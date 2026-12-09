"""Journalisation des expériences et artefacts dans MLflow (CDC EF-14).

Usage :
  python log_mlflow.py --out outputs_real_full
  mlflow ui --backend-store-uri ./mlruns --port 5000
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import mlflow
import pandas as pd


def log_outputs_to_mlflow(out_dir: str, tracking_dir: str = "mlruns", experiment_name: str = "PFA_Bluesky_Viralite_14J") -> None:
    out = Path(out_dir)
    results_path = out / "results.csv"
    report_path = out / "run_report.json"
    if not results_path.is_file() or not report_path.is_file():
        raise FileNotFoundError(f"Fichiers results.csv / run_report.json introuvables dans {out}")

    tracking_uri = f"sqlite:///{Path(tracking_dir).resolve().as_posix()}"
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(experiment_name)

    results = pd.read_csv(results_path)
    with open(report_path, "r", encoding="utf-8") as fh:
        report = json.load(fh)

    common_params = {
        "source": str(report.get("source", "")),
        "raw_files": report.get("raw_files", 0),
        "windows_processed": report.get("windows_processed", 0),
        "n_topics_fit": report.get("split", {}).get("fit", 0),
        "n_topics_val": report.get("split", {}).get("val", 0),
        "n_topics_test": report.get("split", {}).get("test", 0),
        "viral_quantile": report.get("target", {}).get("quantile_fit_only", 0.95),
        "viral_threshold_6h": round(float(report.get("target", {}).get("threshold", 0.0)), 2),
        "embargo_h": report.get("split_bounds", {}).get("embargo_h", 6.0),
    }

    for _, row in results.iterrows():
        model_name = str(row["modèle"])
        with mlflow.start_run(run_name=model_name):
            mlflow.log_params({
                **common_params,
                "model_name": model_name,
                "backend": str(row["backend"]),
                "n_variables": int(row["n_variables"]),
            })
            metrics = {
                "pr_auc": float(row["pr_auc"]),
                "pr_auc_lo": float(row["pr_auc_lo"]),
                "pr_auc_hi": float(row["pr_auc_hi"]),
                "roc_auc": float(row["roc_auc"]),
                "brier": float(row["brier"]),
                "f1": float(row["f1"]),
                "recall": float(row["recall"]),
                "precision_at_k": float(row["precision_at_k"]),
                "n_alerts": int(row["n_alerts"]),
            }
            if pd.notna(row.get("alert_lead_median_min")):
                metrics["alert_lead_median_min"] = float(row["alert_lead_median_min"])
            mlflow.log_metrics(metrics)

            for art in ("results.csv", "results.md", "feature_importance.csv", "pr_curves.png", "run_report.json"):
                art_path = out / art
                if art_path.is_file():
                    mlflow.log_artifact(str(art_path))

    print(f"MLflow: {len(results)} runs enregistrés dans '{experiment_name}' ({tracking_uri}).")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="outputs_real_full")
    ap.add_argument("--tracking-dir", default="mlflow.db")
    ap.add_argument("--experiment", default="PFA_Bluesky_Viralite_14J")
    args = ap.parse_args()
    log_outputs_to_mlflow(args.out, tracking_dir=args.tracking_dir, experiment_name=args.experiment)


if __name__ == "__main__":
    main()
