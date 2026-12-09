# Pipeline ML — Prédiction de la viralité et détection de tendances émergentes sur Bluesky (PFA EMSI)

Pipeline modulaire de Machine Learning pour les jalons J3 & J4 (clean → embed → topics → features → models) :
fenêtre d'observation 30 min, horizon 6 h, découpage chronologique fixe sur 14 jours,
embargo de 6 h, références B0–B2, modèles M1 (XGBoost) et M2 (LightGBM), ablations et bootstrap.

```
pipeline/   io.py · clean.py · embed.py · topics.py · features.py · labels.py · synthetic.py
modeling/   baselines.py (B0, B1, B2) · models.py (M1 XGBoost, M2 LightGBM) · train.py · evaluate.py
tests/      test_pipeline.py            run_prototype.py (orchestration)
```

## Lancer

```bash
pip install -r requirements-pipeline.txt
python run_prototype.py --data-dir ./data            # vos données rapatriées (data/raw, data/authors)
python run_prototype.py --synthetic --oracle-topics --n-topics 1500 --min-posts 8 --viral-quantile 0.90
python -m pytest tests -q                             # 25 tests : pipeline, intégrité temporelle, évaluation, MLflow
```

## Suivi des expériences (MLflow, EF-14)

Chaque exécution de `run_prototype.py` crée un run parent (paramètres, seuil de viralité, tailles des blocs,
empreinte des données, commit Git, artefacts) et un run enfant par modèle (PR-AUC, IC 95 %, ROC-AUC, Brier, F1,
précision@k, avance d'alerte, modèle sérialisé, liste des variables).

```bash
python run_prototype.py --synthetic --oracle-topics --run-name mon-essai   # écrit dans ./mlruns
mlflow ui                                                                  # http://localhost:5000
python run_prototype.py --data-dir ./data --mlflow-uri sqlite:///mlflow.db   # ou une base SQLite / un serveur
python run_prototype.py ... --no-mlflow                                    # désactive le suivi
```
Si `mlflow` n'est pas installé, le suivi est ignoré sans erreur.
Sorties (`outputs/`) : `results.csv|md` (tableau comparatif + IC 95 %), `pr_curves.png`,
`feature_importance.csv`, `topics.csv`, `run_report.json`.

### Run causal complet de 14 jours sur Colab

1. Préparer le paquet local `data/colab_14d_bundle.tar` avec `data/raw/`, `data/authors/` et `pipeline_ml/`.
2. Ouvrir [`colab_viralite_14j.ipynb`](colab_viralite_14j.ipynb), choisir un runtime GPU et téléverser le paquet.
3. Exécuter les cellules dans l'ordre. Le script `run_colab_streaming.py` traite une fenêtre de 30 min à la fois ;
   il ne charge pas les 14 jours d'embeddings ou d'engagements en mémoire.

Le split fixe est jours 1–5 (fit), 6–7 (validation), 8–14 (test). Les 6 dernières heures de fit et de
validation sont écartées pour l'embargo ; les sujets dont l'horizon de 6 h est incomplet sont censurés.
Le quantile 0,95 est estimé sur fit uniquement et n'est jamais abaissé automatiquement après lecture de val/test.
La cible `n_activity_6h` compte les posts et engagements (likes/reposts) des posts rattachés au sujet jusqu'à T0+6 h.
Le mode causal détecte HDBSCAN dans chaque fenêtre, puis associe les fenêtres suivantes aux sujets actifs à partir
de la cohésion sémantique mesurée sur leur cluster initial.

## Ce que fait chaque étape

| Étape | Fichier | Contenu |
|---|---|---|
| Nettoyage | `clean.py` | dédoublonnage sur (time_us, kind, author_hash, post_id), URL retirées, posts courts et spam d'auteur écartés, likes orphelins ou antérieurs au post écartés |
| Plongements | `embed.py` | MiniLM multilingue si disponible, sinon hachage + projection aléatoire **sans état** |
| Sujets | `topics.py` | HDBSCAN (sans fixer le nombre de sujets), mots-clés c-TF-IDF |
| Variables | `features.py` | temporelles (6 taux de 5 min, accélération, ratio d'engagement), graphe (diversité, entropie, abonnés, communautés Louvain, intermédiarité), sémantiques (cohérence, émotion lexicale, liens, médias, urgence) — **uniquement sur [T0, T0+30 min]** |
| Cible / split | `labels.py` | q0,95 estimé sur fit seul ; split 5/2/7 jours ; embargo 6 h ; censure des horizons incomplets |
| Modèles | `modeling/` | B0 prévalence, B1 vélocité, B2 logistique temporelle, M1, M2, ablations (sans graphe / sans sémantique / temporel seul), bootstrap apparié M1 − B1 |

## Limites à connaître (honnêteté scientifique)

1. **Aucune vraie donnée n'était disponible** (`data/` est ignoré par Git). Les scores obtenus avec `--synthetic`
   valident la *chaîne*, pas la science : le lien variables → viralité y est écrit à la main.
2. **Replis actifs si les paquets manquent** (le backend est écrit dans `results.csv`) : XGBoost → HistGradientBoosting,
   LightGBM → HistGradientBoosting (autres réglages), MiniLM → hachage + projection aléatoire. Les chiffres du
   repli ne sont pas des chiffres XGBoost / LightGBM / MiniLM.
3. **Fuite détectée et corrigée pendant le développement** : un TF-IDF + SVD ajusté sur tout le corpus donnait une
   « cohérence » corrélée à 0,84 avec la taille finale du sujet. Le repli est donc sans état ; le backend `tfidf`
   reste disponible mais est marqué NON causal. Test : `test_embedding_fallback_is_stateless`.
4. `run_prototype.py` garde un mode `offline` pour comparer les anciens résultats. Le run Colab causal détecte les
   sujets dans des fenêtres de 30 min, puis les suit jusqu'à 6 h par cohésion sémantique apprise sur leur cluster initial.
   Cette unité d'analyse et son seuil de rattachement doivent être décrits dans le rapport ; ce n'est pas un simple
   clustering global rétrospectif.
   À l'échelle réelle (1,77 M posts en 46 h), HDBSCAN scikit-learn d'un seul bloc sera trop lent : prévoir des
   tranches temporelles ou une réduction de dimension (UMAP) avant.
5. `f_s_emotion_lex` est un proxy lexical, pas le classifieur d'émotions du CDC.
6. Abonnés : instantané pris à la collecte du profil, pas forcément à T0.
7. Hyperparamètres fixes (pas encore de réglage par validation à origine glissante, P5) ; pas de SHAP. MLflow : fait (voir ci-dessus).
8. Seuil de décision F1 choisi sur la validation avec le modèle ajusté sur `fit` seulement ; avec peu de positifs
   (cf. point de décision J4 : ≥ 200 positifs) les IC sont très larges.
