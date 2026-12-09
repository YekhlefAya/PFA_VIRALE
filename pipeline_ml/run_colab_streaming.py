"""Causal, bounded-memory 14-day run for the Colab GPU notebook.

Reads one 30-minute observation batch at a time, embeds it on CUDA, discovers HDBSCAN
clusters using only that batch, and links later batches only to topic states already
observed. It never holds the full corpus of posts, embeddings, or engagements in RAM.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import pickle
import re
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import torch
from sentence_transformers import SentenceTransformer
from sklearn.decomposition import TruncatedSVD
from sklearn.preprocessing import normalize

from modeling.train import permutation_importance_m1, run_experiments
from pipeline import io as pio
from pipeline.clean import clean_posts_and_eng
from pipeline.embed import SBERT_MODEL
from pipeline.features import FeatureConfig, build_topic_table
from pipeline.labels import apply_labels, fit_viral_threshold, fixed_cdc_14d_split
from pipeline.topics import CausalTopicTracker, name_topics
from run_prototype import md_table, plot_pr

HOUR_US = 3_600_000_000
DAY_US = 24 * HOUR_US
WINDOW_US = 30 * 60 * 1_000_000
ENGAGEMENT_KINDS = ("like", "repost")


def _sql_paths(paths: list[Path]) -> str:
    if not paths:
        raise ValueError("Aucun fichier Parquet dans la fenêtre demandée")
    quoted = ["'" + str(p).replace("\\", "/").replace("'", "''") + "'" for p in paths]
    return "[" + ",".join(quoted) + "]"


def _hour_files(raw_root: Path, start_us: int, end_us: int) -> list[Path]:
    start = datetime.fromtimestamp(start_us / 1e6, tz=timezone.utc).replace(minute=0, second=0, microsecond=0)
    end = datetime.fromtimestamp(max(start_us, end_us - 1) / 1e6, tz=timezone.utc).replace(minute=0, second=0, microsecond=0)
    out: list[Path] = []
    cur = start
    while cur <= end:
        day_dir = raw_root / f"dt={cur:%Y-%m-%d}"
        hour_dir = day_dir / f"hour={cur:%H}"
        files = sorted(hour_dir.glob("*.parquet")) if hour_dir.is_dir() else []
        if not files and day_dir.is_dir():
            files = sorted(day_dir.glob(f"*{cur:%H}*.parquet"))
        out.extend(files)
        cur += timedelta(hours=1)
    return sorted(set(out))


def _fr_en_mask(values: pd.Series) -> np.ndarray:
    def keep(value) -> bool:
        if isinstance(value, (list, tuple, set, np.ndarray)):
            codes = {str(x).lower() for x in value}
        else:
            codes = set(re.findall(r"(?<![a-z])[a-z]{2}(?![a-z])", str(value).lower()))
        return bool(codes & {"fr", "en"})
    return values.map(keep).to_numpy(dtype=bool)


def _fetch_posts(con: duckdb.DuckDBPyConnection, files: list[Path], start_us: int,
                 end_us: int) -> pd.DataFrame:
    path_expr = _sql_paths(files)
    return con.execute(f"""
        SELECT time_us, kind, author_hash, post_id, text, langs, has_media, has_link
        FROM read_parquet({path_expr}, union_by_name=true)
        WHERE kind='post' AND time_us >= ? AND time_us < ?
        ORDER BY time_us
    """, [start_us, end_us]).df()


def _fetch_early_engagements(con: duckdb.DuckDBPyConnection, files: list[Path],
                             posts: pd.DataFrame, end_us: int) -> pd.DataFrame:
    if posts.empty or not files:
        return pd.DataFrame(columns=["time_us", "kind", "author_hash", "post_id"])
    lookup = posts[["post_id", "time_us"]].drop_duplicates("post_id").rename(columns={"time_us": "post_time_us"})
    con.register("seed_post_lookup", lookup)
    try:
        path_expr = _sql_paths(files)
        return con.execute(f"""
            SELECT DISTINCT e.time_us, e.kind, e.author_hash, e.post_id
            FROM read_parquet({path_expr}, union_by_name=true) e
            INNER JOIN seed_post_lookup p USING (post_id)
            WHERE e.kind IN ('like','repost') AND e.time_us >= p.post_time_us
              AND e.time_us < ?
            ORDER BY e.time_us
        """, [end_us]).df()
    finally:
        con.unregister("seed_post_lookup")


def _aggregate_activity(con: duckdb.DuckDBPyConnection, raw_files: list[Path],
                        assignment_files: list[Path], topics: pd.DataFrame,
                        batch_size: int = 120) -> pd.DataFrame:
    con.register("topic_base", topics[["topic_id", "t0_us"]])
    assign_expr = _sql_paths(assignment_files)
    con.execute("DROP TABLE IF EXISTS assigned_posts")
    con.execute(f"CREATE TEMP TABLE assigned_posts AS SELECT post_id, time_us, topic_id FROM read_parquet({assign_expr}, union_by_name=true)")

    parts: list[pd.DataFrame] = []
    # 1. Posts activity (fast, only reads assigned_posts)
    post_hist = con.execute(f"""
        SELECT a.topic_id, 'post' AS event_kind,
               CAST(LEAST(FLOOR((a.time_us - t.t0_us) / {5 * 60 * 1_000_000}), 71) AS INTEGER) AS bin,
               COUNT(*)::BIGINT AS n
        FROM assigned_posts a INNER JOIN topic_base t USING(topic_id)
        WHERE a.time_us >= t.t0_us AND a.time_us <= t.t0_us + 6 * {HOUR_US}
        GROUP BY a.topic_id, bin
    """).df()
    if not post_hist.empty:
        parts.append(post_hist)

    # 2. Engagements activity streamed in batches of raw Parquet files to avoid OOM/spill on Colab
    n_batches = max(1, (len(raw_files) + batch_size - 1) // batch_size)
    for bi in range(n_batches):
        batch = raw_files[bi * batch_size:(bi + 1) * batch_size]
        raw_expr = _sql_paths(batch)
        eng_hist = con.execute(f"""
            SELECT a.topic_id, 'engagement' AS event_kind,
                   CAST(LEAST(FLOOR((e.time_us - t.t0_us) / {5 * 60 * 1_000_000}), 71) AS INTEGER) AS bin,
                   COUNT(*)::BIGINT AS n
            FROM read_parquet({raw_expr}, union_by_name=true) e
            INNER JOIN assigned_posts a USING(post_id)
            INNER JOIN topic_base t USING(topic_id)
            WHERE e.kind IN ('like','repost') AND e.time_us >= a.time_us
              AND e.time_us >= t.t0_us AND e.time_us <= t.t0_us + 6 * {HOUR_US}
            GROUP BY a.topic_id, bin
        """).df()
        if not eng_hist.empty:
            parts.append(eng_hist)
        if (bi + 1) % 5 == 0 or (bi + 1) == n_batches:
            print(f"Agrégation finale: lot {bi + 1}/{n_batches} terminé.", flush=True)

    con.unregister("topic_base")
    if not parts:
        return pd.DataFrame(columns=["topic_id", "n_posts_6h", "n_eng_6h", "n_activity_6h", "t_peak_min"])
    hist = pd.concat(parts, ignore_index=True).groupby(["topic_id", "event_kind", "bin"], as_index=False)["n"].sum()
    by_kind = hist.pivot_table(index="topic_id", columns="event_kind", values="n", aggfunc="sum", fill_value=0)
    for col in ("post", "engagement"):
        if col not in by_kind:
            by_kind[col] = 0
    totals = by_kind.rename(columns={"post": "n_posts_6h", "engagement": "n_eng_6h"})
    totals["n_activity_6h"] = totals["n_posts_6h"] + totals["n_eng_6h"]
    peak = hist.groupby(["topic_id", "bin"], as_index=False)["n"].sum().sort_values(
        ["topic_id", "n", "bin"], ascending=[True, False, True], kind="stable"
    ).drop_duplicates("topic_id").set_index("topic_id")["bin"]
    totals["t_peak_min"] = (peak + 0.5) * 5
    return totals.reset_index()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--window-min", type=int, default=30)
    ap.add_argument("--min-cluster-size", type=int, default=15)
    ap.add_argument("--min-samples", type=int, default=5)
    ap.add_argument("--min-posts", type=int, default=15)
    ap.add_argument("--viral-quantile", type=float, default=0.95)
    ap.add_argument("--embargo-h", type=float, default=6.0)
    ap.add_argument("--n-boot", type=int, default=500)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--checkpoint-dir", default=None,
                    help="Dossier persistant (Google Drive monté) pour reprise après déconnexion Colab.")
    ap.add_argument("--checkpoint-every", type=int, default=12,
                    help="Nombre de fenêtres entre deux points de reprise durables.")
    args = ap.parse_args()
    if args.window_min != 30:
        raise SystemExit("Le protocole configuré attend une fenêtre d'observation de 30 min.")
    if args.checkpoint_every < 1:
        raise SystemExit("--checkpoint-every doit être >= 1.")

    data_dir = Path(args.data_dir)
    raw_root = data_dir / "raw"
    all_files = sorted(raw_root.rglob("*.parquet"))
    if not all_files:
        raise SystemExit(f"Aucun Parquet sous {raw_root}")
    os.makedirs(args.out, exist_ok=True)
    scratch = Path(args.out).parent / "causal_stream_scratch"
    assignments_dir = scratch / "assignments"
    assignments_dir.mkdir(parents=True, exist_ok=True)
    spill_dir = scratch / "duckdb_spill"
    spill_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(scratch / "run.duckdb"))
    con.execute("SET memory_limit='4GB'; SET threads=2;")
    con.execute(f"SET temp_directory='{str(spill_dir).replace(chr(92), '/')}'")
    # Do not scan every Parquet file just to discover the date range. The raw
    # archive is partitioned by UTC day/hour; scan only the first and last
    # populated hour (usually a few dozen files rather than thousands).
    print(f"Inventaire: {len(all_files):,} fichiers Parquet; lecture des partitions extrêmes…", flush=True)
    hour_dirs = sorted(p for p in raw_root.glob("dt=*/hour=*") if p.is_dir())
    if not hour_dirs:
        raise SystemExit(f"Partitions horaires absentes sous {raw_root}")

    def _range_for_hour(hour_dir: Path):
        files = sorted(hour_dir.glob("*.parquet"))
        if not files:
            return None
        expr = _sql_paths(files)
        return con.execute(f"""
            SELECT MIN(time_us), MAX(time_us) FROM read_parquet({expr}, union_by_name=true)
            WHERE kind='post' AND regexp_matches(langs, '(^|,)(fr|en)(,|$)')
        """).fetchone()

    data_start = data_end = None
    for hour_dir in hour_dirs:
        bounds = _range_for_hour(hour_dir)
        if bounds and bounds[0] is not None:
            data_start = int(bounds[0])
            break
    for hour_dir in reversed(hour_dirs):
        bounds = _range_for_hour(hour_dir)
        if bounds and bounds[1] is not None:
            data_end = int(bounds[1])
            break
    if data_start is None or data_end is None:
        raise SystemExit("Impossible de déterminer les bornes temporelles des posts fr/en.")
    print(f"Bornes fr/en trouvées: {datetime.fromtimestamp(data_start / 1e6, tz=timezone.utc)} → "
          f"{datetime.fromtimestamp(data_end / 1e6, tz=timezone.utc)}", flush=True)
    data_start, data_end = int(data_start), int(data_end)
    required_end = data_start + 14 * DAY_US - int(args.embargo_h * HOUR_US)
    if data_end < required_end:
        raise SystemExit(f"Couverture insuffisante pour 14 jours; max observé {data_end}, minimum requis {required_end}.")
    data_end_14d = min(data_end, data_start + 14 * DAY_US)

    out = Path(args.out)
    checkpoint_root = Path(args.checkpoint_dir) if args.checkpoint_dir else None
    persistent_assignments_dir = None
    if checkpoint_root is not None:
        drive_root = Path("/content/drive/MyDrive")
        if not drive_root.is_dir() or drive_root.resolve() not in checkpoint_root.resolve().parents:
            raise SystemExit(
                "Google Drive n'est pas monté ou --checkpoint-dir n'est pas sous /content/drive/MyDrive. "
                "Monte Drive avant de lancer un run reprenable."
            )
        checkpoint_root.mkdir(parents=True, exist_ok=True)
        persistent_assignments_dir = checkpoint_root / "assignments"
        persistent_assignments_dir.mkdir(parents=True, exist_ok=True)

    manifest = hashlib.sha256()
    for path in all_files:
        stat = path.stat()
        manifest.update(str(path.relative_to(data_dir)).encode("utf-8"))
        manifest.update(b"\0")
        manifest.update(str(stat.st_size).encode("ascii"))
        manifest.update(b"\n")
    run_signature = {
        "manifest_sha256": manifest.hexdigest(),
        "data_start_us": data_start,
        "data_end_14d_us": data_end_14d,
        "window_min": args.window_min,
        "min_cluster_size": args.min_cluster_size,
        "min_samples": args.min_samples,
        "min_posts": args.min_posts,
        "viral_quantile": args.viral_quantile,
        "embargo_h": args.embargo_h,
        "seed": args.seed,
    }

    authors = pio.load_authors(str(data_dir))
    cfg = FeatureConfig(min_posts=args.min_posts, seed=args.seed)
    tracker = CausalTopicTracker(horizon_h=6.0)
    model = None

    feature_rows: list[pd.DataFrame] = []
    meta_rows: list[pd.DataFrame] = []
    assignment_files: list[Path] = []
    clean_totals = {"posts_before_clean": 0, "posts_after_clean": 0, "unrecognized_language_posts": 0}
    n_windows = 0
    elapsed_before_resume = 0.0
    start_window = 0
    if checkpoint_root is not None:
        checkpoints = sorted(checkpoint_root.glob("checkpoint_*.pkl"))
        for checkpoint_path in reversed(checkpoints):
            try:
                with checkpoint_path.open("rb") as fh:
                    saved = pickle.load(fh)
            except Exception as exc:
                print(f"Point de reprise ignoré ({checkpoint_path.name}): {exc}", flush=True)
                continue
            if saved.get("signature") != run_signature:
                raise SystemExit(
                    "Le checkpoint Drive appartient à un autre jeu de données ou à d'autres paramètres. "
                    "Utilise un nouveau --checkpoint-dir pour ce run."
                )
            tracker = saved["tracker"]
            feature_rows = saved["feature_rows"]
            meta_rows = saved["meta_rows"]
            clean_totals = saved["clean_totals"]
            n_windows = saved["n_windows"]
            start_window = int(saved["next_window"])
            elapsed_before_resume = float(saved.get("elapsed_seconds", 0.0))
            for name in saved["assignment_parts"]:
                persistent_path = persistent_assignments_dir / name
                if not persistent_path.is_file():
                    raise SystemExit(f"Affectation absente du Drive pour le checkpoint: {name}")
                local_path = assignments_dir / name
                if not local_path.is_file():
                    shutil.copy2(persistent_path, local_path)
                assignment_files.append(local_path)
            print(f"Reprise depuis la fenêtre {start_window + 1}/{672} "
                  f"(checkpoint {checkpoint_path.name}, {len(assignment_files)} fichiers d'affectation).", flush=True)
            break

    t_segment = time.time()
    window_us = args.window_min * 60 * 1_000_000
    n_bins = int(np.ceil((data_start + 14 * DAY_US - data_start) / window_us))

    def save_checkpoint(next_window: int, *, force: bool = False) -> None:
        if checkpoint_root is None:
            return
        if not force and next_window % args.checkpoint_every != 0:
            return
        payload = {
            "signature": run_signature,
            "next_window": next_window,
            "tracker": tracker,
            "feature_rows": feature_rows,
            "meta_rows": meta_rows,
            "clean_totals": clean_totals,
            "n_windows": n_windows,
            "assignment_parts": [p.name for p in assignment_files],
            "elapsed_seconds": elapsed_before_resume + time.time() - t_segment,
        }
        final_path = checkpoint_root / f"checkpoint_{next_window:04d}.pkl"
        temp_path = checkpoint_root / f"checkpoint_{next_window:04d}.pkl.tmp"
        with temp_path.open("wb") as fh:
            pickle.dump(payload, fh, protocol=pickle.HIGHEST_PROTOCOL)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_path, final_path)
        print(f"Point de reprise Drive enregistré : fenêtre {next_window}/{n_bins}.", flush=True)

    next_window = start_window
    for wi in range(start_window, n_bins):
        w_start = data_start + wi * window_us
        w_end = min(w_start + window_us, data_start + 14 * DAY_US)
        if w_start >= data_end_14d:
            next_window = n_bins
            break
        files = _hour_files(raw_root, w_start, w_end)
        if not files:
            next_window = wi + 1
            save_checkpoint(next_window)
            continue
        posts = _fetch_posts(con, files, w_start, w_end)
        if posts.empty:
            n_windows += 1
            next_window = wi + 1
            save_checkpoint(next_window)
            continue
        t_window = time.time()
        print(f"Fenêtre {wi + 1}/{n_bins}: {len(posts):,} posts bruts; nettoyage…", flush=True)
        clean_totals["posts_before_clean"] += len(posts)
        if "langs" in posts:
            keep = _fr_en_mask(posts["langs"])
            clean_totals["unrecognized_language_posts"] += int((~keep).sum())
            posts = posts.loc[keep].reset_index(drop=True)
        empty_eng = pd.DataFrame(columns=["time_us", "kind", "author_hash", "post_id"])
        posts, _, _ = clean_posts_and_eng(posts, empty_eng)
        clean_totals["posts_after_clean"] += len(posts)
        n_windows += 1
        if posts.empty:
            next_window = wi + 1
            save_checkpoint(next_window)
            continue

        print(f"Fenêtre {wi + 1}/{n_bins}: {len(posts):,} posts fr/en propres; embeddings GPU…", flush=True)
        if model is None:
            if not torch.cuda.is_available():
                raise SystemExit("Aucun GPU CUDA. Sélectionne un runtime Colab GPU pour traiter les fenêtres restantes.")
            model = SentenceTransformer(SBERT_MODEL, device="cuda")
            model.max_seq_length = 48
        embeddings = model.encode(posts["text_clean"].tolist(), batch_size=256,
                                  normalize_embeddings=True, show_progress_bar=False,
                                  convert_to_numpy=True).astype(np.float32, copy=False)
        if min(embeddings.shape) > 32:
            cluster_embeddings = normalize(TruncatedSVD(n_components=32, n_iter=5,
                                                        random_state=args.seed).fit_transform(embeddings))
        else:
            cluster_embeddings = embeddings
        labels, started = tracker.assign_batch(posts, embeddings, window_start_us=w_start,
                                               cluster_emb=cluster_embeddings,
                                               min_cluster_size=args.min_cluster_size,
                                               min_samples=args.min_samples, n_jobs=2)
        posts["topic_id"] = labels
        assigned = posts[posts["topic_id"] >= 0][["post_id", "time_us", "topic_id"]]
        if not assigned.empty:
            assignment_path = assignments_dir / f"part-{wi:04d}.parquet"
            assigned.to_parquet(assignment_path, index=False)
            if persistent_assignments_dir is not None:
                persistent_path = persistent_assignments_dir / assignment_path.name
                temp_persistent_path = persistent_assignments_dir / (assignment_path.name + ".tmp")
                shutil.copyfile(assignment_path, temp_persistent_path)
                os.replace(temp_persistent_path, persistent_path)
            assignment_files.append(assignment_path)

        if started:
            seed_mask = posts["topic_id"].isin(started).to_numpy()
            seed_posts = posts.loc[seed_mask].reset_index(drop=True)
            seed_emb = embeddings[seed_mask]
            seed_eng = _fetch_early_engagements(con, files, seed_posts, w_end)
            batch_features = build_topic_table(seed_posts, seed_eng, seed_emb, authors, cfg,
                                               data_end_us=data_end_14d)
            if not batch_features.empty:
                feature_rows.append(batch_features)
                meta_rows.append(name_topics(seed_posts))
        print(f"Fenêtre {wi + 1}/{n_bins} terminée en {time.time() - t_window:.1f}s; "
              f"posts={len(posts):,}, sujets démarrés={tracker.next_id:,}, "
              f"RAM={__import__('psutil').virtual_memory().used / 1e9:.1f} GB", flush=True)
        del posts, embeddings, cluster_embeddings, labels, assigned
        gc.collect()
        next_window = wi + 1
        save_checkpoint(next_window)

    save_checkpoint(next_window, force=True)

    if not feature_rows or not assignment_files:
        raise SystemExit("Aucun sujet causal exploitable détecté sur les 14 jours.")
    topics = pd.concat(feature_rows, ignore_index=True).drop_duplicates("topic_id").reset_index(drop=True)
    topic_names = pd.concat(meta_rows, ignore_index=True).drop_duplicates("topic_id").reset_index(drop=True)
    label_counts = _aggregate_activity(con, all_files, assignment_files, topics)
    topics = topics.drop(columns=["n_posts_6h", "n_eng_6h", "n_activity_6h", "t_peak_min"], errors="ignore").merge(
        label_counts, on="topic_id", how="left")
    for c in ("n_posts_6h", "n_eng_6h", "n_activity_6h"):
        topics[c] = topics[c].fillna(0).astype("int64")
    topics["horizon_complete"] = topics["horizon_complete"].fillna(False).astype(bool)
    topics = topics[topics["horizon_complete"]].reset_index(drop=True)
    topics = topics.drop(columns="horizon_complete")

    fit, val, test, bounds = fixed_cdc_14d_split(topics, data_start, embargo_h=args.embargo_h)
    if fit.empty or val.empty or test.empty:
        raise SystemExit(f"Split incomplet: fit={len(fit)}, val={len(val)}, test={len(test)}.")
    target_col = "n_activity_6h"
    threshold = fit_viral_threshold(fit[target_col], args.viral_quantile)
    fit, val, test = (apply_labels(d, threshold, target_col=target_col) for d in (fit, val, test))
    print({"topics": len(topics), "split": {"fit": len(fit), "val": len(val), "test": len(test)},
           "threshold": threshold, "q_fit": args.viral_quantile}, flush=True)

    results, preds, trained = run_experiments(fit, val, test, seed=args.seed,
                                              n_boot=args.n_boot, obs_min=cfg.obs_min)
    importance = permutation_importance_m1(trained, val, seed=args.seed)
    out.mkdir(parents=True, exist_ok=True)
    results.to_csv(out / "results.csv", index=False)
    importance.to_csv(out / "feature_importance.csv", index=False)
    topic_names.merge(topics[["topic_id", "t0_us", "n_activity_6h"]], on="topic_id", how="right").to_csv(
        out / "topics.csv", index=False)
    test_out = test[["topic_id", "t0_us", "n_posts_6h", "n_eng_6h", "n_activity_6h", "is_viral"]].copy()
    test_out["p_viral_M1"] = preds["M1 toutes variables"]
    topic_names.merge(test_out, on="topic_id", how="right").to_csv(out / "topics_test.csv", index=False)
    show = results[["modèle", "backend", "pr_auc", "pr_auc_lo", "pr_auc_hi", "roc_auc", "brier", "f1",
                    "precision_at_k", "alert_lead_median_min", "n_pos_test"]]
    with open(out / "results.md", "w", encoding="utf-8") as fh:
        fh.write(f"# Résultats (14 jours Bluesky, suivi causal)\n\n{md_table(show)}\n")
    plot_pr(test, preds, str(out / "pr_curves.png"))
    report = {
        "source": str(data_dir), "period_start_us": data_start, "period_end_us": data_end_14d,
        "raw_files": len(all_files), "posts_cleaning": clean_totals,
        "topic_tracking": tracker.report(window_min=args.window_min),
        "target": {"column": target_col, "definition": "posts + likes + reposts rattachés au sujet jusqu'à T0+6h",
                   "quantile_fit_only": args.viral_quantile, "threshold": threshold},
        "split_bounds": bounds,
        "split": {"fit": len(fit), "val": len(val), "test": len(test),
                  "positives": {"fit": int(fit.is_viral.sum()), "val": int(val.is_viral.sum()),
                                "test": int(test.is_viral.sum())}},
        "M1_vs_B1_pr_auc_diff": results.attrs["M1_vs_B1_pr_auc_diff"],
        "windows_processed": n_windows,
        "seconds_total": round(elapsed_before_resume + time.time() - t_segment, 1),
        "runtime_gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU (finalisation depuis checkpoints)", "ram_gb": round(__import__('psutil').virtual_memory().total / 1e9, 1),
        "topic_matching_cutoff": "5th percentile of each topic's seed-cluster cosine cohesion; active for 6h",
        "limitations": ["the analysis unit is a tracked semantic topic episode",
                        "only French/English posts with recognized langs metadata are retained"]
    }
    with open(out / "run_report.json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, default=float)
    if checkpoint_root is not None:
        persistent_results = checkpoint_root / "final_outputs"
        persistent_results.mkdir(parents=True, exist_ok=True)
        for path in out.iterdir():
            if path.name != "run_report.json" and path.is_file():
                shutil.copy2(path, persistent_results / path.name)
        shutil.copy2(out / "run_report.json", persistent_results / "run_report.json")
        print(f"Résultats sauvegardés durablement dans {persistent_results}.", flush=True)
    print(f"Run terminé en {report['seconds_total']} s. Sorties: {out}", flush=True)


if __name__ == "__main__":
    main()
