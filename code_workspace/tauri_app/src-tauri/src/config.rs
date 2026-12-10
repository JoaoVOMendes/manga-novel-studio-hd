use serde::{Deserialize, Serialize};
use sha1::{Digest, Sha1};
use std::cmp::Ordering;
use std::fs;
use std::path::{Path, PathBuf};

pub const APP_VERSION: &str = "3.2.0";
pub const HD_SUFFIX: &str = " [HD-Upscaled]";
pub const UNIVERSAL_ROOT_NAME: &str = "Manga_Downloads_Universal";
pub const READER_EXPORT_DIR: &str = "_Leitura (CBZ-PDF)";

pub fn is_image_ext(path: &Path) -> bool {
    matches!(
        path.extension().and_then(|s| s.to_str()).map(|s| s.to_ascii_lowercase()).as_deref(),
        Some("jpg" | "jpeg" | "png" | "webp" | "bmp" | "gif" | "avif")
    )
}

pub fn user_home() -> PathBuf {
    dirs::home_dir().unwrap_or_else(|| PathBuf::from("."))
}

pub fn downloads_dir() -> PathBuf {
    dirs::download_dir().unwrap_or_else(|| user_home().join("Downloads"))
}

pub fn tools_dir() -> PathBuf {
    let p = user_home().join(".manga_tools");
    let _ = fs::create_dir_all(&p);
    p
}

pub fn cover_cache_dir() -> PathBuf {
    let p = tools_dir().join("cover_cache");
    let _ = fs::create_dir_all(&p);
    p
}

pub fn thumb_cache_dir() -> PathBuf {
    let p = tools_dir().join("thumb_cache");
    let _ = fs::create_dir_all(&p);
    p
}

pub fn settings_file() -> PathBuf {
    tools_dir().join("manga_settings.json")
}

pub fn history_file() -> PathBuf {
    tools_dir().join("manga_reading_history.json")
}

pub fn queue_file() -> PathBuf {
    tools_dir().join("manga_download_queue.json")
}

pub fn favorites_file() -> PathBuf {
    tools_dir().join("manga_favorites.json")
}

pub fn sources_file() -> PathBuf {
    tools_dir().join("manga_sources.json")
}

pub fn atomic_write_text(path: &Path, content: &str) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp = path.with_extension("tmp");
    fs::write(&tmp, content.as_bytes())?;
    let _ = fs::remove_file(path);
    fs::rename(&tmp, path)
}

pub fn clean_filename(name: &str) -> String {
    let invalid = ['\\', '/', ':', '*', '?', '"', '<', '>', '|'];
    let filtered: String = name.chars().filter(|c| !invalid.contains(c)).collect();
    let collapsed = filtered.split_whitespace().collect::<Vec<_>>().join(" ");
    let trimmed = collapsed.trim_matches(|c| c == '.' || c == ' ').to_string();
    if trimmed.is_empty() {
        "Manga".to_string()
    } else {
        trimmed
    }
}

pub fn pad_chapter_label(raw: &str, width: usize) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return "000".to_string();
    }
    let sep_pos = trimmed.find(|c| c == '.' || c == '_' || c == '-');
    let (main_part, dec_part) = match sep_pos {
        Some(idx) => (&trimmed[..idx], &trimmed[idx..]),
        None => (trimmed, ""),
    };
    if !main_part.is_empty()
        && main_part.chars().all(|c| c.is_ascii_digit())
        && (dec_part.is_empty() || dec_part[1..].chars().all(|c| c.is_ascii_digit()))
    {
        return format!("{:0>width$}{}", main_part, dec_part, width = width);
    }
    clean_filename(trimmed)
}

pub fn natural_cmp(a: &str, b: &str) -> Ordering {
    let mut ia = a.chars().peekable();
    let mut ib = b.chars().peekable();
    loop {
        match (ia.peek(), ib.peek()) {
            (None, None) => return Ordering::Equal,
            (None, Some(_)) => return Ordering::Less,
            (Some(_), None) => return Ordering::Greater,
            (Some(&ca), Some(&cb)) => {
                if ca.is_ascii_digit() && cb.is_ascii_digit() {
                    let mut na = String::new();
                    while let Some(&c) = ia.peek() {
                        if c.is_ascii_digit() {
                            na.push(c);
                            ia.next();
                        } else {
                            break;
                        }
                    }
                    let mut nb = String::new();
                    while let Some(&c) = ib.peek() {
                        if c.is_ascii_digit() {
                            nb.push(c);
                            ib.next();
                        } else {
                            break;
                        }
                    }
                    let va: u128 = na.parse().unwrap_or(0);
                    let vb: u128 = nb.parse().unwrap_or(0);
                    match va.cmp(&vb) {
                        Ordering::Equal => match na.len().cmp(&nb.len()) {
                            Ordering::Equal => {}
                            ord => return ord,
                        },
                        ord => return ord,
                    }
                } else {
                    ia.next();
                    ib.next();
                    let la = ca.to_ascii_lowercase();
                    let lb = cb.to_ascii_lowercase();
                    if la != lb {
                        return la.cmp(&lb);
                    }
                }
            }
        }
    }
}

pub fn norm_path_key(path: &Path) -> String {
    let abs = std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let s = abs.to_string_lossy().replace('/', "\\");
    s.strip_prefix("\\\\?\\").unwrap_or(&s).to_lowercase()
}

pub fn sha1_short(input: &str) -> String {
    let mut hasher = Sha1::new();
    hasher.update(input.as_bytes());
    let res = hasher.finalize();
    res.iter().take(10).map(|b| format!("{:02x}", b)).collect()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReaderPrefs {
    #[serde(default = "default_mode")]
    pub mode: String,
    #[serde(default = "default_fit")]
    pub fit_mode: String,
    #[serde(default = "default_zoom")]
    pub zoom: f64,
}

fn default_mode() -> String {
    "single".to_string()
}
fn default_fit() -> String {
    "contain".to_string()
}
fn default_zoom() -> f64 {
    1.0
}

impl Default for ReaderPrefs {
    fn default() -> Self {
        Self {
            mode: default_mode(),
            fit_mode: default_fit(),
            zoom: 1.0,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SettingsData {
    #[serde(default)]
    pub download_dir: String,
    #[serde(default)]
    pub reader_prefs: ReaderPrefs,
}

pub fn load_settings() -> SettingsData {
    let path = settings_file();
    if let Ok(raw) = fs::read_to_string(&path) {
        if let Ok(mut parsed) = serde_json::from_str::<SettingsData>(&raw) {
            if parsed.download_dir.is_empty() || !Path::new(&parsed.download_dir).is_dir() {
                parsed.download_dir = downloads_dir().to_string_lossy().to_string();
            }
            return parsed;
        }
    }
    SettingsData {
        download_dir: downloads_dir().to_string_lossy().to_string(),
        reader_prefs: ReaderPrefs::default(),
    }
}

pub fn save_settings(settings: &SettingsData) {
    if let Ok(json) = serde_json::to_string_pretty(settings) {
        let _ = atomic_write_text(&settings_file(), &json);
    }
}

pub fn load_download_dir() -> PathBuf {
    let s = load_settings();
    let p = PathBuf::from(&s.download_dir);
    if p.is_dir() {
        p
    } else {
        downloads_dir()
    }
}

pub fn save_download_dir(dir: &Path) -> PathBuf {
    let _ = fs::create_dir_all(dir);
    let mut s = load_settings();
    s.download_dir = dir.to_string_lossy().to_string();
    save_settings(&s);
    dir.to_path_buf()
}

pub fn save_reader_prefs(prefs: ReaderPrefs) -> ReaderPrefs {
    let mut s = load_settings();
    s.reader_prefs = ReaderPrefs {
        mode: if matches!(prefs.mode.as_str(), "single" | "double_rtl" | "webtoon") {
            prefs.mode
        } else {
            "single".to_string()
        },
        fit_mode: if matches!(prefs.fit_mode.as_str(), "contain" | "width" | "65" | "original") {
            prefs.fit_mode
        } else {
            "contain".to_string()
        },
        zoom: prefs.zoom.clamp(0.4, 3.5),
    };
    save_settings(&s);
    s.reader_prefs
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OnlineSource {
    pub name: String,
    pub url: String,
    #[serde(default)]
    pub search_tpl: String,
}

pub fn default_online_sources() -> Vec<OnlineSource> {
    vec![
        OnlineSource {
            name: "Manga Livre .blog (PT-BR)".into(),
            url: "https://mangalivre.blog".into(),
            search_tpl: "https://mangalivre.blog/?s={q}".into(),
        },
        OnlineSource {
            name: "Manga Livre .to (PT-BR)".into(),
            url: "https://mangalivre.to".into(),
            search_tpl: "https://mangalivre.to/?s={q}&post_type=wp-manga".into(),
        },
        OnlineSource {
            name: "Manhastro (PT-BR)".into(),
            url: "https://manhastro.net".into(),
            search_tpl: "https://manhastro.net/".into(),
        },
        OnlineSource {
            name: "ArthurScan (PT-BR)".into(),
            url: "https://arthurscan.xyz".into(),
            search_tpl: "https://arthurscan.xyz/?s={q}&post_type=wp-manga".into(),
        },
        OnlineSource {
            name: "Fliptru (PT-BR Indie)".into(),
            url: "https://fliptru.com.br".into(),
            search_tpl: "https://fliptru.com.br/pesquisa?q={q}".into(),
        },
        OnlineSource {
            name: "Webtoons (PT-BR)".into(),
            url: "https://www.webtoons.com/pt/".into(),
            search_tpl: "https://www.webtoons.com/pt/search?keyword={q}".into(),
        },
        OnlineSource {
            name: "MangaDex (Global API)".into(),
            url: "https://mangadex.org".into(),
            search_tpl: "https://mangadex.org/search?q={q}".into(),
        },
        OnlineSource {
            name: "WeebCentral (EN HD)".into(),
            url: "https://weebcentral.com".into(),
            search_tpl: "https://weebcentral.com/search?text={q}".into(),
        },
        OnlineSource {
            name: "MangaPill (EN)".into(),
            url: "https://mangapill.com".into(),
            search_tpl: "https://mangapill.com/search?q={q}".into(),
        },
        OnlineSource {
            name: "MangaKatana (EN)".into(),
            url: "https://mangakatana.com".into(),
            search_tpl: "https://mangakatana.com/?search={q}&search_by=book_name".into(),
        },
        OnlineSource {
            name: "AsuraScans (EN Manhwa)".into(),
            url: "https://asurascans.com".into(),
            search_tpl: "https://asurascans.com/browse?search={q}".into(),
        },
    ]
}

pub fn load_online_sources() -> Vec<OnlineSource> {
    if let Ok(raw) = fs::read_to_string(sources_file()) {
        if let Ok(list) = serde_json::from_str::<Vec<OnlineSource>>(&raw) {
            if !list.is_empty() {
                return list;
            }
        }
    }
    default_online_sources()
}

pub fn save_online_sources(sources: &[OnlineSource]) {
    if let Ok(json) = serde_json::to_string_pretty(sources) {
        let _ = atomic_write_text(&sources_file(), &json);
    }
}
