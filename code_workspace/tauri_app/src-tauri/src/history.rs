use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::config::{atomic_write_text, history_file, norm_path_key, READER_EXPORT_DIR, UNIVERSAL_ROOT_NAME};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReadingEntry {
    pub work_key: String,
    pub source_path: String,
    pub title: String,
    pub page_index: usize,
    pub total_pages: usize,
    pub updated_at: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct HistoryFilePayload {
    #[serde(default)]
    works: HashMap<String, ReadingEntry>,
    #[serde(default)]
    chapters: HashMap<String, ReadingEntry>,
}

#[derive(Debug, Default)]
pub struct ReadingHistoryManager {
    pub works: HashMap<String, ReadingEntry>,
    pub chapters: HashMap<String, ReadingEntry>,
}

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

impl ReadingHistoryManager {
    pub fn load() -> Self {
        let path = history_file();
        let Ok(raw) = fs::read_to_string(&path) else {
            return Self::default();
        };
        if let Ok(payload) = serde_json::from_str::<HistoryFilePayload>(&raw) {
            if !payload.works.is_empty() || !payload.chapters.is_empty() {
                return Self {
                    works: payload.works,
                    chapters: payload.chapters,
                };
            }
        }
        if let Ok(legacy) = serde_json::from_str::<HashMap<String, ReadingEntry>>(&raw) {
            let mut chapters = HashMap::new();
            for entry in legacy.values() {
                chapters.insert(norm_path_key(Path::new(&entry.source_path)), entry.clone());
            }
            return Self {
                works: legacy,
                chapters,
            };
        }
        Self::default()
    }

    pub fn save(&self) {
        let payload = HistoryFilePayload {
            works: self.works.clone(),
            chapters: self.chapters.clone(),
        };
        if let Ok(json) = serde_json::to_string_pretty(&payload) {
            let _ = atomic_write_text(&history_file(), &json);
        }
    }

    fn derive_work_dir(source_path: &Path, root_dir: Option<&Path>) -> PathBuf {
        let p = std::fs::canonicalize(source_path).unwrap_or_else(|_| source_path.to_path_buf());
        if let Some(root) = root_dir {
            let r = std::fs::canonicalize(root).unwrap_or_else(|_| root.to_path_buf());
            if let Ok(rel) = p.strip_prefix(&r) {
                if let Some(first) = rel.components().next() {
                    let s = first.as_os_str().to_string_lossy();
                    if s != UNIVERSAL_ROOT_NAME {
                        return r.join(first);
                    }
                }
            }
        }
        if let Some(parent) = p.parent() {
            if parent.file_name().and_then(|s| s.to_str()) == Some(READER_EXPORT_DIR) {
                if let Some(gp) = parent.parent() {
                    return gp.to_path_buf();
                }
            }
            return parent.to_path_buf();
        }
        p
    }

    pub fn record_progress(
        &mut self,
        source_path: &Path,
        title: &str,
        page_index: usize,
        total_pages: usize,
        root_dir: Option<&Path>,
        persist: bool,
    ) -> ReadingEntry {
        let work_dir = Self::derive_work_dir(source_path, root_dir);
        let work_key = norm_path_key(&work_dir);
        let chap_key = norm_path_key(source_path);
        let entry = ReadingEntry {
            work_key: work_dir.to_string_lossy().to_string(),
            source_path: source_path.to_string_lossy().to_string(),
            title: title.to_string(),
            page_index,
            total_pages: total_pages.max(1),
            updated_at: now_secs(),
        };
        self.works.insert(work_key, entry.clone());
        self.chapters.insert(chap_key, entry.clone());
        if persist {
            self.save();
        }
        entry
    }

    pub fn get_latest(&self) -> Option<ReadingEntry> {
        self.works
            .values()
            .filter(|e| Path::new(&e.source_path).exists())
            .max_by(|a, b| a.updated_at.total_cmp(&b.updated_at))
            .cloned()
    }

    pub fn get_for_work(&self, work_dir: &Path) -> Option<ReadingEntry> {
        let entry = self.works.get(&norm_path_key(work_dir))?;
        if Path::new(&entry.source_path).exists() {
            Some(entry.clone())
        } else {
            None
        }
    }

    pub fn get_for_chapter(&self, source_path: &Path) -> Option<ReadingEntry> {
        let key = norm_path_key(source_path);
        if let Some(e) = self.chapters.get(&key) {
            if Path::new(&e.source_path).exists() {
                return Some(e.clone());
            }
        }
        let target_clean = source_path.to_string_lossy().to_lowercase();
        for e in self.works.values() {
            if e.source_path.to_lowercase() == target_clean && Path::new(&e.source_path).exists() {
                return Some(e.clone());
            }
        }
        None
    }
}
