# Relancer le run Colab avec reprise

Le run précédent utilisait seulement le disque temporaire `/content`; il n'avait pas de reprise. Le nouveau `run_colab_streaming.py` sauvegarde son état et ses affectations sur Google Drive toutes les 12 fenêtres, puis y copie les résultats finaux. Il exige que Drive soit monté.

## Avant le premier lancement de cette version

1. Reconnecter un runtime T4.
2. Dans le notebook, retélécharger les quatre morceaux depuis Drive et extraire l'archive comme précédemment. Le dossier `/content/PFA_Virale` doit exister.
3. Exécuter cette cellule une seule fois pour monter Drive et y déposer le nouveau script :

```python
from google.colab import drive, files
from pathlib import Path
import shutil

drive.mount('/content/drive')
ROOT = Path('/content/PFA_Virale')
CHECKPOINT_DIR = Path('/content/drive/MyDrive/PFA_Virale_resume_14j')
CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
RUNNER_ON_DRIVE = CHECKPOINT_DIR / 'run_colab_streaming.py'
if not RUNNER_ON_DRIVE.is_file():
    uploaded = files.upload()
    assert 'run_colab_streaming.py' in uploaded, 'Choisis le run_colab_streaming.py mis à jour.'
    shutil.copy2('/content/run_colab_streaming.py', RUNNER_ON_DRIVE)
shutil.copy2(RUNNER_ON_DRIVE, ROOT / 'pipeline_ml' / 'run_colab_streaming.py')
print('Script reprenable prêt :', RUNNER_ON_DRIVE)
```

Dans la fenêtre de sélection, choisir le fichier local :
`C:\Users\hp\Downloads\PFA_Virale\pipeline_ml\run_colab_streaming.py`.

## Cellule d'entraînement

Remplacer l'ancienne cellule qui modifiait le script par celle-ci :

```python
import subprocess, sys
from pathlib import Path

ROOT = Path('/content/PFA_Virale')
CHECKPOINT_DIR = Path('/content/drive/MyDrive/PFA_Virale_resume_14j')
script_path = ROOT / 'pipeline_ml' / 'run_colab_streaming.py'
cmd = [
    sys.executable, str(script_path),
    '--data-dir', str(ROOT / 'data'),
    '--out', str(ROOT / 'pipeline_ml' / 'outputs_real_full'),
    '--window-min', '30', '--min-cluster-size', '15', '--min-samples', '5',
    '--min-posts', '15', '--viral-quantile', '0.95', '--embargo-h', '6',
    '--n-boot', '500', '--checkpoint-dir', str(CHECKPOINT_DIR),
    '--checkpoint-every', '12'
]
print('Commande :', ' '.join(cmd), flush=True)
subprocess.run(cmd, cwd=ROOT / 'pipeline_ml', check=True)
```

## Après une déconnexion

Reconnecter un runtime GPU, réexécuter les cellules de téléchargement/extraction, dépendances et montage de Drive, puis recopier le script depuis `RUNNER_ON_DRIVE` vers `ROOT / 'pipeline_ml' / 'run_colab_streaming.py'` et relancer la cellule d'entraînement. Le script reprend au dernier checkpoint valide; au plus 11 fenêtres peuvent être recalculées.

Si le run est terminé mais le notebook n'a pas téléchargé les résultats, exporter la copie durable :

```python
from google.colab import files
import shutil

out_dir = CHECKPOINT_DIR / 'final_outputs'
assert (out_dir / 'run_report.json').is_file(), 'Le rapport final n’est pas encore présent.'
archive = shutil.make_archive('/content/outputs_real_full', 'zip', out_dir)
files.download(archive)
```

Ne pas réutiliser ce dossier de checkpoints pour un dataset ou des paramètres différents. Le script vérifie une signature du corpus et des réglages et refusera une reprise incompatible.
