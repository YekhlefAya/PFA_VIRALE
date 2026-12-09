# DVC — versionner les données et rejouer le pipeline

`dvc.yaml` décrit deux étapes : `synthetic` (teste la chaîne, sans données) et `real` (vos données Bluesky).
`params.yaml` contient tous les réglages : modifiez-le, puis `dvc repro` ne relance que ce qui a changé.

## Une fois (par poste)
```bash
pip install dvc
dvc repro synthetic          # vérifie que tout tourne sans données (~20 s)
dvc metrics show             # PR-AUC, Brier, F1... par modèle
```

## Versionner les vraies données (`data/` n'est pas dans Git)
```bash
dvc add data                 # crée data.dvc (petit fichier, lui, va dans Git) ; data/ reste hors Git
git add data.dvc .gitignore && git commit -m "data: collecte 5 jours"
dvc repro real               # entraîne sur data/ ; sorties dans outputs_dvc/real
```

## Partager les données entre Aya et Imane (remote à choisir)
Aucun remote n'est configuré : à décider ensemble. Exemples :
```bash
dvc remote add -d partage /chemin/dossier/partage          # disque ou dossier réseau
# ou : dvc remote add -d partage gdrive://<id-du-dossier>  (pip install "dvc[gdrive]")
dvc push                     # envoyer      |      dvc pull   # récupérer chez l'autre
```
Comparer deux essais : `dvc params diff` et `dvc metrics diff`. Les détails de chaque run sont dans MLflow.
