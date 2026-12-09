"""Suivi des expériences avec MLflow (CDC EF-14, ENF-05 : traçabilité).

Un run « parent » par exécution de `run_prototype.py` (paramètres, seuil de viralité, découpage, rapport),
un run « enfant » par modèle (métriques, intervalle de confiance, modèle sérialisé). Chaque chiffre du rapport
peut ainsi être relié au code, aux paramètres et aux données qui l'ont produit.

MLflow est optionnel : s'il n'est pas installé, `Tracker` ne fait rien et le pipeline tourne comme avant.
"""
from __future__ import annotations

import hashlib
import math
import os
import subprocess
from contextlib import contextmanager
from typing import Any, Iterator

import pandas as pd

try:  # MLflow est facultatif
    import mlflow
except ImportError:  # pragma: no cover - dépend de l'environnement
    mlflow = None

DEFAULT_EXPERIMENT = "pfa-viralite-bluesky"
# colonnes de results.csv qui ne sont pas des métriques
_NON_METRIC = {"modèle", "backend", "n_variables"}


def mlflow_available() -> bool:
    return mlflow is not None


def _ascii(name: str) -> str:
    """MLflow n'accepte que lettres ASCII, chiffres, _ - . espace / : dans les noms de métriques."""
    table = str.maketrans("éèêëàâäîïôöùûüç", "eeeeaaaiioouuuc")
    out = name.lower().translate(table)
    return "".join(c if c.isalnum() or c in "_-. /" else "_" for c in out)


def git_commit(cwd: str | None = None) -> str:
    """Hash du commit courant (ENF-05), 'inconnu' hors dépôt Git."""
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cwd, stderr=subprocess.DEVNULL,
                                       text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "inconnu"


def fingerprint_frame(df: pd.DataFrame, cols: list[str] | None = None) -> str:
    """Empreinte courte et déterministe d'un tableau : relie un modèle à la version exacte de ses données."""
    cols = cols or sorted(df.columns)
    h = hashlib.sha256()
    h.update(",".join(cols).encode())
    h.update(pd.util.hash_pandas_object(df[cols], index=False).to_numpy().tobytes())
    return h.hexdigest()[:16]


def _clean_metrics(metrics: dict[str, Any]) -> dict[str, float]:
    out = {}
    for k, v in metrics.items():
        if k in _NON_METRIC or isinstance(v, (str, bool)) or v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):          # MLflow refuse NaN / inf
            out[_ascii(k)] = f
    return out


class Tracker:
    """Façade minimale : no-op si MLflow est absent ou désactivé."""

    def __init__(self, enabled: bool = True, tracking_uri: str | None = None, experiment: str = DEFAULT_EXPERIMENT):
        self.enabled = bool(enabled and mlflow is not None)
        self.run_id: str | None = None
        if not self.enabled:
            return
        if tracking_uri:
            mlflow.set_tracking_uri(tracking_uri)
        mlflow.set_experiment(experiment)

    @contextmanager
    def run(self, name: str, params: dict[str, Any] | None = None, tags: dict[str, str] | None = None) -> Iterator["Tracker"]:
        """Run parent de l'exécution complète."""
        if not self.enabled:
            yield self
            return
        with mlflow.start_run(run_name=name) as r:
            self.run_id = r.info.run_id
            mlflow.set_tags({"git_commit": git_commit(), **(tags or {})})
            if params:
                self.log_params(params)
            yield self

    def log_params(self, params: dict[str, Any]) -> None:
        if not self.enabled:
            return
        flat = {_ascii(str(k)): str(v)[:500] for k, v in params.items() if v is not None}
        mlflow.log_params(flat)

    def log_metrics(self, metrics: dict[str, Any]) -> None:
        if self.enabled:
            mlflow.log_metrics(_clean_metrics(metrics))

    def log_artifacts(self, paths: list[str]) -> None:
        if not self.enabled:
            return
        for p in paths:
            if os.path.exists(p):
                mlflow.log_artifact(p)

    def log_model_run(self, name: str, backend: str, n_variables: int, metrics: dict[str, Any],
                      model: Any = None, columns: list[str] | None = None) -> None:
        """Run enfant pour un modèle : une ligne du tableau comparatif."""
        if not self.enabled:
            return
        with mlflow.start_run(run_name=name, nested=True):
            mlflow.set_tags({"modele": name, "backend": backend})
            mlflow.log_param("n_variables", n_variables)
            self.log_metrics(metrics)
            if columns:
                mlflow.log_dict({"variables": list(columns)}, "variables.json")
            if model is not None and backend.startswith(("xgboost", "lightgbm", "sklearn")):
                try:
                    from mlflow import sklearn as mlflow_sklearn
                    mlflow_sklearn.log_model(model, name="model")
                except Exception as exc:    # un modèle non sérialisable ne doit jamais faire échouer l'expérience
                    mlflow.set_tag("model_log_error", str(exc)[:250])

    def log_results(self, results: pd.DataFrame, models: dict | None = None) -> None:
        """Un run enfant par ligne de `results` (sortie de `run_experiments`)."""
        if not self.enabled:
            return
        for _, row in results.iterrows():
            model, cols = (models or {}).get(row["modèle"], (None, None))
            self.log_model_run(row["modèle"], str(row["backend"]), int(row["n_variables"]),
                               row.to_dict(), model=model, columns=cols)
