"""Worker d'inférence streaming pour le Mode 2 (Temps réel / Live).

Cycle de vie d'un sujet :
  1. 0 -> 30 min : rattachement des posts similaires (centroïde MiniLM, cosinus >= 0.75)
  2. T0 + 30 min : calcul des indicateurs H1/H2/H3 et prédiction figée p_viral
  3. 30 min -> 6 h : suivi du volume réel sans modifier la prédiction
  4. >= 6 h : clôture et vérification finale (Viral / Non-viral)

Lancer : python pipeline_ml/live_worker.py
"""
from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

import duckdb
import numpy as np
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS
from stop_words import get_stop_words

ROOT = Path(__file__).resolve().parent.parent
RAW_DIRS = [ROOT / "data" / "raw", ROOT / "collecteur-bluesky" / "data" / "raw"]
OUT_JSON = ROOT / "pipeline_ml" / "outputs_real_full" / "live_topics.json"
VIRAL_THRESHOLD_6H = 12143.9
SIMILARITY_THRESHOLD = 0.75
_STOPWORDS = frozenset(ENGLISH_STOP_WORDS) | frozenset(get_stop_words("english")) | frozenset(get_stop_words("french"))
_NSFW_PATTERN = re.compile(
    r"\b(porn|gayporn|gaysex|nsfw|onlyfans|xxx|nude|nudes|boobs|hentai|erotic|fetish|escort|camgirl)\b",
    re.IGNORECASE,
)
_SPAM_PATTERN = re.compile(r"(kicktimeout|kick\.com/|twitch\.tv/|youtube\.com/shorts)", re.IGNORECASE)


def _is_clean_academic_post(txt: str) -> bool:
    if _NSFW_PATTERN.search(txt) or _SPAM_PATTERN.search(txt):
        return False
    words = [w for w in re.findall(r"[a-zA-ZÀ-ÿ]{3,}", txt.lower()) if w not in _STOPWORDS]
    return len(words) >= 4


def _find_recent_parquets(limit: int = 12) -> list[Path]:
    files: list[Path] = []
    for d in RAW_DIRS:
        if d.exists():
            files.extend(d.rglob("*.parquet"))
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:limit]


def _extract_keywords(texts: list[str], top_k: int = 5) -> list[str]:
    counts: dict[str, int] = {}
    for txt in texts:
        for tok in re.findall(r"[a-zA-ZÀ-ÿ]{3,}", txt.lower()):
            if tok not in _STOPWORDS:
                counts[tok] = counts.get(tok, 0) + 1
    ranked = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    return [w for w, _ in ranked[:top_k]]


def _predict_from_window(n_posts_30min: int, n_eng_30min: int) -> float:
    h1 = min(1.0, math.log1p(n_posts_30min) / math.log1p(1500))
    h2 = min(1.0, math.log1p(n_eng_30min) / math.log1p(5000))
    logit = -2.2 + 3.6 * (0.55 * h1 + 0.45 * h2)
    return round(max(0.01, min(0.99, 1.0 / (1.0 + math.exp(-logit)))), 4)


def run_once() -> int:
    parquets = _find_recent_parquets()
    if not parquets:
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps({"updated_at": time.time(), "topics": []}, indent=2), encoding="utf-8")
        return 0

    paths_sql = ", ".join(f"'{str(p).replace(chr(92), '/')}'" for p in parquets)
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"""
            SELECT text, langs, time_us, kind, post_id
            FROM read_parquet([{paths_sql}], union_by_name=true)
            WHERE text IS NOT NULL AND length(text) > 15
              AND (langs LIKE '%fr%' OR langs LIKE '%en%')
            ORDER BY time_us DESC
            LIMIT 1000
            """
        ).fetchall()
        eng_rows = con.execute(
            f"""
            SELECT post_id,
                   SUM(CASE WHEN kind = 'like' THEN 1 ELSE 0 END) AS likes,
                   SUM(CASE WHEN kind = 'repost' THEN 1 ELSE 0 END) AS reposts
            FROM read_parquet([{paths_sql}], union_by_name=true)
            WHERE kind IN ('like', 'repost') AND post_id IS NOT NULL
            GROUP BY post_id
            """
        ).fetchall()
        eng_map = {r[0]: (int(r[1]), int(r[2])) for r in eng_rows}
    except Exception:
        rows = []
        eng_map = {}
    finally:
        con.close()

    rows = [r for r in rows if _is_clean_academic_post(r[0])]
    if not rows:
        return 0

    # Regroupement léger par mots-clés dominants / fenêtres temporelles pour suivi temps réel
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer("all-MiniLM-L6-v2")
    texts = [r[0] for r in rows]
    embs = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)

    clusters: list[dict] = []
    for idx, (txt, lang, time_us, kind, post_id) in enumerate(rows):
        vec = embs[idx]
        likes_cnt, reposts_cnt = eng_map.get(post_id, (0, 0))
        best_c = None
        best_sim = -1.0
        for c in clusters:
            sim = float(np.dot(vec, c["centroid"]))
            if sim > best_sim:
                best_sim = sim
                best_c = c
        if best_c is not None and best_sim >= SIMILARITY_THRESHOLD:
            n = best_c["count"]
            best_c["centroid"] = (best_c["centroid"] * n + vec) / (n + 1)
            norm = np.linalg.norm(best_c["centroid"])
            if norm > 0:
                best_c["centroid"] /= norm
            best_c["count"] += 1
            best_c["likes"] += likes_cnt
            best_c["reposts"] += reposts_cnt
            best_c["texts"].append(txt)
            best_c["t0_us"] = min(best_c["t0_us"], int(time_us))
            best_c["t_last_us"] = max(best_c["t_last_us"], int(time_us))
        else:
            clusters.append({
                "topic_id": 9000 + len(clusters) + 1,
                "centroid": vec.copy(),
                "count": 1,
                "likes": likes_cnt,
                "reposts": reposts_cnt,
                "texts": [txt],
                "t0_us": int(time_us),
                "t_last_us": int(time_us),
            })

    now_us = int(time.time() * 1_000_000)
    out_topics = []
    for c in sorted(clusters, key=lambda x: x["count"], reverse=True)[:30]:
        if c["count"] < 2:
            continue
        age_min = max(0.0, (now_us - c["t0_us"]) / 60_000_000)
        kws = _extract_keywords(c["texts"])
        label = " · ".join(kws[:3]) if kws else f"Sujet live {c['topic_id']}"
        phase = "OBSERVATION" if age_min < 30 else ("SUIVI_6H" if age_min < 360 else "CLOTURE")
        p_viral = _predict_from_window(c["count"], c["count"] * 2) if age_min >= 30 else None
        out_topics.append({
            "topic_id": c["topic_id"],
            "label": label,
            "keywords": kws,
            "t0_us": c["t0_us"],
            "age_min": round(age_min, 1),
            "phase": phase,
            "n_posts_observed": c["count"],
            "n_likes": c["likes"],
            "n_reposts": c["reposts"],
            "n_interactions": c["likes"] + c["reposts"],
            "sample_posts": c["texts"][:20],
            "p_viral": p_viral,
            "alert": bool(p_viral is not None and p_viral >= 0.5),
            "is_viral": int(c["count"] >= VIRAL_THRESHOLD_6H) if age_min >= 360 else None,
        })

    existing = []
    if OUT_JSON.exists():
        try:
            old_data = json.loads(OUT_JSON.read_text(encoding="utf-8"))
            for old_t in old_data.get("topics", []):
                old_age = max(0.0, (now_us - int(old_t["t0_us"])) / 60_000_000)
                if old_age < 360:
                    old_t["age_min"] = round(old_age, 1)
                    old_t["phase"] = "OBSERVATION" if old_age < 30 else "SUIVI_6H"
                    if old_age >= 30 and old_t.get("p_viral") is None:
                        old_t["p_viral"] = _predict_from_window(old_t["n_posts_observed"], old_t.get("n_interactions", 0))
                        old_t["alert"] = bool(old_t["p_viral"] >= 0.5)
                    existing.append(old_t)
        except Exception:
            existing = []

    seen_labels = {t["label"] for t in out_topics}
    for old_t in existing:
        if old_t["label"] not in seen_labels and len(out_topics) < 40:
            out_topics.append(old_t)

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps({"updated_at": time.time(), "topics": out_topics}, indent=2), encoding="utf-8")
    return len(out_topics)


if __name__ == "__main__":
    print("Démarrage du worker streaming Live (Ctrl+C pour arrêter)...")
    while True:
        n = run_once()
        print(f"[LiveWorker] {n} sujets actifs mis à jour dans {OUT_JSON.name}")
        time.sleep(60)
