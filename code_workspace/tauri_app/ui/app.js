(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const SOURCE_META = {
    mangadex: { badge: "MD", label: "MangaDex", rating: "SAFE", group: "global" },
    mangalivre: { badge: "ML", label: "MangaLivre .blog", rating: "MANGALIVRE", group: "pt" },
    manhastro: { badge: "MH", label: "Manhastro", rating: "MANHASTRO", group: "pt" },
    mangalivre_to: { badge: "ML2", label: "MangaLivre .to", rating: "MANGALIVRE.TO", group: "pt" },
    arthurscan: { badge: "AS", label: "ArthurScan", rating: "ARTHURSCAN", group: "pt" },
    weebcentral: { badge: "WC", label: "WeebCentral", rating: "WEEBCENTRAL", group: "en" },
    mangapill: { badge: "MP", label: "MangaPill", rating: "MANGAPILL", group: "en" },
    mangakatana: { badge: "MK", label: "MangaKatana", rating: "MANGAKATANA", group: "en" },
  };

  function getSourceMeta(src) {
    const key = String(src || "mangadex");
    return SOURCE_META[key] || {
      badge: key.slice(0, 3).toUpperCase(),
      label: key.toUpperCase(),
      rating: key.toUpperCase(),
      group: "global",
    };
  }

  function sourceGroupClass(src) {
    const g = getSourceMeta(src).group;
    if (g === "pt") return "src-pt";
    if (g === "en") return "src-en";
    return "src-global";
  }

  function inferSourceFromId(id) {
    const s = String(id || "").toLowerCase();
    if (s.includes("mangalivre.blog")) return "mangalivre";
    if (s.includes("mangalivre.to")) return "mangalivre_to";
    if (s.includes("arthurscan.xyz")) return "arthurscan";
    if (s.includes("manhastro.net") || s.includes("manhastro.com")) return "manhastro";
    if (s.includes("weebcentral.com")) return "weebcentral";
    if (s.includes("mangapill.com")) return "mangapill";
    if (s.includes("mangakatana.com")) return "mangakatana";
    return "mangadex";
  }

  const state = {
    view: "library",
    downloadDir: "",
    historyLatest: null,
    sources: [],
    catalogWorks: [],
    catalogFailedSources: [],
    catalogViewMode: localStorage.getItem("mshd_cat_view") === "list" ? "list" : "grid",
    catalogSourceFilter: "all",
    catalogQuickFilter: "",
    trendingWorks: [],
    trendingMode: "popular",
    trendingHidden: false,
    selectedWork: null,
    chapters: [],
    usedLang: "pt-br",
    selectedChapterIndices: new Set(),
    libraryEntries: [],
    activeLibraryWork: null,
    activeLibraryChapters: [],
    upscaleTargets: [],
    upscaleScanned: false,
    reader: {
      path: "",
      title: "",
      totalPages: 0,
      pageIndex: 0,
      siblings: [],
      siblingIdx: -1,
      mode: "single", // single | double_rtl | webtoon
      fitMode: "contain", // contain | width | original
      showThumbs: false,
      pendingNextChap: false,
      zoom: 1.0,
      panX: 0,
      panY: 0,
      isCompare: false,
    },
    fullscreen: false,
    taskRunning: false,
    lastUrlLogLen: 0,
    lastUpLogLen: 0,
  };

  function normalizeError(err) {
    if (err instanceof Error) return err;
    const msg = typeof err === "string" ? err : (err && err.message) ? err.message : String(err || "Erro inesperado.");
    return new Error(msg);
  }

  async function invokeTauri(cmd, args = {}) {
    try {
      return await window.__TAURI__.core.invoke(cmd, args);
    } catch (err) {
      throw normalizeError(err);
    }
  }

  async function api(url, options = {}) {
    if (window.__TAURI__ && window.__TAURI__.core) {
      const [path, qs] = url.split("?");
      const q = new URLSearchParams(qs || "");
      const body = options.body ? JSON.parse(options.body) : {};
      switch (path) {
        case "/api/state": return invokeTauri("api_state");
        case "/api/pick-folder": return invokeTauri("api_pick_folder", { initialDir: body.initial_dir || null });
        case "/api/pick-file": return invokeTauri("api_pick_file", { kind: body.kind || null });
        case "/api/open-explorer": return invokeTauri("api_open_explorer", { path: body.path });
        case "/api/settings/download-dir": return invokeTauri("api_set_download_dir", { path: body.path });
        case "/api/settings/reader": return invokeTauri("api_save_reader_prefs", { mode: body.mode, fitMode: body.fit_mode, zoom: body.zoom });
        case "/api/library/scan": return invokeTauri("api_library_scan", { root: q.get("root") || null });
        case "/api/library/chapters": return invokeTauri("api_library_chapters", { workPath: q.get("work_path") || "" });
        case "/api/library/generate-covers": return invokeTauri("api_library_generate_covers", { root: body.root || null, forceSearch: !!body.force_search });
        case "/api/library/set-cover": return invokeTauri("api_library_set_cover", { workPath: body.work_path, imagePath: body.image_path || null, coverUrl: body.cover_url || null });
        case "/api/organizer/preview": return invokeTauri("api_organizer_preview", { root: body.root || null, normalize: !!body.normalize, universal: !!body.universal, collectExports: !!body.collect_exports, cleanupTemp: !!body.cleanup_temp, cleanupOrig: !!body.cleanup_orig });
        case "/api/organizer/apply": return invokeTauri("api_organizer_apply", { root: body.root || null, normalize: !!body.normalize, universal: !!body.universal, collectExports: !!body.collect_exports, cleanupTemp: !!body.cleanup_temp, cleanupOrig: !!body.cleanup_orig });
        case "/api/search": return invokeTauri("api_search", { q: q.get("q") || "", source: q.get("source") || "mangadex", rating: q.get("rating") || "Todas Faixas" });
        case "/api/catalog/popular": return invokeTauri("api_catalog_popular", { source: q.get("source") || "mangadex", rating: q.get("rating") || "Todas Faixas", mode: q.get("mode") || "popular", refresh: q.get("refresh") === "1" });
        case "/api/chapters": return invokeTauri("api_chapters", { source: q.get("source") || "mangadex", id: q.get("id") || "", lang: q.get("lang") || "pt-br", title: q.get("title") || "" });
        case "/api/download/start": return invokeTauri("api_download_start", { payload: body });
        case "/api/download/cancel": return invokeTauri("api_download_cancel");
        case "/api/queue": return invokeTauri("api_queue_list");
        case "/api/queue/enqueue": return invokeTauri("api_queue_enqueue", { payload: body });
        case "/api/queue/remove": return invokeTauri("api_queue_remove", { id: body.id });
        case "/api/queue/move": return invokeTauri("api_queue_move", { id: body.id, delta: body.direction || 0 });
        case "/api/queue/clear": return invokeTauri("api_queue_clear", { all: !!body.all });
        case "/api/queue/process": return invokeTauri("api_queue_process");
        case "/api/sources/add": return invokeTauri("api_sources_add", { name: body.name, url: body.url, searchTpl: body.search_tpl || null });
        case "/api/sources/remove": return invokeTauri("api_sources_remove", { index: body.index });
        case "/api/url/download": return invokeTauri("api_url_download", { url: body.url, destDir: body.dest_dir || null });
        case "/api/upscale/discover": return invokeTauri("api_upscale_discover", { path: q.get("path") || body.path || "" });
        case "/api/upscale/start": return invokeTauri("api_upscale_start", { payload: body });
        case "/api/reader/open": return invokeTauri("api_reader_open", { path: body.path, pageIndex: body.page_index ?? null, resume: body.resume !== false });
        case "/api/reader/progress": return invokeTauri("api_reader_progress", { path: body.path, title: body.title, pageIndex: body.page_index, totalPages: body.total_pages });
        case "/api/reader/compare-pair": return invokeTauri("api_reader_compare_pair", { path: q.get("path") || "", index: parseInt(q.get("index") || "0", 10) });
        case "/api/favorites": return invokeTauri("api_favorites_list");
        case "/api/favorites/add": return invokeTauri("api_favorites_add", { id: body.id, title: body.title, source: body.source || null, coverUrl: body.cover_url || null, lastKnownChapter: body.last_known_chapter || null });
        case "/api/favorites/remove": return invokeTauri("api_favorites_remove", { id: body.id });
        case "/api/favorites/check": return invokeTauri("api_favorites_check");
        case "/api/favorites/download-new": return invokeTauri("api_favorites_download_new", { id: body.id });
      }
    }
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  function toast(msg, isError = false) {
    const text = (typeof msg === "string" ? msg : (msg && msg.message) ? msg.message : String(msg || "")).trim();
    if (!text) return;
    const el = document.createElement("div");
    el.className = `toast${isError ? " error" : ""}`;
    el.textContent = text;
    $("toastStack").appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // ==================== NAVIGATION ====================
  function navigateTo(view) {
    state.view = view;
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === view);
    });
    document.querySelectorAll(".view").forEach((sec) => {
      sec.classList.toggle("active", sec.id === `view-${view}`);
    });
    if (view === "favorites") loadFavorites();
    if (view === "catalog" && !state.trendingWorks.length) {
      loadTrendingCatalog(false);
    }
    if (view === "upscale" && !state.upscaleScanned) {
      state.upscaleScanned = true;
      loadUpscaleTargets();
    }
    if (view === "library" && state.downloadDir) {
      if (state.activeLibraryWork) openWorkChapters(state.activeLibraryWork, true);
      else scanLibrary();
    }
  }

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => navigateTo(btn.dataset.view));
  });

  // ==================== STATE POLLING ====================
  async function syncGlobalState(initial = false) {
    try {
      const snap = await api("/api/state");
      $("appVersion").textContent = `Workstation v${snap.version}`;
      state.downloadDir = snap.download_dir;
      state.historyLatest = snap.history_latest;
      state.sources = snap.sources || [];

      if (initial) {
        $("orgRootInput").value = snap.download_dir;
        $("dlDestInput").value = snap.download_dir;
        $("urlDestInput").value = snap.download_dir;
        $("upscalePathInput").value = snap.download_dir;
        const rp = snap.reader_prefs || {};
        if (rp.mode) state.reader.mode = rp.mode;
        if (rp.fit_mode) state.reader.fitMode = rp.fit_mode;
        if (typeof rp.zoom === "number") state.reader.zoom = rp.zoom;
        $("btnReaderMode").textContent = READER_MODE_LABELS[state.reader.mode] || "Página Única";
        $("readerFitSelect").value = state.reader.fitMode;
        $("lblReaderZoom").textContent = `${Math.round(state.reader.zoom * 100)}%`;
        renderSourcePills();
        scanLibrary();
      }

      $("btnEnqueue").textContent = `+ Fila (${snap.queue_count})`;
      const t = snap.task || {};
      state.taskRunning = !!t.running;
      $("sidebarStatus").textContent = t.status || "Pronto";
      $("sidebarProgress").style.width = `${Math.round((t.progress || 0) * 100)}%`;
      $("btnGlobalCancel").classList.toggle("hidden", !t.running);

      if (Array.isArray(t.url_logs) && t.url_logs.length !== state.lastUrlLogLen) {
        state.lastUrlLogLen = t.url_logs.length;
        const el = $("urlConsoleLog");
        el.textContent = t.url_logs.join("\n");
        el.scrollTop = el.scrollHeight;
      }
      if (Array.isArray(t.upscale_logs) && t.upscale_logs.length !== state.lastUpLogLen) {
        state.lastUpLogLen = t.upscale_logs.length;
        const el = $("upscaleConsoleLog");
        el.textContent = t.upscale_logs.join("\n");
        el.scrollTop = el.scrollHeight;
      }
      if (t.kind === "download" || t.kind === "queue") {
        $("lblDownloadStatus").textContent = t.status || "Pronto";
      } else if (t.kind === "upscale") {
        $("lblUpscaleStatus").textContent = t.status || "Aguardando comando.";
      }
    } catch {
      // Ignore transient poll errors
    }
  }

  $("btnGlobalCancel").addEventListener("click", async () => {
    await api("/api/download/cancel", { method: "POST", body: "{}" });
    toast("Cancelamento solicitado.");
  });

  // ==================== DESTINATION SYNC ====================
  async function pickNativeFolder(initial) {
    const res = await api("/api/pick-folder", {
      method: "POST",
      body: JSON.stringify({ initial_dir: initial || state.downloadDir }),
    });
    return res.path || "";
  }

  async function setDownloadDir(newPath, refreshLibrary = true) {
    if (!newPath) return;
    const res = await api("/api/settings/download-dir", {
      method: "POST",
      body: JSON.stringify({ path: newPath }),
    });
    state.downloadDir = res.download_dir;
    $("dlDestInput").value = res.download_dir;
    $("urlDestInput").value = res.download_dir;
    $("orgRootInput").value = res.download_dir;
    $("upscalePathInput").value = res.download_dir;
    if (state.selectedWork) {
      loadWorkChapters(state.selectedWork);
    }
    if (refreshLibrary) {
      scanLibrary();
    }
  }

  $("btnPickDlDest").addEventListener("click", async () => {
    const p = await pickNativeFolder($("dlDestInput").value);
    if (p) await setDownloadDir(p);
  });
  $("btnPickUrlDest").addEventListener("click", async () => {
    const p = await pickNativeFolder($("urlDestInput").value);
    if (p) await setDownloadDir(p);
  });
  $("dlDestInput").addEventListener("change", () => setDownloadDir($("dlDestInput").value.trim()));
  $("urlDestInput").addEventListener("change", () => setDownloadDir($("urlDestInput").value.trim()));

  // ==================== VIEW 1: LIBRARY COVER GRID & ORGANIZER ====================
  function setLibraryMode(mode) {
    const isGrid = mode === "grid";
    $("libGridPane").classList.toggle("hidden", !isGrid);
    $("libOrgPane").classList.toggle("hidden", isGrid);
    $("btnModeGrid").classList.toggle("active", isGrid);
    $("btnModeOrg").classList.toggle("active", !isGrid);
  }
  $("btnModeGrid").addEventListener("click", () => setLibraryMode("grid"));
  $("btnModeOrg").addEventListener("click", () => setLibraryMode("organizer"));

  $("btnPickOrgRoot").addEventListener("click", async () => {
    const p = await pickNativeFolder($("orgRootInput").value);
    if (p) {
      await setDownloadDir(p);
      toast(`Pasta principal definida: ${p}`);
    }
  });
  $("orgRootInput").addEventListener("change", async () => {
    const p = $("orgRootInput").value.trim();
    if (p && p !== state.downloadDir) {
      await setDownloadDir(p);
    }
  });
  $("orgRootInput").addEventListener("keydown", async (e) => {
    if (e.key === "Enter") {
      const p = $("orgRootInput").value.trim();
      if (p) await setDownloadDir(p);
    }
  });
  $("btnScanLibrary").addEventListener("click", async () => {
    const p = $("orgRootInput").value.trim();
    if (p && p !== state.downloadDir) {
      await setDownloadDir(p);
    } else {
      scanLibrary();
    }
  });

  async function scanLibrary() {
    const root = $("orgRootInput").value.trim() || state.downloadDir;
    $("lblLibrarySummary").textContent = "Escaneando biblioteca...";
    try {
      const data = await api(`/api/library/scan?root=${encodeURIComponent(root)}`);
      state.libraryEntries = data.entries || [];
      showWorksGrid();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function getReadStatus(item, isChapter = false) {
    const h = isChapter ? item.read_progress : item.history;
    if (!h) return "unread";
    const total = Math.max(1, h.total_pages || (isChapter ? item.pages_count : 1) || 1);
    return h.page_index >= total - 1 ? "done" : "reading";
  }

  function filterAndSortWorks(entries) {
    const q = ($("libSearchInput").value || "").trim().toLowerCase();
    const st = $("libStatusFilter").value || "all";
    const sortBy = $("libSortSelect").value || "name";
    const filtered = entries.filter((ent) => {
      if (q && !(ent.name || "").toLowerCase().includes(q)) return false;
      if (st !== "all" && getReadStatus(ent, false) !== st) return false;
      return true;
    });
    filtered.sort((a, b) => {
      if (sortBy === "recent") {
        const ta = (a.history && a.history.updated_at) || 0;
        const tb = (b.history && b.history.updated_at) || 0;
        if (tb !== ta) return tb - ta;
      } else if (sortBy === "chapters") {
        if ((b.chapters_count || 0) !== (a.chapters_count || 0)) {
          return (b.chapters_count || 0) - (a.chapters_count || 0);
        }
      } else if (sortBy === "size") {
        if ((b.size_mb || 0) !== (a.size_mb || 0)) {
          return (b.size_mb || 0) - (a.size_mb || 0);
        }
      }
      return (a.name || "").localeCompare(b.name || "");
    });
    return filtered;
  }

  function showWorksGrid() {
    state.activeLibraryWork = null;
    state.activeLibraryChapters = [];
    $("btnGridBack").classList.add("hidden");
    $("hdrWorkCover").classList.add("hidden");
    $("workActionsBar").classList.add("hidden");
    $("libSortSelect").classList.remove("hidden");

    const filtered = filterAndSortWorks(state.libraryEntries);
    const totalMb = state.libraryEntries.reduce((acc, e) => acc + (e.size_mb || 0), 0);
    const suffix = filtered.length !== state.libraryEntries.length
      ? ` · ${filtered.length} exibida(s)`
      : "";
    $("lblLibrarySummary").textContent = `Biblioteca: ${state.libraryEntries.length} obra(s) (${totalMb.toFixed(1)} MB)${suffix}`;

    const grid = $("coverGrid");
    grid.innerHTML = "";
    if (!filtered.length) {
      grid.innerHTML = `<div class="reader-empty">${state.libraryEntries.length ? "Nenhuma obra corresponde ao filtro." : "Nenhuma obra encontrada nesta pasta."}</div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    filtered.forEach((ent) => {
      const card = document.createElement("div");
      card.className = "cover-card";
      const thumbHtml = ent.thumb_url
        ? `<img src="${escapeHtml(ent.thumb_url)}" alt="${escapeHtml(ent.name)}" loading="lazy" />`
        : `<span>SEM CAPA</span>`;
      const h = ent.history;
      let progressHtml = "";
      let continueBtnHtml = "";
      if (h) {
        const pct = Math.min(100, Math.round(((h.page_index + 1) / Math.max(1, h.total_pages || 1)) * 100));
        const chapShort = h.title.length > 14 ? `${h.title.slice(0, 12)}…` : h.title;
        progressHtml = `
          <span class="cover-progress-pill" title="${escapeHtml(h.title)} · Pág ${h.page_index + 1}/${h.total_pages || "?"}">${escapeHtml(chapShort)} · Pág ${h.page_index + 1}</span>
          <div class="cover-progress-bar"><div class="cover-progress-fill" style="width:${pct}%"></div></div>
        `;
        continueBtnHtml = `<button class="btn btn-success btn-xs cover-continue-btn" type="button">▶ Continuar (Pág ${h.page_index + 1})</button>`;
      }
      card.innerHTML = `
        <div class="cover-thumb-wrap">${thumbHtml}${progressHtml}</div>
        <div class="cover-card-title" title="${escapeHtml(ent.name)}">${escapeHtml(ent.name)}</div>
        <div class="cover-card-sub">${ent.chapters_count} caps · ${ent.size_mb} MB</div>
        ${continueBtnHtml}
      `;
      const btnCont = card.querySelector(".cover-continue-btn");
      if (btnCont && h) {
        btnCont.addEventListener("click", (e) => {
          e.stopPropagation();
          openInReader(h.source_path, h.page_index || 0);
        });
      }
      card.addEventListener("click", () => {
        $("libSearchInput").value = "";
        $("libStatusFilter").value = "all";
        openWorkChapters(ent);
      });
      frag.appendChild(card);
    });
    grid.appendChild(frag);
  }

  $("btnGridBack").addEventListener("click", () => {
    $("libSearchInput").value = "";
    $("libStatusFilter").value = "all";
    scanLibrary();
  });

  function renderChaptersGrid() {
    const entry = state.activeLibraryWork;
    if (!entry) return;
    const chaps = state.activeLibraryChapters || [];
    const q = ($("libSearchInput").value || "").trim().toLowerCase();
    const st = $("libStatusFilter").value || "all";
    const filtered = chaps.filter((ch) => {
      if (q && !(ch.name || "").toLowerCase().includes(q)) return false;
      if (st !== "all" && getReadStatus(ch, true) !== st) return false;
      return true;
    });

    const histLabel = entry.history
      ? ` · Última lida: ${entry.history.title} (Pág ${entry.history.page_index + 1})`
      : "";
    $("lblLibrarySummary").textContent = `${entry.name} — ${filtered.length}/${chaps.length} capítulo(s) (${entry.size_mb} MB)${histLabel}`;

    const grid = $("coverGrid");
    grid.innerHTML = "";
    if (!filtered.length) {
      grid.innerHTML = `<div class="reader-empty">${chaps.length ? "Nenhum capítulo corresponde ao filtro." : "Nenhum capítulo com imagens, CBZ ou PDF encontrado."}</div>`;
      return;
    }

    const frag = document.createDocumentFragment();
    filtered.forEach((ch) => {
      const card = document.createElement("div");
      card.className = `cover-card${ch.is_last_read ? " last-read" : ""}`;
      const rp = ch.read_progress;
      let chapBadge = "";
      if (rp) {
        const total = Math.max(1, rp.total_pages || ch.pages_count || 1);
        const pct = Math.min(100, Math.round(((rp.page_index + 1) / total) * 100));
        const isDone = rp.page_index >= total - 1;
        const label = ch.is_last_read
          ? `Último · Pág ${rp.page_index + 1}/${total}`
          : (isDone ? `✓ Lido (${total})` : `Pág ${rp.page_index + 1}/${total}`);
        chapBadge = `
          <span class="cover-progress-pill${isDone && !ch.is_last_read ? " done" : ""}">${label}</span>
          <div class="cover-progress-bar"><div class="cover-progress-fill" style="width:${pct}%"></div></div>
        `;
      }
      card.innerHTML = `
        <div class="cover-thumb-wrap">
          <img src="${escapeHtml(ch.thumb_url)}" alt="${escapeHtml(ch.name)}" loading="lazy" />
          ${chapBadge}
        </div>
        <div class="cover-card-title" title="${escapeHtml(ch.name)}">${escapeHtml(ch.name)}</div>
        <div class="cover-card-sub${ch.is_hd ? " hd" : ""}">${escapeHtml(ch.badge_label)}</div>
      `;
      card.addEventListener("click", () => openInReader(ch.path, null, true));
      frag.appendChild(card);
    });
    grid.appendChild(frag);
  }

  function refreshCurrentLibraryView() {
    if (state.activeLibraryWork) renderChaptersGrid();
    else showWorksGrid();
  }
  $("libSearchInput").addEventListener("input", refreshCurrentLibraryView);
  $("libStatusFilter").addEventListener("change", refreshCurrentLibraryView);
  $("libSortSelect").addEventListener("change", refreshCurrentLibraryView);

  async function openWorkChapters(entry, silent = false) {
    state.activeLibraryWork = entry;
    $("btnGridBack").classList.remove("hidden");
    $("workActionsBar").classList.remove("hidden");
    $("libSortSelect").classList.add("hidden");
    if (entry.thumb_url) {
      $("hdrWorkCover").src = entry.thumb_url;
      $("hdrWorkCover").classList.remove("hidden");
    } else {
      $("hdrWorkCover").classList.add("hidden");
    }
    if (!silent) {
      $("lblLibrarySummary").textContent = `${entry.name} — carregando capítulos...`;
    }

    try {
      const data = await api(`/api/library/chapters?work_path=${encodeURIComponent(entry.path)}`);
      const chaps = data.chapters || [];
      if (data.work_history) {
        entry.history = data.work_history;
      }
      state.activeLibraryChapters = chaps;
      renderChaptersGrid();
    } catch (err) {
      toast(err.message, true);
    }
  }

  $("btnGenCovers").addEventListener("click", async () => {
    const btn = $("btnGenCovers");
    const prev = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Buscando Capas...";
    try {
      const res = await api("/api/library/generate-covers", {
        method: "POST",
        body: JSON.stringify({ root: $("orgRootInput").value.trim(), force_search: true }),
      });
      toast(`${res.created} capa(s) atualizada(s)!`);
      if (state.activeLibraryWork) {
        const refreshed = await api(`/api/library/scan?root=${encodeURIComponent($("orgRootInput").value.trim() || state.downloadDir)}`);
        state.libraryEntries = refreshed.entries || [];
        const match = state.libraryEntries.find((e) => e.path === state.activeLibraryWork.path);
        if (match) {
          openWorkChapters(match);
        } else {
          showWorksGrid();
        }
      } else {
        scanLibrary();
      }
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = prev;
    }
  });

  $("btnWorkContinue").addEventListener("click", () => {
    const ent = state.activeLibraryWork;
    if (!ent) return;
    if (ent.history) {
      openInReader(ent.history.source_path, ent.history.page_index || 0);
    } else if (state.activeLibraryChapters.length) {
      openInReader(state.activeLibraryChapters[0].path, 0);
    } else if (ent.sample_reader_path) {
      openInReader(ent.sample_reader_path, 0);
    }
  });

  $("btnWorkUpscale").addEventListener("click", () => {
    if (!state.activeLibraryWork) return;
    $("upscalePathInput").value = state.activeLibraryWork.path;
    state.upscaleScanned = true;
    navigateTo("upscale");
    loadUpscaleTargets();
  });

  $("btnWorkExplorer").addEventListener("click", () => {
    if (!state.activeLibraryWork) return;
    api("/api/open-explorer", {
      method: "POST",
      body: JSON.stringify({ path: state.activeLibraryWork.path }),
    });
  });

  $("btnWorkSetCover").addEventListener("click", () => {
    if (!state.activeLibraryWork) return;
    $("covFileInput").value = "";
    $("covUrlInput").value = "";
    $("coverModal").classList.remove("hidden");
  });
  $("btnCloseCoverModal").addEventListener("click", () => $("coverModal").classList.add("hidden"));
  $("btnPickCoverFile").addEventListener("click", async () => {
    const res = await api("/api/pick-file", { method: "POST", body: JSON.stringify({ kind: "image" }) });
    if (res.path) $("covFileInput").value = res.path;
  });
  $("btnSaveCustomCover").addEventListener("click", async () => {
    const work = state.activeLibraryWork;
    if (!work) return;
    const image_path = $("covFileInput").value.trim();
    const cover_url = $("covUrlInput").value.trim();
    if (!image_path && !cover_url) {
      toast("Selecione um arquivo ou informe uma URL de imagem.", true);
      return;
    }
    const btn = $("btnSaveCustomCover");
    btn.disabled = true;
    try {
      await api("/api/library/set-cover", {
        method: "POST",
        body: JSON.stringify({ work_path: work.path, image_path, cover_url }),
      });
      $("coverModal").classList.add("hidden");
      toast("Capa da obra atualizada!");
      const refreshed = await api(`/api/library/scan?root=${encodeURIComponent($("orgRootInput").value.trim() || state.downloadDir)}`);
      state.libraryEntries = refreshed.entries || [];
      const match = state.libraryEntries.find((e) => e.path === work.path);
      if (match) await openWorkChapters(match, true);
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  // Organizer Dry-Run & Apply
  function getOrganizerPayload() {
    return {
      root: $("orgRootInput").value.trim(),
      normalize: $("chkOrgNorm").checked,
      universal: $("chkOrgUniv").checked,
      collect_exports: $("chkOrgCollect").checked,
      cleanup_temp: $("chkOrgTemp").checked,
      cleanup_orig: $("chkOrgOrig").checked,
    };
  }

  $("btnOrgPreview").addEventListener("click", async () => {
    try {
      const res = await api("/api/organizer/preview", {
        method: "POST",
        body: JSON.stringify(getOrganizerPayload()),
      });
      if (!res.count) {
        $("orgPreviewLog").textContent = "Tudo organizado! Nenhuma alteração necessária.";
        $("btnOrgApply").disabled = true;
        return;
      }
      const lines = [
        `[PREVIEW] ${res.count} ação(ões) | Espaço a liberar: ${res.reclaim_mb} MB\n`,
        ...res.actions.map((a, i) => `${String(i + 1).padStart(2, "0")}. ${a.description}`),
      ];
      $("orgPreviewLog").textContent = lines.join("\n");
      $("btnOrgApply").disabled = false;
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("btnOrgApply").addEventListener("click", async () => {
    if (!confirm("Aplicar todas as alterações listadas na prévia?")) return;
    try {
      const res = await api("/api/organizer/apply", {
        method: "POST",
        body: JSON.stringify(getOrganizerPayload()),
      });
      $("btnOrgApply").disabled = true;
      $("orgPreviewLog").textContent += `\n\n[CONCLUÍDO] ${res.applied} alteração(ões) aplicada(s).`;
      if (res.errors && res.errors.length) {
        $("orgPreviewLog").textContent += `\n[ERROS]\n${res.errors.join("\n")}`;
      }
      toast(`${res.applied} alteração(ões) aplicada(s)!`);
      scanLibrary();
    } catch (err) {
      toast(err.message, true);
    }
  });

  // ==================== VIEW 2: CATALOG & QUEUE ====================
  function coverProxyUrl(work) {
    return `http://manga.localhost/cover-proxy?url=${encodeURIComponent(work.cover_url)}&id=${encodeURIComponent(work.id)}`;
  }

  function setTrendingCollapsed(collapsed) {
    state.trendingHidden = !!collapsed;
    $("trendingStrip").classList.toggle("hidden", state.trendingHidden);
    $("catalogTrendingCard").classList.toggle("collapsed", state.trendingHidden);
    $("btnToggleTrending").textContent = state.trendingHidden ? "Mostrar" : "Ocultar";
  }

  function updateRatingSelectVisibility() {
    const src = $("searchSourceSelect").value;
    const show = src === "mangadex" || src === "all_ptbr" || src === "all_sources";
    $("searchRatingSelect").classList.toggle("hidden", !show);
  }

  function syncCatalogViewToggle() {
    const isGrid = state.catalogViewMode !== "list";
    $("btnCatViewGrid").classList.toggle("active", isGrid);
    $("btnCatViewList").classList.toggle("active", !isGrid);
  }

  function renderCatalogSkeleton() {
    const area = $("catalogResultsArea");
    const isGrid = state.catalogViewMode !== "list";
    const items = Array.from({ length: 8 }, () =>
      isGrid ? `<div class="cat-skeleton-card"></div>` : `<div class="cat-skeleton-row"></div>`
    ).join("");
    area.innerHTML = `<div class="${isGrid ? "cat-grid" : "cat-list"}">${items}</div>`;
  }

  async function searchCatalog() {
    const q = $("searchQueryInput").value.trim();
    if (!q) {
      toast("Digite o nome de um mangá ou cole uma URL.", true);
      return;
    }
    $("btnSearchCatalog").disabled = true;
    setTrendingCollapsed(true);
    state.catalogSourceFilter = "all";
    state.catalogQuickFilter = "";
    state.catalogFailedSources = [];
    $("catResultFilterInput").value = "";
    $("catalogSourceChips").classList.add("hidden");
    $("lblDownloadStatus").textContent = `Buscando '${q}'...`;
    renderCatalogSkeleton();
    try {
      const params = new URLSearchParams({
        q,
        source: $("searchSourceSelect").value,
        rating: $("searchRatingSelect").value,
      });
      const res = await api(`/api/search?${params.toString()}`);
      state.catalogWorks = res.results || [];
      state.catalogFailedSources = res.failed_sources || [];
      renderCatalogSourceChips();
      renderCatalogWorks();
    } catch (err) {
      $("catalogResultsArea").innerHTML = `<div class="cat-empty-state">Falha na busca: ${escapeHtml(err.message)}</div>`;
      toast(err.message, true);
    } finally {
      $("btnSearchCatalog").disabled = false;
    }
  }

  async function loadTrendingCatalog(applyToTable = false, refresh = false) {
    const strip = $("trendingStrip");
    if (applyToTable) {
      setTrendingCollapsed(false);
      state.catalogSourceFilter = "all";
    }
    if (!state.trendingWorks.length || refresh) {
      strip.innerHTML = `<span class="field-label">Carregando sugestões mais lidas...</span>`;
    }
    try {
      const params = new URLSearchParams({
        source: $("searchSourceSelect").value,
        rating: $("searchRatingSelect").value,
        mode: state.trendingMode,
        refresh: refresh ? "1" : "0",
      });
      const res = await api(`/api/catalog/popular?${params.toString()}`);
      state.trendingWorks = res.results || [];
      renderTrendingStrip();
      if (applyToTable || !state.catalogWorks.length) {
        state.catalogWorks = state.trendingWorks.slice();
        state.catalogFailedSources = [];
        renderCatalogSourceChips();
        renderCatalogWorks();
      }
    } catch (err) {
      strip.innerHTML = `<span class="field-label">Não foi possível carregar os mais lidos.</span>`;
      if (applyToTable) toast(err.message, true);
    }
  }

  function renderTrendingStrip() {
    const strip = $("trendingStrip");
    strip.innerHTML = "";
    if (!state.trendingWorks.length) {
      strip.innerHTML = `<span class="field-label">Nenhuma sugestão disponível.</span>`;
      return;
    }
    const frag = document.createDocumentFragment();
    state.trendingWorks.forEach((w, idx) => {
      const item = document.createElement("div");
      const meta = getSourceMeta(w.source);
      item.className = `trend-item${state.selectedWork && state.selectedWork.id === w.id && state.selectedWork.source === w.source ? " selected" : ""}`;
      const covHtml = w.cover_url
        ? `<img src="${coverProxyUrl(w)}" alt="${escapeHtml(w.title)}" loading="lazy" />`
        : `<span>CAPA</span>`;
      item.innerHTML = `
        <div class="trend-thumb">
          ${covHtml}
          <span class="trend-rank">#${idx + 1}</span>
          <span class="trend-src ${sourceGroupClass(w.source)}">${escapeHtml(meta.badge)}</span>
        </div>
        <div class="trend-title" title="${escapeHtml(w.title)}">${escapeHtml(w.title)}</div>
      `;
      const img = item.querySelector("img");
      if (img) {
        img.onerror = () => {
          const thumb = item.querySelector(".trend-thumb");
          img.remove();
          const ph = document.createElement("span");
          ph.textContent = "CAPA";
          thumb.prepend(ph);
        };
      }
      item.addEventListener("click", () => {
        if (!state.catalogWorks.some((c) => c.id === w.id && c.source === w.source)) {
          state.catalogWorks = state.trendingWorks.slice();
          renderCatalogSourceChips();
        }
        loadWorkChapters(w);
        renderCatalogWorks();
        renderTrendingStrip();
      });
      frag.appendChild(item);
    });
    strip.appendChild(frag);
  }

  $("btnPopularCatalog").addEventListener("click", () => loadTrendingCatalog(true, false));
  $("btnRefreshTrending").addEventListener("click", () => loadTrendingCatalog(false, true));
  $("btnToggleTrending").addEventListener("click", () => setTrendingCollapsed(!state.trendingHidden));
  $("btnTrendPop").addEventListener("click", () => {
    state.trendingMode = "popular";
    $("btnTrendPop").classList.add("active");
    $("btnTrendRecent").classList.remove("active");
    loadTrendingCatalog(!$("searchQueryInput").value.trim(), false);
  });
  $("btnTrendRecent").addEventListener("click", () => {
    state.trendingMode = "recent";
    $("btnTrendRecent").classList.add("active");
    $("btnTrendPop").classList.remove("active");
    loadTrendingCatalog(!$("searchQueryInput").value.trim(), false);
  });
  $("searchSourceSelect").addEventListener("change", () => {
    updateRatingSelectVisibility();
    loadTrendingCatalog(!$("searchQueryInput").value.trim(), false);
  });

  $("btnSearchCatalog").addEventListener("click", searchCatalog);
  $("searchQueryInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") searchCatalog();
  });
  $("searchQueryInput").addEventListener("input", () => {
    $("btnClearSearch").classList.toggle("hidden", !$("searchQueryInput").value.trim());
  });
  $("btnClearSearch").addEventListener("click", () => {
    $("searchQueryInput").value = "";
    $("btnClearSearch").classList.add("hidden");
    $("searchQueryInput").focus();
  });
  $("chkOnlyOriginals").addEventListener("change", () => {
    renderCatalogSourceChips();
    renderCatalogWorks();
  });
  $("catResultFilterInput").addEventListener("input", (e) => {
    state.catalogQuickFilter = e.target.value.trim().toLowerCase();
    renderCatalogWorks();
  });
  $("btnCatViewGrid").addEventListener("click", () => {
    state.catalogViewMode = "grid";
    localStorage.setItem("mshd_cat_view", "grid");
    syncCatalogViewToggle();
    renderCatalogWorks();
  });
  $("btnCatViewList").addEventListener("click", () => {
    state.catalogViewMode = "list";
    localStorage.setItem("mshd_cat_view", "list");
    syncCatalogViewToggle();
    renderCatalogWorks();
  });

  function renderCatalogSourceChips() {
    const wrap = $("catalogSourceChips");
    const onlyOrig = $("chkOnlyOriginals").checked;
    const base = onlyOrig
      ? state.catalogWorks.filter((w) => w.is_original !== false)
      : state.catalogWorks;

    const counts = new Map();
    base.forEach((w) => {
      const s = w.source || "mangadex";
      counts.set(s, (counts.get(s) || 0) + 1);
    });

    if (counts.size <= 1) {
      state.catalogSourceFilter = "all";
      wrap.innerHTML = "";
      wrap.classList.add("hidden");
      return;
    }
    if (state.catalogSourceFilter !== "all" && !counts.has(state.catalogSourceFilter)) {
      state.catalogSourceFilter = "all";
    }

    wrap.innerHTML = "";
    const makeChip = (key, label, cnt) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `cat-chip${state.catalogSourceFilter === key ? " active" : ""}`;
      btn.innerHTML = `<span>${escapeHtml(label)}</span><span class="chip-count">(${cnt})</span>`;
      btn.addEventListener("click", () => {
        state.catalogSourceFilter = key;
        renderCatalogSourceChips();
        renderCatalogWorks();
      });
      return btn;
    };

    wrap.appendChild(makeChip("all", "Todas", base.length));
    for (const [src, cnt] of counts.entries()) {
      const meta = getSourceMeta(src);
      wrap.appendChild(makeChip(src, meta.label, cnt));
    }
    wrap.classList.remove("hidden");
  }

  function renderCatalogWorks() {
    const onlyOrig = $("chkOnlyOriginals").checked;
    const quick = state.catalogQuickFilter;
    const srcFilter = state.catalogSourceFilter;

    const base = onlyOrig
      ? state.catalogWorks.filter((w) => w.is_original !== false)
      : state.catalogWorks;
    const visible = base.filter((w) => {
      if (srcFilter !== "all" && (w.source || "mangadex") !== srcFilter) return false;
      if (quick) {
        const hay = `${w.title || ""} ${getSourceMeta(w.source).label}`.toLowerCase();
        if (!hay.includes(quick)) return false;
      }
      return true;
    });
    const origCount = state.catalogWorks.filter((w) => w.is_original !== false).length;

    $("lblCatalogCount").textContent = `Resultados (${visible.length} / ${origCount} originais)`;
    const failNote = state.catalogFailedSources.length
      ? ` · ${state.catalogFailedSources.length} fonte(s) sem resposta (${state.catalogFailedSources.join(", ")})`
      : "";
    $("lblDownloadStatus").textContent = visible.length
      ? `${visible.length} obra(s) exibida(s). Clique para carregar capítulos.${failNote}`
      : `Nenhum resultado encontrado.${failNote}`;

    const area = $("catalogResultsArea");
    area.innerHTML = "";
    if (!visible.length) {
      area.innerHTML = `<div class="cat-empty-state">Nenhuma obra corresponde aos filtros atuais.</div>`;
      return;
    }

    const isGrid = state.catalogViewMode !== "list";
    const container = document.createElement("div");
    container.className = isGrid ? "cat-grid" : "cat-list";
    const frag = document.createDocumentFragment();

    visible.forEach((w) => {
      const meta = getSourceMeta(w.source);
      const grpCls = sourceGroupClass(w.source);
      const isSelected = state.selectedWork && state.selectedWork.id === w.id && state.selectedWork.source === w.source;
      const el = document.createElement("div");
      el.className = `${isGrid ? "cat-card" : "cat-list-row"}${w.is_original === false ? " deriv" : ""}${isSelected ? " selected" : ""}`;

      const covHtml = w.cover_url
        ? `<img src="${coverProxyUrl(w)}" alt="${escapeHtml(w.title)}" loading="lazy" />`
        : `<span>CAPA</span>`;
      const typePill = w.is_original === false
        ? `<span class="cat-type-badge">${escapeHtml(w.work_type || "Derivado")}</span>`
        : "";
      const yearText = w.year && w.year !== "-" && w.year !== "N/A" ? w.year : "";
      const statusText = w.status && w.status !== "N/A" ? w.status : "Online";

      if (isGrid) {
        el.innerHTML = `
          <div class="cat-thumb">
            ${covHtml}
            <span class="cat-src-badge ${grpCls}" title="${escapeHtml(meta.label)}">${escapeHtml(meta.badge)}</span>
            ${typePill}
          </div>
          <div class="cat-card-title" title="${escapeHtml(w.title)}">${escapeHtml(w.title)}</div>
          <div class="cat-card-meta">
            <span>${escapeHtml(statusText)}</span>
            <span>${escapeHtml(yearText || meta.label)}</span>
          </div>
        `;
      } else {
        el.innerHTML = `
          <div class="cat-list-thumb">${covHtml}</div>
          <div class="cat-list-body">
            <div class="cat-list-head">
              <span class="src-tag ${grpCls}">${escapeHtml(meta.badge)}</span>
              <span class="cat-list-title" title="${escapeHtml(w.title)}">${escapeHtml(w.title)}</span>
            </div>
            <p class="cat-list-desc">${escapeHtml(w.desc || "Sem sinopse.")}</p>
          </div>
          <div class="cat-list-aside">
            <span>${escapeHtml(statusText)}</span>
            <span>${escapeHtml(yearText || (w.work_type || "Original"))}</span>
          </div>
        `;
      }

      const img = el.querySelector("img");
      if (img) {
        img.onerror = () => {
          const thumb = img.parentElement;
          img.remove();
          const ph = document.createElement("span");
          ph.textContent = "CAPA";
          thumb.prepend(ph);
        };
      }

      el.addEventListener("click", () => {
        container.querySelectorAll(".selected").forEach((node) => node.classList.remove("selected"));
        el.classList.add("selected");
        loadWorkChapters(w);
      });
      frag.appendChild(el);
    });

    container.appendChild(frag);
    area.appendChild(container);
  }

  async function loadWorkChapters(work, selectLatest = false) {
    state.selectedWork = work;
    state.selectedChapterIndices.clear();
    const meta = getSourceMeta(work.source);
    $("catWorkTitle").textContent = work.title;
    $("catSourceBadge").textContent = meta.label;
    $("catSourceBadge").className = `src-tag ${sourceGroupClass(work.source)}`;
    $("catLangBadge").classList.add("hidden");

    const pills = [work.work_type || "Original", work.status || "Online"];
    if (work.year && work.year !== "-" && work.year !== "N/A") pills.push(work.year);
    if (work.rating && work.rating !== meta.rating) pills.push(work.rating);
    const pillsWrap = $("catWorkMetaPills");
    pillsWrap.innerHTML = pills.map((p) => `<span class="meta-pill">${escapeHtml(p)}</span>`).join("");
    pillsWrap.classList.remove("hidden");

    $("catWorkDesc").textContent = work.desc || "Carregando capítulos...";

    if (work.cover_url) {
      $("catCoverImg").src = coverProxyUrl(work);
      $("catCoverImg").classList.remove("hidden");
      $("catCoverPlaceholder").classList.add("hidden");
    } else {
      $("catCoverImg").classList.add("hidden");
      $("catCoverPlaceholder").classList.remove("hidden");
    }

    $("catalogChaptersBody").innerHTML = `<tr><td colspan="5">Carregando capítulos...</td></tr>`;
    try {
      const params = new URLSearchParams({
        source: work.source || "mangadex",
        id: work.id,
        lang: $("searchLangSelect").value,
        title: work.title,
      });
      const res = await api(`/api/chapters?${params.toString()}`);
      state.chapters = res.chapters || [];
      state.usedLang = res.used_lang || "pt-br";

      const badge = $("catLangBadge");
      badge.textContent = `${state.usedLang.toUpperCase()}${res.is_fallback ? " (Fallback)" : ""}`;
      badge.classList.toggle("fallback", !!res.is_fallback);
      badge.classList.remove("hidden");
      const extCount = state.chapters.filter((c) => !!(c.external_url && c.external_url.trim())).length;
      const dlCount = state.chapters.length - extCount;
      $("catWorkTitle").textContent = `${work.title} (${state.chapters.length} caps)`;
      if (extCount > 0) {
        $("lblDownloadStatus").textContent = `${state.chapters.length} capítulos (${dlCount} baixáveis, ${extCount} externos).`;
      }

      if (selectLatest && state.chapters.length) {
        for (let i = state.chapters.length - 1; i >= 0; i--) {
          if (!state.chapters[i].external_url) {
            state.selectedChapterIndices.add(i);
            break;
          }
        }
      }
      renderCatalogChapters();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function renderCatalogChapters() {
    const tbody = $("catalogChaptersBody");
    tbody.innerHTML = "";
    if (!state.chapters.length) {
      tbody.innerHTML = `<tr><td colspan="5">Nenhum capítulo disponível.</td></tr>`;
      $("lblSelectedChaps").textContent = "0 selecionados";
      return;
    }

    const frag = document.createDocumentFragment();
    state.chapters.forEach((ch, idx) => {
      const tr = document.createElement("tr");
      const extUrl = (ch.external_url || "").trim();
      const isExternal = !!extUrl;
      const checked = !isExternal && state.selectedChapterIndices.has(idx);
      if (checked) tr.classList.add("selected");
      if (isExternal) tr.classList.add("chap-external");
      const vol = ch.volume && ch.volume !== "none" ? `Vol. ${ch.volume}` : "Avulso";
      let statusCell = ch.local ? '<span class="text-green">Baixado</span>' : "—";
      if (isExternal) {
        let host = "link externo";
        try {
          if (extUrl.startsWith("http")) host = new URL(extUrl).hostname.replace(/^www\./, "");
        } catch {}
        statusCell = `<span class="badge fallback" title="Hospedado externamente (${escapeHtml(host)})">Externo</span>`;
      }
      tr.innerHTML = `
        <td><input type="checkbox" ${checked ? "checked" : ""} ${isExternal ? "disabled" : ""} /></td>
        <td>Capítulo ${escapeHtml(ch.chapter)}</td>
        <td>${escapeHtml(vol)}</td>
        <td>${escapeHtml((ch.lang || state.usedLang).toUpperCase())}</td>
        <td>${statusCell}</td>
      `;
      const cb = tr.querySelector("input");
      const toggle = (forceVal) => {
        if (isExternal) return;
        const next = forceVal !== undefined ? forceVal : !state.selectedChapterIndices.has(idx);
        if (next) state.selectedChapterIndices.add(idx);
        else state.selectedChapterIndices.delete(idx);
        cb.checked = next;
        tr.classList.toggle("selected", next);
        $("lblSelectedChaps").textContent = `${state.selectedChapterIndices.size} selecionados`;
      };
      cb.addEventListener("click", (e) => {
        e.stopPropagation();
        toggle(cb.checked);
      });
      tr.addEventListener("click", () => toggle());
      frag.appendChild(tr);
    });
    tbody.appendChild(frag);
    $("lblSelectedChaps").textContent = `${state.selectedChapterIndices.size} selecionados`;
  }

  $("btnChapAll").addEventListener("click", () => {
    state.selectedChapterIndices.clear();
    state.chapters.forEach((ch, idx) => {
      if (!(ch.external_url && ch.external_url.trim())) state.selectedChapterIndices.add(idx);
    });
    renderCatalogChapters();
  });
  $("btnChapNone").addEventListener("click", () => {
    state.selectedChapterIndices.clear();
    renderCatalogChapters();
  });
  $("btnChapFilter").addEventListener("click", () => {
    const raw = $("chapRangeInput").value.trim();
    if (!raw) return;
    const targets = new Set();
    raw.split(",").forEach((part) => {
      const p = part.trim();
      if (p.includes("-")) {
        const [a, b] = p.split("-").map((x) => parseInt(x, 10));
        if (!isNaN(a) && !isNaN(b)) {
          for (let n = a; n <= b; n++) targets.add(String(n));
        }
      } else if (p) {
        targets.add(p);
      }
    });
    state.selectedChapterIndices.clear();
    state.chapters.forEach((ch, idx) => {
      if (!(ch.external_url && ch.external_url.trim()) && targets.has(String(ch.chapter))) {
        state.selectedChapterIndices.add(idx);
      }
    });
    renderCatalogChapters();
  });

  function getSelectedChapters() {
    return Array.from(state.selectedChapterIndices)
      .sort((a, b) => a - b)
      .map((idx) => state.chapters[idx])
      .filter(Boolean);
  }

  function getDownloadPayload() {
    return {
      title: state.selectedWork.title,
      manga_id: state.selectedWork.id,
      cover_url: state.selectedWork.cover_url || "",
      source: state.selectedWork.source || "mangadex",
      lang: state.usedLang,
      chapters: getSelectedChapters(),
      dest_dir: $("dlDestInput").value.trim(),
      auto_upscale: $("chkDlUpscale").checked,
      auto_cbz: $("chkDlCbz").checked,
      auto_cbz_dupla: $("chkDlCbz2").checked,
      auto_pdf: $("chkDlPdf").checked,
      skip_existing: $("chkDlSkip").checked,
      delete_original: $("chkDlDelOrig").checked,
    };
  }

  $("btnDownloadNow").addEventListener("click", async () => {
    const sel = getSelectedChapters();
    if (!state.selectedWork || !sel.length) {
      toast("Selecione pelo menos um capítulo.", true);
      return;
    }
    try {
      await api("/api/download/start", { method: "POST", body: JSON.stringify(getDownloadPayload()) });
      toast(`Download de ${sel.length} capítulo(s) iniciado.`);
      syncGlobalState();
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("btnEnqueue").addEventListener("click", async () => {
    const sel = getSelectedChapters();
    if (!state.selectedWork || !sel.length) {
      toast("Selecione capítulos para adicionar à fila.", true);
      return;
    }
    try {
      const res = await api("/api/queue/enqueue", { method: "POST", body: JSON.stringify(getDownloadPayload()) });
      $("btnEnqueue").textContent = `+ Fila (${res.queue_count})`;
      toast(`${res.added} capítulo(s) adicionado(s) à fila.`);
    } catch (err) {
      toast(err.message, true);
    }
  });

  async function processQueue() {
    try {
      await api("/api/queue/process", { method: "POST", body: "{}" });
      toast("Processando fila de downloads.");
      syncGlobalState();
    } catch (err) {
      toast(err.message, true);
    }
  }
  $("btnProcessQueue").addEventListener("click", processQueue);
  $("btnModalRunQueue").addEventListener("click", () => {
    $("queueModal").classList.add("hidden");
    processQueue();
  });

  async function refreshQueueModal() {
    const res = await api("/api/queue");
    const tbody = $("queueTableBody");
    tbody.innerHTML = "";
    (res.items || []).forEach((it) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(it.title)}</td>
        <td>Cap. ${escapeHtml(it.chapter || "-")}</td>
        <td>${escapeHtml(it.source || "mangadex")}</td>
        <td>${escapeHtml(it.status)}</td>
        <td>
          <button class="btn btn-secondary btn-xs q-up">↑</button>
          <button class="btn btn-secondary btn-xs q-dn">↓</button>
          <button class="btn btn-danger btn-xs q-rm">✕</button>
        </td>
      `;
      tr.querySelector(".q-up").addEventListener("click", async () => {
        await api("/api/queue/move", { method: "POST", body: JSON.stringify({ id: it.id, direction: -1 }) });
        refreshQueueModal();
      });
      tr.querySelector(".q-dn").addEventListener("click", async () => {
        await api("/api/queue/move", { method: "POST", body: JSON.stringify({ id: it.id, direction: 1 }) });
        refreshQueueModal();
      });
      tr.querySelector(".q-rm").addEventListener("click", async () => {
        await api("/api/queue/remove", { method: "POST", body: JSON.stringify({ id: it.id }) });
        refreshQueueModal();
        syncGlobalState();
      });
      tbody.appendChild(tr);
    });
  }

  $("btnViewQueue").addEventListener("click", async () => {
    await refreshQueueModal();
    $("queueModal").classList.remove("hidden");
  });
  $("btnCloseQueueModal").addEventListener("click", () => $("queueModal").classList.add("hidden"));
  $("btnClearQueue").addEventListener("click", async () => {
    await api("/api/queue/clear", { method: "POST", body: "{}" });
    refreshQueueModal();
    syncGlobalState();
  });

  $("btnFavoriteCurrent").addEventListener("click", async () => {
    if (!state.selectedWork) {
      toast("Selecione uma obra primeiro.", true);
      return;
    }
    const lastCh = state.chapters.length ? state.chapters[state.chapters.length - 1].chapter : "?";
    await api("/api/favorites/add", {
      method: "POST",
      body: JSON.stringify({
        id: state.selectedWork.id,
        title: state.selectedWork.title,
        source: state.selectedWork.source || "mangadex",
        cover_url: state.selectedWork.cover_url || "",
        last_known_chapter: lastCh,
      }),
    });
    toast(`'${state.selectedWork.title}' favoritado!`);
  });

  // ==================== VIEW 3: URL & SOURCES ====================
  function renderSourcePills() {
    const wrap = $("sourcesPillList");
    wrap.innerHTML = "";
    state.sources.forEach((src, idx) => {
      const pill = document.createElement("div");
      pill.className = "source-pill";
      pill.innerHTML = `
        <button type="button" class="pill-open">${escapeHtml(src.name)}</button>
        <button type="button" class="pill-del" title="Remover">✕</button>
      `;
      pill.querySelector(".pill-open").addEventListener("click", () => {
        const q = $("searchQueryInput").value.trim();
        const url = q && src.search_tpl ? src.search_tpl.replace("{q}", encodeURIComponent(q)) : src.url;
        window.open(url, "_blank");
      });
      pill.querySelector(".pill-del").addEventListener("click", async () => {
        const res = await api("/api/sources/remove", { method: "POST", body: JSON.stringify({ index: idx }) });
        state.sources = res.sources || [];
        renderSourcePills();
      });
      wrap.appendChild(pill);
    });
  }

  $("btnAddSource").addEventListener("click", () => $("sourceModal").classList.remove("hidden"));
  $("btnCloseSourceModal").addEventListener("click", () => $("sourceModal").classList.add("hidden"));
  $("btnSaveSource").addEventListener("click", async () => {
    const name = $("srcNameInput").value.trim();
    const url = $("srcUrlInput").value.trim();
    const search_tpl = $("srcTplInput").value.trim() || url;
    if (!name || !url) {
      toast("Informe nome e URL.", true);
      return;
    }
    const res = await api("/api/sources/add", { method: "POST", body: JSON.stringify({ name, url, search_tpl }) });
    state.sources = res.sources || [];
    renderSourcePills();
    $("sourceModal").classList.add("hidden");
  });

  $("btnDownloadUrl").addEventListener("click", async () => {
    const url = $("urlDirectInput").value.trim();
    if (!url) {
      toast("Cole uma URL para baixar.", true);
      return;
    }
    try {
      await api("/api/url/download", {
        method: "POST",
        body: JSON.stringify({
          url,
          dest_dir: $("urlDestInput").value.trim(),
          auto_upscale: $("chkUrlUpscale").checked,
          auto_cbz: $("chkUrlCbz").checked,
          auto_cbz_dupla: $("chkUrlCbz2").checked,
          auto_pdf: $("chkUrlPdf").checked,
        }),
      });
      toast("Download por link iniciado.");
      syncGlobalState();
    } catch (err) {
      toast(err.message, true);
    }
  });

  // ==================== VIEW 4: AI UPSCALER ====================
  function updateUpscaleSelectedLabels() {
    const total = state.upscaleTargets.length;
    const sel = state.upscaleTargets.filter((t) => t.checked).length;
    $("lblUpSelected").textContent = `${sel} / ${total} selecionado(s)`;
    const suffix = sel > 0 ? ` (${sel})` : "";
    $("btnStartUpscale").textContent = `Remasterizar HD${suffix}`;
    $("btnConvertOnly").textContent = `Apenas CBZ / PDF${suffix}`;
  }

  function renderUpscaleTargetList() {
    const q = ($("upFilterInput").value || "").trim().toLowerCase();
    const listEl = $("upscaleTargetList");
    listEl.innerHTML = "";
    const filtered = state.upscaleTargets.filter((t) => !q || t.work.toLowerCase().includes(q) || t.name.toLowerCase().includes(q));
    if (!filtered.length) {
      listEl.innerHTML = `<div class="reader-empty" style="padding:16px;">${state.upscaleTargets.length ? "Nenhum capítulo corresponde ao filtro." : "Nenhum capítulo encontrado nesta pasta."}</div>`;
      updateUpscaleSelectedLabels();
      return;
    }
    const frag = document.createDocumentFragment();
    filtered.forEach((t) => {
      const row = document.createElement("label");
      row.className = `upscale-target-row${t.checked ? " checked" : ""}`;
      row.title = t.path;
      row.innerHTML = `
        <input type="checkbox" ${t.checked ? "checked" : ""} />
        <span>${escapeHtml(t.work)} › <strong>${escapeHtml(t.name)}</strong> (${t.pages} pág)</span>
        ${t.already_hd ? `<span class="hd-tag">HD</span>` : ""}
      `;
      const cb = row.querySelector("input");
      cb.addEventListener("change", () => {
        t.checked = cb.checked;
        row.classList.toggle("checked", t.checked);
        updateUpscaleSelectedLabels();
      });
      frag.appendChild(row);
    });
    listEl.appendChild(frag);
    updateUpscaleSelectedLabels();
  }

  async function loadUpscaleTargets() {
    const p = $("upscalePathInput").value.trim();
    if (!p) return;
    $("lblUpSelected").textContent = "Escaneando...";
    try {
      const res = await api(`/api/upscale/discover?path=${encodeURIComponent(p)}`);
      const targets = (res.targets || []).map((t) => ({ ...t, checked: false }));
      const distinctWorks = new Set(targets.map((t) => t.work));
      if (distinctWorks.size <= 1 && targets.length) {
        const hasPending = targets.some((t) => !t.already_hd);
        targets.forEach((t) => { t.checked = hasPending ? !t.already_hd : true; });
      }
      state.upscaleTargets = targets;
      renderUpscaleTargetList();
    } catch (err) {
      toast(err.message, true);
    }
  }

  function markVisibleUpscale(mode) {
    const q = ($("upFilterInput").value || "").trim().toLowerCase();
    state.upscaleTargets.forEach((t) => {
      if (q && !t.work.toLowerCase().includes(q) && !t.name.toLowerCase().includes(q)) return;
      if (mode === "all") t.checked = true;
      else if (mode === "pending") t.checked = !t.already_hd;
      else t.checked = false;
    });
    renderUpscaleTargetList();
  }

  $("btnLoadUpscaleTargets").addEventListener("click", loadUpscaleTargets);
  $("upscalePathInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadUpscaleTargets();
  });
  $("upFilterInput").addEventListener("input", renderUpscaleTargetList);
  $("btnUpMarkAll").addEventListener("click", () => markVisibleUpscale("all"));
  $("btnUpMarkPending").addEventListener("click", () => markVisibleUpscale("pending"));
  $("btnUpMarkNone").addEventListener("click", () => markVisibleUpscale("none"));

  $("btnPickUpscalePath").addEventListener("click", async () => {
    const p = await pickNativeFolder($("upscalePathInput").value);
    if (p) {
      $("upscalePathInput").value = p;
      loadUpscaleTargets();
    }
  });

  async function runUpscale(convertOnly) {
    const path = $("upscalePathInput").value.trim();
    const selectedPaths = state.upscaleTargets.filter((t) => t.checked).map((t) => t.path);
    if (state.upscaleTargets.length && !selectedPaths.length) {
      toast("Marque pelo menos um capítulo na lista.", true);
      return;
    }
    if (!path && !selectedPaths.length) {
      toast("Selecione uma pasta válida.", true);
      return;
    }
    try {
      const res = await api("/api/upscale/start", {
        method: "POST",
        body: JSON.stringify({
          path,
          paths: selectedPaths,
          convert_only: convertOnly,
          engine: $("upEngineSelect").value,
          scale: $("upScaleSelect").value,
          denoise: $("upDenoiseSelect").value,
          cbz: $("chkUpCbz").checked,
          cbz_dupla: $("chkUpCbz2").checked,
          pdf: $("chkUpPdf").checked,
          slice: $("chkUpSlice").checked,
          crop: $("chkUpCrop").checked,
          split: $("chkUpSplit").checked,
          eink: $("chkUpEink").checked,
          delete_original: $("chkUpDelOrig").checked,
        }),
      });
      toast(convertOnly ? `Convertidas ${res.converted} pasta(s).` : `Remasterização IA iniciada (${selectedPaths.length || "lote"} capítulo(s)).`);
      syncGlobalState();
    } catch (err) {
      toast(err.message, true);
    }
  }
  $("btnStartUpscale").addEventListener("click", () => runUpscale(false));
  $("btnConvertOnly").addEventListener("click", () => runUpscale(true));

  // ==================== VIEW 5: GPU READER & COMPARATOR ====================
  const READER_MODES = ["single", "double_rtl", "webtoon"];
  const READER_MODE_LABELS = {
    single: "Página Única",
    double_rtl: "Dupla (RTL)",
    webtoon: "Scroll Contínuo",
  };
  let progressSaveTimer = null;

  function populateReaderChapterSelect() {
    const sel = $("readerChapterSelect");
    sel.innerHTML = "";
    if (state.reader.siblings.length) {
      state.reader.siblings.forEach((p, idx) => {
        const opt = document.createElement("option");
        opt.value = p;
        const name = p.split(/[\\/]/).pop().replace(/\.(cbz|zip|pdf)$/i, "");
        opt.textContent = name || `Capítulo ${idx + 1}`;
        if (idx === state.reader.siblingIdx) opt.selected = true;
        sel.appendChild(opt);
      });
    } else if (state.reader.title) {
      const opt = document.createElement("option");
      opt.value = state.reader.path;
      opt.textContent = state.reader.title;
      opt.selected = true;
      sel.appendChild(opt);
    } else {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "Nenhum capítulo aberto";
      sel.appendChild(opt);
    }
  }

  function buildThumbsStrip() {
    const drawer = $("readerThumbsDrawer");
    drawer.innerHTML = "";
    if (!state.reader.totalPages || state.reader.isCompare) return;
    const frag = document.createDocumentFragment();
    for (let i = 0; i < state.reader.totalPages; i++) {
      const btn = document.createElement("div");
      btn.className = `thumb-item${i === state.reader.pageIndex ? " active" : ""}`;
      btn.dataset.pageIdx = String(i);
      btn.innerHTML = `
        <img src="${readerPageUrl(i)}" loading="lazy" decoding="async" alt="Pág ${i + 1}" />
        <span class="thumb-num">${i + 1}</span>
      `;
      btn.addEventListener("click", () => jumpToReaderPage(i));
      frag.appendChild(btn);
    }
    drawer.appendChild(frag);
  }

  function syncReaderHUD() {
    const idx = state.reader.pageIndex;
    const total = state.reader.totalPages;
    $("lblReaderPage").textContent = total ? `${idx + 1} / ${total}` : "0 / 0";
    const bar = $("readerScrubberBar");
    if (!total || state.reader.isCompare) {
      bar.classList.add("hidden");
      $("readerNextChapBanner").classList.add("hidden");
      return;
    }
    bar.classList.remove("hidden");
    const scrubber = $("readerPageScrubber");
    scrubber.max = String(total);
    scrubber.value = String(idx + 1);
    $("lblScrubberPos").textContent = `Pág ${idx + 1} / ${total}`;
    $("lblScrubberPct").textContent = `${Math.round(((idx + 1) / total) * 100)}%`;

    if (state.reader.showThumbs) {
      const items = $("readerThumbsDrawer").querySelectorAll(".thumb-item");
      items.forEach((el, i) => {
        const active = i === idx;
        el.classList.toggle("active", active);
        if (active) el.scrollIntoView({ behavior: "smooth", inline: "center", block: "nearest" });
      });
    }

    const hasNextChap = state.reader.siblingIdx >= 0 && state.reader.siblingIdx < state.reader.siblings.length - 1;
    const atEnd = idx >= total - 1;
    if (atEnd && hasNextChap && state.reader.mode !== "webtoon") {
      const nextName = state.reader.siblings[state.reader.siblingIdx + 1].split(/[\\/]/).pop();
      $("lblNextChapBanner").textContent = `Fim do capítulo · Próximo: ${nextName}`;
      $("readerNextChapBanner").classList.remove("hidden");
    } else {
      $("readerNextChapBanner").classList.add("hidden");
      state.reader.pendingNextChap = false;
    }
  }

  async function openInReader(targetPath, pageIndex = null, resume = true) {
    try {
      const payload = { path: targetPath, resume };
      if (pageIndex !== null && pageIndex !== undefined) {
        payload.page_index = pageIndex;
      }
      const info = await api("/api/reader/open", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.reader.path = info.path;
      state.reader.title = info.title;
      state.reader.totalPages = info.total_pages;
      state.reader.pageIndex = info.page_index;
      state.reader.siblings = info.siblings || [];
      state.reader.siblingIdx = info.sibling_idx ?? -1;
      state.reader.isCompare = false;
      state.reader.pendingNextChap = false;
      state.reader.panX = 0;
      state.reader.panY = 0;

      $("btnReaderCompare").textContent = "Comparar Orig vs HD";
      $("readerChapterSelect").classList.remove("hidden");
      $("lblReaderTitle").classList.add("hidden");
      populateReaderChapterSelect();
      buildThumbsStrip();

      $("btnReaderPrevChap").disabled = state.reader.siblingIdx <= 0;
      $("btnReaderNextChap").disabled = state.reader.siblingIdx < 0 || state.reader.siblingIdx >= state.reader.siblings.length - 1;
      navigateTo("reader");
      renderReader();
    } catch (err) {
      toast(err.message, true);
    }
  }

  let readerPrefsTimer = null;
  function saveReaderPrefs() {
    clearTimeout(readerPrefsTimer);
    readerPrefsTimer = setTimeout(() => {
      api("/api/settings/reader", {
        method: "POST",
        body: JSON.stringify({
          mode: state.reader.mode,
          fit_mode: state.reader.fitMode,
          zoom: state.reader.zoom,
        }),
      }).catch(() => {});
    }, 250);
  }

  function applyWebtoonImgScale(img) {
    if (state.reader.fitMode === "original") {
      img.classList.add("orig-scale");
      img.style.maxWidth = "none";
      img.style.width = state.reader.zoom !== 1.0 ? `${Math.round(state.reader.zoom * 100)}%` : "auto";
      return;
    }
    img.classList.remove("orig-scale");
    img.style.width = "100%";
    if (state.reader.fitMode === "width") img.style.maxWidth = `${Math.round(100 * state.reader.zoom)}%`;
    else if (state.reader.fitMode === "65") img.style.maxWidth = `${Math.round(65 * state.reader.zoom)}%`;
    else img.style.maxWidth = `${Math.round(860 * state.reader.zoom)}px`;
  }

  function readerPageUrl(idx) {
    return `http://manga.localhost/page?path=${encodeURIComponent(state.reader.path)}&index=${idx}`;
  }

  function recordProgress(debounced = false) {
    if (!state.reader.path) return;
    const send = () => api("/api/reader/progress", {
      method: "POST",
      body: JSON.stringify({
        path: state.reader.path,
        title: state.reader.title,
        page_index: state.reader.pageIndex,
        total_pages: state.reader.totalPages,
      }),
    }).catch(() => {});
    if (!debounced) {
      send();
      return;
    }
    clearTimeout(progressSaveTimer);
    progressSaveTimer = setTimeout(send, 350);
  }

  function applyReaderTransform() {
    const t = `translate(${state.reader.panX}px, ${state.reader.panY}px) scale(${state.reader.zoom})`;
    $("readerSingleImg").style.transform = t;
    $("readerDoubleImg2").style.transform = t;
    $("lblReaderZoom").textContent = `${Math.round(state.reader.zoom * 100)}%`;

    if (state.reader.mode === "webtoon") {
      $("readerWebtoonWrap").querySelectorAll("img").forEach(applyWebtoonImgScale);
    }
  }

  function renderReader() {
    $("readerEmpty").classList.add("hidden");
    $("readerSingleWrap").classList.add("hidden");
    $("readerWebtoonWrap").classList.add("hidden");
    $("readerCompareWrap").classList.add("hidden");
    $("zonePrevPage").classList.add("hidden");
    $("zoneNextPage").classList.add("hidden");
    $("readerThumbsDrawer").classList.toggle("hidden", !state.reader.showThumbs || !state.reader.totalPages || state.reader.isCompare);
    $("btnReaderCompare").textContent = state.reader.isCompare ? "Sair Comparador" : "Comparar Orig vs HD";

    if (state.reader.isCompare) {
      $("readerCompareWrap").classList.remove("hidden");
      syncReaderHUD();
      return;
    }
    if (!state.reader.totalPages) {
      $("readerEmpty").classList.remove("hidden");
      syncReaderHUD();
      return;
    }

    const idx = state.reader.pageIndex;
    const total = state.reader.totalPages;
    syncReaderHUD();

    if (state.reader.mode === "webtoon") {
      const wrap = $("readerWebtoonWrap");
      wrap.classList.remove("hidden");
      wrap.innerHTML = "";

      const frag = document.createDocumentFragment();
      for (let i = 0; i < total; i++) {
        const img = document.createElement("img");
        img.src = readerPageUrl(i);
        img.loading = "lazy";
        img.decoding = "async";
        img.dataset.pageIdx = String(i);
        applyWebtoonImgScale(img);
        frag.appendChild(img);
      }
      if (state.reader.siblingIdx >= 0 && state.reader.siblingIdx < state.reader.siblings.length - 1) {
        const endBar = document.createElement("div");
        endBar.className = "webtoon-end-bar";
        const btnNext = document.createElement("button");
        btnNext.type = "button";
        btnNext.className = "btn btn-success";
        btnNext.textContent = "Próximo Capítulo →";
        btnNext.addEventListener("click", () => openInReader(state.reader.siblings[state.reader.siblingIdx + 1], 0, false));
        endBar.appendChild(btnNext);
        frag.appendChild(endBar);
      }
      wrap.appendChild(frag);
      const targetImg = wrap.querySelector(`img[data-page-idx="${idx}"]`);
      if (targetImg && idx > 0) targetImg.scrollIntoView({ block: "start" });
      else wrap.scrollTop = 0;
      return;
    }

    const wrap = $("readerSingleWrap");
    const img1 = $("readerSingleImg");
    const img2 = $("readerDoubleImg2");
    wrap.classList.remove("hidden", "fit-width", "fit-65", "fit-original");
    if (state.reader.fitMode === "width") wrap.classList.add("fit-width");
    else if (state.reader.fitMode === "65") wrap.classList.add("fit-65");
    else if (state.reader.fitMode === "original") wrap.classList.add("fit-original");
    $("zonePrevPage").classList.remove("hidden");
    $("zoneNextPage").classList.remove("hidden");
    wrap.scrollTop = 0;

    const isDouble = state.reader.mode === "double_rtl" && idx + 1 < total;
    wrap.classList.toggle("double", isDouble);

    if (isDouble) {
      img2.src = readerPageUrl(idx + 1);
      img1.src = readerPageUrl(idx);
      img2.classList.remove("hidden");
    } else {
      img1.src = readerPageUrl(idx);
      img2.classList.add("hidden");
    }
    applyReaderTransform();

    // Prefetch next 2 pages
    [idx + 1, idx + 2].forEach((n) => {
      if (n < total) {
        const pre = new Image();
        pre.src = readerPageUrl(n);
      }
    });
  }

  function jumpToReaderPage(targetIdx) {
    if (!state.reader.totalPages || state.reader.isCompare) return;
    const clamped = Math.max(0, Math.min(state.reader.totalPages - 1, targetIdx));
    state.reader.pageIndex = clamped;
    state.reader.panX = 0;
    state.reader.panY = 0;
    state.reader.pendingNextChap = false;
    recordProgress(true);
    if (state.reader.mode === "webtoon") {
      syncReaderHUD();
      const targetImg = $("readerWebtoonWrap").querySelector(`img[data-page-idx="${clamped}"]`);
      if (targetImg) targetImg.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    renderReader();
  }

  function stepReaderPage(delta) {
    if (!state.reader.totalPages || state.reader.isCompare) return;
    const hasNextChap = state.reader.siblingIdx >= 0 && state.reader.siblingIdx < state.reader.siblings.length - 1;
    if (delta > 0 && state.reader.pageIndex >= state.reader.totalPages - 1) {
      if (hasNextChap) {
        if (state.reader.pendingNextChap) {
          openInReader(state.reader.siblings[state.reader.siblingIdx + 1], 0, false);
        } else {
          state.reader.pendingNextChap = true;
          toast("Última página! Pressione Próxima (→) novamente para avançar ao próximo capítulo.");
        }
      }
      return;
    }
    if (delta < 0 && state.reader.pageIndex <= 0 && state.reader.siblingIdx > 0) {
      toast("Primeira página. Use << Cap para voltar ao capítulo anterior.");
      return;
    }

    const mult = state.reader.mode === "double_rtl" ? 2 : 1;
    const next = Math.max(0, Math.min(state.reader.totalPages - 1, state.reader.pageIndex + delta * mult));
    if (next === state.reader.pageIndex) return;
    state.reader.pageIndex = next;
    state.reader.pendingNextChap = false;
    state.reader.panX = 0;
    state.reader.panY = 0;
    recordProgress();
    renderReader();
  }

  // Webtoon scroll tracking
  let webtoonScrollRaf = null;
  $("readerWebtoonWrap").addEventListener("scroll", () => {
    if (state.reader.mode !== "webtoon" || webtoonScrollRaf) return;
    webtoonScrollRaf = requestAnimationFrame(() => {
      webtoonScrollRaf = null;
      const wrap = $("readerWebtoonWrap");
      const midY = wrap.scrollTop + wrap.clientHeight * 0.4;
      const imgs = wrap.querySelectorAll("img[data-page-idx]");
      let activeIdx = state.reader.pageIndex;
      for (let i = 0; i < imgs.length; i++) {
        if (imgs[i].offsetTop <= midY) activeIdx = i;
        else break;
      }
      if (activeIdx !== state.reader.pageIndex) {
        state.reader.pageIndex = activeIdx;
        syncReaderHUD();
        recordProgress(true);
      }
    });
  });

  $("readerChapterSelect").addEventListener("change", (e) => {
    const target = e.target.value;
    if (target && target !== state.reader.path) {
      openInReader(target, 0, false);
    }
  });
  $("readerFitSelect").addEventListener("change", (e) => {
    state.reader.fitMode = e.target.value;
    state.reader.panX = 0;
    state.reader.panY = 0;
    saveReaderPrefs();
    if (state.reader.mode === "webtoon" && state.reader.totalPages && !state.reader.isCompare) {
      applyReaderTransform();
      return;
    }
    renderReader();
  });
  $("readerPageScrubber").addEventListener("input", (e) => {
    jumpToReaderPage(parseInt(e.target.value, 10) - 1);
  });
  $("btnReaderThumbs").addEventListener("click", () => {
    state.reader.showThumbs = !state.reader.showThumbs;
    $("btnReaderThumbs").classList.toggle("btn-primary", state.reader.showThumbs);
    $("btnReaderThumbs").classList.toggle("btn-secondary", !state.reader.showThumbs);
    $("readerThumbsDrawer").classList.toggle("hidden", !state.reader.showThumbs || !state.reader.totalPages || state.reader.isCompare);
    if (state.reader.showThumbs) syncReaderHUD();
  });

  $("zonePrevPage").addEventListener("click", (e) => {
    e.stopPropagation();
    stepReaderPage(-1);
  });
  $("zoneNextPage").addEventListener("click", (e) => {
    e.stopPropagation();
    stepReaderPage(1);
  });
  $("btnBannerNextChap").addEventListener("click", () => {
    const i = state.reader.siblingIdx + 1;
    if (i < state.reader.siblings.length) openInReader(state.reader.siblings[i], 0, false);
  });

  $("btnReaderPrevPage").addEventListener("click", () => stepReaderPage(-1));
  $("btnReaderNextPage").addEventListener("click", () => stepReaderPage(1));
  $("btnReaderPrevChap").addEventListener("click", () => {
    const i = state.reader.siblingIdx - 1;
    if (i >= 0) openInReader(state.reader.siblings[i], 0, false);
  });
  $("btnReaderNextChap").addEventListener("click", () => {
    const i = state.reader.siblingIdx + 1;
    if (i < state.reader.siblings.length) openInReader(state.reader.siblings[i], 0, false);
  });

  $("btnZoomIn").addEventListener("click", () => {
    state.reader.zoom = Math.min(3.5, +(state.reader.zoom + 0.15).toFixed(2));
    applyReaderTransform();
    saveReaderPrefs();
  });
  $("btnZoomOut").addEventListener("click", () => {
    state.reader.zoom = Math.max(0.4, +(state.reader.zoom - 0.15).toFixed(2));
    applyReaderTransform();
    saveReaderPrefs();
  });
  $("btnZoomReset").addEventListener("click", () => {
    state.reader.zoom = 1.0;
    state.reader.panX = 0;
    state.reader.panY = 0;
    applyReaderTransform();
    saveReaderPrefs();
  });
  $("btnReaderMode").addEventListener("click", () => {
    const idx = (READER_MODES.indexOf(state.reader.mode) + 1) % READER_MODES.length;
    state.reader.mode = READER_MODES[idx];
    $("btnReaderMode").textContent = READER_MODE_LABELS[state.reader.mode];
    state.reader.panX = 0;
    state.reader.panY = 0;
    saveReaderPrefs();
    renderReader();
  });

  // Mouse wheel & pan
  let panning = false;
  let panLast = { x: 0, y: 0 };
  $("readerSingleWrap").addEventListener("mousedown", (e) => {
    if (state.reader.zoom <= 1.0 || e.target.classList.contains("nav-zone")) return;
    panning = true;
    panLast = { x: e.clientX, y: e.clientY };
  });
  window.addEventListener("mousemove", (e) => {
    if (!panning) return;
    state.reader.panX += e.clientX - panLast.x;
    state.reader.panY += e.clientY - panLast.y;
    panLast = { x: e.clientX, y: e.clientY };
    applyReaderTransform();
  });
  window.addEventListener("mouseup", () => { panning = false; });

  let lastEdgeFlipAt = 0;
  $("readerViewport").addEventListener("wheel", (e) => {
    if (e.ctrlKey) {
      e.preventDefault();
      state.reader.zoom = Math.max(0.4, Math.min(3.5, +(state.reader.zoom + (e.deltaY < 0 ? 0.15 : -0.15)).toFixed(2)));
      applyReaderTransform();
      saveReaderPrefs();
      return;
    }
    if (state.reader.mode !== "webtoon" && !state.reader.isCompare && state.reader.totalPages) {
      if (state.reader.fitMode === "contain") {
        e.preventDefault();
        stepReaderPage(e.deltaY > 0 ? 1 : -1);
        return;
      }
      const wrap = $("readerSingleWrap");
      const atBottom = wrap.scrollTop + wrap.clientHeight >= wrap.scrollHeight - 4;
      const atTop = wrap.scrollTop <= 2;
      if ((e.deltaY > 0 && atBottom) || (e.deltaY < 0 && atTop)) {
        e.preventDefault();
        const now = performance.now();
        if (now - lastEdgeFlipAt < 280) return;
        lastEdgeFlipAt = now;
        stepReaderPage(e.deltaY > 0 ? 1 : -1);
      }
    }
  }, { passive: false });

  $("btnReaderOpenFolder").addEventListener("click", async () => {
    const p = await pickNativeFolder(state.downloadDir);
    if (p) openInReader(p, 0);
  });
  $("btnReaderOpenFile").addEventListener("click", async () => {
    const res = await api("/api/pick-file", { method: "POST", body: JSON.stringify({ kind: "reader" }) });
    if (res.path) openInReader(res.path, 0);
  });
  $("btnReaderBookmark").addEventListener("click", async () => {
    if (!state.reader.path || !state.reader.totalPages) {
      toast("Abra um capítulo primeiro para marcar a página.", true);
      return;
    }
    await api("/api/reader/progress", {
      method: "POST",
      body: JSON.stringify({
        path: state.reader.path,
        title: state.reader.title,
        page_index: state.reader.pageIndex,
        total_pages: state.reader.totalPages,
      }),
    });
    toast(`Marcado: ${state.reader.title} — Pág ${state.reader.pageIndex + 1}/${state.reader.totalPages}`);
  });
  $("btnReaderResume").addEventListener("click", async () => {
    await syncGlobalState();
    if (!state.historyLatest) {
      toast("Nenhuma leitura recente registrada.");
      return;
    }
    openInReader(state.historyLatest.source_path, state.historyLatest.page_index || 0);
  });

  $("btnReaderCompare").addEventListener("click", async () => {
    if (state.reader.isCompare) {
      state.reader.isCompare = false;
      if (state.reader.path) {
        $("readerChapterSelect").classList.remove("hidden");
        $("lblReaderTitle").classList.add("hidden");
      }
      renderReader();
      return;
    }

    if (state.reader.path && state.reader.totalPages) {
      try {
        const pair = await api(
          `/api/reader/compare-pair?path=${encodeURIComponent(state.reader.path)}&index=${state.reader.pageIndex}`
        );
        if (pair.found) {
          $("cmpOrigImg").src = `http://manga.localhost/page?path=${encodeURIComponent(pair.orig_path)}&index=${pair.orig_index}`;
          $("cmpHdImg").src = `http://manga.localhost/page?path=${encodeURIComponent(pair.hd_path)}&index=${pair.hd_index}`;
          $("readerChapterSelect").classList.add("hidden");
          $("lblReaderTitle").classList.remove("hidden");
          $("lblReaderTitle").textContent = `Comparador Orig vs HD — Pág ${state.reader.pageIndex + 1}`;
          state.reader.isCompare = true;
          renderReader();
          return;
        }
      } catch {
        // Fallback to manual picker below
      }
    }

    const r1 = await api("/api/pick-file", { method: "POST", body: JSON.stringify({ kind: "image" }) });
    if (!r1.path) return;
    const r2 = await api("/api/pick-file", { method: "POST", body: JSON.stringify({ kind: "image" }) });
    if (!r2.path) return;
    $("cmpOrigImg").src = `http://manga.localhost/compare?path=${encodeURIComponent(r1.path)}`;
    $("cmpHdImg").src = `http://manga.localhost/compare?path=${encodeURIComponent(r2.path)}`;
    $("readerChapterSelect").classList.add("hidden");
    $("lblReaderTitle").classList.remove("hidden");
    $("lblReaderTitle").textContent = "Comparador Antes / Depois";
    state.reader.isCompare = true;
    renderReader();
  });

  $("cmpSlider").addEventListener("input", (e) => {
    const pct = `${e.target.value}%`;
    $("cmpOrigClip").style.width = pct;
    $("cmpDivider").style.left = pct;
  });

  function toggleFullscreen(force) {
    const target = force !== undefined ? force : !state.fullscreen;
    state.fullscreen = target;
    $("appShell").classList.toggle("fullscreen", target);
    $("btnReaderFullscreen").textContent = target ? "Sair Tela Cheia" : "Tela Cheia (F11)";
    if (target && !document.fullscreenElement) {
      document.documentElement.requestFullscreen().catch(() => {});
    } else if (!target && document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    }
  }
  $("btnReaderFullscreen").addEventListener("click", () => toggleFullscreen());

  // Keyboard shortcuts
  window.addEventListener("keydown", (e) => {
    if (e.key === "F11") {
      e.preventDefault();
      toggleFullscreen();
      return;
    }
    if (e.key === "Escape" && state.fullscreen) {
      toggleFullscreen(false);
      return;
    }
    if (state.view !== "reader") return;
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    if (["INPUT", "TEXTAREA", "SELECT"].includes(tag)) return;

    if (e.key === "ArrowLeft") stepReaderPage(-1);
    else if (e.key === "ArrowRight") stepReaderPage(1);
    else if (e.key === "+" || e.key === "=") {
      state.reader.zoom = Math.min(3.5, +(state.reader.zoom + 0.15).toFixed(2));
      applyReaderTransform();
      saveReaderPrefs();
    } else if (e.key === "-") {
      state.reader.zoom = Math.max(0.4, +(state.reader.zoom - 0.15).toFixed(2));
      applyReaderTransform();
      saveReaderPrefs();
    } else if (e.key === "0") {
      state.reader.zoom = 1.0;
      state.reader.panX = 0;
      state.reader.panY = 0;
      applyReaderTransform();
      saveReaderPrefs();
    }
  });

  // ==================== VIEW 6: FAVORITES ====================
  async function loadFavorites() {
    const res = await api("/api/favorites");
    renderFavorites(res.favorites || {});
  }

  function renderFavorites(favs) {
    const list = $("favoritesList");
    list.innerHTML = "";
    const entries = Object.entries(favs);
    if (!entries.length) {
      list.innerHTML = `<div class="reader-empty">Nenhuma obra favoritada. Pesquise no Catálogo e clique em ★ Favoritar.</div>`;
      return;
    }

    entries.forEach(([mId, info]) => {
      const src = info.source || inferSourceFromId(mId);
      const meta = getSourceMeta(src);
      const badge = meta.badge;
      const card = document.createElement("div");
      card.className = "fav-card";
      card.innerHTML = `
        <div class="fav-left">
          <span class="src-tag">${badge}</span>
          <strong>${escapeHtml(info.title)}</strong>
          <span class="field-label">Último Cap: ${escapeHtml(info.last_known_chapter || "?")}</span>
          ${info.has_new ? `<span class="badge">NOVO</span>` : ""}
        </div>
        <div class="row-gap">
          <button class="btn ${info.has_new ? "btn-success" : "btn-secondary"} btn-xs fav-dl-new">Baixar Novos</button>
          <button class="btn btn-primary btn-xs fav-open">Abrir Catálogo</button>
          <button class="btn btn-success btn-xs fav-latest">Último Cap</button>
          <button class="btn btn-danger btn-xs fav-del">Remover</button>
        </div>
      `;
      const workObj = {
        id: mId,
        title: info.title,
        source: src,
        cover_url: info.cover_url || "",
        work_type: "Original",
        rating: meta.rating,
        desc: "",
      };
      const btnDlNew = card.querySelector(".fav-dl-new");
      btnDlNew.addEventListener("click", async () => {
        btnDlNew.disabled = true;
        try {
          const res = await api("/api/favorites/download-new", {
            method: "POST",
            body: JSON.stringify({ id: mId }),
          });
          if (res.favorites) renderFavorites(res.favorites);
          toast(res.count ? `Baixando ${res.count} novo(s) capítulo(s) de '${info.title}'!` : (res.message || "Sem capítulos novos para baixar."));
        } catch (err) {
          toast(err.message, true);
        } finally {
          btnDlNew.disabled = false;
        }
      });
      card.querySelector(".fav-open").addEventListener("click", () => {
        navigateTo("catalog");
        loadWorkChapters(workObj, false);
      });
      card.querySelector(".fav-latest").addEventListener("click", () => {
        navigateTo("catalog");
        loadWorkChapters(workObj, true);
      });
      card.querySelector(".fav-del").addEventListener("click", async () => {
        const res = await api("/api/favorites/remove", { method: "POST", body: JSON.stringify({ id: mId }) });
        renderFavorites(res.favorites || {});
      });
      list.appendChild(card);
    });
  }

  $("btnCheckFavs").addEventListener("click", async () => {
    $("btnCheckFavs").disabled = true;
    $("btnCheckFavs").textContent = "Verificando...";
    try {
      const res = await api("/api/favorites/check", { method: "POST", body: "{}" });
      renderFavorites(res.favorites || {});
      if (res.updates && res.updates.length) {
        toast(`Novidades em ${res.updates.length} obra(s)!`);
      } else {
        toast("Todos os favoritos estão em dia.");
      }
    } catch (err) {
      toast(err.message, true);
    } finally {
      $("btnCheckFavs").disabled = false;
      $("btnCheckFavs").textContent = "Verificar Novos Capítulos";
    }
  });

  // Boot
  syncCatalogViewToggle();
  updateRatingSelectVisibility();
  const bootView = new URLSearchParams(window.location.search).get("view");
  if (bootView && document.getElementById(`view-${bootView}`)) {
    navigateTo(bootView);
  }
  syncGlobalState(true);
  setInterval(() => {
    if (state.taskRunning) syncGlobalState(false);
  }, 500);
  setInterval(() => {
    if (!state.taskRunning) syncGlobalState(false);
  }, 3000);
})();
