"""API REST de consultation des alertes de viralité (CDC EF-12).

Lancer :  uvicorn api.main:app --reload      puis  http://localhost:8000/docs  (schéma OpenAPI publié)
Source :  TOPICS_CSV (défaut pipeline_ml/outputs_5days/topics_test.csv), produit par run_prototype.py.

Limite assumée : l'API sert les probabilités déjà calculées sur le bloc de test ; le scoring à la volée
d'un nouveau sujet viendra quand le modèle sera rechargé depuis le registre MLflow.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = ROOT / "pipeline_ml" / "outputs_5days" / "topics_test.csv"
ALERT_THRESHOLD = float(os.environ.get("ALERT_THRESHOLD", "0.5"))

app = FastAPI(title="PFA Viralité Bluesky", version="1.0",
              description="Alertes de viralité à 6 h, prédites à partir des 30 premières minutes d'un sujet.")


class Topic(BaseModel):
    topic_id: int
    label: str
    keywords: list[str]
    t0_us: int = Field(description="Première publication du sujet (µs UTC)")
    n_posts_30min: int = Field(description="Taille du sujet dans sa fenêtre d'observation")
    n_posts_6h: int
    is_viral: int = Field(description="Étiquette réelle (0/1), lue à T0 + 6 h")
    p_viral: float = Field(ge=0, le=1, description="Probabilité de viralité prédite par M1")
    alert: bool = Field(description="p_viral au-dessus du seuil d'alerte")


@lru_cache(maxsize=1)
def _load(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    if "t0_us_x" in df:                     # fusion topics + test : deux colonnes t0
        df = df.rename(columns={"t0_us_x": "t0_us"}).drop(columns=["t0_us_y"], errors="ignore")
    return df.dropna(subset=["p_viral_M1"]).reset_index(drop=True)


def _frame() -> pd.DataFrame:
    path = os.environ.get("TOPICS_CSV", str(DEFAULT_CSV))
    if not os.path.exists(path):
        raise HTTPException(503, f"Fichier de prédictions introuvable : {path}")
    return _load(path)


def _to_topic(r) -> Topic:
    return Topic(topic_id=int(r.topic_id), label=str(r.label),
                 keywords=[k.strip() for k in str(r.keywords).split(",") if k.strip()],
                 t0_us=int(r.t0_us), n_posts_30min=int(r.n_posts_total), n_posts_6h=int(r.n_posts_6h),
                 is_viral=int(r.is_viral), p_viral=float(r.p_viral_M1), alert=bool(r.p_viral_M1 >= ALERT_THRESHOLD))


@app.get("/health")
def health() -> dict:
    df = _frame()
    return {"status": "ok", "n_topics": len(df), "alert_threshold": ALERT_THRESHOLD}


@app.get("/topics", response_model=list[Topic])
def list_topics(min_p: float = Query(0.0, ge=0, le=1, description="probabilité minimale"),
                only_alerts: bool = False, limit: int = Query(50, ge=1, le=500)) -> list[Topic]:
    """Sujets classés par probabilité de viralité décroissante."""
    df = _frame()
    df = df[df["p_viral_M1"] >= max(min_p, ALERT_THRESHOLD if only_alerts else 0.0)]
    return [_to_topic(r) for r in df.sort_values("p_viral_M1", ascending=False).head(limit).itertuples()]


@app.get("/topics/{topic_id}", response_model=Topic)
def get_topic(topic_id: int) -> Topic:
    df = _frame()
    row = df[df["topic_id"] == topic_id]
    if row.empty:
        raise HTTPException(404, f"Sujet {topic_id} inconnu")
    return _to_topic(next(row.itertuples()))


_FRONT = ROOT / "frontend"
if _FRONT.exists():                          # le dashboard est servi par la même application
    app.mount("/", StaticFiles(directory=_FRONT, html=True), name="frontend")
