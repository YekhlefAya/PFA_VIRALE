"""Détection et nommage des sujets (prototype de cluster.py / topics.py, EF-06 et EF-07).

HDBSCAN (scikit-learn >= 1.3) sur les plongements, sans fixer le nombre de sujets ; le bruit
reçoit l'étiquette -1. Mots-clés par c-TF-IDF (idée de BERTopic), implémentés en sparse.

Limite assumée du prototype : le clustering est *hors ligne* sur tout le jeu fourni. La version
de production (ENF-04) doit rejouer les micro-lots de 10 min et n'utiliser que le passé.
Les variables (features.py) et les étiquettes, elles, respectent déjà la fenêtre T0 + 30 min.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import scipy.sparse as sp

from .embed import TOKEN


def detect_topics(emb: np.ndarray, *, min_cluster_size: int = 15, min_samples: int = 5, n_jobs: int = -1) -> np.ndarray:
    from sklearn.cluster import HDBSCAN

    model = HDBSCAN(min_cluster_size=min_cluster_size, min_samples=min_samples, metric="euclidean",
                    n_jobs=n_jobs, copy=True)
    return model.fit_predict(emb).astype(int)


class CausalTopicTracker:
    """Suivi incrémental de sujets ; chaque appel n'utilise que le lot courant et le passé."""

    def __init__(self, *, horizon_h: float = 6.0):
        self.horizon_us = int(horizon_h * 60 * 60 * 1_000_000)
        self.next_id = 0
        self.active: dict[int, dict] = {}
        self.matched_clusters = 0
        self.matched_noise = 0
        self.windows_processed = 0

    def assign_batch(self, posts: pd.DataFrame, emb: np.ndarray, *, window_start_us: int,
                     cluster_emb: np.ndarray | None = None,
                     min_cluster_size: int = 15, min_samples: int = 5,
                     n_jobs: int = -1) -> tuple[np.ndarray, list[int]]:
        if len(posts) != len(emb):
            raise ValueError("posts et embeddings doivent avoir le même nombre de lignes")
        if cluster_emb is not None and len(posts) != len(cluster_emb):
            raise ValueError("cluster_emb doit avoir le même nombre de lignes que posts")
        out = np.full(len(posts), -1, dtype=np.int64)
        started: list[int] = []
        self.windows_processed += 1
        if len(posts) < min_cluster_size:
            return out, started
        local = detect_topics(emb if cluster_emb is None else cluster_emb, min_cluster_size=min_cluster_size,
                              min_samples=min_samples, n_jobs=n_jobs)
        active_ids = [tid for tid, state in self.active.items()
                      if window_start_us <= state["t0_us"] + self.horizon_us]
        labels = np.unique(local[local >= 0])
        centers: dict[int, np.ndarray] = {}
        cutoffs: dict[int, float] = {}
        sizes: dict[int, int] = {}
        for label in labels:
            members = np.flatnonzero(local == label)
            center = emb[members].mean(axis=0)
            center = center / (np.linalg.norm(center) + 1e-12)
            centers[int(label)] = center
            cutoffs[int(label)] = float(np.quantile(emb[members] @ center, 0.05))
            sizes[int(label)] = len(members)

        pairs = []
        label_order = list(centers)
        if active_ids and label_order:
            sims = np.vstack([centers[label] for label in label_order]) @ np.vstack(
                [self.active[tid]["center"] for tid in active_ids]).T
            for i, label in enumerate(label_order):
                for j, tid in enumerate(active_ids):
                    score = float(sims[i, j])
                    if score >= self.active[tid]["cutoff"]:
                        pairs.append((score, label, tid))
        pairs.sort(reverse=True)
        assigned: dict[int, int] = {}
        used: set[int] = set()
        for _, label, tid in pairs:
            if label not in assigned and tid not in used:
                assigned[label] = tid
                used.add(tid)
                self.matched_clusters += 1

        for label in labels:
            label = int(label)
            members = np.flatnonzero(local == label)
            first = int(posts.iloc[members]["time_us"].min())
            last = int(posts.iloc[members]["time_us"].max())
            if label not in assigned:
                tid = self.next_id
                self.next_id += 1
                started.append(tid)
                self.active[tid] = {"center": centers[label].copy(), "cutoff": cutoffs[label],
                                    "weight": sizes[label], "t0_us": first, "last_us": last}
                assigned[label] = tid
            else:
                tid = assigned[label]
                state = self.active[tid]
                total = state["weight"] + sizes[label]
                center = (state["center"] * state["weight"] + centers[label] * sizes[label]) / total
                state["center"] = center / (np.linalg.norm(center) + 1e-12)
                state["weight"] = total
                state["last_us"] = last
            out[members] = tid

        noise_idx = np.flatnonzero(local < 0)
        candidates = [tid for tid, state in self.active.items()
                      if window_start_us <= state["t0_us"] + self.horizon_us]
        if len(noise_idx) and candidates:
            candidate_centers = np.vstack([self.active[tid]["center"] for tid in candidates])
            for start in range(0, len(noise_idx), 2048):
                chunk = noise_idx[start:start + 2048]
                sims = emb[chunk] @ candidate_centers.T
                best = sims.argmax(axis=1)
                score = sims[np.arange(len(chunk)), best]
                for post_idx, candidate_idx, sim in zip(chunk, best, score):
                    tid = candidates[int(candidate_idx)]
                    if float(sim) >= self.active[tid]["cutoff"]:
                        out[post_idx] = tid
                        self.active[tid]["last_us"] = int(posts.iloc[post_idx]["time_us"])
                        self.matched_noise += 1
        return out, started

    def report(self, *, window_min: int) -> dict:
        return {"mode": "causal_observation_windows", "window_min": window_min,
                "windows_processed": self.windows_processed, "n_topics": self.next_id,
                "matched_clusters": self.matched_clusters, "matched_noise_posts": self.matched_noise,
                "topic_unit": "sujets suivis chronologiquement; appariement limité à 6 h"}


def detect_topics_by_observation_window(posts: pd.DataFrame, emb: np.ndarray, *, origin_us: int,
                                        window_min: int = 30, min_cluster_size: int = 15,
                                        min_samples: int = 5, n_jobs: int = -1) -> tuple[np.ndarray, dict]:
    """Wrapper en mémoire pour le tracker causal, utile sur corpus synthétiques et petits."""
    if len(posts) != len(emb):
        raise ValueError("posts et embeddings doivent avoir le même nombre de lignes")
    if window_min <= 0:
        raise ValueError("window_min doit être positif")
    window_us = int(window_min * 60 * 1_000_000)
    window_ids = ((posts["time_us"].to_numpy(dtype=np.int64) - int(origin_us)) // window_us).astype(np.int64)
    out = np.full(len(posts), -1, dtype=np.int64)
    tracker = CausalTopicTracker()
    for wid in np.unique(window_ids):
        idx = np.flatnonzero(window_ids == wid)
        labels, _ = tracker.assign_batch(posts.iloc[idx].reset_index(drop=True), emb[idx],
                                         window_start_us=int(origin_us + wid * window_us),
                                         min_cluster_size=min_cluster_size,
                                         min_samples=min_samples, n_jobs=n_jobs)
        out[idx] = labels
    meta = tracker.report(window_min=window_min)
    meta["noise_share"] = float((out < 0).mean())
    return out, meta


def ctfidf_keywords(texts, labels, top_k: int = 6) -> dict[int, list[str]]:
    """Mots-clés par sujet : tf de classe × log(1 + A / f_terme), A = taille moyenne d'une classe."""
    from sklearn.feature_extraction.text import CountVectorizer

    labels = np.asarray(labels)
    docs = pd.Series(np.asarray(list(texts), dtype=object)).groupby(labels).agg(" ".join)
    docs = docs.drop(index=-1, errors="ignore")
    if docs.empty:
        return {}
    cv = CountVectorizer(token_pattern=TOKEN, strip_accents="unicode", lowercase=True)
    X = cv.fit_transform(docs.values).tocsr().astype(np.float64)
    vocab = np.asarray(cv.get_feature_names_out())
    row_sum = np.asarray(X.sum(axis=1)).ravel()
    freq = np.asarray(X.sum(axis=0)).ravel()
    idf = np.log(1.0 + row_sum.mean() / np.maximum(freq, 1.0))
    W = (sp.diags(1.0 / np.maximum(row_sum, 1.0)) @ X @ sp.diags(idf)).tocsr()
    out: dict[int, list[str]] = {}
    for i, tid in enumerate(docs.index):
        a, b = W.indptr[i], W.indptr[i + 1]
        idx, val = W.indices[a:b], W.data[a:b]
        out[int(tid)] = list(vocab[idx[np.argsort(-val)[:top_k]]])
    return out


def name_topics(posts: pd.DataFrame, text_col: str = "text_clean", top_k: int = 6) -> pd.DataFrame:
    """Table des sujets : topic_id, label (3 premiers mots-clés), keywords, t0_us, n_posts_total."""
    kw = ctfidf_keywords(posts[text_col].values, posts["topic_id"].values, top_k=top_k)
    g = posts[posts["topic_id"] >= 0].groupby("topic_id")["time_us"].agg(t0_us="min", n_posts_total="size")
    t = g.reset_index()
    t["keywords"] = t["topic_id"].map(lambda i: ", ".join(kw.get(int(i), [])))
    t["label"] = t["topic_id"].map(lambda i: " · ".join(kw.get(int(i), [])[:3]))
    return t[["topic_id", "label", "keywords", "t0_us", "n_posts_total"]]
