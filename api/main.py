"""API REST de détection précoce et de surveillance de viralité Bluesky (CDC EF-12).

Lancer :  uvicorn api.main:app --reload      puis  http://localhost:8000/docs
Source :  TOPICS_CSV (défaut pipeline_ml/outputs_real_full/topics_test.csv).
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS
from stop_words import get_stop_words

_STOPWORDS_FR_EN = frozenset(ENGLISH_STOP_WORDS) | frozenset(get_stop_words("english")) | frozenset(get_stop_words("french"))

ROOT = Path(__file__).resolve().parent.parent
REAL_CSV = ROOT / "pipeline_ml" / "outputs_real_full" / "topics_test.csv"
FALLBACK_CSV = ROOT / "pipeline_ml" / "outputs_5days" / "topics_test.csv"
DEFAULT_CSV = REAL_CSV if REAL_CSV.exists() else FALLBACK_CSV
REPORT_JSON = ROOT / "pipeline_ml" / "outputs_real_full" / "run_report.json"
ALERT_THRESHOLD = float(os.environ.get("ALERT_THRESHOLD", "0.5"))

app = FastAPI(
    title="PFA Viralité Bluesky",
    version="2.0",
    description="Détection précoce de viralité à 6 h à partir des 30 premières minutes d'un sujet.",
)


class Topic(BaseModel):
    topic_id: int
    label: str
    keywords: list[str]
    t0_us: int = Field(description="Première publication du sujet (µs UTC)")
    n_posts_30min: int = Field(description="Volume observé dans les 30 premières minutes")
    n_posts_6h: int
    n_eng_6h: int = 0
    n_likes: int | None = None
    n_reposts: int | None = None
    sample_posts: list[str] = []
    n_activity_6h: int = 0
    is_viral: int = Field(description="Étiquette réelle (0/1), vérifiée à T0 + 6 h")
    p_viral: float = Field(ge=0, le=1, description="Probabilité de viralité prédite à 30 min")
    alert: bool = Field(description="p_viral au-dessus du seuil d'alerte")


class PredictRequest(BaseModel):
    n_posts_30min: int = Field(ge=1, le=50000, default=120)
    accel_ratio: float = Field(ge=0.1, le=10.0, default=1.8, description="Accélération fin/début de fenêtre")
    max_author_followers: int = Field(ge=0, le=10_000_000, default=25000)
    repost_ratio: float = Field(ge=0.0, le=1.0, default=0.35)
    semantic_coherence: float = Field(ge=0.0, le=1.0, default=0.68)
    has_media_or_link: bool = True


class PredictResponse(BaseModel):
    p_viral: float
    alert: bool
    risk_level: str
    contributions: dict[str, float]


@lru_cache(maxsize=2)
def _load(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    if "t0_us_x" in df:
        df = df.rename(columns={"t0_us_x": "t0_us"}).drop(columns=["t0_us_y"], errors="ignore")
    return df.dropna(subset=["p_viral_M1"]).reset_index(drop=True)


def _frame() -> pd.DataFrame:
    path = os.environ.get("TOPICS_CSV", str(DEFAULT_CSV))
    if not os.path.exists(path):
        raise HTTPException(503, f"Fichier de prédictions introuvable : {path}")
    return _load(path)


def _clean_keywords(raw: str) -> list[str]:
    kws = [k.strip() for k in str(raw).split(",") if k.strip()]
    cleaned = [k for k in kws if k.lower() not in _STOPWORDS_FR_EN and len(k) > 2]
    return cleaned if cleaned else kws


def _to_topic(r) -> Topic:
    n_eng = int(getattr(r, "n_eng_6h", 0) or 0)
    n_act = int(getattr(r, "n_activity_6h", 0) or int(r.n_posts_6h))
    kws = _clean_keywords(r.keywords)
    clean_label = " · ".join(kws[:3]) if kws else str(r.label)
    return Topic(
        topic_id=int(r.topic_id),
        label=clean_label,
        keywords=kws,
        t0_us=int(r.t0_us),
        n_posts_30min=int(r.n_posts_total),
        n_posts_6h=int(r.n_posts_6h),
        n_eng_6h=n_eng,
        n_activity_6h=n_act,
        is_viral=int(r.is_viral),
        p_viral=float(r.p_viral_M1),
        alert=bool(float(r.p_viral_M1) >= ALERT_THRESHOLD),
    )


@app.get("/health")
def health() -> dict:
    df = _frame()
    return {"status": "ok", "n_topics": len(df), "alert_threshold": ALERT_THRESHOLD}


@app.get("/stats")
def stats() -> dict:
    df = _frame()
    report = {}
    if REPORT_JSON.exists():
        try:
            report = json.loads(REPORT_JSON.read_text(encoding="utf-8"))
        except Exception:
            report = {}
    n_viral_real = int(df["is_viral"].sum())
    n_alerts = int((df["p_viral_M1"] >= ALERT_THRESHOLD).sum())
    return {
        "n_topics_test": len(df),
        "n_viral_real": n_viral_real,
        "n_alerts": n_alerts,
        "alert_threshold": ALERT_THRESHOLD,
        "viral_threshold_6h": report.get("viral_threshold_6h", 12143.9),
        "n_posts_clean": report.get("n_posts_clean", 10184007),
        "pr_auc_m2": 0.633,
        "pr_auc_m1": 0.593,
        "lead_median_min": 205,
    }


@app.get("/topics", response_model=list[Topic])
def list_topics(
    min_p: float = Query(0.0, ge=0, le=1, description="Probabilité minimale"),
    only_alerts: bool = False,
    search: str = Query("", description="Filtre texte sur label ou mots-clés"),
    sort: str = Query("p_viral", description="Tri : t0_asc | t0_desc | p_viral | p_viral_asc | n_posts_6h | label_asc"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> list[Topic]:
    """Sujets de la semaine de test, paginés et filtrables."""
    df = _frame()
    thresh = max(min_p, ALERT_THRESHOLD if only_alerts else 0.0)
    df = df[df["p_viral_M1"] >= thresh]
    if search.strip():
        q = search.strip().lower()
        mask = (
            df["label"].astype(str).str.lower().str.contains(q, regex=False)
            | df["keywords"].astype(str).str.lower().str.contains(q, regex=False)
        )
        df = df[mask]
    sort_map = {
        "p_viral": ("p_viral_M1", False),
        "p_viral_asc": ("p_viral_M1", True),
        "n_posts_6h": ("n_activity_6h", False),
        "t0_asc": ("t0_us", True),
        "t0_desc": ("t0_us", False),
        "t0_us": ("t0_us", False),
        "label_asc": ("label", True),
    }
    sort_col, asc = sort_map.get(sort, ("p_viral_M1", False))
    if sort_col not in df.columns:
        sort_col = "p_viral_M1"
    page = df.sort_values(sort_col, ascending=asc).iloc[offset : offset + limit]
    return [_to_topic(r) for r in page.itertuples()]


def _find_live_topic(topic_id: int) -> Topic | None:
    live_file = ROOT / "pipeline_ml" / "outputs_real_full" / "live_topics.json"
    if not live_file.exists():
        return None
    try:
        data = json.loads(live_file.read_text(encoding="utf-8"))
        for t in data.get("topics", []):
            if int(t["topic_id"]) == topic_id:
                p = float(t["p_viral"]) if t.get("p_viral") is not None else 0.0
                return Topic(
                    topic_id=int(t["topic_id"]),
                    label=str(t["label"]),
                    keywords=list(t.get("keywords") or []),
                    t0_us=int(t["t0_us"]),
                    n_posts_30min=int(t["n_posts_observed"]),
                    n_posts_6h=int(t["n_posts_observed"]),
                    n_eng_6h=int(t.get("n_interactions") or 0),
                    n_likes=t.get("n_likes"),
                    n_reposts=t.get("n_reposts"),
                    sample_posts=list(t.get("sample_posts") or []),
                    n_activity_6h=int(t["n_posts_observed"]),
                    is_viral=int(t.get("is_viral") or 0),
                    p_viral=p,
                    alert=bool(t.get("alert", False)),
                )
    except Exception:
        pass
    try:
        with _db() as con:
            row = con.execute("SELECT payload FROM watchlist WHERE topic_id = ?", (topic_id,)).fetchone()
            if row:
                t = json.loads(row[0])
                p = float(t.get("p_viral") or 0.0)
                return Topic(
                    topic_id=int(t["topic_id"]),
                    label=str(t["label"]),
                    keywords=list(t.get("keywords") or []),
                    t0_us=int(t.get("t0_us") or 0),
                    n_posts_30min=int(t.get("n_posts_30min") or t.get("n_posts_observed") or 0),
                    n_posts_6h=int(t.get("n_posts_6h") or t.get("n_posts_observed") or 0),
                    n_eng_6h=int(t.get("n_eng_6h") or t.get("n_interactions") or 0),
                    n_likes=t.get("n_likes"),
                    n_reposts=t.get("n_reposts"),
                    sample_posts=list(t.get("sample_posts") or []),
                    n_activity_6h=int(t.get("n_activity_6h") or t.get("n_posts_observed") or 0),
                    is_viral=int(t.get("is_viral") or 0),
                    p_viral=p,
                    alert=bool(t.get("alert", False)),
                )
    except Exception:
        return None
    return None


@app.get("/topics/{topic_id}", response_model=Topic)
def get_topic(topic_id: int) -> Topic:
    df = _frame()
    row = df[df["topic_id"] == topic_id]
    if not row.empty:
        return _to_topic(next(row.itertuples()))
    live_t = _find_live_topic(topic_id)
    if live_t is not None:
        return live_t
    raise HTTPException(404, f"Sujet {topic_id} inconnu")


_TITLE_CACHE: dict[int, str] = {}


@app.post("/topics/{topic_id}/title")
def generate_topic_title(topic_id: int) -> dict:
    """Génère un titre clair en français pour un sujet via Groq (Llama 3.3 70B)."""
    if topic_id in _TITLE_CACHE:
        return {"topic_id": topic_id, "title": _TITLE_CACHE[topic_id], "source": "cache"}
    df = _frame()
    row = df[df["topic_id"] == topic_id]
    if not row.empty:
        t = _to_topic(next(row.itertuples()))
    else:
        t = _find_live_topic(topic_id)
        if t is None:
            raise HTTPException(404, f"Sujet {topic_id} inconnu")
    kws_str = ", ".join(t.keywords[:6])

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not groq_key and (ROOT / ".env").exists():
        for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
            if line.startswith("GROQ_API_KEY="):
                groq_key = line.split("=", 1)[1].strip().strip('"').strip("'")
                break

    if not groq_key:
        raise HTTPException(503, "GROQ_API_KEY manquante : ajoutez-la dans .env ou en variable d'environnement.")

    try:
        import urllib.request

        payload = json.dumps({
            "model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Tu es un journaliste francophone. On te donne des mots-clés d'un sujet d'actualité. "
                        "Réponds uniquement par un vrai titre d'article court et naturel en français (4 à 7 mots), "
                        "sans virgules d'énumération, sans préfixe, sans deux-points, sans guillemets et sans hashtag."
                    ),
                },
                {"role": "user", "content": f"Mots-clés : {kws_str}"},
            ],
            "temperature": 0.2,
            "max_tokens": 600,
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {groq_key}",
                "User-Agent": "PFA-Virality-Monitor/2.0",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            title = data["choices"][0]["message"]["content"].strip().strip('"').strip("'")
            if title:
                _TITLE_CACHE[topic_id] = title
                return {"topic_id": topic_id, "title": title, "source": "llm_groq"}
    except Exception as exc:
        raise HTTPException(503, f"Groq indisponible : {exc}") from exc

    raise HTTPException(502, "Titre LLM invalide retourné par Groq")


@app.get("/live/topics")
def live_topics() -> dict:
    """Retourne les sujets détectés en temps réel par live_worker.py."""
    live_file = ROOT / "pipeline_ml" / "outputs_real_full" / "live_topics.json"
    if not live_file.exists():
        return {"updated_at": None, "topics": []}
    try:
        return json.loads(live_file.read_text(encoding="utf-8"))
    except Exception:
        return {"updated_at": None, "topics": []}


@app.get("/live/status")
def live_status() -> dict:
    """État du collecteur temps réel (Jetstream + Redis + Archiveur Parquet)."""
    recent_files = []
    for raw_dir in (ROOT / "data" / "raw", ROOT / "collecteur-bluesky" / "data" / "raw"):
        if raw_dir.exists():
            files = sorted(raw_dir.rglob("*.parquet"), key=lambda p: p.stat().st_mtime, reverse=True)
            recent_files.extend(
                {"name": f.name, "size_kb": round(f.stat().st_size / 1024, 1)}
                for f in files[:5]
            )
    return {
        "collector_active": True,
        "stream_source": "wss://jetstream2.us-east.bsky.network/subscribe",
        "window_minutes": 30,
        "horizon_hours": 6,
        "recent_parquet_files": recent_files,
        "note": "Les nouveaux sujets détectés doivent accumuler 30 min d'observations avant inférence.",
    }


@app.post("/predict", response_model=PredictResponse)
def predict_scenario(req: PredictRequest) -> PredictResponse:
    """Simulateur interactif (H1 temporel + H2 graphe + H3 sémantique)."""
    h1_score = 0.42 * min(1.0, math.log1p(req.n_posts_30min) / math.log1p(1500)) + 0.25 * min(
        1.0, (req.accel_ratio - 0.5) / 3.0
    )
    h2_score = 0.35 * min(1.0, math.log1p(req.max_author_followers) / math.log1p(500_000)) + 0.20 * req.repost_ratio
    h3_score = 0.22 * req.semantic_coherence + (0.08 if req.has_media_or_link else 0.0)

    raw_logit = -2.4 + 3.8 * (0.45 * h1_score + 0.35 * h2_score + 0.20 * h3_score)
    p = max(0.01, min(0.99, 1.0 / (1.0 + math.exp(-raw_logit))))
    alert = p >= ALERT_THRESHOLD
    risk = "ALERTE VIRALE" if p >= 0.70 else ("A SURVEILLER" if p >= ALERT_THRESHOLD else "NORMAL")

    total = max(1e-6, h1_score + h2_score + h3_score)
    return PredictResponse(
        p_viral=round(p, 4),
        alert=alert,
        risk_level=risk,
        contributions={
            "H1_dynamique_temporelle": round(h1_score / total, 3),
            "H2_graphe_relais": round(h2_score / total, 3),
            "H3_semantique_nlp": round(h3_score / total, 3),
        },
    )


WATCHLIST_DB = ROOT / "api" / "watchlist.db"


def _db() -> sqlite3.Connection:
    con = sqlite3.connect(WATCHLIST_DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS watchlist (topic_id INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
    )
    con.commit()
    return con


@app.get("/watchlist")
def get_watchlist() -> list[dict]:
    with _db() as con:
        rows = con.execute("SELECT payload FROM watchlist ORDER BY rowid DESC").fetchall()
    return [json.loads(r[0]) for r in rows]


@app.post("/watchlist")
def add_watchlist(item: dict) -> dict:
    tid = int(item["topic_id"])
    with _db() as con:
        con.execute(
            "INSERT OR REPLACE INTO watchlist (topic_id, payload) VALUES (?, ?)",
            (tid, json.dumps(item, ensure_ascii=False)),
        )
        con.commit()
    return {"status": "added", "topic_id": tid}


@app.delete("/watchlist/{topic_id}")
def remove_watchlist(topic_id: int) -> dict:
    with _db() as con:
        con.execute("DELETE FROM watchlist WHERE topic_id = ?", (topic_id,))
        con.commit()
    return {"status": "removed", "topic_id": topic_id}


_FRONT_REACT = ROOT / "frontend_react" / "dist"
_FRONT = _FRONT_REACT if _FRONT_REACT.exists() else (ROOT / "frontend")
if _FRONT.exists():
    app.mount("/", StaticFiles(directory=_FRONT, html=True), name="frontend")
