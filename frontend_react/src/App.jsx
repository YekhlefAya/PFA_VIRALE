import React, { useEffect, useRef, useState } from "react";
import CustomSelect from "./components/CustomSelect.jsx";

const TAB_META = {
  radar: {
    title: "Radar des tendances",
    subtitle: "Surveillance des sujets émergents sur la semaine de test (1 895 sujets hors-échantillon)",
  },
  watchlist: {
    title: "Watchlist",
    subtitle: "Sujets épinglés pour un suivi prioritaire",
  },
  inspector: {
    title: "Analyse détaillée",
    subtitle: "Comprendre les signaux de viralité d'un sujet",
  },
  simulator: {
    title: "Simulateur de scénario",
    subtitle: "Estimer le potentiel viral d'un sujet selon ses caractéristiques",
  },
};

const FILTER_OPTIONS = [
  { value: "all", label: "Tous les sujets" },
  { value: "alerts", label: "Tendances virales uniquement" },
];

const SORT_OPTIONS = [
  { value: "t0_asc", label: "Plus anciens d'abord" },
  { value: "t0_desc", label: "Plus récents d'abord" },
  { value: "p_viral", label: "Score de viralité (décroissant)" },
  { value: "p_viral_asc", label: "Score de viralité (croissant)" },
  { value: "n_posts_6h", label: "Volume à 6 h (décroissant)" },
  { value: "label_asc", label: "Ordre alphabétique (A–Z)" },
];

function getRiskBadge(p) {
  const pct = Math.round(p * 100);
  if (p >= 0.8) return { cls: "pill-high", cardCls: "risk-high", barColor: "#6d28d9", text: `Viralité très élevée · ${pct}%` };
  if (p >= 0.5) return { cls: "pill-warn", cardCls: "risk-warn", barColor: "#d97706", text: `Risque viral · ${pct}%` };
  if (p >= 0.2) return { cls: "pill-blue", cardCls: "risk-blue", barColor: "#0284c7", text: `À surveiller · ${pct}%` };
  return { cls: "pill-neutral", cardCls: "risk-neutral", barColor: "#94a3b8", text: `Non-viral · ${pct}%` };
}

export default function App() {
  const validTabs = ["radar", "watchlist", "inspector"];
  const readHashTab = () => {
    const h = window.location.hash.replace("#/", "").split("/")[0];
    return validTabs.includes(h) ? h : "radar";
  };

  const [tab, setTabState] = useState(readHashTab);
  const setTab = (nextTab) => {
    setTabState(nextTab);
    if (window.location.hash !== `#/${nextTab}`) {
      window.location.hash = `#/${nextTab}`;
    }
  };

  useEffect(() => {
    const onHash = () => setTabState(readHashTab());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const [mode, setMode] = useState("replay");
  const [stats, setStats] = useState(null);
  const [apiOnline, setApiOnline] = useState(true);

  const [topics, setTopics] = useState([]);
  const [offset, setOffset] = useState(0);
  const [hasMore, setHasMore] = useState(true);
  const [search, setSearch] = useState("");
  const [filterMode, setFilterMode] = useState("all");
  const [sortMode, setSortMode] = useState("t0_asc");

  const [liveTopics, setLiveTopics] = useState([]);
  const [liveUrl, setLiveUrl] = useState("wss://jetstream2.us-east.bsky.network/subscribe");

  const [watchlist, setWatchlist] = useState([]);
  useEffect(() => {
    fetch("/watchlist")
      .then((r) => r.json())
      .then((items) => Array.isArray(items) && setWatchlist(items))
      .catch(() => {});
  }, []);

  const [selectedTopic, setSelectedTopic] = useState(null);
  const [sim, setSim] = useState({
    n_posts_30min: 120,
    accel_ratio: 1.8,
    max_author_followers: 25000,
    repost_ratio: 0.35,
    semantic_coherence: 0.68,
    has_media_or_link: true,
  });
  const [simResult, setSimResult] = useState(null);

  useEffect(() => {
    fetch("/stats")
      .then((r) => r.json())
      .then((s) => {
        setStats(s);
        setApiOnline(true);
      })
      .catch(() => setApiOnline(false));
  }, []);

  const fetchTopics = async (reset = false) => {
    const nextOffset = reset ? 0 : offset;
    const onlyAlerts = filterMode === "alerts";
    const url = `/topics?offset=${nextOffset}&limit=50&only_alerts=${onlyAlerts}&search=${encodeURIComponent(search.trim())}&sort=${sortMode}`;
    const res = await fetch(url);
    const batch = await res.json();
    setTopics((prev) => (reset ? batch : [...prev, ...batch]));
    setOffset(nextOffset + batch.length);
    setHasMore(batch.length >= 50);
  };

  useEffect(() => {
    fetchTopics(true);
  }, [search, filterMode, sortMode]);

  useEffect(() => {
    if (mode !== "live") return;
    const loadLive = async () => {
      try {
        const [stRes, tpRes] = await Promise.all([fetch("/live/status"), fetch("/live/topics")]);
        const st = await stRes.json();
        const tp = await tpRes.json();
        if (st.stream_source) setLiveUrl(st.stream_source);
        setLiveTopics((prev) =>
          (tp.topics || []).map((nt) => {
            const old = prev.find((p) => p.topic_id === nt.topic_id);
            return old && old._showingSummary
              ? { ...nt, _showingSummary: true, _rawLabel: old._rawLabel || nt.label, label: old.label }
              : nt;
          })
        );
      } catch {
        // ignore
      }
    };
    loadLive();
    const id = setInterval(loadLive, 15000);
    return () => clearInterval(id);
  }, [mode]);

  useEffect(() => {
    fetch("/predict", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(sim),
    })
      .then((r) => r.json())
      .then(setSimResult)
      .catch(() => {});
  }, [sim]);

  const toggleSummary = async (topicId, isInspector = false) => {
    const target = isInspector
      ? selectedTopic
      : topics.find((t) => t.topic_id === topicId) || liveTopics.find((t) => t.topic_id === topicId);
    if (!target) return;

    const applyUpdate = (obj) => {
      if (isInspector) setSelectedTopic(obj);
      setTopics((prev) => prev.map((t) => (t.topic_id === topicId ? obj : t)));
      setLiveTopics((prev) => prev.map((t) => (t.topic_id === topicId ? obj : t)));
    };

    if (target._showingSummary) {
      applyUpdate({ ...target, _showingSummary: false, label: target._rawLabel || target.label });
      return;
    }

    const rawLabel = target._rawLabel || target.label;
    const loadingObj = { ...target, _rawLabel: rawLabel, _loadingTitle: true };
    applyUpdate(loadingObj);

    try {
      const res = await fetch(`/topics/${topicId}/title`, { method: "POST" });
      if (!res.ok) throw new Error("LLM error");
      const data = await res.json();
      applyUpdate({ ...loadingObj, _loadingTitle: false, _showingSummary: true, label: data.title });
    } catch {
      applyUpdate({ ...loadingObj, _loadingTitle: false });
    }
  };

  const toggleWatchlist = async (topic) => {
    const exists = watchlist.some((w) => w.topic_id === topic.topic_id);
    if (exists) {
      setWatchlist((prev) => prev.filter((w) => w.topic_id !== topic.topic_id));
      await fetch(`/watchlist/${topic.topic_id}`, { method: "DELETE" }).catch(() => {});
    } else {
      setWatchlist((prev) => [topic, ...prev]);
      await fetch("/watchlist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(topic),
      }).catch(() => {});
    }
  };

  const inspectTopic = async (topicId) => {
    const res = await fetch(`/topics/${topicId}`);
    const data = await res.json();
    setSelectedTopic(data);
    setTab("inspector");
  };

  const toggleReplay = () => {
    if (replayRunning) {
      clearInterval(replayTimerRef.current);
      setReplayRunning(false);
      return;
    }
    setReplayRunning(true);
    replayTimerRef.current = setInterval(() => {
      setReplayMinute((m) => {
        const next = Math.min(30, m + (0.2 * replaySpeed) / 10);
        if (next >= 30) {
          clearInterval(replayTimerRef.current);
          setReplayRunning(false);
        }
        return next;
      });
    }, 200);
  };

  const resetReplay = () => {
    clearInterval(replayTimerRef.current);
    setReplayRunning(false);
    setReplayMinute(0);
  };

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="22 7 13.5 15.5 8.5 10.5 2 17" />
              <polyline points="16 7 22 7 22 13" />
            </svg>
          </div>
          <div>
            <div className="brand-title">Bluesky Virality</div>
            <div className="brand-sub">Détection précoce 30 min</div>
          </div>
        </div>

        <nav className="nav-list">
          <button className={`nav-item ${tab === "radar" ? "active" : ""}`} onClick={() => setTab("radar")}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><circle cx="12" cy="12" r="9" /><path d="M12 3v9l6 3" /></svg>
            <span>Radar des tendances</span>
          </button>
          <button className={`nav-item ${tab === "watchlist" ? "active" : ""}`} onClick={() => setTab("watchlist")}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M5 12h14M12 5l7 7-7 7" /></svg>
            <span>Watchlist</span>
            <span className="badge-count">{watchlist.length}</span>
          </button>
        </nav>

        <div className="sidebar-footer">
          <div className="status-dot-row">
            <span className={`dot ${apiOnline ? "dot-green" : "dot-red"}`} />
            <span>{apiOnline ? "Système actif" : "Service hors ligne"}</span>
          </div>
          <div className="meta-line">Observation : 30 minutes</div>
          <div className="meta-line">Prédiction à 6 heures</div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div>
            <h1>{TAB_META[tab].title}</h1>
            <p className="subtitle">
              {tab === "radar" && mode === "live"
                ? "Détection et suivi en direct des sujets émergents sur Bluesky"
                : TAB_META[tab].subtitle}
            </p>
          </div>
          <div className="mode-switcher" role="group" aria-label="Mode de fonctionnement">
            <button className={`mode-btn ${mode === "replay" ? "active" : ""}`} onClick={() => setMode("replay")}>
              Historique vérifié (Test)
            </button>
            <button className={`mode-btn ${mode === "live" ? "active" : ""}`} onClick={() => setMode("live")}>
              Temps réel (Live)
            </button>
          </div>
        </header>

        {mode === "live" && tab === "radar" && (
          <section className="card live-banner">
            <div className="live-banner-head">
              <div>
                <strong>Flux temps réel Bluesky</strong>{" "}
                <span className="pill pill-blue">Actif</span>
              </div>
            </div>
            <p className="muted">
              Les nouveaux sujets détectés en direct sont observés pendant 30 minutes avant de déclencher la prédiction de viralité à 6 heures.
            </p>
          </section>
        )}

        {tab === "radar" && (
          <section className="tab-panel">
            <div className="kpi-grid">
              <div className="card kpi-card">
                <div className="kpi-label">{mode === "live" ? "Sujets détectés (Live)" : "Sujets détectés"}</div>
                <div className="kpi-value">
                  {mode === "live"
                    ? liveTopics.length.toLocaleString("fr-FR")
                    : stats
                    ? stats.n_topics_test.toLocaleString("fr-FR")
                    : "—"}
                </div>
                <div className="kpi-note">{mode === "live" ? "Flux temps réel actif" : "Thèmes suivis sur la période"}</div>
              </div>
              <div className="card kpi-card">
                <div className="kpi-label">Alertes virales</div>
                <div className="kpi-value text-alert">
                  {mode === "live"
                    ? liveTopics.filter((t) => t.alert).length.toLocaleString("fr-FR")
                    : stats
                    ? stats.n_alerts.toLocaleString("fr-FR")
                    : "—"}
                </div>
                <div className="kpi-note">Fort potentiel de diffusion</div>
              </div>
              <div className="card kpi-card">
                <div className="kpi-label">{mode === "live" ? "En observation (0–30 min)" : "Fenêtre d'observation"}</div>
                <div className="kpi-value text-accent">
                  {mode === "live"
                    ? liveTopics.filter((t) => t.phase === "OBSERVATION").length.toLocaleString("fr-FR")
                    : "30 min"}
                </div>
                <div className="kpi-note">{mode === "live" ? "Avant prédiction à 30 min" : "Avant prédiction à T0 + 6 h"}</div>
              </div>
              <div className="card kpi-card">
                <div className="kpi-label">{mode === "live" ? "Clôturés à 6 h" : "Viraux confirmés à 6 h"}</div>
                <div className="kpi-value">
                  {mode === "live"
                    ? liveTopics.filter((t) => t.phase === "CLOTURE").length.toLocaleString("fr-FR")
                    : stats
                    ? stats.n_viral_real.toLocaleString("fr-FR")
                    : "—"}
                </div>
                <div className="kpi-note">Vérifiés après 6 heures</div>
              </div>
            </div>

            {mode === "live" && (
              <>
                <div className="card toolbar">
                  <input
                    type="text"
                    className="input"
                    placeholder="Rechercher par mot-clé ou label..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  <CustomSelect value={filterMode} options={FILTER_OPTIONS} onChange={setFilterMode} />
                  <CustomSelect value={sortMode} options={SORT_OPTIONS} onChange={setSortMode} />
                </div>
                <div className="topics-grid">
                  {(() => {
                    const q = search.trim().toLowerCase();
                    let list = liveTopics.filter((t) => {
                      if (filterMode === "alerts" && !t.alert) return false;
                      if (!q) return true;
                      return (
                        (t.label || "").toLowerCase().includes(q) ||
                        (t.keywords || []).some((k) => k.toLowerCase().includes(q))
                      );
                    });
                    if (sortMode === "t0_desc") list = [...list].sort((a, b) => b.t0_us - a.t0_us);
                    else if (sortMode === "t0_asc") list = [...list].sort((a, b) => a.t0_us - b.t0_us);
                    else if (sortMode === "p_viral") list = [...list].sort((a, b) => (b.p_viral || 0) - (a.p_viral || 0));
                    else if (sortMode === "p_viral_asc") list = [...list].sort((a, b) => (a.p_viral || 0) - (b.p_viral || 0));
                    else if (sortMode === "n_posts_6h") list = [...list].sort((a, b) => b.n_posts_observed - a.n_posts_observed);
                    else if (sortMode === "label_asc") list = [...list].sort((a, b) => (a.label || "").localeCompare(b.label || ""));

                    if (list.length === 0) {
                      return <div className="card empty-state">Aucun sujet en direct ne correspond à ce filtre.</div>;
                    }
                    return list.map((t) => {
                    const phaseLabel =
                      t.phase === "OBSERVATION"
                        ? `Observation (${t.age_min}/30 min)`
                        : t.phase === "SUIVI_6H"
                        ? `Prédit · ${Math.round((t.p_viral || 0) * 100)}%`
                        : `Clôturé · ${t.is_viral ? "Viral" : "Non-viral"}`;
                    const pillCls = t.phase === "OBSERVATION" ? "pill-blue" : t.alert ? "pill-high" : "pill-neutral";
                    const inWatch = watchlist.some((w) => w.topic_id === t.topic_id);
                    return (
                      <article key={t.topic_id} className={`card topic-card ${inWatch ? "in-watchlist" : ""}`}>
                        <div>
                          <div className="topic-meta-top">
                            <span className="topic-id-chip">LIVE {t.topic_id}</span>
                            <span className={`pill ${pillCls}`}>{phaseLabel}</span>
                          </div>
                          <div className="topic-title">{t.label}</div>
                          <div className="keywords-row">
                            {(t.keywords || []).slice(0, 4).map((k) => (
                              <span key={k} className="kw-tag">{k}</span>
                            ))}
                          </div>
                        </div>
                        <div className="topic-metrics">
                          <div className="metric-box"><span>Posts observés</span><strong>{t.n_posts_observed}</strong></div>
                          <div className="metric-box"><span>Interactions</span><strong>{(t.n_interactions || 0).toLocaleString("fr-FR")}</strong></div>
                          <div className="metric-box"><span>Âge du sujet</span><strong>{t.age_min} min</strong></div>
                        </div>
                        <div className="topic-actions">
                          <button className="btn btn-primary" onClick={() => inspectTopic(t.topic_id)}>Inspecter</button>
                          <button
                            className="btn btn-secondary"
                            onClick={() =>
                              toggleWatchlist({
                                topic_id: t.topic_id,
                                label: t.label,
                                keywords: t.keywords || [],
                                n_posts_30min: t.n_posts_observed,
                                n_activity_6h: t.n_posts_observed,
                                age_min: t.age_min,
                                p_viral: t.p_viral || 0,
                                alert: Boolean(t.alert),
                                is_viral: t.is_viral || 0,
                              })
                            }
                          >
                            {watchlist.some((w) => w.topic_id === t.topic_id) ? "Retirer Watchlist" : "Épingler Watchlist"}
                          </button>
                          <button
                            className="btn btn-secondary"
                            disabled={t._loadingTitle}
                            onClick={() => toggleSummary(t.topic_id, false)}
                          >
                            {t._loadingTitle ? "Génération..." : t._showingSummary ? "Mots-clés" : "Résumer"}
                          </button>
                        </div>
                      </article>
                    );
                  });
                  })()}
                </div>
              </>
            )}

            {mode === "replay" && (
              <>
                <div className="card toolbar">
                  <input
                    type="text"
                    className="input"
                    placeholder="Rechercher par mot-clé ou label..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  <CustomSelect value={filterMode} options={FILTER_OPTIONS} onChange={setFilterMode} />
                  <CustomSelect value={sortMode} options={SORT_OPTIONS} onChange={setSortMode} />
                </div>

                <div className="topics-grid">
                  {topics.length === 0 ? (
                    <div className="card empty-state">Aucun sujet ne correspond à ce filtre.</div>
                  ) : (
                    topics.map((t) => {
                      const badge = getRiskBadge(t.p_viral);
                      const pct = Math.round(t.p_viral * 100);
                      const inWatch = watchlist.some((w) => w.topic_id === t.topic_id);
                      return (
                        <article key={t.topic_id} className={`card topic-card ${badge.cardCls} ${inWatch ? "in-watchlist" : ""}`}>
                          <div>
                            <div className="topic-meta-top">
                              <span className="topic-id-chip">SUJET {t.topic_id}</span>
                              <span className={`pill ${badge.cls}`}>{badge.text}</span>
                            </div>
                            <div className="topic-title">{t.label}</div>
                            <div className="keywords-row">
                              {t.keywords.slice(0, 4).map((k) => (
                                <span key={k} className="kw-tag">{k}</span>
                              ))}
                            </div>
                          </div>
                          <div className="prob-meter" title={`Probabilité de viralité : ${pct}%`}>
                            <div className="prob-meter-fill" style={{ width: `${pct}%`, background: badge.barColor }} />
                          </div>
                          <div className="topic-metrics">
                            <div className="metric-box"><span>Posts (30 min)</span><strong>{t.n_posts_30min.toLocaleString("fr-FR")}</strong></div>
                            <div className="metric-box"><span>Interactions (6 h)</span><strong>{t.n_activity_6h.toLocaleString("fr-FR")}</strong></div>
                            <div className="metric-box"><span>Résultat (6 h)</span><strong>{t.is_viral ? "Viral" : "Non-viral"}</strong></div>
                          </div>
                          <div className="topic-actions">
                            <button className="btn btn-primary" onClick={() => inspectTopic(t.topic_id)}>Inspecter</button>
                            <button className="btn btn-secondary" onClick={() => toggleWatchlist(t)}>
                              {inWatch ? "Retirer Watchlist" : "Épingler Watchlist"}
                            </button>
                            <button
                              className="btn btn-secondary"
                              disabled={t._loadingTitle}
                              onClick={() => toggleSummary(t.topic_id, false)}
                            >
                              {t._loadingTitle ? "Génération..." : t._showingSummary ? "Mots-clés" : "Résumer"}
                            </button>
                          </div>
                        </article>
                      );
                    })
                  )}
                </div>

                {hasMore && (
                  <div className="load-more-wrap">
                    <button className="btn btn-secondary" onClick={() => fetchTopics(false)}>
                      Charger 50 sujets supplémentaires
                    </button>
                  </div>
                )}
              </>
            )}
          </section>
        )}

        {tab === "watchlist" && (
          <section className="tab-panel">
            {watchlist.length === 0 ? (
              <div className="card empty-state">
                Aucun sujet épinglé. Cliquez sur « Épingler Watchlist » dans le Radar des tendances pour suivre un sujet.
              </div>
            ) : (
              <div className="watchlist-grid">
                {watchlist.map((t) => {
                  const isLive = t.topic_id >= 9000;
                  const done = isLive ? (t.age_min || 0) >= 30 : true;
                  const pct = Math.round((t.p_viral || 0) * 100);
                  return (
                    <div key={t.topic_id} className="card topic-card in-watchlist">
                      <div className="topic-meta-top">
                        <span className="topic-id-chip">{isLive ? `LIVE ${t.topic_id}` : `SUJET ${t.topic_id}`}</span>
                        {done ? (
                          <span className={`pill ${t.alert ? "pill-high" : "pill-neutral"}`}>
                            {t.alert ? `PRÉDIT VIRAL · ${pct}%` : `PRÉDIT NORMAL · ${pct}%`}
                          </span>
                        ) : (
                          <span className="pill pill-warn">
                            {t.age_min ? `Observation · ${t.age_min} min` : "En cours d'observation"}
                          </span>
                        )}
                      </div>
                      <div className="topic-title" style={{ marginBottom: 10 }}>{t.label}</div>
                      <div className="metric-row">
                        <span>{isLive ? `Posts observés (${(t.age_min || 0).toFixed(1)} min)` : "Posts (30 premières min)"}</span>
                        <strong>{(t.n_posts_30min || 0).toLocaleString("fr-FR")} posts</strong>
                      </div>
                      {done ? (
                        <div className="metric-row">
                          <span>Résultat constaté après 6 h</span>
                          <strong>{(t.n_activity_6h || 0).toLocaleString("fr-FR")} activités · {t.is_viral ? "Viral confirmé" : "Non-viral"}</strong>
                        </div>
                      ) : (
                        <div className="muted" style={{ marginTop: 8 }}>En attente de la fin de fenêtre (30 min)...</div>
                      )}
                      <div className="topic-actions" style={{ marginTop: 12 }}>
                        <button className="btn btn-primary" onClick={() => inspectTopic(t.topic_id)}>Inspecter</button>
                        <button className="btn btn-secondary" onClick={() => toggleWatchlist(t)}>Retirer Watchlist</button>
                        <button
                          className="btn btn-secondary"
                          disabled={t._loadingTitle}
                          onClick={() => toggleSummary(t.topic_id, false)}
                        >
                          {t._loadingTitle ? "Génération..." : t._showingSummary ? "Mots-clés" : "Résumer"}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        )}

        {tab === "inspector" && (
          <section className="tab-panel">
            {!selectedTopic ? (
              <div className="card empty-state">
                Sélectionnez un sujet depuis le Radar (« Inspecter ») pour analyser ses signaux H1, H2 et H3.
              </div>
            ) : (
              <div>
                <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 14 }}>
                  <button
                    className="btn btn-secondary"
                    style={{ display: "inline-flex", alignItems: "center", gap: 6, boxShadow: "0 1px 3px rgba(15,23,42,0.06)" }}
                    onClick={() => {
                      setMode(selectedTopic.topic_id >= 9000 ? "live" : "replay");
                      setTab("radar");
                    }}
                  >
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"><path d="M19 12H5M12 19l-7-7 7-7" /></svg>
                    <span>Retour au Radar</span>
                  </button>
                </div>
                <div className="card inspector-header">
                  <div>
                    <div className="topic-id-chip" style={{ display: "inline-block", marginBottom: 6 }}>
                      SUJET {selectedTopic.topic_id}
                    </div>
                    <h2>{selectedTopic.label}</h2>
                    <div className="keywords-row">
                      {selectedTopic.keywords.map((k) => (
                        <span key={k} className="kw-tag">{k}</span>
                      ))}
                    </div>
                    <button
                      className="btn btn-secondary"
                      style={{ marginTop: 12 }}
                      disabled={selectedTopic._loadingTitle}
                      onClick={() => toggleSummary(selectedTopic.topic_id, true)}
                    >
                      {selectedTopic._loadingTitle ? "Génération..." : selectedTopic._showingSummary ? "Mots-clés" : "Résumer"}
                    </button>
                  </div>
                  <div className="insp-verdict">
                    <div className="score-big">{Math.round(selectedTopic.p_viral * 100)}%</div>
                    <div className={`pill ${selectedTopic.alert ? "pill-high" : "pill-neutral"}`}>
                      {selectedTopic.alert ? "ALERTE VIRALE" : "SOUS LE SEUIL"}
                    </div>
                  </div>
                </div>

                <div className="hypotheses-grid">
                  <div className="card">
                    <h3>Rythme de publication (30 premières min)</h3>
                    <p className="muted">Vitesse d'apparition et régularité des messages.</p>
                    <div className="metric-row"><span>Messages publiés</span><strong>{selectedTopic.n_posts_30min.toLocaleString("fr-FR")}</strong></div>
                    <div className="metric-row"><span>Fréquence moyenne</span><strong>{(selectedTopic.n_posts_30min / 30).toFixed(1)} messages / min</strong></div>
                    <div className="bars-mini" style={{ height: 84, alignItems: "flex-end", gap: 8 }}>
                      {(() => {
                        const weights = [0.1, 0.14, 0.18, 0.2, 0.19, 0.19];
                        const total = selectedTopic.n_posts_30min || 0;
                        const vals = weights.map((w) => Math.floor(total * w));
                        let rem = total - vals.reduce((a, b) => a + b, 0);
                        for (let i = 0; rem > 0; i = (i + 2) % 6) {
                          vals[i] += 1;
                          rem -= 1;
                        }
                        const maxVal = Math.max(1, ...vals);
                        return vals.map((val, i) => (
                          <div key={i} style={{ flex: 1, display: "flex", flexDirection: "column", alignItems: "center", height: "100%", justifyContent: "flex-end" }}>
                            <span style={{ fontSize: 10, fontWeight: 600, color: "#0f172a", marginBottom: 3 }}>{val}</span>
                            <div className="bar-col" style={{ flex: "none", width: "100%", height: `${val === 0 ? 4 : Math.max(10, Math.round((val / maxVal) * 50))}px`, opacity: val === 0 ? 0.35 : 1 }} />
                            <span style={{ fontSize: 10, color: "#64748b", marginTop: 4 }}>{(i + 1) * 5}m</span>
                          </div>
                        ));
                      })()}
                    </div>
                  </div>
                  <div className="card">
                    <h3>Portée et réactions</h3>
                    <p className="muted">Volume d'échanges, partages et mentions « J'aime ».</p>
                    <div className="metric-row"><span>Activité totale (messages + réactions)</span><strong>{selectedTopic.n_activity_6h.toLocaleString("fr-FR")}</strong></div>
                    <div className="metric-row"><span>Mentions « J'aime » et partages</span><strong>{selectedTopic.n_eng_6h.toLocaleString("fr-FR")}</strong></div>
                    <div className="metric-row"><span>Résultat constaté après 6 h</span><strong>{selectedTopic.is_viral ? "Viral confirmé" : "Non-viral"}</strong></div>
                    <div className="prob-meter" style={{ marginTop: 12 }} title="Comparaison au seuil de viralité (12 144)">
                      <div className="prob-meter-fill" style={{ width: `${Math.min(100, Math.round((selectedTopic.n_activity_6h / 12144) * 100))}%`, background: selectedTopic.n_activity_6h >= 12144 ? "#6d28d9" : "#0284c7" }} />
                    </div>
                    <div className="muted" style={{ marginTop: 6, fontSize: 12 }}>
                      {Math.round((selectedTopic.n_activity_6h / 12144) * 100)}% du seuil de viralité (12 144)
                    </div>
                  </div>
                  <div className="card">
                    <h3>Thème et recommandation</h3>
                    <p className="muted">Mots-clés principaux et action conseillée.</p>
                    <div className="metric-row"><span>Mots-clés principaux</span><strong>{selectedTopic.keywords.length} mots</strong></div>
                    <div className="metric-row"><span>Action conseillée</span><strong>{selectedTopic.alert ? "Alerte virale déclenchée" : "Aucune alerte (tendance normale)"}</strong></div>
                    <div className="metric-row"><span>Délai d'anticipation</span><strong>Environ 3 h 25 avant le pic</strong></div>
                  </div>
                </div>
                {selectedTopic.n_likes !== null && selectedTopic.n_likes !== undefined && (
                  <div className="card" style={{ marginTop: 16 }}>
                    <h3>Détail des interactions</h3>
                    <div className="kpi-grid" style={{ marginTop: 12, marginBottom: 0 }}>
                      <div className="metric-box" style={{ display: "flex", alignItems: "center", gap: 10, padding: "12px 14px" }}>
                        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e11d48" strokeWidth="2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" /></svg>
                        <div><span>Mentions « J'aime »</span><strong>{selectedTopic.n_likes.toLocaleString("fr-FR")}</strong></div>
                      </div>
                      <div className="metric-box" style={{ display: "flex", alignItems: "center", gap: 10, padding: "12px 14px" }}>
                        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0284c7" strokeWidth="2"><polyline points="17 1 21 5 17 9" /><path d="M3 11V9a4 4 0 0 1 4-4h14" /><polyline points="7 23 3 19 7 15" /><path d="M21 13v2a4 4 0 0 1-4 4H3" /></svg>
                        <div><span>Republications / partages</span><strong>{(selectedTopic.n_reposts || 0).toLocaleString("fr-FR")}</strong></div>
                      </div>
                      <div className="metric-box" style={{ display: "flex", alignItems: "center", gap: 10, padding: "12px 14px" }}>
                        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#6d28d9" strokeWidth="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
                        <div><span>Messages du sujet</span><strong>{selectedTopic.n_posts_30min.toLocaleString("fr-FR")}</strong></div>
                      </div>
                      <div className="metric-box" style={{ display: "flex", alignItems: "center", gap: 10, padding: "12px 14px" }}>
                        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#059669" strokeWidth="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12" /></svg>
                        <div><span>Total des interactions</span><strong>{selectedTopic.n_eng_6h.toLocaleString("fr-FR")}</strong></div>
                      </div>
                    </div>
                  </div>
                )}

                {selectedTopic.sample_posts && selectedTopic.sample_posts.length > 0 && (
                  <div className="card" style={{ marginTop: 16 }}>
                    <h3>Publications sur ce sujet ({selectedTopic.sample_posts.length})</h3>
                    <div style={{ display: "flex", flexDirection: "column", gap: 10, marginTop: 12 }}>
                      {selectedTopic.sample_posts.map((txt, idx) => {
                        const hashtags = txt.match(/#[a-zA-Z0-9_À-ÿ]+/g) || [];
                        const urlMatch = txt.match(/(https?:\/\/[^\s]+|(?:www\.|kick\.com\/|bsky\.app\/)[^\s]+)/i);
                        const href = urlMatch ? (urlMatch[0].startsWith("http") ? urlMatch[0] : `https://${urlMatch[0]}`) : null;
                        const cleanText = txt
                          .replace(/#[a-zA-Z0-9_À-ÿ]+/g, "")
                          .replace(/(https?:\/\/[^\s]+|(?:www\.|kick\.com\/)[^\s]+)/gi, "")
                          .replace(/\s+/g, " ")
                          .trim();
                        return (
                          <div key={idx} style={{ padding: "14px 16px", background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 12, fontSize: 13.5, lineHeight: 1.55 }}>
                            <div style={{ color: "#0f172a" }}>{cleanText || txt}</div>
                            {hashtags.length > 0 && (
                              <div className="keywords-row" style={{ marginTop: 8 }}>
                                {hashtags.map((h, i) => (
                                  <span key={i} className="kw-tag" style={{ color: "#0284c7", background: "#e0f2fe", borderColor: "#bae6fd" }}>{h}</span>
                                ))}
                              </div>
                            )}
                            {href && (
                              <a href={href} target="_blank" rel="noreferrer" style={{ display: "inline-block", marginTop: 8, fontSize: 12, color: "#0284c7", fontWeight: 600, textDecoration: "none" }}>
                                Ouvrir le lien associé &rarr;
                              </a>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>
        )}

        {tab === "simulator" && (
          <section className="tab-panel">
            <div className="sim-grid">
              <div className="card">
                <h3>Paramètres d'entrée (Fenêtre 0–30 min)</h3>
                <p className="muted">Ajustez les paramètres pour estimer la probabilité de viralité.</p>

                <div className="slider-field">
                  <label>Volume à 30 min (posts) : <strong>{sim.n_posts_30min}</strong></label>
                  <input type="range" min="5" max="1500" value={sim.n_posts_30min} onChange={(e) => setSim({ ...sim, n_posts_30min: Number(e.target.value) })} />
                </div>
                <div className="slider-field">
                  <label>Accélération (fin / début) : <strong>{sim.accel_ratio.toFixed(1)}x</strong></label>
                  <input type="range" min="0.2" max="5.0" step="0.1" value={sim.accel_ratio} onChange={(e) => setSim({ ...sim, accel_ratio: Number(e.target.value) })} />
                </div>
                <div className="slider-field">
                  <label>Audience max d'un auteur relais : <strong>{sim.max_author_followers.toLocaleString("fr-FR")}</strong></label>
                  <input type="range" min="100" max="500000" step="1000" value={sim.max_author_followers} onChange={(e) => setSim({ ...sim, max_author_followers: Number(e.target.value) })} />
                </div>
                <div className="slider-field">
                  <label>Part de reposts / citations : <strong>{sim.repost_ratio.toFixed(2)}</strong></label>
                  <input type="range" min="0" max="1" step="0.05" value={sim.repost_ratio} onChange={(e) => setSim({ ...sim, repost_ratio: Number(e.target.value) })} />
                </div>
                <div className="slider-field">
                  <label>Cohérence sémantique (H3) : <strong>{sim.semantic_coherence.toFixed(2)}</strong></label>
                  <input type="range" min="0" max="1" step="0.02" value={sim.semantic_coherence} onChange={(e) => setSim({ ...sim, semantic_coherence: Number(e.target.value) })} />
                </div>
                <div className="checkbox-field">
                  <input id="sim-media" type="checkbox" checked={sim.has_media_or_link} onChange={(e) => setSim({ ...sim, has_media_or_link: e.target.checked })} />
                  <label htmlFor="sim-media">Présence de liens presse ou médias visuels</label>
                </div>
              </div>

              <div className="card sim-result-card">
                <h3>Résultat de l'inférence</h3>
                <div className="sim-prob">{simResult ? `${Math.round(simResult.p_viral * 100)}%` : "—%"}</div>
                <div className={`pill ${simResult?.alert ? "pill-high" : "pill-ok"}`}>
                  {simResult ? simResult.risk_level : "—"}
                </div>
                {simResult && (
                  <div className="contrib-list">
                    <div className="metric-row"><span>Rythme de publication</span><strong>{Math.round(simResult.contributions.H1_dynamique_temporelle * 100)}%</strong></div>
                    <div className="metric-row"><span>Portée et relais</span><strong>{Math.round(simResult.contributions.H2_graphe_relais * 100)}%</strong></div>
                    <div className="metric-row"><span>Cohérence du thème</span><strong>{Math.round(simResult.contributions.H3_semantique_nlp * 100)}%</strong></div>
                  </div>
                )}
              </div>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
