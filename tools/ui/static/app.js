const STORAGE_KEY_BASE_URL = "aniworld_ui_base_url";
const STORAGE_KEY_LANG = "maloader_ui_lang";
const ALL_LANGS = ["ger-dub", "eng-dub", "ger-sub", "eng-sub", "jap-dub", "eng-ger-sub"];
const LANG_META_KEYS = {
  "ger-dub": { code: "ger-dub", label: "GerDub", audioKey: "lang.de", subKey: null },
  "ger-sub": { code: "ger-sub", label: "GerSub", audioKey: "lang.ja", subKey: "lang.de" },
  "eng-sub": { code: "eng-sub", label: "EngSub", audioKey: "lang.ja", subKey: "lang.en" },
  "eng-dub": { code: "eng-dub", label: "EngDub", audioKey: "lang.en", subKey: null },
  "eng-ger-sub": { code: "eng-ger-sub", label: "Eng/GerSub", audioKey: "lang.en", subKey: "lang.de" },
  "jap-dub": { code: "jap-dub", label: "JapDub", audioKey: "lang.ja", subKey: null },
};
const STATUS_LABEL_KEYS = {
  browser: "status.browser",
  playwright: "status.playwright",
  patchright: "status.patchright",
  downloader: "status.downloader",
  yt_dlp: "status.yt_dlp",
  "yt-dlp": "status.yt_dlp",
  merger: "status.merger",
  mkvmerge: "status.mkvmerge",
  ffmpeg: "status.ffmpeg",
};

const state = {
  lang: "en",
  i18n: {},
  baseUrl: "",
  defaultBaseUrl: "https://aniworld.to",
  lastSearchQuery: "",
  results: [],
  resultsSource: "",
  suggestions: [],
  activeSuggestionIdx: -1,
  currentSeries: null,
  activeSeasonKey: null,
  seasonCache: new Map(),
  qualityCache: new Map(),
  qualityLoading: new Set(),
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
  settings: null,
  settingsDefaults: null,
  settingsStatus: null,
  settingsDirty: false,
  settingsFormLanguages: [],
  settingsFormHosters: [],
  mergerTracks: [],
  mergerHistory: [],
  browseCategory: "popular",
  browseItems: [],
  browseOffset: 0,
  browseTotal: 0,
  browseHasMore: false,
  browseLoaded: false,
};

const els = {
  selectionJumpBtn: document.getElementById("selection-jump-btn"),
  baseUrlPill: document.getElementById("base-url-pill"),
  settingsToggle: document.getElementById("settings-toggle"),
  langBtnEn: document.getElementById("lang-btn-en"),
  langBtnDe: document.getElementById("lang-btn-de"),
  settingUiLanguage: document.getElementById("setting-ui-language"),
  baseUrlInput: document.getElementById("base-url-input"),
  saveSettingsBtn: document.getElementById("save-settings-btn"),
  resetSettingsBtn: document.getElementById("reset-settings-btn"),
  clearCacheBtn: document.getElementById("clear-cache-btn"),
  cacheFeedback: document.getElementById("cache-feedback"),
  tabCatalogBtn: document.getElementById("tab-catalog-btn"),
  tabQueueBtn: document.getElementById("tab-queue-btn"),
  tabMergerBtn: document.getElementById("tab-merger-btn"),
  tabSettingsBtn: document.getElementById("tab-settings-btn"),
  settingsDirtyDot: document.getElementById("settings-dirty-dot"),
  queueTabBadge: document.getElementById("queue-tab-badge"),
  queueRunningDot: document.getElementById("queue-running-dot"),
  catalogTabPanel: document.getElementById("catalog-tab-panel"),
  queueTabPanel: document.getElementById("queue-tab-panel"),
  mergerTabPanel: document.getElementById("merger-tab-panel"),
  settingsTabPanel: document.getElementById("settings-tab-panel"),
  mergerActiveBackend: document.getElementById("merger-active-backend"),
  mergerRunBtn: document.getElementById("merger-run-btn"),
  mergerResetBtn: document.getElementById("merger-reset-btn"),
  mergerFeedback: document.getElementById("merger-feedback"),
  mergerProgressWrap: document.getElementById("merger-progress-wrap"),
  mergerTracksList: document.getElementById("merger-tracks-list"),
  mergerAddTrackBtn: document.getElementById("merger-add-track-btn"),
  mergerOutputPath: document.getElementById("merger-output-path"),
  mergerBackendSelect: document.getElementById("merger-backend-select"),
  mergerOverwrite: document.getElementById("merger-overwrite"),
  mergerDeleteSources: document.getElementById("merger-delete-sources"),
  mergerHistoryEmpty: document.getElementById("merger-history-empty"),
  mergerHistoryList: document.getElementById("merger-history-list"),
  settingsQueueRunningNotice: document.getElementById("settings-queue-running-notice"),
  settingsFeedback: document.getElementById("settings-feedback"),
  settingDownloadDir: document.getElementById("setting-download-dir"),
  settingOrganizeFolders: document.getElementById("setting-organize-folders"),
  settingOverwrite: document.getElementById("setting-overwrite"),
  settingKeepTempFiles: document.getElementById("setting-keep-temp-files"),
  settingDownloadAllLanguages: document.getElementById("setting-download-all-languages"),
  settingMergeLanguages: document.getElementById("setting-merge-languages"),
  settingDeduplicateAudio: document.getElementById("setting-deduplicate-audio"),
  settingsLanguagesList: document.getElementById("settings-languages-list"),
  settingsHostersList: document.getElementById("settings-hosters-list"),
  settingsAddHosterInput: document.getElementById("settings-add-hoster-input"),
  settingsAddHosterBtn: document.getElementById("settings-add-hoster-btn"),
  settingsHosterSuggestions: document.getElementById("settings-hoster-suggestions"),
  settingDownloaderBackend: document.getElementById("setting-downloader-backend"),
  settingMergerBackend: document.getElementById("setting-merger-backend"),
  settingConcurrentFragments: document.getElementById("setting-concurrent-fragments"),
  settingExtractorTimeout: document.getElementById("setting-extractor-timeout"),
  settingExtractorHeadless: document.getElementById("setting-extractor-headless"),
  settingsStatusCard: document.getElementById("settings-status-card"),
  settingsStatusSummary: document.getElementById("settings-status-summary"),
  settingsStatusList: document.getElementById("settings-status-list"),
  refreshStatusBtn: document.getElementById("refresh-status-btn"),
  searchForm: document.getElementById("search-form"),
  searchInput: document.getElementById("search-input"),
  suggestionsList: document.getElementById("suggestions-list"),
  statusBanner: document.getElementById("status-banner"),
  browseSection: document.getElementById("browse-section"),
  browseTabPopular: document.getElementById("browse-tab-popular"),
  browseTabNew: document.getElementById("browse-tab-new"),
  browseTabAll: document.getElementById("browse-tab-all"),
  browseMeta: document.getElementById("browse-meta"),
  browseRefreshBtn: document.getElementById("browse-refresh-btn"),
  browseLoading: document.getElementById("browse-loading"),
  browseGrid: document.getElementById("browse-grid"),
  browseLoadMoreWrap: document.getElementById("browse-load-more-wrap"),
  browseLoadMoreBtn: document.getElementById("browse-load-more-btn"),
  resultsSection: document.getElementById("results-section"),
  resultsBackBrowseBtn: document.getElementById("results-back-browse-btn"),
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
  queueProgressRunning: document.getElementById("queue-progress-running"),
  queueProgressError: document.getElementById("queue-progress-error"),
  queueCounters: document.getElementById("queue-counters"),
  queueCurrentBanner: document.getElementById("queue-current-banner"),
  queueEmptyState: document.getElementById("queue-empty-state"),
  queueGoCatalogBtn: document.getElementById("queue-go-catalog-btn"),
  queueItemsList: document.getElementById("queue-items-list"),
};

function t(key, params = {}) {
  const template = state.i18n && Object.prototype.hasOwnProperty.call(state.i18n, key)
    ? state.i18n[key]
    : key;
  return String(template).replace(/\{([a-zA-Z0-9_]+)\}/g, (match, name) =>
    Object.prototype.hasOwnProperty.call(params, name) && params[name] !== undefined && params[name] !== null
      ? String(params[name])
      : match,
  );
}

function applyDomTranslations() {
  document.documentElement.lang = state.lang;
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = t(node.getAttribute("data-i18n"));
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((node) => {
    node.setAttribute("placeholder", t(node.getAttribute("data-i18n-placeholder")));
  });
  document.querySelectorAll("[data-i18n-title]").forEach((node) => {
    node.setAttribute("title", t(node.getAttribute("data-i18n-title")));
  });
  document.querySelectorAll("[data-i18n-aria-label]").forEach((node) => {
    node.setAttribute("aria-label", t(node.getAttribute("data-i18n-aria-label")));
  });
  els.langBtnEn.classList.toggle("active", state.lang === "en");
  els.langBtnDe.classList.toggle("active", state.lang === "de");
  els.settingUiLanguage.value = state.lang;
}

function rerenderDynamicViews() {
  if (state.browseLoaded) {
    els.browseMeta.textContent = t("catalog.browse_count", { loaded: state.browseItems.length, total: state.browseTotal });
  }
  if (!els.resultsSection.classList.contains("hidden") && state.lastSearchQuery) {
    els.resultsHeading.textContent = t("catalog.results_heading", { query: state.lastSearchQuery });
    const srcText = t(`catalog.source_${state.resultsSource || "search"}`);
    els.resultsMeta.textContent = t("catalog.results_meta", { count: state.results.length, source: srcText });
  }
  if (state.currentSeries) {
    renderHero(state.currentSeries);
    renderMatrix();
    renderSeasonTabs();
    els.backToResultsBtn.textContent = state.results.length > 0 ? t("catalog.back_results") : t("catalog.back_catalog");
    const cached = state.activeSeasonKey && state.seasonCache.get(seasonCacheKey(state.currentSeries.slug, state.activeSeasonKey));
    if (cached) renderEpisodes(cached);
  }
  if (state.queue) renderQueuePanel(state.queue);
  syncSelectionUi();
  renderMergerTracks();
  renderMergerHistory();
  renderLanguagesEditor();
  renderHostersEditor();
  renderStatusCard(state.settingsStatus);
}

async function loadTranslations(lang, { rerender = true } = {}) {
  const target = lang === "de" ? "de" : "en";
  const res = await fetch(buildApiUrl("/api/i18n", { lang: target }));
  const data = await res.json().catch(() => null);
  if (data && data.messages) {
    state.lang = data.lang || target;
    state.i18n = data.messages;
  } else {
    state.lang = target;
  }
  localStorage.setItem(STORAGE_KEY_LANG, state.lang);
  applyDomTranslations();
  if (rerender) rerenderDynamicViews();
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "attrs") Object.entries(v).forEach(([ak, av]) => node.setAttribute(ak, String(av)));
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else if (k in node) node[k] = v;
    else node.setAttribute(k, String(v));
  }
  children.flat().forEach((c) => c != null && c !== false && node.append(c));
  return node;
}

function iconBtn(symbol, title, disabled, onClick) {
  return el("button", {
    type: "button", class: "icon-btn", text: symbol, title, disabled,
    attrs: { "aria-label": title }, onclick: onClick,
  });
}

function effectiveBaseUrl() {
  return state.baseUrl || state.defaultBaseUrl;
}

function seasonCacheKey(slug, seasonKey) {
  return `${effectiveBaseUrl()}|${slug}|${seasonKey}`;
}

function buildApiUrl(path, params = {}) {
  const url = new URL(path, window.location.origin);
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).length > 0) url.searchParams.set(k, String(v));
  });
  const base = state.baseUrl.trim();
  if (base) url.searchParams.set("base_url", base);
  return url.toString();
}

async function api(path, { method = "GET", params = {}, body } = {}) {
  const opts = {
    method,
    headers: { "X-Lang": state.lang },
  };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(buildApiUrl(path, params), opts);
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const localizedMsg = data && data.error_code
      ? t(data.error_code, data.error_params || {})
      : null;
    const message = (localizedMsg && localizedMsg !== data.error_code)
      ? localizedMsg
      : ((data && data.error) || t("common.http_error", { status: res.status }));
    const err = new Error(message);
    err.code = (data && data.code) || "http_error";
    err.errorCode = (data && data.error_code) || null;
    err.status = res.status;
    throw err;
  }
  return data;
}

const isMovieKey = (k) => k === "filme" || k === "0" || k === "movies";
const seasonLabel = (k) => (isMovieKey(k) ? t("series.movies_label") : t("series.season_label", { season: k }));
const seasonRank = (k) => (isMovieKey(k) ? 999999 : Number.parseInt(k, 10) || 999998);
const langDesc = (code) => {
  const meta = LANG_META_KEYS[code];
  if (!meta) return { code, label: code, audio: code, sub: null };
  return {
    code: meta.code,
    label: meta.label,
    audio: t(meta.audioKey),
    sub: meta.subKey ? t(meta.subKey) : null,
  };
};
const getSeasonKeys = (s) => (s ? [...(s.seasons || []).map(String), ...(s.has_movies ? [s.movies_season_key || "filme"] : [])] : []);

function langBadge(lang, count = null) {
  const title = lang.audio
    ? (lang.sub ? t("lang.tooltip_sub", { audio: lang.audio, sub: lang.sub }) : t("lang.tooltip_dub", { audio: lang.audio }))
    : "";
  return el("span", { class: `lang-badge lang-${lang.code}`, text: count !== null ? `${lang.label}: ${count}` : lang.label, title });
}

function showBanner(msg, type = "error") {
  els.statusBanner.textContent = msg;
  els.statusBanner.className = `banner ${type}`;
}

function clearBanner() {
  els.statusBanner.className = "banner hidden";
  els.statusBanner.textContent = "";
}

function updateBaseUrlDisplay() {
  const active = effectiveBaseUrl();
  els.baseUrlPill.textContent = active;
  els.baseUrlInput.value = active;
}

function makeItem(series, seasonKey, ep) {
  return {
    url: ep.url, slug: series.slug, anime: series.title || series.slug,
    seasonKey: String(seasonKey),
    seasonLabel: isMovieKey(String(seasonKey)) ? "Movies" : `Season ${seasonKey}`,
    episode: ep.number, title_de: ep.title_de || "", title_en: ep.title_en || "",
    languages: (ep.languages || []).map((l) => l.code),
  };
}

function switchTab(tab) {
  const valid = new Set(["catalog", "queue", "merger", "settings"]);
  const target = valid.has(tab) ? tab : "catalog";
  state.activeTab = target;
  [
    ["catalog", els.tabCatalogBtn, els.catalogTabPanel],
    ["queue", els.tabQueueBtn, els.queueTabPanel],
    ["merger", els.tabMergerBtn, els.mergerTabPanel],
    ["settings", els.tabSettingsBtn, els.settingsTabPanel],
  ].forEach(([name, btn, panel]) => {
    const active = name === target;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
    panel.classList.toggle("hidden", !active);
  });
  if (target === "queue") refreshQueue().catch((e) => showBanner(e.message, "error"));
  if (target === "settings") {
    syncSettingsQueueNotice();
    if (!state.settingsDirty) loadSettings().catch((e) => setSettingsFeedback(e.message, "error"));
  }
}

function setSettingsDirty(dirty) {
  state.settingsDirty = Boolean(dirty);
  els.settingsDirtyDot.classList.toggle("hidden", !state.settingsDirty);
}

function setSettingsFeedback(msg, type = "info") {
  els.settingsFeedback.textContent = msg || "";
  els.settingsFeedback.className = msg ? `notice is-${type}` : "notice hidden";
}

function setMergerFeedback(msg, type = "info") {
  els.mergerFeedback.textContent = msg || "";
  els.mergerFeedback.className = msg ? `notice is-${type}` : "notice hidden";
}

function defaultMergerTracks() {
  return [
    { path: "", language: "ger", title: "", default: true },
    { path: "", language: "jpn", title: "", default: false },
  ];
}

function renderMergerTracks() {
  els.mergerTracksList.replaceChildren();
  const list = state.mergerTracks;
  list.forEach((track, idx) => {
    const pathInput = el("input", {
      type: "text", class: "input mono", value: track.path,
      placeholder: t("merger.track_path_placeholder"),
      oninput: () => { track.path = pathInput.value; },
    });
    const langInput = el("input", {
      type: "text", class: "input mono", value: track.language,
      placeholder: t("merger.track_lang_placeholder"),
      oninput: () => { track.language = langInput.value; },
    });
    const titleInput = el("input", {
      type: "text", class: "input", value: track.title,
      placeholder: t("merger.track_title_placeholder"),
      oninput: () => { track.title = titleInput.value; },
    });
    const defaultCb = el("input", {
      type: "checkbox", class: "check-input", checked: Boolean(track.default),
      onchange: () => { track.default = defaultCb.checked; },
    });
    els.mergerTracksList.append(el("div", { class: "track-row" },
      el("div", { class: "track-row-head" },
        el("span", { class: "track-row-label", text: t("merger.track_label", { index: idx + 1 }) }),
        el("div", { class: "priority-actions" },
          iconBtn("↑", t("common.move_up"), idx === 0, () => { [list[idx], list[idx - 1]] = [list[idx - 1], list[idx]]; renderMergerTracks(); }),
          iconBtn("↓", t("common.move_down"), idx >= list.length - 1, () => { [list[idx], list[idx + 1]] = [list[idx + 1], list[idx]]; renderMergerTracks(); }),
          iconBtn("×", t("merger.remove_track"), list.length <= 1, () => { list.splice(idx, 1); renderMergerTracks(); }),
        ),
      ),
      pathInput,
      el("div", { class: "track-row-meta" },
        langInput,
        titleInput,
        el("label", { class: "inline-check", style: "margin:0" }, defaultCb, el("span", { text: t("common.default") })),
      ),
    ));
  });
}

function renderMergerHistory() {
  els.mergerHistoryEmpty.classList.toggle("hidden", state.mergerHistory.length > 0);
  els.mergerHistoryList.replaceChildren(
    ...state.mergerHistory.map((entry) => {
      const msg = entry.messageKey ? t(entry.messageKey, entry.messageParams || {}) : entry.message;
      const badge = entry.ok ? (entry.dryRun ? t("common.dry_run") : t("common.ok")) : t("common.error");
      return el("div", { class: "history-item" },
        el("div", { class: "history-item-top" },
          el("strong", { text: msg }),
          el("span", { class: `status-badge ${entry.ok ? "is-ok" : "is-missing"}`, text: badge }),
        ),
        el("div", { class: "history-item-path", text: entry.outputPath }),
      );
    }),
  );
}

function resetMergerForm() {
  state.mergerTracks = defaultMergerTracks();
  els.mergerOutputPath.value = "";
  els.mergerBackendSelect.value = "";
  els.mergerOverwrite.checked = state.settings ? Boolean(state.settings.overwrite) : true;
  els.mergerDeleteSources.checked = false;
  setMergerFeedback("");
  renderMergerTracks();
}

async function runMerge() {
  const outputPath = els.mergerOutputPath.value.trim();
  const inputs = state.mergerTracks
    .filter((tItem) => tItem.path.trim().length > 0)
    .map((tItem) => ({ path: tItem.path.trim(), language: tItem.language.trim() || "und", title: tItem.title.trim(), default: Boolean(tItem.default) }));
  if (!outputPath) return setMergerFeedback(t("merger.err_output_required"), "error");
  if (!inputs.length) return setMergerFeedback(t("merger.err_input_required"), "error");

  els.mergerRunBtn.disabled = true;
  els.mergerProgressWrap.classList.remove("hidden");
  setMergerFeedback(t("merger.merge_running"), "info");
  try {
    const data = await api("/api/merge", {
      method: "POST",
      body: {
        output_path: outputPath,
        inputs,
        backend: els.mergerBackendSelect.value || undefined,
        overwrite: els.mergerOverwrite.checked,
        delete_sources: els.mergerDeleteSources.checked,
      },
    });
    const msg = data.message_key ? t(data.message_key, data.message_params || {}) : (data.message || t("merger.success"));
    setMergerFeedback(msg, "success");
    state.mergerHistory.unshift({
      ok: true,
      dryRun: Boolean(data.dry_run),
      message: msg,
      messageKey: data.message_key || null,
      messageParams: data.message_params || null,
      outputPath,
    });
    state.mergerHistory = state.mergerHistory.slice(0, 8);
    renderMergerHistory();
  } catch (err) {
    setMergerFeedback(err.message, "error");
    state.mergerHistory.unshift({ ok: false, dryRun: false, message: err.message, outputPath });
    state.mergerHistory = state.mergerHistory.slice(0, 8);
    renderMergerHistory();
  } finally {
    els.mergerRunBtn.disabled = false;
    els.mergerProgressWrap.classList.add("hidden");
  }
}

function syncSettingsQueueNotice() {
  els.settingsQueueRunningNotice.classList.toggle("hidden", !(state.queue && state.queue.running));
}

function renderStatusCard(status) {
  if (!status || typeof status !== "object" || Object.keys(status).length === 0) {
    els.settingsStatusCard.classList.add("hidden");
    els.settingsStatusList.replaceChildren();
    return;
  }
  els.settingsStatusCard.classList.remove("hidden");
  els.settingsStatusList.replaceChildren();
  const statusErr = status.error_code ? t(status.error_code, status.error_params || {}) : status.error;
  els.settingsStatusSummary.textContent = statusErr ? t("settings.status_failed", { error: statusErr }) : "";
  els.settingsStatusSummary.classList.toggle("hidden", !statusErr);

  const labelFor = (k) => (STATUS_LABEL_KEYS[k] ? t(STATUS_LABEL_KEYS[k]) : k.replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()));
  const entries = Array.isArray(status.checks)
    ? status.checks.filter((c) => c && typeof c === "object").map((c, i) => [c.label || c.name || labelFor(String(c.id || i)), c])
    : Object.entries(status.tools && typeof status.tools === "object" ? status.tools : status)
        .filter(([k]) => k !== "ok" && k !== "error" && k !== "error_code" && k !== "error_params")
        .map(([k, v]) => [labelFor(k), v]);

  entries.forEach(([label, val]) => {
    let cls = "is-info", text = t("status.info"), detail = "";
    if (typeof val === "boolean") {
      cls = val ? "is-ok" : "is-missing";
      text = val ? t("status.ready") : t("status.missing");
    } else if (typeof val === "string") {
      cls = val.trim() ? "is-info" : "is-missing";
      text = val.trim() || t("status.missing");
    } else if (val && typeof val === "object") {
      const ok = [val.available, val.ok, val.installed].find((x) => typeof x === "boolean");
      cls = ok === true ? "is-ok" : (ok === false ? "is-missing" : "is-info");
      text = val.status_key
        ? t(val.status_key)
        : (val.status || (ok === true ? t("status.ready") : ok === false ? t("status.missing") : val.backend || t("status.info")));
      const localizedDetail = val.detail_key ? t(val.detail_key, val.detail_params || {}) : val.detail;
      detail = [val.version && t("status.version", { version: val.version }), val.path, localizedDetail, val.message, val.error].filter(Boolean).join(" · ");
    } else if (val != null) {
      text = String(val);
    }
    els.settingsStatusList.append(el("div", { class: "status-card-item" },
      el("div", { class: "status-card-top" },
        el("span", { class: "status-card-label", text: label }),
        el("span", { class: `status-badge ${cls}`, text }),
      ),
      detail && el("div", { class: "status-detail", text: detail }),
    ));
  });
}

function moveItem(arr, from, to) {
  [arr[from], arr[to]] = [arr[to], arr[from]];
  setSettingsDirty(true);
  setSettingsFeedback("");
}

function renderLanguagesEditor() {
  els.settingsLanguagesList.replaceChildren();
  const active = state.settingsFormLanguages.filter((x) => x.enabled);
  state.settingsFormLanguages.forEach((entry, idx) => {
    const desc = langDesc(entry.code);
    const rank = entry.enabled ? active.findIndex((x) => x.code === entry.code) + 1 : null;
    const cb = el("input", {
      type: "checkbox", class: "select-checkbox", checked: entry.enabled,
      attrs: { "aria-label": t("settings.enable_lang_aria", { label: desc.label }) },
      onchange: () => {
        if (!cb.checked && active.length <= 1) {
          cb.checked = true;
          return setSettingsFeedback(t("settings.min_one_lang"), "error");
        }
        entry.enabled = cb.checked;
        state.settingsFormLanguages = [
          ...state.settingsFormLanguages.filter((x) => x.enabled),
          ...state.settingsFormLanguages.filter((x) => !x.enabled),
        ];
        setSettingsDirty(true);
        setSettingsFeedback("");
        renderLanguagesEditor();
      },
    });
    const detailText = desc.sub
      ? t("lang.priority_desc_sub", { audio: desc.audio, sub: desc.sub, code: entry.code })
      : t("lang.priority_desc_dub", { audio: desc.audio, code: entry.code });
    els.settingsLanguagesList.append(el("div", { class: `priority-item${entry.enabled ? "" : " is-inactive"}` },
      cb,
      el("span", { class: "priority-rank", text: rank !== null ? `#${rank}` : "–" }),
      el("div", { class: "priority-main" }, langBadge(desc), el("span", { class: "priority-desc", text: detailText })),
      el("div", { class: "priority-actions" },
        iconBtn("↑", t("common.increase_priority"), !entry.enabled || idx === 0, () => { moveItem(state.settingsFormLanguages, idx, idx - 1); renderLanguagesEditor(); }),
        iconBtn("↓", t("common.decrease_priority"), !entry.enabled || idx >= active.length - 1, () => { moveItem(state.settingsFormLanguages, idx, idx + 1); renderLanguagesEditor(); }),
      ),
    ));
  });
}

function renderHostersEditor() {
  els.settingsHostersList.replaceChildren();
  const list = state.settingsFormHosters;
  list.forEach((hoster, idx) => {
    els.settingsHostersList.append(el("div", { class: "priority-item" },
      el("span", { class: "priority-rank", text: `#${idx + 1}` }),
      el("div", { class: "priority-main" }, el("span", { class: "priority-hoster-name", text: hoster })),
      el("div", { class: "priority-actions" },
        iconBtn("↑", t("common.increase_priority"), idx === 0, () => { moveItem(list, idx, idx - 1); renderHostersEditor(); }),
        iconBtn("↓", t("common.decrease_priority"), idx >= list.length - 1, () => { moveItem(list, idx, idx + 1); renderHostersEditor(); }),
        iconBtn("×", t("settings.remove_hoster"), list.length <= 1, () => {
          if (list.length <= 1) return setSettingsFeedback(t("settings.min_one_hoster"), "error");
          list.splice(idx, 1);
          setSettingsDirty(true);
          setSettingsFeedback("");
          renderHostersEditor();
        }),
      ),
    ));
  });

  const missing = ((state.settingsDefaults && state.settingsDefaults.preferred_hosters) || []).filter((h) => !list.includes(h));
  els.settingsHosterSuggestions.replaceChildren();
  els.settingsHosterSuggestions.classList.toggle("hidden", missing.length === 0);
  if (missing.length > 0) {
    els.settingsHosterSuggestions.append(
      el("span", { class: "hoster-suggestions-label", text: t("settings.restore_hosters") }),
      ...missing.map((h) => el("button", {
        type: "button", class: "filter-chip", text: `+ ${h}`,
        onclick: () => { if (!list.includes(h)) { list.push(h); setSettingsDirty(true); setSettingsFeedback(""); renderHostersEditor(); } },
      })),
    );
  }
}

function addHoster() {
  const raw = els.settingsAddHosterInput.value.trim().toLowerCase();
  if (!raw) return;
  if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(raw)) {
    return setSettingsFeedback(t("settings.invalid_hoster", { name: raw }), "error");
  }
  if (state.settingsFormHosters.includes(raw)) {
    els.settingsAddHosterInput.value = "";
    return setSettingsFeedback(t("settings.hoster_exists", { name: raw }), "info");
  }
  state.settingsFormHosters.push(raw);
  els.settingsAddHosterInput.value = "";
  setSettingsDirty(true);
  setSettingsFeedback("");
  renderHostersEditor();
}

function applySettings(data) {
  if (!data || !data.settings) return;
  const s = data.settings;
  state.settings = s;
  if (data.defaults) state.settingsDefaults = data.defaults;
  state.settingsStatus = data.status ?? null;

  els.settingDownloadDir.value = s.download_dir ?? "";
  els.settingOrganizeFolders.checked = Boolean(s.organize_folders);
  els.settingOverwrite.checked = Boolean(s.overwrite);
  els.settingKeepTempFiles.checked = Boolean(s.keep_temp_files);
  els.settingDownloadAllLanguages.checked = Boolean(s.download_all_languages);
  els.settingMergeLanguages.checked = Boolean(s.merge_languages);
  els.settingDeduplicateAudio.checked = Boolean(s.deduplicate_audio_languages);
  els.settingDownloaderBackend.value = s.downloader_backend || "auto";
  els.settingMergerBackend.value = s.merger_backend || "auto";
  els.settingConcurrentFragments.value = String(s.concurrent_fragments ?? 4);
  els.settingExtractorTimeout.value = String(s.extractor_timeout ?? 20);
  els.settingExtractorHeadless.checked = Boolean(s.extractor_headless);
  els.mergerActiveBackend.textContent = s.merger_backend || "auto";

  const active = Array.isArray(s.preferred_languages) ? s.preferred_languages : [];
  const activeSet = new Set(active);
  state.settingsFormLanguages = [
    ...active.map((code) => ({ code, enabled: true })),
    ...ALL_LANGS.filter((code) => !activeSet.has(code)).map((code) => ({ code, enabled: false })),
  ];
  state.settingsFormHosters = Array.isArray(s.preferred_hosters) ? [...s.preferred_hosters] : [];

  renderLanguagesEditor();
  renderHostersEditor();
  renderStatusCard(state.settingsStatus);
  setSettingsDirty(false);
}

async function loadSettings() {
  const data = await api("/api/settings");
  applySettings(data);
  return data;
}

function readSettingsPayload() {
  const fragRaw = els.settingConcurrentFragments.value.trim();
  const fragVal = fragRaw === "" ? NaN : Number(fragRaw);
  const timeoutRaw = els.settingExtractorTimeout.value.trim();
  const timeoutVal = timeoutRaw === "" ? NaN : Number(timeoutRaw);
  return {
    download_dir: els.settingDownloadDir.value.trim(),
    organize_folders: els.settingOrganizeFolders.checked,
    preferred_languages: state.settingsFormLanguages.filter((x) => x.enabled).map((x) => x.code),
    download_all_languages: els.settingDownloadAllLanguages.checked,
    merge_languages: els.settingMergeLanguages.checked,
    deduplicate_audio_languages: els.settingDeduplicateAudio.checked,
    preferred_hosters: [...state.settingsFormHosters],
    downloader_backend: els.settingDownloaderBackend.value,
    concurrent_fragments: Number.isInteger(fragVal) ? fragVal : fragRaw,
    merger_backend: els.settingMergerBackend.value,
    extractor_timeout: Number.isFinite(timeoutVal) ? timeoutVal : timeoutRaw,
    extractor_headless: els.settingExtractorHeadless.checked,
    overwrite: els.settingOverwrite.checked,
    keep_temp_files: els.settingKeepTempFiles.checked,
  };
}

async function saveSettings() {
  const rawBase = els.baseUrlInput.value.trim();
  if (rawBase && rawBase !== state.defaultBaseUrl) {
    try {
      const p = new URL(rawBase);
      if (p.protocol !== "http:" && p.protocol !== "https:") throw new Error();
    } catch {
      return setSettingsFeedback(t("settings.invalid_base_url"), "error");
    }
  }
  els.saveSettingsBtn.disabled = true;
  setSettingsFeedback(t("settings.saving"), "info");
  try {
    const data = await api("/api/settings", { method: "POST", body: readSettingsPayload() });
    if (!rawBase || rawBase === state.defaultBaseUrl) {
      state.baseUrl = "";
      localStorage.removeItem(STORAGE_KEY_BASE_URL);
    } else {
      state.baseUrl = rawBase.replace(/\/+$/, "");
      localStorage.setItem(STORAGE_KEY_BASE_URL, state.baseUrl);
    }
    updateBaseUrlDisplay();
    applySettings(data);
    const suffix = state.queue && state.queue.running ? t("settings.saved_running_suffix") : "";
    setSettingsFeedback(`${data.message || t("settings.saved")}${suffix}`, "success");
  } catch (err) {
    setSettingsFeedback(err.message, "error");
  } finally {
    els.saveSettingsBtn.disabled = false;
  }
}

async function resetSettings() {
  els.resetSettingsBtn.disabled = true;
  setSettingsFeedback(t("settings.resetting"), "info");
  try {
    state.baseUrl = "";
    localStorage.removeItem(STORAGE_KEY_BASE_URL);
    updateBaseUrlDisplay();
    const data = await api("/api/settings/reset", { method: "POST" });
    applySettings(data);
    setSettingsFeedback(data.message || t("settings.reset_done"), "success");
  } catch (err) {
    setSettingsFeedback(err.message, "error");
  } finally {
    els.resetSettingsBtn.disabled = false;
  }
}

async function refreshQueue() {
  applyQueueSnapshot(await api("/api/queue"));
}

async function queueAction(path, body, forceCatalogRefresh = false) {
  try {
    applyQueueSnapshot(await api(path, { method: "POST", body }), { forceCatalogRefresh });
  } catch (err) {
    showBanner(err.message, "error");
  }
}

function renderQueuePanel(snap) {
  if (!snap) return;
  els.queueTabBadge.textContent = String(snap.total || 0);
  els.queueRunningDot.classList.toggle("hidden", !snap.running);

  if (snap.running && snap.stop_requested) {
    els.queueStatusPill.textContent = t("queue.stopping");
    els.queueStatusPill.className = "pill is-stopping";
  } else if (snap.running) {
    els.queueStatusPill.textContent = t("queue.running");
    els.queueStatusPill.className = "pill is-running";
  } else {
    els.queueStatusPill.textContent = t("queue.ready");
    els.queueStatusPill.className = "pill";
  }

  els.queueStartBtn.classList.toggle("hidden", snap.running);
  els.queueStartBtn.disabled = snap.pending === 0;
  els.queueStopBtn.classList.toggle("hidden", !snap.running);
  els.queueStopBtn.disabled = snap.stop_requested;
  els.queueRetryBtn.classList.toggle("hidden", snap.error === 0);
  els.queueClearDoneBtn.disabled = snap.done === 0;
  els.queueClearAllBtn.disabled = snap.total === 0 || (snap.total === 1 && snap.in_progress === 1);

  const total = snap.total || 0;
  const pct = snap.progress_percent || 0;
  const cur = snap.current_item;
  const curPct = cur ? Math.max(0, Math.min(100, Number(cur.progress || 0))) : 0;
  const isIndeterminate = Boolean(snap.running && snap.in_progress > 0 && curPct <= 0);
  const donePct = total > 0 ? (snap.done / total) * 100 : 0;
  const errPct = total > 0 ? (snap.error / total) * 100 : 0;
  const runPct = total > 0 ? Number(snap.running_progress_percent || 0) : 0;

  els.queueProgressLabel.textContent = t("queue.processed", { processed: snap.processed || 0, total });
  els.queueProgressPercent.textContent = `${pct} %`;
  els.queueProgressbar.setAttribute("aria-valuenow", String(pct));
  els.queueProgressbar.classList.toggle("is-indeterminate", isIndeterminate);
  els.queueProgressDone.style.width = `${donePct}%`;
  els.queueProgressRunning.style.width = isIndeterminate ? "32%" : `${runPct}%`;
  els.queueProgressError.style.width = `${errPct}%`;

  const kpis = [
    [t("queue.done"), snap.done, "is-done"],
    [t("queue.running"), snap.in_progress, "is-running"],
    [t("queue.pending"), snap.pending, ""],
    [t("queue.error"), snap.error, "is-error"],
  ];
  els.queueCounters.replaceChildren(
    ...kpis.map(([label, val, cls]) => el("div", { class: `kpi-cell ${cls}`.trim() },
      el("span", { class: "kpi-value", text: String(val) }),
      el("span", { class: "kpi-label", text: label }),
    )),
  );

  els.queueCurrentBanner.classList.toggle("hidden", !cur);
  els.queueCurrentBanner.replaceChildren();
  if (cur) {
    const epText = cur.episode != null ? ` ${t("series.episode_label", { number: cur.episode })}` : "";
    const curSeason = cur.seasonKey ? seasonLabel(String(cur.seasonKey)) : cur.seasonLabel;
    const label = t("queue.current_item", {
      title: cur.anime || cur.slug,
      season: curSeason,
      episode: epText,
      ep_title: cur.title_de ? ` – ${cur.title_de}` : "",
    });
    const barIndet = curPct <= 0;
    els.queueCurrentBanner.append(
      el("div", { class: "queue-current-top" },
        el("span", { class: "queue-current-title", text: label }),
        el("div", { class: "queue-current-meta" },
          cur.stage && el("span", { class: "pill is-running", text: cur.stage }),
          el("span", { class: "mono", text: barIndet ? t("queue.running_ellipsis").toLowerCase() : `${Math.round(curPct)} %` }),
        ),
      ),
      el("div", { class: `progress-track progress-sm${barIndet ? " is-indeterminate" : ""}` },
        el("div", { class: "progress-fill-running", style: `width: ${barIndet ? 32 : curPct}%` }),
      ),
      cur.message && el("div", { class: "queue-current-msg", text: cur.message }),
    );
  }

  const items = snap.items || [];
  els.queueEmptyState.classList.toggle("hidden", items.length > 0);
  els.queueItemsList.replaceChildren();
  const pendingIdx = items.map((it, i) => (it.status === "pending" ? i : -1)).filter((i) => i !== -1);
  const firstPending = pendingIdx[0] ?? -1;
  const lastPending = pendingIdx[pendingIdx.length - 1] ?? -1;
  const statusText = {
    pending: t("queue.pending"),
    running: t("queue.running"),
    done: t("queue.done"),
    error: t("queue.error"),
  };

  items.forEach((item, idx) => {
    const itemSeason = item.seasonKey ? seasonLabel(String(item.seasonKey)) : item.seasonLabel;
    const epLabel = item.episode != null ? t("series.episode_label", { number: item.episode }) : "";
    const sub = [itemSeason, epLabel, item.title_de].filter(Boolean).join(" · ");
    const itemPct = Math.max(0, Math.min(100, Number(item.progress || 0)));
    const isRunning = item.status === "running";
    const rowIndet = isRunning && itemPct <= 0;
    const badgeLabel = isRunning
      ? (rowIndet ? t("queue.running_ellipsis") : `${Math.round(itemPct)} %`)
      : (statusText[item.status] || item.status);
    const localizedErr = item.error_code ? t(item.error_code, item.error_params || {}) : item.error;
    els.queueItemsList.append(el("div", { class: `queue-item status-${item.status}` },
      el("div", { class: "queue-item-pos", text: String(idx + 1) }),
      el("div", { class: "queue-item-main" },
        el("div", { class: "queue-item-title", text: item.anime || item.slug || t("queue.unknown_anime") }),
        sub && el("div", { class: "queue-item-sub", text: sub }),
        el("div", { class: "queue-item-url", text: item.url }),
        isRunning && el("div", { class: "queue-item-progress" },
          el("div", { class: `progress-track progress-sm${rowIndet ? " is-indeterminate" : ""}` },
            el("div", { class: "progress-fill-running", style: `width: ${rowIndet ? 32 : itemPct}%` }),
          ),
          el("span", { class: "queue-item-progress-pct", text: rowIndet ? "…" : `${Math.round(itemPct)} %` }),
        ),
        localizedErr
          ? el("div", { class: "queue-item-msg is-error", text: t("queue.item_error", { error: localizedErr }) })
          : item.message && el("div", {
              class: "queue-item-msg",
              text: item.stage ? t("queue.stage_message", { stage: item.stage, message: item.message }) : item.message,
            }),
      ),
      el("span", { class: `queue-status-badge status-${item.status}`, text: badgeLabel }),
      el("div", { class: "queue-item-actions" },
        iconBtn("↑", t("common.move_up"), item.status !== "pending" || idx === firstPending, () => queueAction("/api/queue/reorder", { url: item.url, direction: "up" })),
        iconBtn("↓", t("common.move_down"), item.status !== "pending" || idx === lastPending, () => queueAction("/api/queue/reorder", { url: item.url, direction: "down" })),
        iconBtn("×", t("queue.remove_from_queue"), item.status === "running", () => queueAction("/api/queue/remove", { urls: [item.url] }, true)),
      ),
    ));
  });
}

function applyQueueSnapshot(snap, { forceCatalogRefresh = false } = {}) {
  const prevKeys = new Set(state.selectedEpisodes.keys());
  const nextMap = new Map((snap.items || []).map((it) => [it.url, it]));
  const changed = prevKeys.size !== nextMap.size || [...nextMap.keys()].some((u) => !prevKeys.has(u));

  state.queue = snap;
  state.selectedEpisodes = nextMap;
  renderQueuePanel(snap);
  syncSelectionUi();
  syncSettingsQueueNotice();

  if ((changed || forceCatalogRefresh) && state.currentSeries) {
    renderMatrix();
    const cached = state.activeSeasonKey && state.seasonCache.get(seasonCacheKey(state.currentSeries.slug, state.activeSeasonKey));
    if (cached) renderEpisodes(cached);
  }

  if (snap.running && state.queuePollTimer === null) {
    state.queuePollTimer = setInterval(() => refreshQueue().catch(() => {}), 350);
  } else if (!snap.running && state.queuePollTimer !== null) {
    clearInterval(state.queuePollTimer);
    state.queuePollTimer = null;
  }
}

function countSelected(slug, sKey) {
  let n = 0;
  state.selectedEpisodes.forEach((it) => { if (it.slug === slug && it.seasonKey === String(sKey)) n += 1; });
  return n;
}

function syncCheckboxes() {
  const cbAnime = els.selectAnimeCheckbox;
  const s = state.currentSeries;
  if (!s) {
    cbAnime.checked = cbAnime.indeterminate = false;
    cbAnime.disabled = true;
  } else {
    const keys = getSeasonKeys(s);
    cbAnime.disabled = state.scanningAll || keys.length === 0;
    let selected = 0, total = 0, allLoaded = keys.length > 0;
    state.selectedEpisodes.forEach((it) => { if (it.slug === s.slug) selected += 1; });
    keys.forEach((k) => {
      const c = state.seasonCache.get(seasonCacheKey(s.slug, k));
      if (!c) allLoaded = false; else total += (c.episodes || []).length;
    });
    cbAnime.checked = selected > 0 && allLoaded && total > 0 && selected >= total;
    cbAnime.indeterminate = selected > 0 && !cbAnime.checked;
  }

  const visible = state.currentFilteredEpisodes || [];
  const cbVis = els.selectVisibleCheckbox;
  cbVis.disabled = visible.length === 0;
  const checked = visible.filter((ep) => state.selectedEpisodes.has(ep.url)).length;
  cbVis.checked = visible.length > 0 && checked === visible.length;
  cbVis.indeterminate = checked > 0 && checked < visible.length;
}

function syncSelectionUi() {
  const items = [...state.selectedEpisodes.values()].sort((a, b) =>
    a.anime.toLowerCase().localeCompare(b.anime.toLowerCase(), state.lang) ||
    seasonRank(a.seasonKey) - seasonRank(b.seasonKey) ||
    a.episode - b.episode
  );
  const count = items.length;
  const slugs = new Set(items.map((i) => i.slug));

  els.selectionJumpBtn.classList.toggle("hidden", count === 0);
  els.selectionJumpBtn.textContent = t("nav.queue_jump", { count });
  els.selectionSection.classList.toggle("hidden", count === 0);
  if (count) {
    const epPart = count === 1 ? t("series.selection_meta_ep_one") : t("series.selection_meta_ep_many", { count });
    const titlePart = slugs.size === 1 ? t("series.selection_meta_anime_one") : t("series.selection_meta_anime_many", { count: slugs.size });
    els.selectionMeta.textContent = t("series.selection_meta", { episodes: epPart, titles: titlePart });
  } else {
    els.selectionMeta.textContent = "";
  }
  els.selectionPreviewSummary.textContent = count ? t("series.show_urls_count", { count }) : t("series.show_urls");
  els.selectionUrlPreview.textContent = items.map((i) => i.url).join("\n");
  els.clearCurrentAnimeBtn.classList.toggle("hidden", !(state.currentSeries && slugs.has(state.currentSeries.slug) && slugs.size > 1));
  syncCheckboxes();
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
  if (state.suggestions.length === 0) return closeSuggestions();

  state.suggestions.forEach((item, idx) => {
    const sub = (item.alternative_titles && item.alternative_titles.length)
      ? item.alternative_titles.join(" · ")
      : (item.year ? t("catalog.year", { year: item.year }) : item.description);
    els.suggestionsList.append(el("li", {
      class: "suggestion-item", attrs: { role: "option", "data-index": String(idx) },
      onmousedown: (e) => { e.preventDefault(); openAnime(item.slug); },
    }, el("span", { class: "suggestion-title", text: item.title }), sub && el("span", { class: "suggestion-sub", text: sub })));
  });
  els.suggestionsList.classList.remove("hidden");
  els.searchInput.setAttribute("aria-expanded", "true");
}

function createPosterCard(item) {
  const title = item.title || item.slug;
  const monogram = title.replace(/[^a-zA-Z0-9]/g, "").slice(0, 2).toUpperCase() || "AW";
  const fallback = el("div", { class: "poster-fallback", text: monogram });
  const frame = el("div", { class: "poster-frame" });
  if (item.cover_path) {
    const img = el("img", {
      class: "poster-img",
      src: buildApiUrl("/api/cover", { path: item.cover_path }),
      alt: title,
      loading: "lazy",
    });
    img.onerror = () => frame.replaceChildren(fallback);
    frame.append(img);
  } else {
    frame.append(fallback);
  }

  return el("button", { type: "button", class: "poster-card", onclick: () => openAnime(item.slug) },
    frame,
    el("div", { class: "poster-title", text: title }),
  );
}

function renderBrowseSkeleton(count = 12) {
  els.browseLoading.replaceChildren(
    ...Array.from({ length: count }, () => el("div", { class: "poster-skeleton" },
      el("div", { class: "poster-skeleton-box" }),
      el("div", { class: "poster-skeleton-line" }),
    )),
  );
}

function showBrowseView() {
  clearBanner();
  els.detailSection.classList.add("hidden");
  els.resultsSection.classList.add("hidden");
  els.browseSection.classList.remove("hidden");
  if (!state.browseLoaded) loadBrowse(state.browseCategory);
}

async function loadBrowse(category = "popular", { refresh = false, append = false } = {}) {
  const PAGE_SIZE = 48;
  state.browseCategory = category;
  [
    ["popular", els.browseTabPopular],
    ["new", els.browseTabNew],
    ["all", els.browseTabAll],
  ].forEach(([name, btn]) => {
    const active = name === category;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });

  const offset = append ? state.browseOffset : 0;
  if (!append) {
    els.browseGrid.replaceChildren();
    renderBrowseSkeleton(12);
    els.browseLoading.classList.remove("hidden");
    els.browseLoadMoreWrap.classList.add("hidden");
    els.browseMeta.textContent = t("common.loading");
  } else {
    els.browseLoadMoreBtn.disabled = true;
  }

  try {
    const data = await api("/api/browse", {
      params: { category, offset, limit: PAGE_SIZE, refresh: refresh ? "1" : "0" },
    });
    const batch = data.results || [];
    state.browseLoaded = true;
    state.browseItems = append ? [...state.browseItems, ...batch] : batch;
    state.browseOffset = offset + batch.length;
    state.browseTotal = data.total ?? state.browseItems.length;
    state.browseHasMore = Boolean(data.has_more);
    els.browseLoading.classList.add("hidden");
    els.browseMeta.textContent = t("catalog.browse_count", { loaded: state.browseItems.length, total: state.browseTotal });

    if (!append && !batch.length) {
      els.browseGrid.replaceChildren(el("div", { class: "panel", text: t("catalog.no_entries") }));
    } else {
      batch.forEach((item) => els.browseGrid.append(createPosterCard(item)));
    }
    els.browseLoadMoreWrap.classList.toggle("hidden", !state.browseHasMore);
  } catch (err) {
    els.browseLoading.classList.add("hidden");
    els.browseMeta.textContent = "";
    showBanner(err.message, err.code === "blocked" ? "warning" : "error");
  } finally {
    els.browseLoadMoreBtn.disabled = false;
  }
}

async function runSearch(query, refresh = false) {
  const cleaned = query.trim();
  if (!cleaned) return showBrowseView();
  clearBanner();
  closeSuggestions();
  state.lastSearchQuery = cleaned;
  els.browseSection.classList.add("hidden");
  els.detailSection.classList.add("hidden");
  els.resultsSection.classList.remove("hidden");
  els.resultsHeading.textContent = t("catalog.results_heading", { query: cleaned });
  els.resultsMeta.textContent = t("catalog.searching");
  els.resultsList.replaceChildren();

  try {
    const data = await api("/api/search", { params: { q: cleaned, refresh: refresh ? "1" : "0" } });
    const results = data.results || [];
    state.results = results;
    state.resultsSource = data.source || "search";
    const srcLabel = t(`catalog.source_${state.resultsSource}`);
    els.resultsMeta.textContent = t("catalog.results_meta", { count: results.length, source: srcLabel });
    if (!results.length) {
      els.resultsList.append(el("div", { class: "panel", text: t("catalog.no_matches") }));
      return;
    }
    results.forEach((item) => els.resultsList.append(createPosterCard(item)));
  } catch (err) {
    els.resultsMeta.textContent = "";
    showBanner(err.message, err.code === "blocked" ? "warning" : "error");
  }
}

async function openAnime(slug, refresh = false) {
  clearBanner();
  closeSuggestions();
  state.scanAbortToken += 1;
  state.scanningAll = false;
  els.scanProgressWrap.classList.add("hidden");
  els.browseSection.classList.add("hidden");
  els.resultsSection.classList.add("hidden");
  els.detailSection.classList.remove("hidden");
  els.backToResultsBtn.classList.toggle("hidden", false);
  els.backToResultsBtn.textContent = state.results.length > 0 ? t("catalog.back_results") : t("catalog.back_catalog");
  els.seriesTitle.textContent = t("series.loading");
  els.episodesLoading.classList.remove("hidden");
  els.episodesTable.classList.add("hidden");
  els.episodesEmpty.classList.add("hidden");

  try {
    const series = await api(`/api/anime/${encodeURIComponent(slug)}`, { params: { refresh: refresh ? "1" : "0" } });
    state.currentSeries = series;
    state.langFilter = "all";
    state.episodeFilterText = "";
    els.episodeFilterInput.value = "";
    if (series.initial_season && series.initial_season_key) {
      state.seasonCache.set(seasonCacheKey(series.slug, series.initial_season_key), series.initial_season);
    }
    state.activeSeasonKey = series.initial_season_key || getSeasonKeys(series)[0] || null;
    renderHero(series);
    renderMatrix();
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

function renderHero(s) {
  els.seriesTitle.textContent = s.title || s.slug;
  els.seriesExternalLink.href = s.url || `${effectiveBaseUrl()}/anime/stream/${s.slug}`;
  const alts = s.alternative_titles || [];
  els.seriesAltTitles.classList.toggle("hidden", alts.length === 0);
  els.seriesAltTitles.textContent = alts.length ? t("series.alt_titles", { titles: alts.join(" · ") }) : "";

  if (s.cover_path) {
    els.seriesCover.src = buildApiUrl("/api/cover", { path: s.cover_path });
    els.seriesCover.alt = t("series.cover_alt_for", { title: s.title });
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

  const sc = (s.seasons || []).length;
  const meta = [
    s.years,
    sc === 1 ? t("series.season_one") : t("series.season_many", { count: sc }),
    s.has_movies && t("series.movies_available"),
  ].filter(Boolean);
  if (s.rating) {
    if (s.rating.percent && s.rating.count) {
      meta.push(t("series.rating_label", { label: t("series.rating_detail", { percent: s.rating.percent, count: s.rating.count }) }));
    } else if (s.rating.label) {
      meta.push(t("series.rating_label", { label: s.rating.label }));
    } else if (s.rating.value != null) {
      meta.push(s.rating.count
        ? t("series.rating_value_count", { value: s.rating.value, count: s.rating.count })
        : t("series.rating_value", { value: s.rating.value }));
    }
  }
  els.seriesMetaBadges.replaceChildren(...meta.map((text) => el("span", { class: "meta-pill", text })));
  els.seriesGenres.replaceChildren(...(s.genres || []).map((text) => el("span", { class: "genre-pill", text })));
  els.seriesDescription.textContent = s.description || t("series.no_description");
}

async function ensureSeason(slug, seasonKey, refresh = false) {
  const key = seasonCacheKey(slug, seasonKey);
  if (!refresh && state.seasonCache.has(key)) return state.seasonCache.get(key);
  const data = await api(`/api/anime/${encodeURIComponent(slug)}/season/${encodeURIComponent(seasonKey)}`, { params: { refresh: refresh ? "1" : "0" } });
  state.seasonCache.set(key, data);
  return data;
}

async function toggleSeasonSelection(sKey, shouldSelect) {
  const s = state.currentSeries;
  if (!s) return;
  const key = String(sKey);
  if (!shouldSelect) {
    const urls = [...state.selectedEpisodes.values()].filter((it) => it.slug === s.slug && it.seasonKey === key).map((it) => it.url);
    if (urls.length) await queueAction("/api/queue/remove", { urls }, true);
    return;
  }
  let data = state.seasonCache.get(seasonCacheKey(s.slug, key));
  if (!data) {
    state.loadingSeasonChecks.add(key);
    renderMatrix();
    try { data = await ensureSeason(s.slug, key); }
    catch (err) { state.loadingSeasonChecks.delete(key); renderMatrix(); return showBanner(err.message, err.code === "blocked" ? "warning" : "error"); }
    state.loadingSeasonChecks.delete(key);
  }
  renderSeasonTabs();
  const items = (data.episodes || []).map((ep) => makeItem(s, key, ep));
  if (items.length) await queueAction("/api/queue/items", { items }, true);
}

async function toggleWholeAnime(shouldSelect) {
  const s = state.currentSeries;
  if (!s) return;
  if (!shouldSelect) {
    const urls = [...state.selectedEpisodes.values()].filter((it) => it.slug === s.slug).map((it) => it.url);
    if (urls.length) await queueAction("/api/queue/remove", { urls }, true);
    return;
  }
  els.selectAnimeCheckbox.disabled = true;
  await scanAllSeasons();
  if (!state.currentSeries || state.currentSeries.slug !== s.slug) return;
  const items = getSeasonKeys(s).flatMap((k) => ((state.seasonCache.get(seasonCacheKey(s.slug, k)) || {}).episodes || []).map((ep) => makeItem(s, k, ep)));
  renderSeasonTabs();
  if (items.length) await queueAction("/api/queue/items", { items }, true);
}

function renderMatrix() {
  const s = state.currentSeries;
  els.availabilityMatrix.replaceChildren();
  if (!s) return;
  const keys = getSeasonKeys(s);
  els.scanAllBtn.disabled = state.scanningAll || keys.length === 0;

  keys.forEach((key) => {
    const cached = state.seasonCache.get(seasonCacheKey(s.slug, key));
    const loading = state.loadingSeasonChecks.has(key);
    const sel = countSelected(s.slug, key);
    const total = cached ? (cached.episodes || []).length : 0;
    const label = seasonLabel(key);

    const cb = el("input", {
      type: "checkbox", class: "select-checkbox", disabled: loading,
      checked: Boolean(cached && total > 0 && sel === total),
      attrs: { "aria-label": t("series.select_season_aria", { label }) },
      onclick: (e) => e.stopPropagation(),
      onchange: () => toggleSeasonSelection(key, cb.checked),
    });
    cb.indeterminate = sel > 0 && !(cached && total > 0 && sel === total);

    const langEntries = cached ? Object.entries(cached.language_counts || {}) : [];
    const countText = loading
      ? t("common.loading")
      : (cached
          ? (isMovieKey(key)
              ? t("series.count_movies", { count: cached.episode_count })
              : t("series.count_episodes", { count: cached.episode_count }))
          : t("series.not_loaded"));
    const card = el("div", {
      class: `matrix-item${key === state.activeSeasonKey ? " active" : ""}`,
      attrs: { role: "button", tabindex: "0" },
      onclick: () => selectSeason(key),
      onkeydown: (e) => { if (e.target === card && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); selectSeason(key); } },
    },
      el("div", { class: "matrix-item-top" },
        el("div", { class: "matrix-item-left" },
          el("label", { class: "matrix-check-label", title: t("series.select_season_title", { label }), onclick: (e) => e.stopPropagation() }, cb, el("span", { class: "matrix-item-name", text: label })),
          sel > 0 && el("span", { class: "matrix-item-selected", text: cached ? `${sel}/${total}` : String(sel) }),
        ),
        el("span", { class: "matrix-item-count", text: countText }),
      ),
      el("div", { class: "matrix-item-langs" },
        cached && (langEntries.length ? langEntries.map(([c, n]) => langBadge(langDesc(c), n)) : el("span", { class: "matrix-item-count", text: t("series.no_lang_info") })),
      ),
    );
    els.availabilityMatrix.append(card);
  });
  syncCheckboxes();
}

function renderSeasonTabs() {
  const s = state.currentSeries;
  els.seasonTabs.replaceChildren();
  if (!s) return;
  getSeasonKeys(s).forEach((key) => {
    const cached = state.seasonCache.get(seasonCacheKey(s.slug, key));
    els.seasonTabs.append(el("button", {
      type: "button", class: `season-tab${key === state.activeSeasonKey ? " active" : ""}`,
      attrs: { role: "tab", "aria-selected": String(key === state.activeSeasonKey) },
      onclick: () => selectSeason(key),
    }, el("span", { text: seasonLabel(key) }), cached && el("span", { class: "season-tab-count", text: String(cached.episode_count) })));
  });
}

async function selectSeason(key) {
  state.activeSeasonKey = key;
  renderMatrix();
  renderSeasonTabs();
  await loadSeason(key, false);
}

async function loadSeason(key, refresh = false) {
  const s = state.currentSeries;
  if (!s) return;
  if (!refresh && state.seasonCache.has(seasonCacheKey(s.slug, key))) {
    return renderEpisodes(state.seasonCache.get(seasonCacheKey(s.slug, key)));
  }
  els.episodesLoading.classList.remove("hidden");
  els.episodesTable.classList.add("hidden");
  els.episodesEmpty.classList.add("hidden");
  try {
    const data = await ensureSeason(s.slug, key, refresh);
    renderMatrix();
    renderSeasonTabs();
    if (state.activeSeasonKey === key) renderEpisodes(data);
  } catch (err) {
    els.episodesLoading.classList.add("hidden");
    showBanner(err.message, err.code === "blocked" ? "warning" : "error");
  }
}

function renderQualityCell(epUrl) {
  const cell = el("td", { class: "col-quality" });
  const wrap = el("div", { class: "ep-quality-cell" });
  if (state.qualityLoading.has(epUrl)) {
    wrap.append(el("span", { class: "muted small", text: t("series.checking_quality") }));
    cell.append(wrap);
    return cell;
  }

  const cached = state.qualityCache.get(epUrl);
  if (cached) {
    if (cached.error) {
      wrap.append(el("span", { class: "quality-pill is-error", text: cached.error }));
    } else if (cached.dry_run) {
      wrap.append(el("span", { class: "muted small", text: cached.message || t("series.quality_unavailable") }));
    } else {
      const variants = cached.variants || [];
      if (!variants.length) {
        wrap.append(el("span", { class: "muted small", text: t("series.quality_unavailable") }));
      } else {
        variants.forEach((v) => {
          if (v.error) {
            wrap.append(el("span", { class: "quality-pill is-error", text: `${v.label}: ${v.error}` }));
            return;
          }
          const vText = v.video ? v.video.summary : t("series.quality_unavailable");
          const aText = v.audio && v.audio.length ? v.audio[0].summary : "";
          const full = aText ? `${v.label}: ${vText} · ${aText}` : `${v.label}: ${vText}`;
          wrap.append(el("span", { class: "quality-pill", text: full, title: v.hoster || "" }));
        });
      }
    }
  } else {
    const btn = el("button", {
      type: "button",
      class: "btn btn-ghost btn-xs quality-check-btn",
      text: t("series.check_quality"),
      onclick: async () => {
        state.qualityLoading.add(epUrl);
        const curSeason = state.currentSeries && state.activeSeasonKey && state.seasonCache.get(seasonCacheKey(state.currentSeries.slug, state.activeSeasonKey));
        if (curSeason) renderEpisodes(curSeason);
        try {
          const data = await api("/api/probe", {
            method: "POST",
            body: { url: epUrl, all_languages: true },
          });
          state.qualityCache.set(epUrl, data);
        } catch (err) {
          state.qualityCache.set(epUrl, { error: err.message });
        } finally {
          state.qualityLoading.delete(epUrl);
          const refreshed = state.currentSeries && state.activeSeasonKey && state.seasonCache.get(seasonCacheKey(state.currentSeries.slug, state.activeSeasonKey));
          if (refreshed) renderEpisodes(refreshed);
        }
      },
    });
    wrap.append(btn);
  }
  cell.append(wrap);
  return cell;
}

function renderEpisodes(data) {
  els.episodesLoading.classList.add("hidden");
  const langs = new Map();
  (data.episodes || []).forEach((ep) => (ep.languages || []).forEach((l) => { if (!langs.has(l.code)) langs.set(l.code, l); }));
  if (state.langFilter !== "all" && !langs.has(state.langFilter)) state.langFilter = "all";

  const chip = (code, text) => el("button", {
    type: "button", class: `filter-chip${state.langFilter === code ? " active" : ""}`, text,
    onclick: () => { state.langFilter = code; renderEpisodes(data); },
  });
  els.languageFilters.replaceChildren(
    chip("all", t("series.all_filter", { count: data.episode_count })),
    ...[...langs.values()].map((l) => chip(l.code, `${l.label} (${(data.language_counts && data.language_counts[l.code]) || 0})`)),
  );
  const sLabel = seasonLabel(String(data.season || state.activeSeasonKey || "1"));
  els.seasonSummary.replaceChildren(
    el("span", { text: t("series.season_summary", { label: sLabel, count: data.episode_count }) }),
    ...[...langs.values()].map((l) => langBadge(l, (data.language_counts && data.language_counts[l.code]) || 0)),
  );

  const q = state.episodeFilterText.trim().toLowerCase();
  const filtered = (data.episodes || []).filter((ep) => {
    if (state.langFilter !== "all" && !(ep.languages || []).some((l) => l.code === state.langFilter)) return false;
    if (q && !String(ep.number).includes(q) && !(ep.title_de || "").toLowerCase().includes(q) && !(ep.title_en || "").toLowerCase().includes(q)) return false;
    return true;
  });
  state.currentFilteredEpisodes = filtered;
  els.episodesTbody.replaceChildren();
  els.episodesTable.classList.toggle("hidden", filtered.length === 0);
  els.episodesEmpty.classList.toggle("hidden", filtered.length > 0);
  if (!filtered.length) return syncCheckboxes();

  const s = state.currentSeries;
  const activeKey = data.season || state.activeSeasonKey || "1";
  filtered.forEach((ep) => {
    const selected = state.selectedEpisodes.has(ep.url);
    const cb = el("input", {
      type: "checkbox", class: "select-checkbox", checked: selected,
      attrs: { "aria-label": t("series.select_episode_aria", { number: ep.number }) },
      onchange: () => cb.checked && s
        ? queueAction("/api/queue/items", { items: [makeItem(s, activeKey, ep)] }, true)
        : queueAction("/api/queue/remove", { urls: [ep.url] }, true),
    });
    els.episodesTbody.append(el("tr", { class: selected ? "is-selected" : "" },
      el("td", { class: "col-check" }, cb),
      el("td", { class: "col-num", text: String(ep.number) }),
      el("td", {}, el("div", { class: "ep-title-de", text: ep.title_de }), ep.title_en && el("div", { class: "ep-title-en", text: ep.title_en })),
      el("td", {}, el("div", { class: "ep-langs-cell" },
        ep.languages && ep.languages.length ? ep.languages.map((l) => langBadge(l)) : el("span", { class: "matrix-item-count", text: t("series.no_lang_info") }),
      )),
      renderQualityCell(ep.url),
    ));
  });
  syncCheckboxes();
}

async function scanAllSeasons() {
  const s = state.currentSeries;
  if (!s || state.scanningAll) return;
  const keys = getSeasonKeys(s);
  const pending = keys.filter((k) => !state.seasonCache.has(seasonCacheKey(s.slug, k)));
  if (!pending.length) return renderMatrix();

  const token = ++state.scanAbortToken;
  state.scanningAll = true;
  els.scanAllBtn.disabled = true;
  let done = keys.length - pending.length;
  const update = (vis) => {
    els.scanProgressWrap.classList.toggle("hidden", !vis);
    els.scanProgressFill.style.width = `${keys.length ? Math.round((done / keys.length) * 100) : 0}%`;
    els.scanProgressText.textContent = t("series.checking_seasons", { done, total: keys.length });
  };
  update(true);

  let idx = 0;
  const worker = async () => {
    while (idx < pending.length && token === state.scanAbortToken) {
      const k = pending[idx++];
      try {
        const data = await ensureSeason(s.slug, k);
        if (token !== state.scanAbortToken) return;
        done += 1; update(true); renderMatrix(); renderSeasonTabs();
        if (state.activeSeasonKey === k) renderEpisodes(data);
      } catch (err) {
        if (token !== state.scanAbortToken) return;
        showBanner(err.message, err.code === "blocked" ? "warning" : "error");
        if (err.code === "blocked") { state.scanAbortToken += 1; return; }
        done += 1; update(true);
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(2, pending.length) }, worker));
  if (token === state.scanAbortToken) {
    state.scanningAll = false;
    update(false);
    renderMatrix();
  }
}

function wireEvents() {
  els.langBtnEn.addEventListener("click", () => loadTranslations("en"));
  els.langBtnDe.addEventListener("click", () => loadTranslations("de"));
  els.settingUiLanguage.addEventListener("change", () => loadTranslations(els.settingUiLanguage.value));

  els.searchForm.addEventListener("submit", (e) => { e.preventDefault(); runSearch(els.searchInput.value); });
  els.searchInput.addEventListener("input", () => {
    clearTimeout(state.debounceTimer);
    const val = els.searchInput.value.trim();
    if (val.length < 2) return closeSuggestions();
    state.debounceTimer = setTimeout(async () => {
      try {
        const data = await api("/api/search", { params: { q: val } });
        if (els.searchInput.value.trim() === val) renderSuggestions(data.results || []);
      } catch { closeSuggestions(); }
    }, 280);
  });
  els.searchInput.addEventListener("keydown", (e) => {
    if (!state.suggestions.length || els.suggestionsList.classList.contains("hidden")) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      state.activeSuggestionIdx = (state.activeSuggestionIdx + (e.key === "ArrowDown" ? 1 : -1) + state.suggestions.length) % state.suggestions.length;
      els.suggestionsList.querySelectorAll(".suggestion-item").forEach((n, i) => n.classList.toggle("active", i === state.activeSuggestionIdx));
    } else if (e.key === "Enter" && state.activeSuggestionIdx >= 0) {
      e.preventDefault();
      openAnime(state.suggestions[state.activeSuggestionIdx].slug);
    } else if (e.key === "Escape") closeSuggestions();
  });
  document.addEventListener("click", (e) => { if (!els.searchForm.contains(e.target)) closeSuggestions(); });

  els.tabCatalogBtn.addEventListener("click", () => switchTab("catalog"));
  els.tabQueueBtn.addEventListener("click", () => switchTab("queue"));
  els.tabMergerBtn.addEventListener("click", () => switchTab("merger"));
  els.tabSettingsBtn.addEventListener("click", () => switchTab("settings"));
  els.settingsToggle.addEventListener("click", () => switchTab("settings"));
  els.queueGoCatalogBtn.addEventListener("click", () => switchTab("catalog"));
  els.selectionJumpBtn.addEventListener("click", () => switchTab("queue"));
  els.goToQueueBtn.addEventListener("click", () => switchTab("queue"));

  els.mergerAddTrackBtn.addEventListener("click", () => {
    state.mergerTracks.push({ path: "", language: "und", title: "", default: false });
    renderMergerTracks();
  });
  els.mergerResetBtn.addEventListener("click", resetMergerForm);
  els.mergerRunBtn.addEventListener("click", runMerge);

  els.saveSettingsBtn.addEventListener("click", saveSettings);
  els.resetSettingsBtn.addEventListener("click", resetSettings);
  els.refreshStatusBtn.addEventListener("click", async () => {
    try {
      const data = await api("/api/settings");
      state.settingsStatus = data.status ?? null;
      renderStatusCard(state.settingsStatus);
      setSettingsFeedback(t("settings.status_refreshed"), "info");
    } catch (err) { setSettingsFeedback(err.message, "error"); }
  });
  els.settingsAddHosterBtn.addEventListener("click", addHoster);
  els.settingsAddHosterInput.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addHoster(); } });

  [
    els.baseUrlInput, els.settingDownloadDir, els.settingOrganizeFolders, els.settingOverwrite,
    els.settingKeepTempFiles, els.settingDownloadAllLanguages, els.settingMergeLanguages, els.settingDeduplicateAudio,
    els.settingDownloaderBackend, els.settingMergerBackend, els.settingConcurrentFragments,
    els.settingExtractorTimeout, els.settingExtractorHeadless,
  ].forEach((c) => c.addEventListener(c.tagName === "SELECT" || c.type === "checkbox" ? "change" : "input", () => {
    setSettingsDirty(true);
    if (els.settingsFeedback.classList.contains("is-error")) setSettingsFeedback("");
  }));

  els.clearCacheBtn.addEventListener("click", async () => {
    state.seasonCache.clear();
    try {
      await api("/api/cache/clear", { method: "POST" });
      els.cacheFeedback.textContent = t("common.cache_cleared");
      setTimeout(() => { els.cacheFeedback.textContent = ""; }, 2500);
    } catch { els.cacheFeedback.textContent = t("common.cache_error"); }
  });

  els.backToResultsBtn.addEventListener("click", () => {
    clearBanner();
    els.detailSection.classList.add("hidden");
    if (state.results.length > 0) els.resultsSection.classList.remove("hidden");
    else showBrowseView();
  });
  els.resultsBackBrowseBtn.addEventListener("click", () => {
    els.searchInput.value = "";
    state.results = [];
    state.lastSearchQuery = "";
    showBrowseView();
  });
  els.browseTabPopular.addEventListener("click", () => loadBrowse("popular"));
  els.browseTabNew.addEventListener("click", () => loadBrowse("new"));
  els.browseTabAll.addEventListener("click", () => loadBrowse("all"));
  els.browseRefreshBtn.addEventListener("click", () => loadBrowse(state.browseCategory, { refresh: true }));
  els.browseLoadMoreBtn.addEventListener("click", () => loadBrowse(state.browseCategory, { append: true }));
  els.refreshSeriesBtn.addEventListener("click", () => {
    if (!state.currentSeries) return;
    getSeasonKeys(state.currentSeries).forEach((k) => state.seasonCache.delete(seasonCacheKey(state.currentSeries.slug, k)));
    openAnime(state.currentSeries.slug, true);
  });
  els.scanAllBtn.addEventListener("click", scanAllSeasons);
  els.episodeFilterInput.addEventListener("input", () => {
    state.episodeFilterText = els.episodeFilterInput.value;
    const cached = state.currentSeries && state.activeSeasonKey && state.seasonCache.get(seasonCacheKey(state.currentSeries.slug, state.activeSeasonKey));
    if (cached) renderEpisodes(cached);
  });
  els.selectVisibleCheckbox.addEventListener("change", () => {
    const s = state.currentSeries;
    const vis = state.currentFilteredEpisodes || [];
    if (!s || !state.activeSeasonKey || !vis.length) return;
    els.selectVisibleCheckbox.checked
      ? queueAction("/api/queue/items", { items: vis.map((ep) => makeItem(s, state.activeSeasonKey, ep)) }, true)
      : queueAction("/api/queue/remove", { urls: vis.map((ep) => ep.url) }, true);
  });
  els.selectAnimeCheckbox.addEventListener("change", () => toggleWholeAnime(els.selectAnimeCheckbox.checked));
  els.clearCurrentAnimeBtn.addEventListener("click", () => toggleWholeAnime(false));
  els.clearSelectionBtn.addEventListener("click", () => queueAction("/api/queue/clear", { scope: "all" }, true));
  els.queueStartBtn.addEventListener("click", () => { clearBanner(); queueAction("/api/queue/start"); });
  els.queueStopBtn.addEventListener("click", () => queueAction("/api/queue/stop"));
  els.queueRetryBtn.addEventListener("click", () => queueAction("/api/queue/retry"));
  els.queueClearDoneBtn.addEventListener("click", () => queueAction("/api/queue/clear", { scope: "done" }, true));
  els.queueClearAllBtn.addEventListener("click", () => queueAction("/api/queue/clear", { scope: "all" }, true));
}

async function init() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("embed") === "1") document.body.classList.add("embed-mode");
  state.baseUrl = localStorage.getItem(STORAGE_KEY_BASE_URL) || "";
  const storedLang = localStorage.getItem(STORAGE_KEY_LANG);
  const initialLang = params.get("lang") || storedLang || "en";

  try {
    await loadTranslations(initialLang, { rerender: false });
  } catch {
    state.lang = "en";
  }

  try {
    const health = await api("/api/health");
    if (health && health.default_base_url) state.defaultBaseUrl = health.default_base_url;
  } catch {}

  updateBaseUrlDisplay();
  state.mergerTracks = defaultMergerTracks();
  renderMergerTracks();
  renderMergerHistory();
  wireEvents();
  await Promise.allSettled([refreshQueue(), loadSettings()]);

  const tab = params.get("tab");
  if (tab === "queue" || tab === "merger" || tab === "settings") switchTab(tab);
  if (params.get("slug")) openAnime(params.get("slug"));
  else if (params.get("q")) { els.searchInput.value = params.get("q"); runSearch(params.get("q")); }
  else loadBrowse("popular");
}

init();
