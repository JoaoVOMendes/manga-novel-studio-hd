pub mod config;
mod favorites;
mod history;
pub mod library;
pub mod pipeline;
pub mod providers;
mod queue;
pub mod reader;

use parking_lot::Mutex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{http, Manager, State};

use config::{
    clean_filename, load_download_dir, load_online_sources, load_settings, pad_chapter_label,
    save_download_dir, save_online_sources, save_reader_prefs, APP_VERSION,
};
use favorites::{load_favorites, save_favorites, FavoriteEntry};
use history::ReadingHistoryManager;
use library::{
    apply_organization, discover_upscale_targets, find_work_cover,
    plan_organization, render_thumb_jpeg, scan_library, scan_work_chapters, OrgActionDto,
    UpscaleTargetDto, WorkEntryDto,
};
use pipeline::{ensure_upscaler_exe, export_to_cbz, export_to_pdf, run_gallery_dl, upscale_single_folder};
use providers::{
    chapter_exists_locally, detect_source_from_url, fetch_cached_cover, http_client,
    mangadex_search, map_content_ratings, provider_chapters, provider_pages,
    provider_parse_direct_url, provider_popular, provider_referer, provider_search_multi,
    save_work_cover, CatalogChapterDto, CatalogWorkDto, BROWSER_UA,
};
use queue::{DownloadQueueManager, QueueItem};
use reader::{
    count_source_pages, find_sibling_chapters, mime_for_name, read_page_bytes,
    resolve_compare_pair, ComparePairDto, OpenedReaderDto,
};

#[derive(Debug, Clone, Serialize)]
pub struct TaskStateDto {
    pub running: bool,
    pub kind: String,
    pub status: String,
    pub progress: f64,
    pub url_logs: Vec<String>,
    pub upscale_logs: Vec<String>,
}

pub struct AppState {
    pub download_dir: Mutex<PathBuf>,
    pub history: Mutex<ReadingHistoryManager>,
    pub queue: Mutex<DownloadQueueManager>,
    pub task: Mutex<TaskStateDto>,
    pub stop_flag: Arc<AtomicBool>,
    pub client: reqwest::Client,
    pub popular_cache: Mutex<HashMap<(String, String, String), (f64, Vec<CatalogWorkDto>)>>,
}

impl AppState {
    fn new() -> Self {
        Self {
            download_dir: Mutex::new(load_download_dir()),
            history: Mutex::new(ReadingHistoryManager::load()),
            queue: Mutex::new(DownloadQueueManager::load()),
            task: Mutex::new(TaskStateDto {
                running: false,
                kind: String::new(),
                status: "Pronto".into(),
                progress: 0.0,
                url_logs: vec!["[INFO] Motores nativos (MangaDex, MangaLivre .blog/.to, Manhastro, ArthurScan, WeebCentral, MangaPill, MangaKatana) + Gallery-DL prontos.".into()],
                upscale_logs: vec!["[INFO] Waifu2x, Real-CUGAN e Real-ESRGAN prontos.".into()],
            }),
            stop_flag: Arc::new(AtomicBool::new(false)),
            client: http_client(),
            popular_cache: Mutex::new(HashMap::new()),
        }
    }

    fn set_task(&self, running: bool, kind: &str, status: &str, progress: f64) {
        let mut t = self.task.lock();
        t.running = running;
        t.kind = kind.to_string();
        t.status = status.to_string();
        t.progress = progress.clamp(0.0, 1.0);
    }

    fn append_log(&self, is_upscale: bool, line: String) {
        let mut t = self.task.lock();
        let logs = if is_upscale { &mut t.upscale_logs } else { &mut t.url_logs };
        logs.push(line.trim_end_matches(&['\r', '\n'][..]).to_string());
        if logs.len() > 350 {
            let drain = logs.len() - 350;
            logs.drain(0..drain);
        }
    }
}

#[tauri::command]
fn api_state(state: State<'_, Arc<AppState>>) -> Value {
    let settings = load_settings();
    let dl_dir = state.download_dir.lock().to_string_lossy().to_string();
    let latest = state.history.lock().get_latest();
    let q_count = state.queue.lock().pending_count();
    let task = state.task.lock().clone();
    let sources = load_online_sources();
    json!({
        "version": APP_VERSION,
        "download_dir": dl_dir,
        "reader_prefs": settings.reader_prefs,
        "queue_count": q_count,
        "sources": sources,
        "history_latest": latest,
        "task": task,
    })
}

#[cfg(target_os = "windows")]
fn win32_pick_dialog(pick_folder: bool, initial_dir: Option<&Path>, filter_kind: Option<&str>) -> String {
    use windows::core::{HSTRING, PCWSTR};
    use windows::Win32::System::Com::{
        CoCreateInstance, CoInitializeEx, CoTaskMemFree, CLSCTX_ALL, COINIT_APARTMENTTHREADED,
    };
    use windows::Win32::UI::Shell::Common::COMDLG_FILTERSPEC;
    use windows::Win32::UI::Shell::{
        FileOpenDialog, IFileOpenDialog, IShellItem, SHCreateItemFromParsingName,
        FOS_FORCEFILESYSTEM, FOS_NOCHANGEDIR, FOS_PICKFOLDERS, SIGDN_FILESYSPATH,
    };
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        let Ok(dlg) = CoCreateInstance::<_, IFileOpenDialog>(&FileOpenDialog, None, CLSCTX_ALL) else {
            return String::new();
        };
        if let Ok(mut opts) = dlg.GetOptions() {
            opts |= FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR;
            if pick_folder {
                opts |= FOS_PICKFOLDERS;
            }
            let _ = dlg.SetOptions(opts);
        }
        if !pick_folder {
            match filter_kind {
                Some("image") => {
                    let n = HSTRING::from("Imagens");
                    let p = HSTRING::from("*.jpg;*.jpeg;*.png;*.webp");
                    let spec = [COMDLG_FILTERSPEC { pszName: PCWSTR(n.as_ptr()), pszSpec: PCWSTR(p.as_ptr()) }];
                    let _ = dlg.SetFileTypes(&spec);
                }
                Some("reader") => {
                    let n = HSTRING::from("Mangás");
                    let p = HSTRING::from("*.cbz;*.zip;*.pdf");
                    let spec = [COMDLG_FILTERSPEC { pszName: PCWSTR(n.as_ptr()), pszSpec: PCWSTR(p.as_ptr()) }];
                    let _ = dlg.SetFileTypes(&spec);
                }
                _ => {}
            }
        }
        if let Some(dir) = initial_dir.filter(|d| d.is_dir()) {
            let hdir = HSTRING::from(dir.to_string_lossy().as_ref());
            if let Ok(item) = SHCreateItemFromParsingName::<_, _, IShellItem>(&hdir, None) {
                let _ = dlg.SetFolder(&item);
            }
        }
        if dlg.Show(None).is_err() {
            return String::new();
        }
        let Ok(item) = dlg.GetResult() else {
            return String::new();
        };
        let Ok(pwstr) = item.GetDisplayName(SIGDN_FILESYSPATH) else {
            return String::new();
        };
        let out = pwstr.to_string().unwrap_or_default();
        CoTaskMemFree(Some(pwstr.0 as *const _));
        out
    }
}

#[tauri::command]
fn api_pick_folder(initial_dir: Option<String>, state: State<'_, Arc<AppState>>) -> Value {
    let fallback = state.download_dir.lock().clone();
    let dir = initial_dir
        .filter(|s| !s.trim().is_empty() && Path::new(s).is_dir())
        .map(PathBuf::from)
        .unwrap_or(fallback);
    let chosen = win32_pick_dialog(true, Some(&dir), None);
    json!({ "path": chosen })
}

#[tauri::command]
fn api_pick_file(kind: Option<String>, state: State<'_, Arc<AppState>>) -> Value {
    let dl = state.download_dir.lock().clone();
    let chosen = win32_pick_dialog(false, Some(&dl), kind.as_deref());
    json!({ "path": chosen })
}

#[tauri::command]
fn api_open_explorer(path: String) -> Value {
    let p = PathBuf::from(&path);
    if p.exists() {
        let _ = std::process::Command::new("explorer").arg(&p).spawn();
    }
    json!({ "ok": true })
}

#[tauri::command]
fn api_set_download_dir(path: String, state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    let saved = save_download_dir(Path::new(&path));
    *state.download_dir.lock() = saved.clone();
    Ok(json!({ "download_dir": saved.to_string_lossy().to_string() }))
}

#[tauri::command]
fn api_save_reader_prefs(mode: String, fit_mode: String, zoom: f64) -> Value {
    let prefs = save_reader_prefs(config::ReaderPrefs { mode, fit_mode, zoom });
    json!({ "reader_prefs": prefs })
}

#[tauri::command]
async fn api_library_scan(root: Option<String>, state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    let root_path = root
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| state.download_dir.lock().clone());
    let entries: Vec<WorkEntryDto> = tokio::task::spawn_blocking(move || scan_library(&root_path))
        .await
        .map_err(|e| e.to_string())?;
    let hist = state.history.lock();
    let enriched: Vec<Value> = entries
        .into_iter()
        .map(|e| {
            let h = hist.get_for_work(Path::new(&e.path));
            let mut v = serde_json::to_value(&e).unwrap_or(json!({}));
            v["history"] = serde_json::to_value(h).unwrap_or(Value::Null);
            v
        })
        .collect();
    Ok(json!({ "entries": enriched }))
}

#[tauri::command]
async fn api_library_chapters(work_path: String, state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    let wp = PathBuf::from(&work_path);
    let chaps = tokio::task::spawn_blocking({
        let wp = wp.clone();
        move || scan_work_chapters(&wp)
    })
    .await
    .map_err(|e| e.to_string())?;
    let hist = state.history.lock();
    let wh = hist.get_for_work(&wp);
    let last_norm = wh
        .as_ref()
        .map(|w| config::norm_path_key(Path::new(&w.source_path)))
        .unwrap_or_default();
    let out: Vec<Value> = chaps
        .into_iter()
        .map(|c| {
            let ch_h = hist.get_for_chapter(Path::new(&c.path));
            let is_last = !last_norm.is_empty() && config::norm_path_key(Path::new(&c.path)) == last_norm;
            let mut v = serde_json::to_value(&c).unwrap_or(json!({}));
            v["is_last_read"] = json!(is_last);
            v["read_progress"] = ch_h
                .map(|h| json!({ "page_index": h.page_index, "total_pages": h.total_pages }))
                .unwrap_or(Value::Null);
            v
        })
        .collect();
    Ok(json!({ "chapters": out, "work_history": wh }))
}

#[tauri::command]
async fn api_library_generate_covers(
    root: Option<String>,
    force_search: Option<bool>,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    let root_path = root
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| state.download_dir.lock().clone());
    let force = force_search.unwrap_or(false);
    let client = state.client.clone();
    let entries = tokio::task::spawn_blocking({
        let rp = root_path.clone();
        move || scan_library(&rp)
    })
    .await
    .map_err(|e| e.to_string())?;

    let mut created = 0usize;
    for ent in entries {
        let wp = PathBuf::from(&ent.path);
        if !force && find_work_cover(&wp).is_some() {
            continue;
        }
        let mut cover_url = String::new();
        let mut mid = String::new();
        if let Ok(hits) = mangadex_search(&client, &ent.name, &["safe", "suggestive", "erotica", "pornographic"]).await {
            if let Some(hit) = hits.iter().find(|h| h.is_original).or_else(|| hits.first()) {
                cover_url = hit.cover_url.clone();
                mid = hit.id.clone();
            }
        }
        let fb = if ent.sample_reader_path.is_empty() { None } else { Some(PathBuf::from(&ent.sample_reader_path)) };
        if save_work_cover(&client, &wp, &cover_url, &mid, fb.as_deref(), force)
            .await
            .is_some()
        {
            created += 1;
        }
    }
    Ok(json!({ "created": created }))
}

#[tauri::command]
async fn api_library_set_cover(
    work_path: String,
    image_path: Option<String>,
    cover_url: Option<String>,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    let wp = PathBuf::from(&work_path);
    if !wp.is_dir() {
        return Err("Pasta da obra não encontrada.".into());
    }
    let dest = wp.join("cover.jpg");
    for ext in ["jpg", "jpeg", "png", "webp"] {
        let old = wp.join(format!("cover.{ext}"));
        if old.is_file() && old != dest {
            let _ = fs::remove_file(old);
        }
    }
    if let Some(img_p) = image_path.filter(|s| !s.trim().is_empty()) {
        let im = image::open(&img_p).map_err(|e| format!("Imagem inválida: {e}"))?;
        im.to_rgb8()
            .save_with_format(&dest, image::ImageFormat::Jpeg)
            .map_err(|e| e.to_string())?;
    } else if let Some(url) = cover_url.filter(|s| !s.trim().is_empty()) {
        let bytes = state
            .client
            .get(&url)
            .send()
            .await
            .map_err(|e| e.to_string())?
            .bytes()
            .await
            .map_err(|e| e.to_string())?;
        let im = image::load_from_memory(&bytes).map_err(|e| format!("Imagem inválida: {e}"))?;
        im.to_rgb8()
            .save_with_format(&dest, image::ImageFormat::Jpeg)
            .map_err(|e| e.to_string())?;
    } else {
        return Err("Selecione um arquivo ou informe uma URL.".into());
    }
    Ok(json!({ "ok": true, "cover_path": dest.to_string_lossy().to_string() }))
}

#[tauri::command]
async fn api_organizer_preview(
    root: Option<String>,
    normalize: bool,
    universal: bool,
    collect_exports: bool,
    cleanup_temp: bool,
    cleanup_orig: bool,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    let rp = root
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| state.download_dir.lock().clone());
    let actions: Vec<OrgActionDto> = tokio::task::spawn_blocking(move || {
        plan_organization(&rp, normalize, universal, collect_exports, cleanup_temp, cleanup_orig)
    })
    .await
    .map_err(|e| e.to_string())?;
    let reclaim_mb: f64 = actions.iter().map(|a| a.reclaim_bytes).sum::<u64>() as f64 / (1024.0 * 1024.0);
    Ok(json!({
        "count": actions.len(),
        "reclaim_mb": ((reclaim_mb * 10.0).round() / 10.0),
        "actions": actions,
    }))
}

#[tauri::command]
async fn api_organizer_apply(
    root: Option<String>,
    normalize: bool,
    universal: bool,
    collect_exports: bool,
    cleanup_temp: bool,
    cleanup_orig: bool,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    let rp = root
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| state.download_dir.lock().clone());
    let (applied, errors) = tokio::task::spawn_blocking(move || {
        let actions = plan_organization(&rp, normalize, universal, collect_exports, cleanup_temp, cleanup_orig);
        apply_organization(&actions)
    })
    .await
    .map_err(|e| e.to_string())?;
    Ok(json!({ "applied": applied, "errors": errors }))
}

#[tauri::command]
async fn api_search(
    q: String,
    source: String,
    rating: String,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    let ratings = map_content_ratings(&rating);
    let (results, failed_sources) = provider_search_multi(&state.client, &source, &q, &ratings)
        .await
        .map_err(|e| e.to_string())?;
    Ok(json!({ "results": results, "failed_sources": failed_sources }))
}

#[tauri::command]
async fn api_catalog_popular(
    source: String,
    rating: String,
    mode: String,
    refresh: Option<bool>,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    let key = (source.clone(), rating.clone(), mode.clone());
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    if !refresh.unwrap_or(false) {
        let cache = state.popular_cache.lock();
        if let Some((ts, cached)) = cache.get(&key) {
            if now - ts < 300.0 {
                return Ok(json!({ "results": cached }));
            }
        }
    }
    let ratings = map_content_ratings(&rating);
    let results = provider_popular(&state.client, &source, &ratings, &mode)
        .await
        .map_err(|e| e.to_string())?;
    state.popular_cache.lock().insert(key, (now, results.clone()));
    Ok(json!({ "results": results }))
}

#[tauri::command]
async fn api_chapters(
    source: String,
    id: String,
    lang: String,
    title: String,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    let (mut chaps, used_lang, is_fb) = provider_chapters(&state.client, &source, &id, &lang)
        .await
        .map_err(|e| e.to_string())?;
    let dl = state.download_dir.lock().clone();
    let lu = used_lang.to_uppercase();
    for c in &mut chaps {
        c.local = chapter_exists_locally(&dl, &title, &c.chapter, &lu);
    }
    Ok(json!({
        "chapters": chaps,
        "used_lang": used_lang,
        "is_fallback": is_fb,
    }))
}

#[derive(Debug, Deserialize)]
pub struct DownloadPayload {
    pub title: String,
    #[serde(default)]
    pub manga_id: String,
    #[serde(default)]
    pub cover_url: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub lang: String,
    pub chapters: Vec<Value>,
    #[serde(default)]
    pub dest_dir: String,
    #[serde(default)]
    pub auto_upscale: bool,
    #[serde(default)]
    pub auto_cbz: bool,
    #[serde(default)]
    pub auto_cbz_dupla: bool,
    #[serde(default)]
    pub auto_pdf: bool,
    #[serde(default)]
    pub skip_existing: bool,
    #[serde(default)]
    pub delete_original: bool,
}

async fn download_chapter_pages(
    state: &Arc<AppState>,
    title: &str,
    manga_id: &str,
    cover_url: &str,
    source: &str,
    lang: &str,
    ch_num: &str,
    ch_id: &str,
    dest_dir: &Path,
    skip_existing: bool,
    auto_upscale: bool,
    auto_cbz: bool,
    auto_cbz_dupla: bool,
    auto_pdf: bool,
    delete_original: bool,
) -> anyhow::Result<bool> {
    let lu = if lang.is_empty() { "PT-BR".to_string() } else { lang.to_uppercase() };
    if skip_existing && chapter_exists_locally(dest_dir, title, ch_num, &lu) {
        return Ok(false);
    }
    let work_dir = dest_dir.join(clean_filename(title));
    let chap_dir = work_dir.join(format!("Capitulo {} ({lu})", pad_chapter_label(ch_num, 3)));
    fs::create_dir_all(&chap_dir)?;
    let _ = save_work_cover(&state.client, &work_dir, cover_url, manga_id, None, false).await;

    let urls = provider_pages(&state.client, source, ch_id).await?;
    if urls.is_empty() {
        anyhow::bail!("Capítulo sem páginas hospedadas nesta fonte (pode ser link externo).");
    }

    for (idx, u) in urls.iter().enumerate() {
        if state.stop_flag.load(Ordering::Relaxed) {
            return Ok(false);
        }
        let mut req = state.client.get(u);
        if let Some(ref_url) = provider_referer(source, u) {
            req = req
                .header(reqwest::header::USER_AGENT, BROWSER_UA)
                .header(reqwest::header::REFERER, ref_url);
        }
        let resp = req.send().await?;
        if !resp.status().is_success() {
            anyhow::bail!("Erro HTTP {} ao baixar página {}.", resp.status(), idx + 1);
        }
        let bytes = resp.bytes().await?;
        let ext = u
            .split('?')
            .next()
            .and_then(|s| Path::new(s).extension())
            .and_then(|s| s.to_str())
            .filter(|e| matches!(e.to_ascii_lowercase().as_str(), "jpg" | "jpeg" | "png" | "webp" | "avif"))
            .unwrap_or("jpg");
        let file_path = chap_dir.join(format!("{:03}.{ext}", idx + 1));
        fs::write(file_path, &bytes)?;
    }

    let mut target_for_export = chap_dir.clone();
    if auto_upscale {
        let exe = ensure_upscaler_exe(&state.client, "Waifu2x", |_| {}).await?;
        if let Some(hd) = upscale_single_folder(
            &chap_dir,
            &exe,
            "Waifu2x CUNet",
            "2",
            "1",
            false,
            false,
            true,
            false,
            false,
            false,
            false,
            delete_original,
            state.stop_flag.clone(),
            |m| state.append_log(true, m),
            |_, _| {},
        )
        .await
        {
            target_for_export = hd;
        }
    }
    if auto_cbz || auto_cbz_dupla {
        let _ = export_to_cbz(&target_for_export, auto_cbz_dupla);
    }
    if auto_pdf {
        let _ = export_to_pdf(&target_for_export);
    }
    Ok(true)
}

#[tauri::command]
fn api_download_start(payload: DownloadPayload, state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    if state.task.lock().running {
        return Err("Já existe uma tarefa em andamento.".into());
    }
    state.stop_flag.store(false, Ordering::Relaxed);
    let st = state.inner().clone();
    let dest_root = if payload.dest_dir.trim().is_empty() {
        st.download_dir.lock().clone()
    } else {
        PathBuf::from(&payload.dest_dir)
    };
    let total = payload.chapters.len().max(1);
    st.set_task(true, "download", &format!("Baixando {} capítulo(s)...", total), 0.0);

    tauri::async_runtime::spawn(async move {
        for (i, ch) in payload.chapters.iter().enumerate() {
            if st.stop_flag.load(Ordering::Relaxed) {
                st.set_task(false, "download", "Cancelado", 0.0);
                return;
            }
            let ch_num = ch["chapter"]
                .as_str()
                .map(|s| s.to_string())
                .or_else(|| ch["chapter"].as_f64().map(|n| n.to_string()))
                .unwrap_or_default();
            let ch_id = ch["id"].as_str().unwrap_or("");
            st.set_task(
                true,
                "download",
                &format!("Baixando {} Cap {} ({}/{})", payload.title, ch_num, i + 1, total),
                i as f64 / total as f64,
            );
            let _ = download_chapter_pages(
                &st,
                &payload.title,
                &payload.manga_id,
                &payload.cover_url,
                &payload.source,
                &payload.lang,
                &ch_num,
                ch_id,
                &dest_root,
                payload.skip_existing,
                payload.auto_upscale,
                payload.auto_cbz,
                payload.auto_cbz_dupla,
                payload.auto_pdf,
                payload.delete_original,
            )
            .await;
        }
        st.set_task(false, "download", "Download concluído!", 1.0);
    });

    Ok(json!({ "started": true }))
}

#[tauri::command]
fn api_download_cancel(state: State<'_, Arc<AppState>>) -> Value {
    state.stop_flag.store(true, Ordering::Relaxed);
    let mut t = state.task.lock();
    t.status = "Cancelando...".into();
    json!({ "ok": true })
}

#[tauri::command]
fn api_queue_list(state: State<'_, Arc<AppState>>) -> Value {
    let q = state.queue.lock();
    json!({ "items": q.items })
}

#[tauri::command]
fn api_queue_enqueue(payload: DownloadPayload, state: State<'_, Arc<AppState>>) -> Value {
    let mut q = state.queue.lock();
    let added = q.enqueue_chapters(
        &payload.title,
        &payload.manga_id,
        &payload.chapters,
        &payload.lang,
        if payload.source.is_empty() { "mangadex" } else { &payload.source },
        &payload.dest_dir,
        payload.auto_upscale,
        payload.auto_cbz,
        payload.auto_cbz_dupla,
        payload.auto_pdf,
        payload.delete_original,
        payload.skip_existing,
    );
    json!({ "added": added, "queue_count": q.pending_count() })
}

#[tauri::command]
fn api_queue_remove(id: String, state: State<'_, Arc<AppState>>) -> Value {
    let mut q = state.queue.lock();
    q.remove_item(&id);
    json!({ "items": q.items })
}

#[tauri::command]
fn api_queue_move(id: String, delta: i32, state: State<'_, Arc<AppState>>) -> Value {
    let mut q = state.queue.lock();
    q.move_item(&id, delta);
    json!({ "items": q.items })
}

#[tauri::command]
fn api_queue_clear(all: Option<bool>, state: State<'_, Arc<AppState>>) -> Value {
    let mut q = state.queue.lock();
    q.clear_completed_or_all(all.unwrap_or(false));
    json!({ "items": q.items })
}

#[tauri::command]
fn api_queue_process(state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    if state.task.lock().running {
        return Err("Já existe uma tarefa em andamento.".into());
    }
    let st = state.inner().clone();
    st.stop_flag.store(false, Ordering::Relaxed);
    st.set_task(true, "queue", "Processando fila...", 0.0);

    tauri::async_runtime::spawn(async move {
        loop {
            if st.stop_flag.load(Ordering::Relaxed) {
                break;
            }
            let next: Option<QueueItem> = st.queue.lock().next_pending();
            let Some(item) = next else { break };
            let dest = if item.dest_dir.is_empty() {
                st.download_dir.lock().clone()
            } else {
                PathBuf::from(&item.dest_dir)
            };
            st.set_task(true, "queue", &format!("Fila: {} Cap {}", item.title, item.chapter), 0.5);
            let res = download_chapter_pages(
                &st,
                &item.title,
                &item.manga_id,
                "",
                &item.source,
                &item.lang,
                &item.chapter,
                &item.chapter_id,
                &dest,
                item.skip_existing,
                item.auto_upscale,
                item.auto_cbz,
                item.auto_cbz_dupla,
                item.auto_pdf,
                item.delete_original,
            )
            .await;
            match res {
                Ok(true) => st.queue.lock().mark_status(&item.id, "done", ""),
                Ok(false) => st.queue.lock().mark_status(&item.id, "skipped", ""),
                Err(e) => st.queue.lock().mark_status(&item.id, "error", &e.to_string()),
            }
        }
        st.set_task(false, "queue", "Fila concluída!", 1.0);
    });
    Ok(json!({ "started": true }))
}

#[tauri::command]
fn api_sources_add(name: String, url: String, search_tpl: Option<String>) -> Value {
    let mut list = load_online_sources();
    list.push(config::OnlineSource {
        name,
        url,
        search_tpl: search_tpl.unwrap_or_default(),
    });
    save_online_sources(&list);
    json!({ "sources": list })
}

#[tauri::command]
fn api_sources_remove(index: usize) -> Value {
    let mut list = load_online_sources();
    if index < list.len() {
        list.remove(index);
        save_online_sources(&list);
    }
    json!({ "sources": list })
}

#[tauri::command]
fn api_url_download(
    url: String,
    dest_dir: Option<String>,
    state: State<'_, Arc<AppState>>,
) -> Result<Value, String> {
    if state.task.lock().running {
        return Err("Já existe uma tarefa em andamento.".into());
    }
    let st = state.inner().clone();
    st.stop_flag.store(false, Ordering::Relaxed);
    let dest = dest_dir
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| st.download_dir.lock().clone());
    st.set_task(true, "url", "Baixando via link direto...", 0.2);

    tauri::async_runtime::spawn(async move {
        if let Some(src_detected) = detect_source_from_url(&url) {
            match provider_parse_direct_url(&st.client, &url).await {
                Ok(Some((src, title, chaps, cov, lang))) => {
                    let total = chaps.len().max(1);
                    let skip = total > 1;
                    for (i, c) in chaps.iter().enumerate() {
                        if st.stop_flag.load(Ordering::Relaxed) {
                            break;
                        }
                        st.append_log(
                            false,
                            format!("[{}] Baixando {title} Cap {}", src.to_uppercase(), c.chapter),
                        );
                        if let Err(e) = download_chapter_pages(
                            &st, &title, &url, &cov, &src, &lang, &c.chapter, &c.id, &dest, skip,
                            false, false, false, false, false,
                        )
                        .await
                        {
                            st.append_log(false, format!("[ERRO] Cap {}: {e}", c.chapter));
                        }
                        st.set_task(
                            true,
                            "url",
                            &format!("[{}/{}] {title}", i + 1, total),
                            (i + 1) as f64 / total as f64,
                        );
                    }
                }
                Ok(None) => {
                    st.append_log(false, format!("[ERRO] Fonte não reconhecida para {src_detected}."));
                }
                Err(e) => st.append_log(false, format!("[ERRO] {e}")),
            }
        } else if let Err(e) = run_gallery_dl(&url, &dest, st.stop_flag.clone(), |line| st.append_log(false, line)).await {
            st.append_log(false, format!("[ERRO] {e}"));
        }
        st.set_task(false, "url", "Download URL concluído!", 1.0);
    });
    Ok(json!({ "started": true }))
}

#[tauri::command]
async fn api_upscale_discover(path: String) -> Result<Value, String> {
    let root = PathBuf::from(&path);
    let targets: Vec<UpscaleTargetDto> = tokio::task::spawn_blocking(move || discover_upscale_targets(&root))
        .await
        .map_err(|e| e.to_string())?;
    Ok(json!({ "targets": targets }))
}

#[derive(Debug, Deserialize)]
pub struct UpscaleStartPayload {
    #[serde(default)]
    pub path: String,
    #[serde(default)]
    pub paths: Vec<String>,
    #[serde(default)]
    pub convert_only: bool,
    #[serde(default)]
    pub engine: String,
    #[serde(default = "def_two")]
    pub scale: String,
    #[serde(default = "def_one")]
    pub denoise: String,
    #[serde(default)]
    pub cbz: bool,
    #[serde(default)]
    pub cbz_dupla: bool,
    #[serde(default)]
    pub pdf: bool,
    #[serde(default)]
    pub slice: bool,
    #[serde(default)]
    pub crop: bool,
    #[serde(default)]
    pub split: bool,
    #[serde(default)]
    pub eink: bool,
    #[serde(default)]
    pub delete_original: bool,
}
fn def_two() -> String { "2".into() }
fn def_one() -> String { "1".into() }

#[tauri::command]
async fn api_upscale_start(payload: UpscaleStartPayload, state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    if state.task.lock().running {
        return Err("Já existe uma tarefa em andamento.".into());
    }
    let folders: Vec<PathBuf> = if !payload.paths.is_empty() {
        payload.paths.iter().map(PathBuf::from).filter(|p| p.is_dir()).collect()
    } else {
        discover_upscale_targets(Path::new(&payload.path))
            .into_iter()
            .map(|t| PathBuf::from(t.path))
            .collect()
    };
    if folders.is_empty() {
        return Err("Nenhum capítulo com imagens encontrado.".into());
    }

    let st = state.inner().clone();
    if payload.convert_only {
        let count = folders.len();
        tokio::task::spawn_blocking(move || {
            for f in folders {
                if payload.cbz || payload.cbz_dupla {
                    if let Some(p) = export_to_cbz(&f, payload.cbz_dupla) {
                        st.append_log(true, format!(" -> CBZ: {}", p.file_name().unwrap().to_string_lossy()));
                    }
                }
                if payload.pdf {
                    if let Some(p) = export_to_pdf(&f) {
                        st.append_log(true, format!(" -> PDF: {}", p.file_name().unwrap().to_string_lossy()));
                    }
                }
            }
        })
        .await
        .map_err(|e| e.to_string())?;
        return Ok(json!({ "converted": count }));
    }

    st.stop_flag.store(false, Ordering::Relaxed);
    st.set_task(true, "upscale", "Preparando motor IA...", 0.0);
    tauri::async_runtime::spawn(async move {
        let exe = match ensure_upscaler_exe(&st.client, &payload.engine, |m| st.append_log(true, m)).await {
            Ok(e) => e,
            Err(e) => {
                st.append_log(true, format!("[ERRO] {e}"));
                st.set_task(false, "upscale", &format!("Erro: {e}"), 0.0);
                return;
            }
        };
        let total = folders.len();
        for (idx, folder) in folders.iter().enumerate() {
            if st.stop_flag.load(Ordering::Relaxed) {
                break;
            }
            let cname = folder.file_name().and_then(|s| s.to_str()).unwrap_or("Capítulo").to_string();
            st.append_log(true, format!("\n[INICIANDO] {cname} ({})", payload.engine));
            st.set_task(true, "upscale", &format!("Upscale [{}/{}]: {cname}", idx + 1, total), idx as f64 / total.max(1) as f64);
            let st_ref = st.clone();
            let cname_ref = cname.clone();
            upscale_single_folder(
                folder,
                &exe,
                &payload.engine,
                &payload.scale,
                &payload.denoise,
                payload.crop,
                payload.split,
                payload.slice,
                payload.eink,
                payload.cbz || payload.cbz_dupla,
                payload.pdf,
                payload.cbz_dupla,
                payload.delete_original,
                st.stop_flag.clone(),
                |m| st_ref.append_log(true, m),
                |done_p, total_p| {
                    let frac = (idx as f64 + (done_p as f64 / total_p.max(1) as f64)) / total.max(1) as f64;
                    st_ref.set_task(true, "upscale", &format!("[{}/{}] {cname_ref} — Pág {done_p}/{total_p}", idx + 1, total), frac);
                },
            )
            .await;
        }
        if st.stop_flag.load(Ordering::Relaxed) {
            st.set_task(false, "upscale", "Cancelado", 0.0);
        } else {
            st.append_log(true, "\n[FINALIZADO] Remasterização concluída!".into());
            st.set_task(false, "upscale", "Concluído!", 1.0);
        }
    });
    Ok(json!({ "started": true }))
}

#[tauri::command]
async fn api_reader_open(
    path: String,
    page_index: Option<usize>,
    resume: Option<bool>,
    state: State<'_, Arc<AppState>>,
) -> Result<OpenedReaderDto, String> {
    let raw = PathBuf::from(&path);
    if !raw.exists() {
        return Err("Arquivo ou pasta não encontrado.".into());
    }
    let (resolved_path, title, total_pages, siblings) = tokio::task::spawn_blocking(move || {
        let (rp, t, tot) = count_source_pages(&raw)?;
        let sibs = find_sibling_chapters(&rp);
        Ok::<_, anyhow::Error>((rp, t, tot, sibs))
    })
    .await
    .map_err(|e| e.to_string())?
    .map_err(|e| e.to_string())?;

    let cur_norm = config::norm_path_key(&resolved_path);
    let sib_strs: Vec<String> = siblings.iter().map(|s| s.to_string_lossy().to_string()).collect();
    let sib_idx = siblings
        .iter()
        .position(|s| config::norm_path_key(s) == cur_norm)
        .map(|i| i as isize)
        .unwrap_or(-1);

    let req_idx = if let Some(pi) = page_index {
        if !resume.unwrap_or(true) {
            pi
        } else {
            state
                .history
                .lock()
                .get_for_chapter(&resolved_path)
                .map(|h| h.page_index)
                .unwrap_or(pi)
        }
    } else if resume.unwrap_or(true) {
        state
            .history
            .lock()
            .get_for_chapter(&resolved_path)
            .map(|h| h.page_index)
            .unwrap_or(0)
    } else {
        0
    };
    let clamped = req_idx.min(total_pages.saturating_sub(1));

    if total_pages > 0 {
        let root_dir = state.download_dir.lock().clone();
        let mut hist = state.history.lock();
        hist.record_progress(&resolved_path, &title, clamped, total_pages, Some(&root_dir), true);
    }

    Ok(OpenedReaderDto {
        path: resolved_path.to_string_lossy().to_string(),
        title,
        total_pages,
        page_index: clamped,
        siblings: sib_strs,
        sibling_idx: sib_idx,
    })
}

#[tauri::command]
fn api_reader_progress(
    path: String,
    title: String,
    page_index: usize,
    total_pages: usize,
    state: State<'_, Arc<AppState>>,
) -> Value {
    let root_dir = state.download_dir.lock().clone();
    let mut hist = state.history.lock();
    let ent = hist.record_progress(Path::new(&path), &title, page_index, total_pages, Some(&root_dir), true);
    json!({ "ok": true, "entry": ent })
}

#[tauri::command]
async fn api_reader_compare_pair(path: String, index: usize) -> Result<ComparePairDto, String> {
    tokio::task::spawn_blocking(move || resolve_compare_pair(Path::new(&path), index))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn api_favorites_list() -> Value {
    json!({ "favorites": load_favorites() })
}

#[tauri::command]
fn api_favorites_add(
    id: String,
    title: String,
    source: Option<String>,
    cover_url: Option<String>,
    last_known_chapter: Option<String>,
) -> Value {
    let mut favs = load_favorites();
    favs.insert(
        id,
        FavoriteEntry {
            title,
            source: source.unwrap_or_else(|| "mangadex".into()),
            cover_url: cover_url.unwrap_or_default(),
            last_known_chapter: last_known_chapter.unwrap_or_default(),
            has_new: false,
        },
    );
    save_favorites(&favs);
    json!({ "favorites": favs })
}

#[tauri::command]
fn api_favorites_remove(id: String) -> Value {
    let mut favs = load_favorites();
    favs.remove(&id);
    save_favorites(&favs);
    json!({ "favorites": favs })
}

#[tauri::command]
async fn api_favorites_check(state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    let mut favs = load_favorites();
    let mut updates = Vec::new();
    for (m_id, info) in favs.iter_mut() {
        let chaps = provider_chapters(&state.client, &info.source, m_id, "pt-br")
            .await
            .map(|x| x.0)
            .unwrap_or_default();
        if let Some(last) = chaps.last() {
            if !info.last_known_chapter.is_empty() && last.chapter != info.last_known_chapter {
                info.has_new = true;
                updates.push(json!({ "id": m_id, "title": info.title, "latest": last.chapter }));
            }
            if info.last_known_chapter.is_empty() {
                info.last_known_chapter = last.chapter.clone();
            }
        }
    }
    save_favorites(&favs);
    Ok(json!({ "favorites": favs, "updates": updates }))
}

#[tauri::command]
async fn api_favorites_download_new(id: String, state: State<'_, Arc<AppState>>) -> Result<Value, String> {
    if state.task.lock().running {
        return Err("Já existe uma tarefa em andamento.".into());
    }
    let mut favs = load_favorites();
    let Some(info) = favs.get(&id).cloned() else {
        return Err("Favorito não encontrado.".into());
    };
    let (chaps, used_lang, _) = provider_chapters(&state.client, &info.source, &id, "pt-br")
        .await
        .map_err(|e| e.to_string())?;
    let dl = state.download_dir.lock().clone();
    let lu = used_lang.to_uppercase();
    let missing: Vec<CatalogChapterDto> = chaps
        .into_iter()
        .filter(|c| c.external_url.is_empty() && !chapter_exists_locally(&dl, &info.title, &c.chapter, &lu))
        .collect();
    if let Some(f) = favs.get_mut(&id) {
        f.has_new = false;
        save_favorites(&favs);
    }
    if missing.is_empty() {
        return Ok(json!({ "count": 0, "favorites": favs, "message": "Sem capítulos novos para baixar." }));
    }
    let count = missing.len();
    let st = state.inner().clone();
    st.stop_flag.store(false, Ordering::Relaxed);
    st.set_task(true, "download", &format!("Baixando {} capítulo(s) de {}...", count, info.title), 0.0);
    tauri::async_runtime::spawn(async move {
        for (i, c) in missing.iter().enumerate() {
            if st.stop_flag.load(Ordering::Relaxed) {
                break;
            }
            st.set_task(true, "download", &format!("{} Cap {} ({}/{})", info.title, c.chapter, i + 1, count), i as f64 / count.max(1) as f64);
            let _ = download_chapter_pages(
                &st, &info.title, &id, &info.cover_url, &info.source, &used_lang, &c.chapter, &c.id, &dl, true, false, false, false, false, false,
            )
            .await;
        }
        st.set_task(false, "download", "Novos capítulos baixados!", 1.0);
    });
    Ok(json!({ "count": count, "favorites": favs }))
}

fn parse_query_params(query: &str) -> HashMap<String, String> {
    let mut map = HashMap::new();
    for pair in query.split('&') {
        if let Some((k, v)) = pair.split_once('=') {
            let dk = urlencoding::decode(k).map(|s| s.into_owned()).unwrap_or_else(|_| k.to_string());
            let dv = urlencoding::decode(v).map(|s| s.into_owned()).unwrap_or_else(|_| v.to_string());
            map.insert(dk, dv);
        }
    }
    map
}

fn handle_manga_protocol(state: &Arc<AppState>, req: &http::Request<Vec<u8>>) -> http::Response<Vec<u8>> {
    let uri = req.uri();
    let path = uri.path();
    let params = parse_query_params(uri.query().unwrap_or(""));

    let ok_resp = |bytes: Vec<u8>, mime: &str| {
        http::Response::builder()
            .status(200)
            .header("Content-Type", mime)
            .header("Cache-Control", "no-store")
            .body(bytes)
            .unwrap()
    };
    let err_resp = |code: u16, msg: &str| {
        http::Response::builder()
            .status(code)
            .header("Content-Type", "text/plain; charset=utf-8")
            .body(msg.as_bytes().to_vec())
            .unwrap()
    };

    match path {
        "/thumb" => {
            let image = params.get("image").map(|s| s.as_str()).unwrap_or("");
            let fallback = params.get("fallback").map(|s| s.as_str()).unwrap_or("");
            if let Some(bytes) = render_thumb_jpeg(image, fallback, 240, 336) {
                ok_resp(bytes, "image/jpeg")
            } else {
                err_resp(404, "thumb not found")
            }
        }
        "/page" => {
            let src = params.get("path").map(|s| s.as_str()).unwrap_or("");
            let idx: usize = params.get("index").and_then(|s| s.parse().ok()).unwrap_or(0);
            match read_page_bytes(Path::new(src), idx) {
                Ok((bytes, mime)) => ok_resp(bytes, mime),
                Err(e) => err_resp(404, &e.to_string()),
            }
        }
        "/compare" => {
            let p = params.get("path").map(|s| s.as_str()).unwrap_or("");
            match fs::read(p) {
                Ok(bytes) => ok_resp(bytes, mime_for_name(p)),
                Err(_) => err_resp(404, "image not found"),
            }
        }
        "/cover-proxy" => {
            let url = params.get("url").cloned().unwrap_or_default();
            let id = params.get("id").cloned().unwrap_or_default();
            let client = state.client.clone();
            let res = tauri::async_runtime::block_on(fetch_cached_cover(&client, &url, &id));
            if let Some((bytes, mime)) = res {
                ok_resp(bytes, mime)
            } else {
                err_resp(404, "cover not found")
            }
        }
        _ => err_resp(404, "unknown"),
    }
}

#[cfg(target_os = "windows")]
fn apply_dark_titlebar(win: &tauri::WebviewWindow) {
    use windows::Win32::Foundation::HWND;
    use windows::Win32::Graphics::Dwm::{DwmSetWindowAttribute, DWMWA_USE_IMMERSIVE_DARK_MODE};
    if let Ok(raw) = win.hwnd() {
        let hwnd = HWND(raw.0);
        let val: i32 = 1;
        unsafe {
            let _ = DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                &val as *const i32 as *const _,
                std::mem::size_of::<i32>() as u32,
            );
        }
    }
}

pub fn run() {
    let shared = Arc::new(AppState::new());
    let proto_state = shared.clone();

    tauri::Builder::default()
        .manage(shared)
        .register_asynchronous_uri_scheme_protocol("manga", move |_ctx, req, responder| {
            let st = proto_state.clone();
            rayon::spawn(move || {
                let resp = handle_manga_protocol(&st, &req);
                responder.respond(resp);
            });
        })
        .setup(|app| {
            if let Some(win) = app.get_webview_window("main") {
                #[cfg(target_os = "windows")]
                apply_dark_titlebar(&win);
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            api_state,
            api_pick_folder,
            api_pick_file,
            api_open_explorer,
            api_set_download_dir,
            api_save_reader_prefs,
            api_library_scan,
            api_library_chapters,
            api_library_generate_covers,
            api_library_set_cover,
            api_organizer_preview,
            api_organizer_apply,
            api_search,
            api_catalog_popular,
            api_chapters,
            api_download_start,
            api_download_cancel,
            api_queue_list,
            api_queue_enqueue,
            api_queue_remove,
            api_queue_move,
            api_queue_clear,
            api_queue_process,
            api_sources_add,
            api_sources_remove,
            api_url_download,
            api_upscale_discover,
            api_upscale_start,
            api_reader_open,
            api_reader_progress,
            api_reader_compare_pair,
            api_favorites_list,
            api_favorites_add,
            api_favorites_remove,
            api_favorites_check,
            api_favorites_download_new,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Manga Studio HD");
}
