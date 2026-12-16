const state = {
  mode: "replay",
  offset: 0,
  limit: 50,
  topics: [],
  watchlist: [],
  selectedTopic: null,
  replayMinute: 0,
  replaySpeed: 10,
  replayTimer: null,
};

const TAB_META = {
  radar: {
    title: "Radar des tendances",
    subtitle: "Surveillance des sujets émergents sur la semaine de test (1 895 sujets hors-échantillon)",
  },
  watchlist: {
    title: "Watchlist & Replay temporel",
    subtitle: "Simulation chronologique de la fenêtre 0 -> 30 min avec vérification post-hoc à T0 + 6 h",
  },
  inspector: {
    title: "Inspecteur H1 / H2 / H3",
    subtitle: "Analyse détaillée des signaux temporels, structurels et sémantiques",
  },
  simulator: {
    title: "Simulateur d'inférence",
    subtitle: "Test interactif du modèle de viralité sur un scénario personnalisé (POST /predict)",
  },
};

// Navigation par onglets
document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

function switchTab(tabId) {
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
  document.getElementById(`tab-${tabId}`).classList.remove("hidden");
  document.getElementById("page-title").textContent = TAB_META[tabId].title;
  document.getElementById("page-subtitle").textContent = TAB_META[tabId].subtitle;
}

// Sélecteur Mode 1 (Replay Test) / Mode 2 (Flux Live)
document.querySelectorAll(".mode-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    state.mode = btn.dataset.mode;
    document.querySelectorAll(".mode-btn").forEach((b) => b.classList.toggle("active", b === btn));
    const banner = document.getElementById("live-banner");
    const radarNodes = [
      document.querySelector(".toolbar"),
      document.getElementById("topics-list"),
      document.querySelector(".load-more-wrap"),
    ];
    if (state.mode === "live") {
      banner.classList.remove("hidden");
      radarNodes.forEach((n) => n && n.classList.add("hidden"));
      await loadLiveStatus();
    } else {
      banner.classList.add("hidden");
      radarNodes.forEach((n) => n && n.classList.remove("hidden"));
    }
  });
});

async function loadLiveStatus() {
  try {
    const res = await fetch("/live/status");
    const data = await res.json();
    document.getElementById("live-stream-url").textContent = data.stream_source;
    const filesEl = document.getElementById("live-files-list");
    if (data.recent_parquet_files && data.recent_parquet_files.length) {
      filesEl.innerHTML = data.recent_parquet_files
        .map((f) => `<span class="file-chip">${f.name} (${f.size_kb} Ko)</span>`)
        .join("");
    } else {
      filesEl.innerHTML = `<span class="muted">Collecteur actif. En attente du prochain flush Parquet.</span>`;
    }
    const resTopics = await fetch("/live/topics");
    const liveData = await resTopics.json();
    const grid = document.getElementById("live-topics-grid");
    if (!liveData.topics || !liveData.topics.length) {
      grid.innerHTML = `<div class="card empty-state">En attente des premiers sujets détectés par le worker streaming...</div>`;
    } else {
      grid.innerHTML = liveData.topics
        .map((t) => {
          const kws = (t.keywords || []).slice(0, 4).map((k) => `<span class="kw-tag">${k}</span>`).join("");
          const phaseLabel =
            t.phase === "OBSERVATION"
              ? `Observation (${t.age_min}/30 min)`
              : t.phase === "SUIVI_6H"
              ? `Prédit · ${Math.round((t.p_viral || 0) * 100)}%`
              : `Clôturé · ${t.is_viral ? "Viral" : "Non-viral"}`;
          const pillCls = t.phase === "OBSERVATION" ? "pill-blue" : t.alert ? "pill-high" : "pill-neutral";
          return `
            <article class="card topic-card">
              <div>
                <div class="topic-meta-top">
                  <span class="topic-id-chip">LIVE ${t.topic_id}</span>
                  <span class="pill ${pillCls}">${phaseLabel}</span>
                </div>
                <div class="topic-title">${t.label}</div>
                <div class="keywords-row">${kws}</div>
              </div>
              <div class="topic-metrics">
                <div class="metric-box"><span>Posts observés</span><strong>${t.n_posts_observed}</strong></div>
                <div class="metric-box"><span>Âge du sujet</span><strong>${t.age_min} min</strong></div>
                <div class="metric-box"><span>Phase</span><strong>${t.phase}</strong></div>
              </div>
            </article>`;
        })
        .join("");
    }
  } catch {
    document.getElementById("live-collector-badge").textContent = "Hors ligne";
  }
}

async function loadStats() {
  try {
    const res = await fetch("/stats");
    const s = await res.json();
    document.getElementById("kpi-total").textContent = s.n_topics_test.toLocaleString("fr-FR");
    document.getElementById("kpi-alerts").textContent = s.n_alerts.toLocaleString("fr-FR");
    document.getElementById("kpi-lead").textContent = "30 min";
    document.getElementById("kpi-prauc").textContent = s.n_viral_real.toLocaleString("fr-FR");
  } catch {
    document.getElementById("api-status-dot").className = "dot dot-red";
    document.getElementById("api-status-text").textContent = "API hors ligne";
  }
}

async function loadTopics(reset = false) {
  if (reset) {
    state.offset = 0;
    state.topics = [];
  }
  const search = encodeURIComponent(document.getElementById("search-input").value.trim());
  const onlyAlerts = document.getElementById("filter-select").value === "alerts";
  const sort = document.getElementById("sort-select").value;
  const url = `/topics?offset=${state.offset}&limit=${state.limit}&only_alerts=${onlyAlerts}&search=${search}&sort=${sort}`;

  const res = await fetch(url);
  const batch = await res.json();
  state.topics = state.topics.concat(batch);
  state.offset += batch.length;
  renderTopics();
  document.getElementById("load-more-btn").classList.toggle("hidden", batch.length < state.limit);
}

function getRiskBadge(p) {
  const pct = Math.round(p * 100);
  if (p >= 0.80) return { cls: "pill-high", cardCls: "risk-high", barColor: "#6d28d9", text: `Viralité très élevée · ${pct}%` };
  if (p >= 0.50) return { cls: "pill-warn", cardCls: "risk-warn", barColor: "#d97706", text: `Risque viral · ${pct}%` };
  if (p >= 0.20) return { cls: "pill-blue", cardCls: "risk-blue", barColor: "#0284c7", text: `À surveiller · ${pct}%` };
  return { cls: "pill-neutral", cardCls: "risk-neutral", barColor: "#94a3b8", text: `Non-viral · ${pct}%` };
}

function renderTopics() {
  const container = document.getElementById("topics-list");
  if (!state.topics.length) {
    container.innerHTML = `<div class="card empty-state">Aucun sujet ne correspond à ce filtre.</div>`;
    return;
  }
  container.innerHTML = state.topics
    .map((t) => {
      const badge = getRiskBadge(t.p_viral);
      const pct = Math.round(t.p_viral * 100);
      const inWatch = state.watchlist.some((w) => w.topic_id === t.topic_id);
      const kws = t.keywords.slice(0, 4).map((k) => `<span class="kw-tag">${k}</span>`).join("");

      return `
        <article class="card topic-card ${badge.cardCls}">
          <div>
            <div class="topic-meta-top">
              <span class="topic-id-chip">SUJET ${t.topic_id}</span>
              <span class="pill ${badge.cls}">${badge.text}</span>
            </div>
            <div class="topic-title" id="topic-title-${t.topic_id}">${t.label}</div>
            <div class="keywords-row">${kws}</div>
          </div>
          <div class="prob-meter" title="Probabilité de viralité : ${pct}%">
            <div class="prob-meter-fill" style="width:${pct}%; background:${badge.barColor}"></div>
          </div>
          <div class="topic-metrics">
            <div class="metric-box"><span>Posts (30 min)</span><strong>${t.n_posts_30min.toLocaleString("fr-FR")}</strong></div>
            <div class="metric-box"><span>Interactions (6 h)</span><strong>${t.n_activity_6h.toLocaleString("fr-FR")}</strong></div>
            <div class="metric-box"><span>Résultat (6 h)</span><strong>${t.is_viral ? "Viral" : "Non-viral"}</strong></div>
          </div>
          <div class="topic-actions">
            <button class="btn btn-primary" onclick="inspectTopic(${t.topic_id})">Inspecter</button>
            <button class="btn btn-secondary" onclick="toggleWatchlist(${t.topic_id})">
              ${inWatch ? "Retirer Watchlist" : "Épingler Watchlist"}
            </button>
            <button class="btn btn-secondary" id="btn-title-${t.topic_id}" onclick="generateCardTitle(${t.topic_id})">Résumer</button>
          </div>
        </article>`;
    })
    .join("");
}

window.generateCardTitle = async function (topicId) {
  const btn = document.getElementById(`btn-title-${topicId}`);
  const titleEl = document.getElementById(`topic-title-${topicId}`);
  const found = state.topics.find((x) => x.topic_id === topicId);
  if (!found) return;

  if (found._showingSummary) {
    found._showingSummary = false;
    if (titleEl) titleEl.textContent = found._rawLabel || found.label;
    if (btn) btn.textContent = "Résumer";
    return;
  }

  if (!found._rawLabel) found._rawLabel = found.label;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Génération...";
  }
  try {
    const res = await fetch(`/topics/${topicId}/title`, { method: "POST" });
    if (!res.ok) {
      if (btn) btn.textContent = "Résumer";
      return;
    }
    const data = await res.json();
    found._showingSummary = true;
    found.label = data.title;
    if (titleEl) titleEl.textContent = data.title;
    if (btn) btn.textContent = "Mots-clés";
  } catch {
    if (btn) btn.textContent = "Résumer";
  } finally {
    if (btn) btn.disabled = false;
  }
};

window.toggleWatchlist = function (topicId) {
  const idx = state.watchlist.findIndex((w) => w.topic_id === topicId);
  if (idx >= 0) {
    state.watchlist.splice(idx, 1);
  } else {
    const found = state.topics.find((t) => t.topic_id === topicId);
    if (found) state.watchlist.push(found);
  }
  document.getElementById("watchlist-count").textContent = state.watchlist.length;
  renderTopics();
  renderWatchlist();
};

window.inspectTopic = async function (topicId) {
  const res = await fetch(`/topics/${topicId}`);
  const t = await res.json();
  state.selectedTopic = t;

  document.getElementById("inspector-empty").classList.add("hidden");
  document.getElementById("inspector-content").classList.remove("hidden");
  document.getElementById("insp-id").textContent = `Sujet #${t.topic_id}`;
  document.getElementById("insp-label").textContent = t.label;
  document.getElementById("insp-keywords").innerHTML = t.keywords
    .map((k) => `<span class="kw-tag">${k}</span>`)
    .join("");

  const pct = Math.round(t.p_viral * 100);
  document.getElementById("insp-prob").textContent = `${pct}%`;
  const badge = document.getElementById("insp-badge");
  badge.textContent = t.alert ? "ALERTE VIRALE" : "SOUS LE SEUIL";
  badge.className = `pill ${t.alert ? "pill-alert" : "pill-neutral"}`;

  document.getElementById("insp-n30").textContent = t.n_posts_30min.toLocaleString("fr-FR");
  document.getElementById("insp-rate").textContent = `${(t.n_posts_30min / 30).toFixed(1)} posts/min`;
  document.getElementById("insp-n6h").textContent = t.n_activity_6h.toLocaleString("fr-FR");
  document.getElementById("insp-eng6h").textContent = t.n_eng_6h.toLocaleString("fr-FR");
  document.getElementById("insp-real-status").textContent = t.is_viral ? "Viral confirmé (Top 5%)" : "Non-viral";
  document.getElementById("insp-kw-count").textContent = `${t.keywords.length} termes`;
  document.getElementById("insp-decision").textContent = t.alert ? "Déclencher alerte précoce" : "Surveillance standard";

  // Barres indicatives 6 tranches de 5 min
  const weights = [0.1, 0.14, 0.18, 0.2, 0.19, 0.19];
  document.getElementById("insp-h1-bars").innerHTML = weights
    .map((w) => `<div class="bar-col" style="height:${Math.max(18, Math.round(w * 260))}%"></div>`)
    .join("");

  switchTab("inspector");
};

document.getElementById("insp-llm-btn").addEventListener("click", async () => {
  if (!state.selectedTopic) return;
  const btn = document.getElementById("insp-llm-btn");
  btn.textContent = "Génération en cours...";
  try {
    const res = await fetch(`/topics/${state.selectedTopic.topic_id}/title`, { method: "POST" });
    const data = await res.json();
    document.getElementById("insp-label").textContent = data.title;
  } finally {
    btn.textContent = "Générer un titre clair (LLM)";
  }
});

function renderWatchlist() {
  const empty = document.getElementById("watchlist-empty");
  const grid = document.getElementById("watchlist-cards");
  if (!state.watchlist.length) {
    empty.classList.remove("hidden");
    grid.innerHTML = "";
    return;
  }
  empty.classList.add("hidden");
  const ratio = Math.min(1, state.replayMinute / 30);
  const done = state.replayMinute >= 30;

  grid.innerHTML = state.watchlist
    .map((t) => {
      const currentVol = Math.round(t.n_posts_30min * ratio);
      const pct = Math.round(t.p_viral * 100);
      let statusHtml = `<span class="pill pill-warn">SURVEILLANCE (${state.replayMinute.toFixed(0)}/30 min)</span>`;
      let verifyHtml = `<div class="muted">En attente de la fin de fenêtre (30 min)...</div>`;

      if (done) {
        statusHtml = t.alert
          ? `<span class="pill pill-alert">PRÉDIT VIRAL · ${pct}%</span>`
          : `<span class="pill pill-neutral">PRÉDIT NORMAL · ${pct}%</span>`;
        verifyHtml = `
          <div class="metric-row">
            <span>Vérification post-hoc (T0 + 6 h)</span>
            <strong>${t.n_activity_6h.toLocaleString("fr-FR")} activités · ${t.is_viral ? "Viral confirmé" : "Non-viral"}</strong>
          </div>`;
      }

      return `
        <div class="card">
          <div class="topic-head">
            <div class="topic-title">#${t.topic_id} · ${t.label}</div>
            ${statusHtml}
          </div>
          <div class="metric-row">
            <span>Volume observé à t = ${state.replayMinute.toFixed(1)} min</span>
            <strong>${currentVol.toLocaleString("fr-FR")} posts</strong>
          </div>
          ${verifyHtml}
        </div>`;
    })
    .join("");
  enrichCardTitles(state.topics);
}

async function enrichCardTitles(topics) {
  for (const t of topics) {
    if (t._llmTitled) continue;
    t._llmTitled = true;
    try {
      const res = await fetch(`/topics/${t.topic_id}/title`, { method: "POST" });
      if (!res.ok) continue;
      const data = await res.json();
      t.label = data.title;
      const el = document.getElementById(`topic-title-${t.topic_id}`);
      if (el) el.textContent = `#${t.topic_id} · ${data.title}`;
    } catch {
      // ignore
    }
  }
}

// Contrôles Replay
document.querySelectorAll(".speed-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.replaySpeed = Number(btn.dataset.speed);
    document.querySelectorAll(".speed-btn").forEach((b) => b.classList.toggle("active", b === btn));
  });
});

document.getElementById("replay-play-btn").addEventListener("click", () => {
  if (state.replayTimer) {
    clearInterval(state.replayTimer);
    state.replayTimer = null;
    document.getElementById("replay-play-btn").textContent = "Reprendre le Replay";
    return;
  }
  document.getElementById("replay-play-btn").textContent = "Pause";
  state.replayTimer = setInterval(() => {
    state.replayMinute = Math.min(30, state.replayMinute + (0.2 * state.replaySpeed) / 10);
    document.getElementById("replay-minute").textContent = `${state.replayMinute.toFixed(1)} min / 30.0 min`;
    document.getElementById("replay-progress").style.width = `${(state.replayMinute / 30) * 100}%`;
    renderWatchlist();
    if (state.replayMinute >= 30) {
      clearInterval(state.replayTimer);
      state.replayTimer = null;
      document.getElementById("replay-play-btn").textContent = "Replay terminé (30 min)";
    }
  }, 200);
});

document.getElementById("replay-reset-btn").addEventListener("click", () => {
  if (state.replayTimer) {
    clearInterval(state.replayTimer);
    state.replayTimer = null;
  }
  state.replayMinute = 0;
  document.getElementById("replay-minute").textContent = "0.0 min / 30.0 min";
  document.getElementById("replay-progress").style.width = "0%";
  document.getElementById("replay-play-btn").textContent = "Lancer le Replay (0 -> 30 min)";
  renderWatchlist();
});

// Simulateur POST /predict
async function runSimulation() {
  const payload = {
    n_posts_30min: Number(document.getElementById("sim-n30").value),
    accel_ratio: Number(document.getElementById("sim-accel").value),
    max_author_followers: Number(document.getElementById("sim-followers").value),
    repost_ratio: Number(document.getElementById("sim-repost").value),
    semantic_coherence: Number(document.getElementById("sim-coherence").value),
    has_media_or_link: document.getElementById("sim-media").checked,
  };
  document.getElementById("val-n30").textContent = payload.n_posts_30min;
  document.getElementById("val-accel").textContent = payload.accel_ratio.toFixed(1);
  document.getElementById("val-followers").textContent = payload.max_author_followers.toLocaleString("fr-FR");
  document.getElementById("val-repost").textContent = payload.repost_ratio.toFixed(2);
  document.getElementById("val-coherence").textContent = payload.semantic_coherence.toFixed(2);

  const res = await fetch("/predict", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const out = await res.json();
  document.getElementById("sim-prob").textContent = `${Math.round(out.p_viral * 100)}%`;
  const riskEl = document.getElementById("sim-risk");
  riskEl.textContent = out.risk_level;
  riskEl.className = `pill ${out.alert ? "pill-alert" : "pill-ok"}`;

  document.getElementById("sim-contribs").innerHTML = `
    <div class="metric-row"><span>H1 — Dynamique temporelle</span><strong>${Math.round(out.contributions.H1_dynamique_temporelle * 100)}%</strong></div>
    <div class="metric-row"><span>H2 — Graphe de relais</span><strong>${Math.round(out.contributions.H2_graphe_relais * 100)}%</strong></div>
    <div class="metric-row"><span>H3 — Sémantique NLP</span><strong>${Math.round(out.contributions.H3_semantique_nlp * 100)}%</strong></div>
  `;
}

["sim-n30", "sim-accel", "sim-followers", "sim-repost", "sim-coherence", "sim-media"].forEach((id) => {
  document.getElementById(id).addEventListener("input", runSimulation);
});

// Événements Radar
document.getElementById("search-input").addEventListener("input", () => loadTopics(true));
document.getElementById("filter-select").addEventListener("change", () => loadTopics(true));
document.getElementById("sort-select").addEventListener("change", () => loadTopics(true));
document.getElementById("load-more-btn").addEventListener("click", () => loadTopics(false));

// Dropdowns personnalisés (pour styliser le menu ouvert)
function initCustomSelects() {
  document.querySelectorAll("select.select").forEach((sel) => {
    sel.classList.add("select-native-hidden");
    const wrap = document.createElement("div");
    wrap.className = "custom-select";

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "custom-select-trigger";
    const labelSpan = document.createElement("span");
    labelSpan.textContent = sel.options[sel.selectedIndex]?.textContent || "";
    trigger.appendChild(labelSpan);
    trigger.insertAdjacentHTML(
      "beforeend",
      `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"/></svg>`
    );

    const menu = document.createElement("div");
    menu.className = "custom-select-menu";

    Array.from(sel.options).forEach((opt, idx) => {
      const item = document.createElement("div");
      item.className = "custom-option" + (idx === sel.selectedIndex ? " selected" : "");
      item.textContent = opt.textContent;
      item.addEventListener("click", () => {
        sel.value = opt.value;
        labelSpan.textContent = opt.textContent;
        menu.querySelectorAll(".custom-option").forEach((o) => o.classList.remove("selected"));
        item.classList.add("selected");
        wrap.classList.remove("open");
        sel.dispatchEvent(new Event("change"));
      });
      menu.appendChild(item);
    });

    trigger.addEventListener("click", (e) => {
      e.stopPropagation();
      document.querySelectorAll(".custom-select.open").forEach((el) => {
        if (el !== wrap) el.classList.remove("open");
      });
      wrap.classList.toggle("open");
    });

    wrap.appendChild(trigger);
    wrap.appendChild(menu);
    sel.parentNode.insertBefore(wrap, sel.nextSibling);
  });

  document.addEventListener("click", () => {
    document.querySelectorAll(".custom-select.open").forEach((el) => el.classList.remove("open"));
  });
}

// Initialisation
initCustomSelects();
loadStats();
loadTopics(true);
runSimulation();
