# Résultats (14 jours Bluesky, suivi causal)

| modèle | backend | pr_auc | pr_auc_lo | pr_auc_hi | roc_auc | brier | f1 | precision_at_k | alert_lead_median_min | n_pos_test |
|---|---|---|---|---|---|---|---|---|---|---|
| B0 prévalence | prior | 0.041 | 0.032 | 0.049 | 0.500 | 0.039 | 0.078 | 0.058 | 202.500 | 77 |
| B1 règle de vélocité | logit(log n_posts) | 0.334 | 0.252 | 0.445 | 0.905 | 0.128 | 0.381 | 0.274 | 207.500 | 77 |
| B2 logistique temporelle | sklearn-LogisticRegression | 0.519 | 0.405 | 0.629 | 0.946 | 0.078 | 0.509 | 0.321 | 152.500 | 77 |
| M1 toutes variables | xgboost | 0.593 | 0.477 | 0.704 | 0.947 | 0.031 | 0.553 | 0.316 | 195.000 | 77 |
| M2 toutes variables | lightgbm | 0.633 | 0.516 | 0.731 | 0.957 | 0.027 | 0.605 | 0.321 | 205.000 | 77 |
| M1 sans graphe | xgboost | 0.628 | 0.516 | 0.724 | 0.940 | 0.031 | 0.552 | 0.321 | 207.500 | 77 |
| M1 sans sémantique | xgboost | 0.591 | 0.487 | 0.685 | 0.947 | 0.031 | 0.533 | 0.311 | 162.500 | 77 |
| M1 temporel seul | xgboost | 0.591 | 0.473 | 0.685 | 0.935 | 0.032 | 0.548 | 0.300 | 205.000 | 77 |
