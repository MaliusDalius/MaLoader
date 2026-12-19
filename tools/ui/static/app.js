const STORAGE_KEY_BASE_URL = "aniworld_ui_base_url";

const state = {
  baseUrl: "",
  defaultBaseUrl: "https://aniworld.to",
  lastQuery: "",
  results: [],
  suggestions: [],
  activeSuggestionIdx: -1,
  currentSeries: null,
  activeSeasonKey: null,
  seasonCache: new Map(),
  langFilter: "all",
  episodeFilterText: "",
  scanningAll: false,
  scanAbortToken: 0,
  debounceTimer: null,
  selectedEpisodes: new Map(),
  loadingSeasonChecks: new Set(),
  currentFilteredEpisodes: [],
  activeTab: "catalog",
  queue: null,
  queuePollTimer: null,
};

const els = {
  selectionJumpBtn: document.getElementById("selection-jump-btn"),
  baseUrlPill: document.getElementById("base-url-pill"),
  settingsToggle: document.getElementById("settings-toggle"),
  settingsPopover: document.getElementById("settings-popover"),
  baseUrlInput: document.getElementById("base-url-input"),
  saveSettingsBtn: document.getElementById("save-settings-btn"),
  resetSettingsBtn: document.getElementById("reset-settings-btn"),
  clearCacheBtn: document.getElementById("clear-cache-btn"),
  cacheFeedback: document.getElementById("cache-feedback"),

  tabCatalogBtn: document.getElementById("tab-catalog-btn"),
  tabQueueBtn: document.getElementById("tab-queue-btn"),
  queueTabBadge: document.getElementById("queue-tab-badge"),
  queueRunningDot: document.getElementById("queue-running-dot"),
  catalogTabPanel: document.getElementById("catalog-tab-panel"),
  queueTabPanel: document.getElementById("queue-tab-panel"),

  searchForm: document.getElementById("search-form"),
  searchInput: document.getElementById("search-input"),
  suggestionsList: document.getElementById("suggestions-list"),
  statusBanner: document.getElementById("status-banner"),

  emptyState: document.getElementById("empty-state"),
  resultsSection: document.getElementById("results-section"),
  resultsHeading: document.getElementById("results-heading"),
  resultsMeta: document.getElementById("results-meta"),
  resultsList: document.getElementById("results-list"),

  detailSection: document.getElementById("detail-section"),
  backToResultsBtn: document.getElementById("back-to-results-btn"),
  refreshSeriesBtn: document.getElementById("refresh-series-btn"),
  seriesCover: document.getElementById("series-cover"),
  seriesCoverPlaceholder: document.getElementById("series-cover-placeholder"),
  seriesTitle: document.getElementById("series-title"),
  seriesExternalLink: document.getElementById("series-external-link"),
  seriesAltTitles: document.getElementById("series-alt-titles"),
  seriesMetaBadges: document.getElementById("series-meta-badges"),
  seriesGenres: document.getElementById("series-genres"),
  seriesDescription: document.getElementById("series-description"),

  scanAllBtn: document.getElementById("scan-all-btn"),
  selectAnimeCheckbox: document.getElementById("select-anime-checkbox"),
  scanProgressWrap: document.getElementById("scan-progress-wrap"),
  scanProgressFill: document.getElementById("scan-progress-fill"),
  scanProgressText: document.getElementById("scan-progress-text"),
  availabilityMatrix: document.getElementById("availability-matrix"),

  seasonTabs: document.getElementById("season-tabs"),
  languageFilters: document.getElementById("language-filters"),
  episodeFilterInput: document.getElementById("episode-filter-input"),
  seasonSummary: document.getElementById("season-summary"),
  episodesLoading: document.getElementById("episodes-loading"),
  episodesEmpty: document.getElementById("episodes-empty"),
  episodesTable: document.getElementById("episodes-table"),
  selectVisibleCheckbox: document.getElementById("select-visible-checkbox"),
  episodesTbody: document.getElementById("episodes-tbody"),

  selectionSection: document.getElementById("selection-section"),
  selectionMeta: document.getElementById("selection-meta"),
  goToQueueBtn: document.getElementById("go-to-queue-btn"),
  clearCurrentAnimeBtn: document.getElementById("clear-current-anime-btn"),
  clearSelectionBtn: document.getElementById("clear-selection-btn"),
  selectionPreviewSummary: document.getElementById("selection-preview-summary"),
  selectionUrlPreview: document.getElementById("selection-url-preview"),

  queueStatusPill: document.getElementById("queue-status-pill"),
  queueStartBtn: document.getElementById("queue-start-btn"),
  queueStopBtn: document.getElementById("queue-stop-btn"),
  queueRetryBtn: document.getElementById("queue-retry-btn"),
  queueClearDoneBtn: document.getElementById("queue-clear-done-btn"),
  queueClearAllBtn: document.getElementById("queue-clear-all-btn"),
  queueProgressLabel: document.getElementById("queue-progress-label"),
  queueProgressPercent: document.getElementById("queue-progress-percent"),
  queueProgressbar: document.getElementById("queue-progressbar"),
  queueProgressDone: document.getElementById("queue-progress-done"),
  queueProgressError: document.getElementById("queue-progress-error"),
  queueCounters: document.getElementById("queue-counters"),
  queueCurrentBanner: document.getElementById("queue-current-banner"),
  queueEmptyState: document.getElementById("queue-empty-state"),
  queueGoCatalogBtn: document.getElementById("queue-go-catalog-btn"),
  queueItemsList: document.getElementById("queue-items-list"),
};

function getEffectiveBaseUrl() {
  return state.baseUrl || state.defaultBaseUrl;
}

function cacheKeyForSeason(slug, seasonKey) {
  return `${getEffectiveBaseUrl()}|${slug}|${seasonKey}`;
}

function buildApiUrl(path, params = {}) {
  const url = new URL(path, window.location.origin);
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).length > 0) {
      url.searchParams.set(k, String(v));
    }
  });
  const base = state.baseUrl.trim();
  if (base) {
    url.searchParams.set("base_url", base);
  }
  return url.toString();
}

async function apiGet(path, params = {}) {
  const response = await fetch(buildApiUrl(path, params));
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const err = new Error(
      (data && data.error) || `Anfrage fehlgeschlagen (HTTP ${response.status}).`
    );
    err.code = (data && data.code) || "http_error";
    err.status = response.status;
    throw err;
  }
  return data;
}

function showBanner(message, type = "error") {
  els.statusBanner.textContent = message;
  els.statusBanner.className = `status-banner ${type}`;
  els.statusBanner.classList.remove("hidden");
}

function clearBanner() {
  els.statusBanner.classList.add("hidden");
  els.statusBanner.textContent = "";
}

function updateBaseUrlDisplay() {
  const active = getEffectiveBaseUrl();
  els.baseUrlPill.textContent = active;
  els.baseUrlInput.value = active;
}

function getAllSeasonKeys(series) {
  if (!series) return [];
  const keys = (series.seasons || []).map((num) => String(num));
  if (series.has_movies) {
    keys.push(series.movies_season_key || "filme");
  }
  return keys;
}

function isMovieSeasonKey(seasonKey) {
  return seasonKey === "filme" || seasonKey === "0";
}

function seasonLabel(seasonKey) {
  return isMovieSeasonKey(seasonKey) ? "Filme" : `Staffel ${seasonKey}`;
}

function seasonSortRank(seasonKey) {
  if (isMovieSeasonKey(seasonKey)) return 999999;
  const parsed = Number.parseInt(seasonKey, 10);
  return Number.isNaN(parsed) ? 999998 : parsed;
}

function makeSelectionItem(series, seasonKey, ep) {
  return {
    url: ep.url,
    slug: series.slug,
    anime: series.title || series.slug,
    seasonKey: String(seasonKey),
    seasonLabel: seasonLabel(String(seasonKey)),
    episode: ep.number,
    title_de: ep.title_de || "",
    title_en: ep.title_en || "",
    languages: (ep.languages || []).map((l) => l.code),
  };
}

function getOrderedSelection() {
  return Array.from(state.selectedEpisodes.values()).sort((a, b) => {
    const animeCmp = a.anime.toLowerCase().localeCompare(b.anime.toLowerCase(), "de");
    if (animeCmp !== 0) return animeCmp;
    const seasonCmp = seasonSortRank(a.seasonKey) - seasonSortRank(b.seasonKey);
    if (seasonCmp !== 0) return seasonCmp;
    return a.episode - b.episode;
  });
}

async function apiPost(path, body = {}) {
  const response = await fetch(buildApiUrl(path), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const err = new Error(
      (data && data.error) || `Anfrage fehlgeschlagen (HTTP ${response.status}).`
    );
    err.code = (data && data.code) || "http_error";
    err.status = response.status;
    throw err;
  }
  return data;
}

function stopQueuePolling() {
  if (state.queuePollTimer !== null) {
    clearInterval(state.queuePollTimer);
    state.queuePollTimer = null;
  }
}

function startQueuePolling() {
  if (state.queuePollTimer !== null) return;
  state.queuePollTimer = setInterval(() => {
    refreshQueue().catch(() => {});
  }, 750);
}

async function refreshQueue() {
  const snapshot = await apiGet("/api/queue");
  applyQueueSnapshot(snapshot);
  return snapshot;
}

function switchTab(tabName) {
  const target = tabName === "queue" ? "queue" : "catalog";
  state.activeTab = target;
  const isQueue = target === "queue";

  els.tabCatalogBtn.classList.toggle("active", !isQueue);
  els.tabCatalogBtn.setAttribute("aria-selected", String(!isQueue));
  els.tabQueueBtn.classList.toggle("active", isQueue);
  els.tabQueueBtn.setAttribute("aria-selected", String(isQueue));

  els.catalogTabPanel.classList.toggle("hidden", isQueue);
  els.queueTabPanel.classList.toggle("hidden", !isQueue);

  if (isQueue) {
    refreshQueue().catch((err) => showBanner(err.message, "error"));
  }
}

function queueStatusLabel(status) {
  const labels = {
    pending: "Wartend",
    running: "Läuft...",
    done: "Fertig",
    error: "Fehler",
  };
  return labels[status] || status;
}

function renderQueuePanel(snapshot) {
  if (!snapshot) return;

  els.queueTabBadge.textContent = String(snapshot.total || 0);
  els.queueRunningDot.classList.toggle("hidden", !snapshot.running);

  if (snapshot.running && snapshot.stop_requested) {
    els.queueStatusPill.textContent = "Stoppt nach aktueller Folge...";
    els.queueStatusPill.className = "queue-status-pill is-stopping";
  } else if (snapshot.running) {
    els.queueStatusPill.textContent = "Läuft...";
    els.queueStatusPill.className = "queue-status-pill is-running";
  } else {
    els.queueStatusPill.textContent = "Bereit";
    els.queueStatusPill.className = "queue-status-pill";
  }

  els.queueStartBtn.classList.toggle("hidden", snapshot.running);
  els.queueStartBtn.disabled = snapshot.pending === 0;
  els.queueStopBtn.classList.toggle("hidden", !snapshot.running);
  els.queueStopBtn.disabled = snapshot.stop_requested;
  els.queueRetryBtn.classList.toggle("hidden", snapshot.error === 0);
  els.queueClearDoneBtn.disabled = snapshot.done === 0;
  els.queueClearAllBtn.disabled = snapshot.total === 0 || (snapshot.total === 1 && snapshot.in_progress === 1);

  const total = snapshot.total || 0;
  const processed = snapshot.processed || 0;
  const pct = snapshot.progress_percent || 0;
  const donePct = total > 0 ? (snapshot.done / total) * 100 : 0;
  const errPct = total > 0 ? (snapshot.error / total) * 100 : 0;

  els.queueProgressLabel.textContent = `${processed} / ${total} verarbeitet`;
  els.queueProgressPercent.textContent = `${pct} %`;
  els.queueProgressbar.setAttribute("aria-valuenow", String(pct));
  els.queueProgressDone.style.width = `${donePct}%`;
  els.queueProgressError.style.width = `${errPct}%`;

  els.queueCounters.replaceChildren();
  const addCounter = (text, cls = "") => {
    const pill = document.createElement("span");
    pill.className = `meta-pill ${cls}`.trim();
    pill.textContent = text;
    els.queueCounters.appendChild(pill);
  };
  addCounter(`Fertig: ${snapshot.done}`);
  addCounter(`Läuft: ${snapshot.in_progress}`);
  addCounter(`Wartend: ${snapshot.pending}`);
  addCounter(`Fehler: ${snapshot.error}`);

  if (snapshot.current_item) {
    const cur = snapshot.current_item;
    const epPart = cur.episode !== null && cur.episode !== undefined ? ` Folge ${cur.episode}` : "";
    const titlePart = cur.title_de ? ` – ${cur.title_de}` : "";
    els.queueCurrentBanner.textContent =
      `Aktuell in Bearbeitung: ${cur.anime || cur.slug} (${cur.seasonLabel}${epPart})${titlePart}`;
    els.queueCurrentBanner.classList.remove("hidden");
  } else {
    els.queueCurrentBanner.classList.add("hidden");
    els.queueCurrentBanner.textContent = "";
  }

  const items = snapshot.items || [];
  els.queueEmptyState.classList.toggle("hidden", items.length > 0);
  els.queueItemsList.replaceChildren();

  const pendingIndices = items
    .map((it, idx) => (it.status === "pending" ? idx : -1))
    .filter((idx) => idx !== -1);
  const firstPending = pendingIndices.length > 0 ? pendingIndices[0] : -1;
  const lastPending = pendingIndices.length > 0 ? pendingIndices[pendingIndices.length - 1] : -1;

  items.forEach((item, index) => {
    const row = document.createElement("div");
    row.className = `queue-item status-${item.status}`;

    const posEl = document.createElement("div");
    posEl.className = "queue-item-pos";
    posEl.textContent = String(index + 1);
    row.appendChild(posEl);

    const mainEl = document.createElement("div");
    mainEl.className = "queue-item-main";

    const titleEl = document.createElement("div");
    titleEl.className = "queue-item-title";
    titleEl.textContent = item.anime || item.slug || "Unbekannter Anime";
    mainEl.appendChild(titleEl);

    const epLabel = item.episode !== null && item.episode !== undefined ? `Folge ${item.episode}` : "";
    const subParts = [item.seasonLabel, epLabel, item.title_de].filter(Boolean);
    if (subParts.length > 0) {
      const subEl = document.createElement("div");
      subEl.className = "queue-item-sub";
      subEl.textContent = subParts.join(" · ");
      mainEl.appendChild(subEl);
    }

    const urlEl = document.createElement("div");
    urlEl.className = "queue-item-url";
    urlEl.textContent = item.url;
    mainEl.appendChild(urlEl);

    if (item.error) {
      const msgEl = document.createElement("div");
      msgEl.className = "queue-item-msg is-error";
      msgEl.textContent = `Fehler: ${item.error}`;
      mainEl.appendChild(msgEl);
    } else if (item.message) {
      const msgEl = document.createElement("div");
      msgEl.className = "queue-item-msg";
      msgEl.textContent = item.message;
      mainEl.appendChild(msgEl);
    }

    row.appendChild(mainEl);

    const statusBadge = document.createElement("span");
    statusBadge.className = `queue-status-badge status-${item.status}`;
    statusBadge.textContent = queueStatusLabel(item.status);
    row.appendChild(statusBadge);

    const actionsEl = document.createElement("div");
    actionsEl.className = "queue-item-actions";

    const upBtn = document.createElement("button");
    upBtn.type = "button";
    upBtn.className = "icon-btn";
    upBtn.textContent = "↑";
    upBtn.title = "Nach oben verschieben";
    upBtn.setAttribute("aria-label", "Nach oben verschieben");
    upBtn.disabled = item.status !== "pending" || index === firstPending;
    upBtn.addEventListener("click", () => {
      apiPost("/api/queue/reorder", { url: item.url, direction: "up" })
        .then(applyQueueSnapshot)
        .catch((err) => showBanner(err.message, "error"));
    });

    const downBtn = document.createElement("button");
    downBtn.type = "button";
    downBtn.className = "icon-btn";
    downBtn.textContent = "↓";
    downBtn.title = "Nach unten verschieben";
    downBtn.setAttribute("aria-label", "Nach unten verschieben");
    downBtn.disabled = item.status !== "pending" || index === lastPending;
    downBtn.addEventListener("click", () => {
      apiPost("/api/queue/reorder", { url: item.url, direction: "down" })
        .then(applyQueueSnapshot)
        .catch((err) => showBanner(err.message, "error"));
    });

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "icon-btn";
    removeBtn.textContent = "×";
    removeBtn.title = "Aus Warteschlange entfernen";
    removeBtn.setAttribute("aria-label", "Aus Warteschlange entfernen");
    removeBtn.disabled = item.status === "running";
    removeBtn.addEventListener("click", () => {
      syncRemoveFromQueue([item.url]);
    });

    actionsEl.appendChild(upBtn);
    actionsEl.appendChild(downBtn);
    actionsEl.appendChild(removeBtn);
    row.appendChild(actionsEl);

    els.queueItemsList.appendChild(row);
  });
}

function applyQueueSnapshot(snapshot, { forceCatalogRefresh = false } = {}) {
  const prevKeys = new Set(state.selectedEpisodes.keys());
  const nextMap = new Map();
  (snapshot.items || []).forEach((item) => {
    nextMap.set(item.url, item);
  });

  let selectionChanged = prevKeys.size !== nextMap.size;
  if (!selectionChanged) {
    for (const url of nextMap.keys()) {
      if (!prevKeys.has(url)) {
        selectionChanged = true;
        break;
      }
    }
  }

  state.queue = snapshot;
  state.selectedEpisodes = nextMap;

  renderQueuePanel(snapshot);
  syncSelectionUi();

  if (selectionChanged || forceCatalogRefresh) {
    if (state.currentSeries) {
      renderAvailabilityMatrix();
      if (state.activeSeasonKey) {
        const cached = state.seasonCache.get(
          cacheKeyForSeason(state.currentSeries.slug, state.activeSeasonKey)
        );
        if (cached) renderSeasonEpisodes(cached);
      }
    }
  }

  if (snapshot.running) {
    startQueuePolling();
  } else {
    stopQueuePolling();
  }
}

async function syncAddToQueue(items) {
  if (!items || items.length === 0) return;
  try {
    const snapshot = await apiPost("/api/queue/items", { items });
    applyQueueSnapshot(snapshot, { forceCatalogRefresh: true });
  } catch (err) {
    showBanner(err.message, "error");
  }
}

async function syncRemoveFromQueue(urls) {
  if (!urls || urls.length === 0) return;
  try {
    const snapshot = await apiPost("/api/queue/remove", { urls });
    applyQueueSnapshot(snapshot, { forceCatalogRefresh: true });
  } catch (err) {
    showBanner(err.message, "error");
  }
}

function countSelectedForSeason(slug, seasonKey) {
  let count = 0;
  state.selectedEpisodes.forEach((item) => {
    if (item.slug === slug && item.seasonKey === String(seasonKey)) {
      count += 1;
    }
  });
  return count;
}

function syncAnimeSelectCheckbox() {
  const series = state.currentSeries;
  const cb = els.selectAnimeCheckbox;
  if (!cb) return;
  if (!series) {
    cb.checked = false;
    cb.indeterminate = false;
    cb.disabled = true;
    return;
  }

  const keys = getAllSeasonKeys(series);
  cb.disabled = state.scanningAll || keys.length === 0;
  if (keys.length === 0) {
    cb.checked = false;
    cb.indeterminate = false;
    return;
  }

  let selectedInSeries = 0;
  state.selectedEpisodes.forEach((item) => {
    if (item.slug === series.slug) selectedInSeries += 1;
  });

  if (selectedInSeries === 0) {
    cb.checked = false;
    cb.indeterminate = false;
    return;
  }

  let allLoaded = true;
  let totalInSeries = 0;
  keys.forEach((key) => {
    const cached = state.seasonCache.get(cacheKeyForSeason(series.slug, key));
    if (!cached) {
      allLoaded = false;
    } else {
      totalInSeries += (cached.episodes || []).length;
    }
  });

  if (allLoaded && totalInSeries > 0 && selectedInSeries >= totalInSeries) {
    cb.checked = true;
    cb.indeterminate = false;
  } else {
    cb.checked = false;
    cb.indeterminate = true;
  }
}

function syncVisibleCheckbox() {
  const cb = els.selectVisibleCheckbox;
  if (!cb) return;
  const visible = state.currentFilteredEpisodes || [];
  if (visible.length === 0) {
    cb.checked = false;
    cb.indeterminate = false;
    cb.disabled = true;
    return;
  }
  cb.disabled = false;
  let checkedCount = 0;
  visible.forEach((ep) => {
    if (state.selectedEpisodes.has(ep.url)) checkedCount += 1;
  });
  cb.checked = checkedCount === visible.length;
  cb.indeterminate = checkedCount > 0 && checkedCount < visible.length;
}

function syncSelectionUi() {
  const items = getOrderedSelection();
  const count = items.length;
  const uniqueSlugs = new Set(items.map((i) => i.slug));

  if (count > 0) {
    els.selectionJumpBtn.textContent = `Warteschlange (${count})`;
    els.selectionJumpBtn.classList.remove("hidden");
  } else {
    els.selectionJumpBtn.classList.add("hidden");
  }

  els.selectionSection.classList.toggle("hidden", count === 0);
  if (count > 0) {
    const animeLabel = uniqueSlugs.size === 1 ? "1 Anime" : `${uniqueSlugs.size} Animes`;
    const epLabel = count === 1 ? "1 Folge" : `${count} Folgen`;
    els.selectionMeta.textContent = `${epLabel} aus ${animeLabel} in der Warteschlange`;
    els.selectionPreviewSummary.textContent = `URLs anzeigen (${count})`;
    els.selectionUrlPreview.textContent = items.map((i) => i.url).join("\n");
  } else {
    els.selectionMeta.textContent = "";
    els.selectionPreviewSummary.textContent = "URLs anzeigen";
    els.selectionUrlPreview.textContent = "";
  }

  const currentSlug = state.currentSeries && state.currentSeries.slug;
  const hasCurrentSelected = Boolean(currentSlug && uniqueSlugs.has(currentSlug));
  els.clearCurrentAnimeBtn.classList.toggle(
    "hidden",
    !(hasCurrentSelected && uniqueSlugs.size > 1)
  );

  syncAnimeSelectCheckbox();
  syncVisibleCheckbox();
}

async function ensureSeasonLoaded(slug, seasonKey) {
  const key = cacheKeyForSeason(slug, seasonKey);
  if (state.seasonCache.has(key)) {
    return state.seasonCache.get(key);
  }
  const data = await apiGet(
    `/api/anime/${encodeURIComponent(slug)}/season/${encodeURIComponent(seasonKey)}`
  );
  state.seasonCache.set(key, data);
  return data;
}

async function toggleSeasonSelection(seasonKey, shouldSelect) {
  const series = state.currentSeries;
  if (!series) return;
  const sKey = String(seasonKey);

  if (!shouldSelect) {
    const toDelete = [];
    state.selectedEpisodes.forEach((item, url) => {
      if (item.slug === series.slug && item.seasonKey === sKey) {
        toDelete.push(url);
      }
    });
    await syncRemoveFromQueue(toDelete);
    return;
  }

  let seasonData = state.seasonCache.get(cacheKeyForSeason(series.slug, sKey));
  if (!seasonData) {
    state.loadingSeasonChecks.add(sKey);
    renderAvailabilityMatrix();
    try {
      seasonData = await ensureSeasonLoaded(series.slug, sKey);
    } catch (err) {
      state.loadingSeasonChecks.delete(sKey);
      renderAvailabilityMatrix();
      showBanner(err.message, err.code === "blocked" ? "warning" : "error");
      return;
    }
    state.loadingSeasonChecks.delete(sKey);
  }

  const newItems = (seasonData.episodes || []).map((ep) =>
    makeSelectionItem(series, sKey, ep)
  );
  renderSeasonTabs();
  await syncAddToQueue(newItems);
}

async function toggleWholeAnimeSelection(shouldSelect) {
  const series = state.currentSeries;
  if (!series) return;

  if (!shouldSelect) {
    const toDelete = [];
    state.selectedEpisodes.forEach((item, url) => {
      if (item.slug === series.slug) toDelete.push(url);
    });
    await syncRemoveFromQueue(toDelete);
    return;
  }

  els.selectAnimeCheckbox.disabled = true;
  await scanAllSeasons();
  if (!state.currentSeries || state.currentSeries.slug !== series.slug) return;

  const newItems = [];
  getAllSeasonKeys(series).forEach((sKey) => {
    const cached = state.seasonCache.get(cacheKeyForSeason(series.slug, sKey));
    if (!cached) return;
    (cached.episodes || []).forEach((ep) => {
      newItems.push(makeSelectionItem(series, sKey, ep));
    });
  });

  renderSeasonTabs();
  await syncAddToQueue(newItems);
}

function createLangBadge(lang, count = null) {
  const span = document.createElement("span");
  span.className = `lang-badge lang-${lang.code}`;
  span.textContent = count !== null ? `${lang.label}: ${count}` : lang.label;
  if (lang.audio) {
    span.title = lang.sub
      ? `${lang.audio} mit Untertiteln (${lang.sub})`
      : `${lang.audio} (Synchronisation)`;
  }
  return span;
}

function canonicalLanguageDescriptor(code) {
  const presets = {
    "ger-dub": { code: "ger-dub", label: "GerDub", audio: "Deutsch", sub: null },
    "ger-sub": { code: "ger-sub", label: "GerSub", audio: "Japanisch", sub: "Deutsch" },
    "eng-sub": { code: "eng-sub", label: "EngSub", audio: "Japanisch", sub: "Englisch" },
    "eng-dub": { code: "eng-dub", label: "EngDub", audio: "Englisch", sub: null },
    "eng-ger-sub": { code: "eng-ger-sub", label: "Eng/GerSub", audio: "Englisch", sub: "Deutsch" },
    "jap-dub": { code: "jap-dub", label: "JapDub", audio: "Japanisch", sub: null },
  };
  return presets[code] || { code, label: code, audio: code, sub: null };
}

function closeSuggestions() {
  state.suggestions = [];
  state.activeSuggestionIdx = -1;
  els.suggestionsList.classList.add("hidden");
  els.suggestionsList.replaceChildren();
  els.searchInput.setAttribute("aria-expanded", "false");
}

function renderSuggestions(items) {
  state.suggestions = items.slice(0, 10);
  state.activeSuggestionIdx = -1;
  els.suggestionsList.replaceChildren();

  if (state.suggestions.length === 0) {
    closeSuggestions();
    return;
  }

  state.suggestions.forEach((item, index) => {
    const li = document.createElement("li");
    li.className = "suggestion-item";
    li.setAttribute("role", "option");
    li.dataset.index = String(index);

    const titleEl = document.createElement("span");
    titleEl.className = "suggestion-title";
    titleEl.textContent = item.title;
    li.appendChild(titleEl);

    const subText = (item.alternative_titles && item.alternative_titles.length > 0)
      ? item.alternative_titles.join(" · ")
      : (item.year ? `Jahr: ${item.year}` : item.description);
    if (subText) {
      const subEl = document.createElement("span");
      subEl.className = "suggestion-sub";
      subEl.textContent = subText;
      li.appendChild(subEl);
    }

    li.addEventListener("mousedown", (evt) => {
      evt.preventDefault();
      openAnime(item.slug);
    });

    els.suggestionsList.appendChild(li);
  });

  els.suggestionsList.classList.remove("hidden");
  els.searchInput.setAttribute("aria-expanded", "true");
}

function highlightSuggestion(index) {
  const nodes = els.suggestionsList.querySelectorAll(".suggestion-item");
  nodes.forEach((node, idx) => {
    node.classList.toggle("active", idx === index);
  });
}

async function fetchLiveSuggestions(query) {
  try {
    const data = await apiGet("/api/search", { q: query });
    if (els.searchInput.value.trim() !== query) return;
    renderSuggestions(data.results || []);
  } catch {
    closeSuggestions();
  }
}

async function runSearch(query, refresh = false) {
  const cleaned = query.trim();
  if (!cleaned) {
    showBanner("Bitte gib einen Anime-Namen in das Suchfeld ein.", "warning");
    return;
  }

  clearBanner();
  closeSuggestions();
  state.lastQuery = cleaned;

  els.emptyState.classList.add("hidden");
  els.detailSection.classList.add("hidden");
  els.resultsSection.classList.remove("hidden");
  els.resultsHeading.textContent = `Suchergebnisse für „${cleaned}“`;
  els.resultsMeta.textContent = "Suche läuft...";
  els.resultsList.replaceChildren();

  try {
    const data = await apiGet("/api/search", {
      q: cleaned,
      refresh: refresh ? "1" : "0",
    });
    state.results = data.results || [];
    renderSearchResults(data);
  } catch (err) {
    els.resultsMeta.textContent = "";
    showBanner(err.message, err.code === "blocked" ? "warning" : "error");
  }
}

function renderSearchResults(data) {
  const results = data.results || [];
  const sourceLabels = {
    suggest: "Schnellsuche",
    ajax: "Schnellsuche",
    catalog_fallback: "A-Z Katalog",
  };
  const sourceLabel = sourceLabels[data.source] || "Suche";
  els.resultsMeta.textContent = `${results.length} Treffer (${sourceLabel})`;
  els.resultsList.replaceChildren();

  if (results.length === 0) {
    const emptyCard = document.createElement("div");
    emptyCard.className = "card";
    emptyCard.textContent = "Kein passender Anime gefunden.";
    els.resultsList.appendChild(emptyCard);
    return;
  }

  results.forEach((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "result-card";

    const titleEl = document.createElement("div");
    titleEl.className = "result-card-title";
    titleEl.textContent = item.title;
    btn.appendChild(titleEl);

    if (item.alternative_titles && item.alternative_titles.length > 0) {
      const altEl = document.createElement("div");
      altEl.className = "result-card-alt";
      altEl.textContent = item.alternative_titles.join(" · ");
      btn.appendChild(altEl);
    }

    const descText = item.year && (!item.description || item.description.startsWith("Erscheinungsjahr"))
      ? `Erscheinungsjahr: ${item.year}`
      : item.description;
    if (descText) {
      const descEl = document.createElement("div");
      descEl.className = "result-card-desc";
      descEl.textContent = descText;
      btn.appendChild(descEl);
    }

    const slugEl = document.createElement("div");
    slugEl.className = "result-card-slug";
    slugEl.textContent = item.slug;
    btn.appendChild(slugEl);

    btn.addEventListener("click", () => openAnime(item.slug));
    els.resultsList.appendChild(btn);
  });
}

async function openAnime(slug, refresh = false) {
  clearBanner();
  closeSuggestions();
  state.scanAbortToken += 1;
  state.scanningAll = false;
  updateScanUi(0, 0, false);

  els.emptyState.classList.add("hidden");
  els.resultsSection.classList.add("hidden");
  els.detailSection.classList.remove("hidden");
  els.backToResultsBtn.classList.toggle("hidden", state.results.length === 0);

  els.seriesTitle.textContent = "Lade Anime...";
  els.episodesLoading.classList.remove("hidden");
  els.episodesTable.classList.add("hidden");
  els.episodesEmpty.classList.add("hidden");

  try {
    const series = await apiGet(`/api/anime/${encodeURIComponent(slug)}`, {
      refresh: refresh ? "1" : "0",
    });
    state.currentSeries = series;
    state.langFilter = "all";
    state.episodeFilterText = "";
    els.episodeFilterInput.value = "";

    if (series.initial_season && series.initial_season_key) {
      state.seasonCache.set(
        cacheKeyForSeason(series.slug, series.initial_season_key),
        series.initial_season
      );
    }

    const allKeys = getAllSeasonKeys(series);
    state.activeSeasonKey = series.initial_season_key || allKeys[0] || null;

    renderSeriesHero(series);
    renderAvailabilityMatrix();
    renderSeasonTabs();
    syncSelectionUi();

    if (state.activeSeasonKey) {
      await loadSeason(state.activeSeasonKey, refresh);
    } else {
      state.currentFilteredEpisodes = [];
      els.episodesLoading.classList.add("hidden");
      els.episodesEmpty.classList.remove("hidden");
      syncSelectionUi();
    }
  } catch (err) {
    els.episodesLoading.classList.add("hidden");
    showBanner(err.message, err.code === "blocked" ? "warning" : "error");
  }
}

function renderSeriesHero(series) {
  els.seriesTitle.textContent = series.title || series.slug;
  els.seriesExternalLink.href = series.url || `${getEffectiveBaseUrl()}/anime/stream/${series.slug}`;

  if (series.alternative_titles && series.alternative_titles.length > 0) {
    els.seriesAltTitles.textContent = `Auch bekannt als: ${series.alternative_titles.join(" · ")}`;
    els.seriesAltTitles.classList.remove("hidden");
  } else {
    els.seriesAltTitles.classList.add("hidden");
  }

  if (series.cover_path) {
    els.seriesCover.src = buildApiUrl("/api/cover", { path: series.cover_path });
    els.seriesCover.alt = `Cover für ${series.title}`;
    els.seriesCover.classList.remove("hidden");
    els.seriesCoverPlaceholder.classList.add("hidden");
    els.seriesCover.onerror = () => {
      els.seriesCover.classList.add("hidden");
      els.seriesCoverPlaceholder.classList.remove("hidden");
    };
  } else {
    els.seriesCover.classList.add("hidden");
    els.seriesCoverPlaceholder.classList.remove("hidden");
  }

  els.seriesMetaBadges.replaceChildren();
  const addMetaPill = (text) => {
    const pill = document.createElement("span");
    pill.className = "meta-pill";
    pill.textContent = text;
    els.seriesMetaBadges.appendChild(pill);
  };

  if (series.years) addMetaPill(series.years);
  const seasonCount = (series.seasons || []).length;
  addMetaPill(seasonCount === 1 ? "1 Staffel" : `${seasonCount} Staffeln`);
  if (series.has_movies) addMetaPill("Filme verfügbar");
  if (series.rating) {
    if (series.rating.label) {
      addMetaPill(`Bewertung: ${series.rating.label}`);
    } else if (series.rating.value !== undefined) {
      const countPart = series.rating.count ? ` (${series.rating.count})` : "";
      addMetaPill(`Bewertung: ${series.rating.value}/5${countPart}`);
    }
  }

  els.seriesGenres.replaceChildren();
  (series.genres || []).forEach((genre) => {
    const chip = document.createElement("span");
    chip.className = "genre-pill";
    chip.textContent = genre;
    els.seriesGenres.appendChild(chip);
  });

  els.seriesDescription.textContent =
    series.description || "Keine Beschreibung vorhanden.";
}

function renderAvailabilityMatrix() {
  const series = state.currentSeries;
  els.availabilityMatrix.replaceChildren();
  if (!series) return;

  const keys = getAllSeasonKeys(series);
  els.scanAllBtn.disabled = state.scanningAll || keys.length === 0;

  keys.forEach((key) => {
    const cached = state.seasonCache.get(cacheKeyForSeason(series.slug, key));
    const isLoadingCheck = state.loadingSeasonChecks.has(key);
    const selectedCount = countSelectedForSeason(series.slug, key);
    const totalCount = cached ? (cached.episodes || []).length : 0;

    const item = document.createElement("div");
    item.className = "matrix-item";
    item.setAttribute("role", "button");
    item.setAttribute("tabindex", "0");
    if (key === state.activeSeasonKey) {
      item.classList.add("active");
    }

    const top = document.createElement("div");
    top.className = "matrix-item-top";

    const left = document.createElement("div");
    left.className = "matrix-item-left";

    const checkLabel = document.createElement("label");
    checkLabel.className = "matrix-check-label";
    checkLabel.title = `${seasonLabel(key)} komplett auswählen`;

    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "select-checkbox";
    cb.disabled = isLoadingCheck;
    cb.setAttribute("aria-label", `${seasonLabel(key)} auswählen`);
    if (cached && totalCount > 0) {
      cb.checked = selectedCount === totalCount;
      cb.indeterminate = selectedCount > 0 && selectedCount < totalCount;
    } else {
      cb.checked = false;
      cb.indeterminate = selectedCount > 0;
    }

    checkLabel.addEventListener("click", (evt) => evt.stopPropagation());
    cb.addEventListener("click", (evt) => evt.stopPropagation());
    cb.addEventListener("change", () => {
      toggleSeasonSelection(key, cb.checked);
    });

    const nameEl = document.createElement("span");
    nameEl.className = "matrix-item-name";
    nameEl.textContent = seasonLabel(key);

    checkLabel.appendChild(cb);
    checkLabel.appendChild(nameEl);
    left.appendChild(checkLabel);

    if (selectedCount > 0) {
      const selBadge = document.createElement("span");
      selBadge.className = "matrix-item-selected";
      selBadge.textContent = cached ? `${selectedCount}/${totalCount}` : `${selectedCount}`;
      left.appendChild(selBadge);
    }

    top.appendChild(left);

    const countEl = document.createElement("span");
    countEl.className = "matrix-item-count";
    if (isLoadingCheck) {
      countEl.textContent = "lädt...";
    } else {
      countEl.textContent = cached
        ? `${cached.episode_count} ${isMovieSeasonKey(key) ? "Filme" : "Folgen"}`
        : "noch nicht geladen";
    }
    top.appendChild(countEl);
    item.appendChild(top);

    const langsRow = document.createElement("div");
    langsRow.className = "matrix-item-langs";

    if (cached) {
      const entries = Object.entries(cached.language_counts || {});
      if (entries.length === 0) {
        const noneEl = document.createElement("span");
        noneEl.className = "matrix-item-count";
        noneEl.textContent = "Keine Sprachinfos";
        langsRow.appendChild(noneEl);
      } else {
        entries.forEach(([code, count]) => {
          langsRow.appendChild(createLangBadge(canonicalLanguageDescriptor(code), count));
        });
      }
    }

    item.appendChild(langsRow);
    item.addEventListener("click", () => selectSeason(key));
    item.addEventListener("keydown", (evt) => {
      if (evt.target !== item) return;
      if (evt.key === "Enter" || evt.key === " ") {
        evt.preventDefault();
        selectSeason(key);
      }
    });
    els.availabilityMatrix.appendChild(item);
  });

  syncAnimeSelectCheckbox();
}

function renderSeasonTabs() {
  const series = state.currentSeries;
  els.seasonTabs.replaceChildren();
  if (!series) return;

  getAllSeasonKeys(series).forEach((key) => {
    const cached = state.seasonCache.get(cacheKeyForSeason(series.slug, key));
    const btn = document.createElement("button");
    btn.type = "button";
    btn.role = "tab";
    btn.className = "season-tab";
    btn.setAttribute("aria-selected", key === state.activeSeasonKey ? "true" : "false");
    if (key === state.activeSeasonKey) {
      btn.classList.add("active");
    }

    const labelSpan = document.createElement("span");
    labelSpan.textContent = seasonLabel(key);
    btn.appendChild(labelSpan);

    if (cached) {
      const countSpan = document.createElement("span");
      countSpan.className = "season-tab-count";
      countSpan.textContent = String(cached.episode_count);
      btn.appendChild(countSpan);
    }

    btn.addEventListener("click", () => selectSeason(key));
    els.seasonTabs.appendChild(btn);
  });
}

async function selectSeason(seasonKey) {
  state.activeSeasonKey = seasonKey;
  renderAvailabilityMatrix();
  renderSeasonTabs();
  await loadSeason(seasonKey, false);
}

async function loadSeason(seasonKey, refresh = false) {
  const series = state.currentSeries;
  if (!series) return;

  const key = cacheKeyForSeason(series.slug, seasonKey);
  if (!refresh && state.seasonCache.has(key)) {
    renderSeasonEpisodes(state.seasonCache.get(key));
    return;
  }

  els.episodesLoading.classList.remove("hidden");
  els.episodesTable.classList.add("hidden");
  els.episodesEmpty.classList.add("hidden");

  try {
    const seasonData = await apiGet(
      `/api/anime/${encodeURIComponent(series.slug)}/season/${encodeURIComponent(seasonKey)}`,
      { refresh: refresh ? "1" : "0" }
    );
    state.seasonCache.set(key, seasonData);
    renderAvailabilityMatrix();
    renderSeasonTabs();
    if (state.activeSeasonKey === seasonKey) {
      renderSeasonEpisodes(seasonData);
    }
  } catch (err) {
    els.episodesLoading.classList.add("hidden");
    showBanner(err.message, err.code === "blocked" ? "warning" : "error");
  }
}

function renderSeasonEpisodes(seasonData) {
  els.episodesLoading.classList.add("hidden");

  // Discover all language descriptors present in this season
  const discoveredLangs = new Map();
  (seasonData.episodes || []).forEach((ep) => {
    (ep.languages || []).forEach((lang) => {
      if (!discoveredLangs.has(lang.code)) {
        discoveredLangs.set(lang.code, lang);
      }
    });
  });

  if (state.langFilter !== "all" && !discoveredLangs.has(state.langFilter)) {
    state.langFilter = "all";
  }

  // Filter chips
  els.languageFilters.replaceChildren();
  const addChip = (code, label) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "filter-chip";
    if (state.langFilter === code) {
      chip.classList.add("active");
    }
    chip.textContent = label;
    chip.addEventListener("click", () => {
      state.langFilter = code;
      renderSeasonEpisodes(seasonData);
    });
    els.languageFilters.appendChild(chip);
  };

  addChip("all", `Alle (${seasonData.episode_count})`);
  discoveredLangs.forEach((lang) => {
    const count = (seasonData.language_counts && seasonData.language_counts[lang.code]) || 0;
    addChip(lang.code, `${lang.label} (${count})`);
  });

  // Summary bar
  els.seasonSummary.replaceChildren();
  const summaryPrefix = document.createElement("span");
  summaryPrefix.textContent = `${seasonData.label}: ${seasonData.episode_count} Einträge`;
  els.seasonSummary.appendChild(summaryPrefix);
  discoveredLangs.forEach((lang) => {
    const count = (seasonData.language_counts && seasonData.language_counts[lang.code]) || 0;
    els.seasonSummary.appendChild(createLangBadge(lang, count));
  });

  // Filtered rows
  const textFilter = state.episodeFilterText.trim().toLowerCase();
  const filtered = (seasonData.episodes || []).filter((ep) => {
    if (state.langFilter !== "all") {
      const hasLang = (ep.languages || []).some((l) => l.code === state.langFilter);
      if (!hasLang) return false;
    }
    if (textFilter) {
      const numStr = String(ep.number);
      const de = (ep.title_de || "").toLowerCase();
      const en = (ep.title_en || "").toLowerCase();
      if (!numStr.includes(textFilter) && !de.includes(textFilter) && !en.includes(textFilter)) {
        return false;
      }
    }
    return true;
  });

  state.currentFilteredEpisodes = filtered;

  els.episodesTbody.replaceChildren();
  if (filtered.length === 0) {
    els.episodesTable.classList.add("hidden");
    els.episodesEmpty.classList.remove("hidden");
    syncVisibleCheckbox();
    return;
  }

  els.episodesEmpty.classList.add("hidden");
  els.episodesTable.classList.remove("hidden");

  const series = state.currentSeries;
  const activeKey = seasonData.season || state.activeSeasonKey || "1";

  filtered.forEach((ep) => {
    const tr = document.createElement("tr");
    const isSelected = state.selectedEpisodes.has(ep.url);
    tr.classList.toggle("is-selected", isSelected);

    const tdCheck = document.createElement("td");
    tdCheck.className = "col-check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "select-checkbox";
    cb.checked = isSelected;
    cb.setAttribute("aria-label", `Folge ${ep.number} auswählen`);
    cb.addEventListener("change", () => {
      if (cb.checked && series) {
        syncAddToQueue([makeSelectionItem(series, activeKey, ep)]);
      } else {
        syncRemoveFromQueue([ep.url]);
      }
    });
    tdCheck.appendChild(cb);
    tr.appendChild(tdCheck);

    const tdNum = document.createElement("td");
    tdNum.className = "col-num";
    tdNum.textContent = String(ep.number);
    tr.appendChild(tdNum);

    const tdTitle = document.createElement("td");
    const titleDe = document.createElement("div");
    titleDe.className = "ep-title-de";
    titleDe.textContent = ep.title_de;
    tdTitle.appendChild(titleDe);

    if (ep.title_en) {
      const titleEn = document.createElement("div");
      titleEn.className = "ep-title-en";
      titleEn.textContent = ep.title_en;
      tdTitle.appendChild(titleEn);
    }
    tr.appendChild(tdTitle);

    const tdLangs = document.createElement("td");
    const langsWrap = document.createElement("div");
    langsWrap.className = "ep-langs-cell";
    if (!ep.languages || ep.languages.length === 0) {
      const noneSpan = document.createElement("span");
      noneSpan.className = "matrix-item-count";
      noneSpan.textContent = "Keine Sprachinfos";
      langsWrap.appendChild(noneSpan);
    } else {
      ep.languages.forEach((lang) => langsWrap.appendChild(createLangBadge(lang)));
    }
    tdLangs.appendChild(langsWrap);
    tr.appendChild(tdLangs);

    els.episodesTbody.appendChild(tr);
  });

  syncVisibleCheckbox();
}

function updateScanUi(done, total, visible) {
  els.scanProgressWrap.classList.toggle("hidden", !visible);
  if (!visible) return;
  const pct = total > 0 ? Math.round((done / total) * 100) : 0;
  els.scanProgressFill.style.width = `${pct}%`;
  els.scanProgressText.textContent = `Prüfe ${done}/${total} Staffeln...`;
}

async function scanAllSeasons() {
  const series = state.currentSeries;
  if (!series || state.scanningAll) return;

  const keys = getAllSeasonKeys(series);
  if (keys.length === 0) return;

  const pending = keys.filter((k) => !state.seasonCache.has(cacheKeyForSeason(series.slug, k)));
  if (pending.length === 0) {
    renderAvailabilityMatrix();
    return;
  }

  const token = ++state.scanAbortToken;
  state.scanningAll = true;
  els.scanAllBtn.disabled = true;

  let completed = keys.length - pending.length;
  updateScanUi(completed, keys.length, true);

  let nextIdx = 0;
  const workerCount = Math.min(2, pending.length);

  async function worker() {
    while (nextIdx < pending.length) {
      if (token !== state.scanAbortToken) return;
      const seasonKey = pending[nextIdx++];
      try {
        const data = await apiGet(
          `/api/anime/${encodeURIComponent(series.slug)}/season/${encodeURIComponent(seasonKey)}`
        );
        if (token !== state.scanAbortToken) return;
        state.seasonCache.set(cacheKeyForSeason(series.slug, seasonKey), data);
        completed += 1;
        updateScanUi(completed, keys.length, true);
        renderAvailabilityMatrix();
        renderSeasonTabs();
        if (state.activeSeasonKey === seasonKey) {
          renderSeasonEpisodes(data);
        }
      } catch (err) {
        if (token !== state.scanAbortToken) return;
        showBanner(err.message, err.code === "blocked" ? "warning" : "error");
        if (err.code === "blocked") {
          state.scanAbortToken += 1;
          return;
        }
        completed += 1;
        updateScanUi(completed, keys.length, true);
      }
    }
  }

  await Promise.all(Array.from({ length: workerCount }, () => worker()));
  if (token === state.scanAbortToken) {
    state.scanningAll = false;
    updateScanUi(completed, keys.length, false);
    renderAvailabilityMatrix();
  }
}

function wireEvents() {
  els.searchForm.addEventListener("submit", (evt) => {
    evt.preventDefault();
    runSearch(els.searchInput.value);
  });

  els.searchInput.addEventListener("input", () => {
    clearTimeout(state.debounceTimer);
    const val = els.searchInput.value.trim();
    if (val.length < 2) {
      closeSuggestions();
      return;
    }
    state.debounceTimer = setTimeout(() => fetchLiveSuggestions(val), 280);
  });

  els.searchInput.addEventListener("keydown", (evt) => {
    if (els.suggestionsList.classList.contains("hidden") || state.suggestions.length === 0) {
      return;
    }
    if (evt.key === "ArrowDown") {
      evt.preventDefault();
      state.activeSuggestionIdx = (state.activeSuggestionIdx + 1) % state.suggestions.length;
      highlightSuggestion(state.activeSuggestionIdx);
    } else if (evt.key === "ArrowUp") {
      evt.preventDefault();
      state.activeSuggestionIdx =
        (state.activeSuggestionIdx - 1 + state.suggestions.length) % state.suggestions.length;
      highlightSuggestion(state.activeSuggestionIdx);
    } else if (evt.key === "Enter" && state.activeSuggestionIdx >= 0) {
      evt.preventDefault();
      const chosen = state.suggestions[state.activeSuggestionIdx];
      if (chosen) openAnime(chosen.slug);
    } else if (evt.key === "Escape") {
      closeSuggestions();
    }
  });

  document.addEventListener("click", (evt) => {
    if (!els.searchForm.contains(evt.target)) {
      closeSuggestions();
    }
    if (
      !els.settingsPopover.contains(evt.target) &&
      evt.target !== els.settingsToggle
    ) {
      els.settingsPopover.classList.add("hidden");
      els.settingsToggle.setAttribute("aria-expanded", "false");
    }
  });

  els.settingsToggle.addEventListener("click", () => {
    const isHidden = els.settingsPopover.classList.toggle("hidden");
    els.settingsToggle.setAttribute("aria-expanded", String(!isHidden));
  });

  els.saveSettingsBtn.addEventListener("click", () => {
    const raw = els.baseUrlInput.value.trim();
    if (!raw || raw === state.defaultBaseUrl) {
      state.baseUrl = "";
      localStorage.removeItem(STORAGE_KEY_BASE_URL);
    } else {
      state.baseUrl = raw.replace(/\/+$/, "");
      localStorage.setItem(STORAGE_KEY_BASE_URL, state.baseUrl);
    }
    updateBaseUrlDisplay();
    els.settingsPopover.classList.add("hidden");
    els.settingsToggle.setAttribute("aria-expanded", "false");
  });

  els.resetSettingsBtn.addEventListener("click", () => {
    state.baseUrl = "";
    localStorage.removeItem(STORAGE_KEY_BASE_URL);
    updateBaseUrlDisplay();
  });

  els.clearCacheBtn.addEventListener("click", async () => {
    state.seasonCache.clear();
    try {
      await fetch(buildApiUrl("/api/cache/clear"), { method: "POST" });
      els.cacheFeedback.textContent = "Cache geleert";
      setTimeout(() => {
        els.cacheFeedback.textContent = "";
      }, 2500);
    } catch {
      els.cacheFeedback.textContent = "Fehler";
    }
  });

  els.backToResultsBtn.addEventListener("click", () => {
    clearBanner();
    els.detailSection.classList.add("hidden");
    els.resultsSection.classList.remove("hidden");
  });

  els.refreshSeriesBtn.addEventListener("click", () => {
    if (!state.currentSeries) return;
    const slug = state.currentSeries.slug;
    getAllSeasonKeys(state.currentSeries).forEach((k) => {
      state.seasonCache.delete(cacheKeyForSeason(slug, k));
    });
    openAnime(slug, true);
  });

  els.scanAllBtn.addEventListener("click", () => {
    scanAllSeasons();
  });

  els.episodeFilterInput.addEventListener("input", () => {
    state.episodeFilterText = els.episodeFilterInput.value;
    if (!state.currentSeries || !state.activeSeasonKey) return;
    const cached = state.seasonCache.get(
      cacheKeyForSeason(state.currentSeries.slug, state.activeSeasonKey)
    );
    if (cached) {
      renderSeasonEpisodes(cached);
    }
  });

  els.tabCatalogBtn.addEventListener("click", () => switchTab("catalog"));
  els.tabQueueBtn.addEventListener("click", () => switchTab("queue"));
  els.queueGoCatalogBtn.addEventListener("click", () => switchTab("catalog"));

  els.selectVisibleCheckbox.addEventListener("change", () => {
    const series = state.currentSeries;
    if (!series || !state.activeSeasonKey) return;
    const shouldSelect = els.selectVisibleCheckbox.checked;
    const visible = state.currentFilteredEpisodes || [];
    if (shouldSelect) {
      const items = visible.map((ep) =>
        makeSelectionItem(series, state.activeSeasonKey, ep)
      );
      syncAddToQueue(items);
    } else {
      syncRemoveFromQueue(visible.map((ep) => ep.url));
    }
  });

  els.selectAnimeCheckbox.addEventListener("change", () => {
    toggleWholeAnimeSelection(els.selectAnimeCheckbox.checked);
  });

  els.selectionJumpBtn.addEventListener("click", () => {
    switchTab("queue");
  });

  els.goToQueueBtn.addEventListener("click", () => {
    switchTab("queue");
  });

  els.clearCurrentAnimeBtn.addEventListener("click", () => {
    toggleWholeAnimeSelection(false);
  });

  els.clearSelectionBtn.addEventListener("click", async () => {
    try {
      const snapshot = await apiPost("/api/queue/clear", { scope: "all" });
      applyQueueSnapshot(snapshot, { forceCatalogRefresh: true });
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  els.queueStartBtn.addEventListener("click", async () => {
    clearBanner();
    try {
      const snapshot = await apiPost("/api/queue/start");
      applyQueueSnapshot(snapshot);
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  els.queueStopBtn.addEventListener("click", async () => {
    try {
      const snapshot = await apiPost("/api/queue/stop");
      applyQueueSnapshot(snapshot);
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  els.queueRetryBtn.addEventListener("click", async () => {
    try {
      const snapshot = await apiPost("/api/queue/retry");
      applyQueueSnapshot(snapshot);
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  els.queueClearDoneBtn.addEventListener("click", async () => {
    try {
      const snapshot = await apiPost("/api/queue/clear", { scope: "done" });
      applyQueueSnapshot(snapshot, { forceCatalogRefresh: true });
    } catch (err) {
      showBanner(err.message, "error");
    }
  });

  els.queueClearAllBtn.addEventListener("click", async () => {
    try {
      const snapshot = await apiPost("/api/queue/clear", { scope: "all" });
      applyQueueSnapshot(snapshot, { forceCatalogRefresh: true });
    } catch (err) {
      showBanner(err.message, "error");
    }
  });
}

async function init() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("embed") === "1") {
    document.body.classList.add("embed-mode");
  }

  state.baseUrl = localStorage.getItem(STORAGE_KEY_BASE_URL) || "";
  try {
    const health = await apiGet("/api/health");
    if (health && health.default_base_url) {
      state.defaultBaseUrl = health.default_base_url;
    }
  } catch {
    // Keep default fallback
  }

  updateBaseUrlDisplay();
  wireEvents();

  try {
    await refreshQueue();
  } catch {
    // Ignore initial queue load error
  }

  if (params.get("tab") === "queue") {
    switchTab("queue");
  }

  const initialQuery = params.get("q");
  const initialSlug = params.get("slug");
  if (initialSlug) {
    openAnime(initialSlug);
  } else if (initialQuery) {
    els.searchInput.value = initialQuery;
    runSearch(initialQuery);
  }
}

init();
