"""Tests de l'évaluation (CDC § 9.5, ENF-06) et du suivi MLflow (EF-14, ENF-05)."""
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from modeling.baselines import PriorClassifier, VelocityRule  # noqa: E402
from modeling.evaluate import (best_f1_threshold, bootstrap_ci, evaluate, paired_bootstrap_diff,  # noqa: E402
                               precision_at_k)
from modeling.tracking import Tracker, _clean_metrics, fingerprint_frame, mlflow_available  # noqa: E402


# ---------------------------------------------------------------- métriques ---------------------
def test_evaluate_perfect_ranking():
    y = np.array([0, 0, 0, 0, 1, 1])
    p = np.array([0.1, 0.2, 0.15, 0.3, 0.9, 0.8])
    r = evaluate(y, p, threshold=0.5, n_boot=30)
    assert r["pr_auc"] == pytest.approx(1.0)
    assert r["roc_auc"] == pytest.approx(1.0)
    assert r["f1"] == pytest.approx(1.0) and r["recall"] == pytest.approx(1.0)
    assert r["n_alerts"] == 2 and r["n_pos_test"] == 2 and r["n_test"] == 6


def test_evaluate_random_scores_are_near_prevalence():
    rng = np.random.default_rng(0)
    y = (rng.random(4000) < 0.1).astype(int)
    r = evaluate(y, rng.random(4000), threshold=0.9, n_boot=30)
    assert r["pr_auc"] == pytest.approx(y.mean(), abs=0.03)
    assert r["roc_auc"] == pytest.approx(0.5, abs=0.05)


def test_alert_lead_is_measured_on_true_alerts_only():
    """L'avance d'alerte = pic - fin de la fenêtre, uniquement pour les vrais positifs alertés."""
    y = np.array([1, 1, 0, 1])
    p = np.array([0.9, 0.8, 0.95, 0.1])           # le 3e est une fausse alerte, le 4e un positif manqué
    t_peak = np.array([200.0, 100.0, 5.0, 999.0])
    r = evaluate(y, p, threshold=0.5, t_peak_min=t_peak, obs_min=30, n_boot=10)
    assert r["alert_lead_median_min"] == pytest.approx(np.median([170.0, 70.0]))


def test_alert_lead_is_nan_without_true_alert():
    r = evaluate(np.array([1, 0, 0, 1]), np.array([0.1, 0.2, 0.3, 0.05]), threshold=0.9,
                 t_peak_min=np.array([100.0] * 4), n_boot=10)
    assert np.isnan(r["alert_lead_median_min"])


def test_precision_at_k_edge_cases():
    y, p = [1, 0, 1, 0], [0.9, 0.8, 0.7, 0.1]
    assert precision_at_k(y, p, 1) == 1.0
    assert precision_at_k(y, p, 100) == 0.5          # k borné à la taille du jeu
    assert precision_at_k(y, p, 0) == 1.0            # k minimal = 1


def test_best_f1_threshold_picks_separating_value():
    y = np.array([0, 0, 0, 1, 1])
    p = np.array([0.1, 0.2, 0.3, 0.7, 0.9])
    thr = best_f1_threshold(y, p)
    assert 0.3 < thr <= 0.7


def test_bootstrap_ci_is_reproducible_and_contains_estimate():
    rng = np.random.default_rng(1)
    y = (rng.random(300) < 0.2).astype(int)
    p = np.clip(y * 0.4 + rng.random(300) * 0.6, 0, 1)
    a, b = bootstrap_ci(y, p, n_boot=100, seed=7), bootstrap_ci(y, p, n_boot=100, seed=7)
    assert a == b                                     # même graine, même intervalle
    from sklearn.metrics import average_precision_score
    assert a[0] <= average_precision_score(y, p) <= a[1]


def test_bootstrap_ci_without_positives_is_nan():
    lo, hi = bootstrap_ci(np.zeros(20, dtype=int), np.random.default_rng(0).random(20), n_boot=20)
    assert np.isnan(lo) and np.isnan(hi)


def test_paired_bootstrap_detects_better_model():
    rng = np.random.default_rng(2)
    y = (rng.random(600) < 0.15).astype(int)
    good = np.clip(y * 0.6 + rng.random(600) * 0.4, 0, 1)
    bad = rng.random(600)
    est, (lo, hi) = paired_bootstrap_diff(y, good, bad, n_boot=200, seed=0)
    assert est > 0 and lo > 0 and lo <= est <= hi    # M1 > B1 de façon significative (critère OS3)
    est2, (lo2, hi2) = paired_bootstrap_diff(y, good, good, n_boot=50, seed=0)
    assert est2 == 0 and lo2 == 0 and hi2 == 0       # un modèle contre lui-même : écart nul


# ---------------------------------------------------------------- références --------------------
def test_prior_classifier_returns_prevalence():
    m = PriorClassifier().fit(pd.DataFrame({"a": range(10)}), np.array([1] * 2 + [0] * 8))
    p = m.predict_proba(pd.DataFrame({"a": range(5)}))
    assert p.shape == (5, 2) and np.allclose(p[:, 1], 0.2) and np.allclose(p.sum(axis=1), 1)


def test_velocity_rule_ranks_by_observed_size():
    X = pd.DataFrame({"f_t_n_posts": [5, 10, 20, 40, 80, 160, 8, 16]})
    y = np.array([0, 0, 0, 1, 1, 1, 0, 0])
    p = VelocityRule().fit(X, y).predict_proba(X)[:, 1]
    assert np.all(np.diff(p[:6]) > 0)                # plus gros = plus viral
    assert ((0 <= p) & (p <= 1)).all()


# ---------------------------------------------------------------- suivi MLflow ------------------
def test_clean_metrics_drops_non_numeric_and_nonfinite():
    out = _clean_metrics({"modèle": "M1", "backend": "xgboost", "pr_auc": 0.5, "roc_auc": np.nan,
                          "alert_lead_median_min": np.inf, "n_alerts": np.int64(4), "flag": True, "none": None})
    assert out == {"pr_auc": 0.5, "n_alerts": 4.0}


def test_clean_metrics_ascii_names():
    out = _clean_metrics({"précision à k": 0.3})
    assert all(c.isascii() for k in out for c in k)


def test_fingerprint_is_deterministic_and_sensitive():
    df = pd.DataFrame({"topic_id": [1, 2, 3], "n_posts_6h": [10, 20, 30]})
    assert fingerprint_frame(df) == fingerprint_frame(df.copy())
    changed = df.copy()
    changed.loc[0, "n_posts_6h"] = 11
    assert fingerprint_frame(df) != fingerprint_frame(changed)


def test_tracker_disabled_is_noop():
    t = Tracker(enabled=False)
    with t.run("x", params={"a": 1}) as tr:
        tr.log_params({"b": 2})
        tr.log_metrics({"m": 1.0})
        tr.log_results(pd.DataFrame({"modèle": ["A"], "backend": ["prior"], "n_variables": [1]}))
    assert t.enabled is False and t.run_id is None


@pytest.mark.skipif(not mlflow_available(), reason="mlflow non installé")
def test_tracker_records_parent_and_child_runs(tmp_path):
    import mlflow

    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    tracker = Tracker(enabled=True, tracking_uri=uri, experiment="test-pfa")
    results = pd.DataFrame([
        {"modèle": "B0 prévalence", "backend": "prior", "n_variables": 3, "pr_auc": 0.1, "roc_auc": 0.5},
        {"modèle": "M1 toutes variables", "backend": "xgboost", "n_variables": 9, "pr_auc": 0.6, "roc_auc": np.nan},
    ])
    with tracker.run("run-test", params={"seed": 42, "viral_quantile": 0.95}):
        tracker.log_results(results)
        tracker.log_metrics({"m1_vs_b1_pr_auc_diff": 0.2})

    mlflow.set_tracking_uri(uri)
    runs = mlflow.search_runs(experiment_names=["test-pfa"])
    assert len(runs) == 3                             # 1 parent + 2 modèles
    parent = runs[runs["tags.mlflow.runName"] == "run-test"].iloc[0]
    assert parent["params.seed"] == "42" and parent["metrics.m1_vs_b1_pr_auc_diff"] == pytest.approx(0.2)
    child = runs[runs["tags.mlflow.runName"] == "M1 toutes variables"].iloc[0]
    assert child["metrics.pr_auc"] == pytest.approx(0.6)
    assert pd.isna(child["metrics.roc_auc"])          # NaN non enregistré plutôt que de planter
    assert child["tags.mlflow.parentRunId"] == parent["run_id"]
