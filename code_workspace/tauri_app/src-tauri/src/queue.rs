use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs;
use std::time::{SystemTime, UNIX_EPOCH};

use crate::config::{atomic_write_text, queue_file};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QueueItem {
    pub id: String,
    pub kind: String,
    pub title: String,
    #[serde(default)]
    pub chapter: String,
    #[serde(default)]
    pub manga_id: String,
    #[serde(default)]
    pub chapter_id: String,
    #[serde(default = "def_lang")]
    pub lang: String,
    #[serde(default = "def_src")]
    pub source: String,
    #[serde(default)]
    pub dest_dir: String,
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub auto_upscale: bool,
    #[serde(default)]
    pub auto_cbz: bool,
    #[serde(default)]
    pub auto_cbz_dupla: bool,
    #[serde(default)]
    pub auto_pdf: bool,
    #[serde(default)]
    pub delete_original: bool,
    #[serde(default = "def_true")]
    pub skip_existing: bool,
    #[serde(default = "def_pending")]
    pub status: String,
    #[serde(default)]
    pub error_message: String,
    #[serde(default)]
    pub created_at: f64,
}

fn def_lang() -> String {
    "pt-br".to_string()
}
fn def_src() -> String {
    "mangadex".to_string()
}
fn def_true() -> bool {
    true
}
fn def_pending() -> String {
    "pending".to_string()
}

fn gen_id(salt: usize) -> String {
    let ns = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{:010x}", (ns ^ (salt as u128).wrapping_mul(0x9e37_79b9)) & 0xFF_FFFF_FFFF)
}

#[derive(Debug, Default)]
pub struct DownloadQueueManager {
    pub items: Vec<QueueItem>,
}

impl DownloadQueueManager {
    pub fn load() -> Self {
        let Ok(raw) = fs::read_to_string(queue_file()) else {
            return Self::default();
        };
        if let Ok(mut items) = serde_json::from_str::<Vec<QueueItem>>(&raw) {
            for it in &mut items {
                if it.status == "running" {
                    it.status = "pending".to_string();
                }
            }
            return Self { items };
        }
        Self::default()
    }

    pub fn save(&self) {
        if let Ok(json) = serde_json::to_string_pretty(&self.items) {
            let _ = atomic_write_text(&queue_file(), &json);
        }
    }

    pub fn pending_count(&self) -> usize {
        self.items.iter().filter(|it| it.status == "pending").count()
    }

    pub fn enqueue_chapters(
        &mut self,
        title: &str,
        manga_id: &str,
        chapters: &[serde_json::Value],
        lang: &str,
        source: &str,
        dest_dir: &str,
        auto_upscale: bool,
        auto_cbz: bool,
        auto_cbz_dupla: bool,
        auto_pdf: bool,
        delete_original: bool,
        skip_existing: bool,
    ) -> usize {
        let mut existing: HashSet<String> = self
            .items
            .iter()
            .filter(|it| it.kind == "mangadex_chapter" && it.status == "pending")
            .map(|it| it.chapter_id.clone())
            .collect();
        let mut added = 0;
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        for (i, ch) in chapters.iter().enumerate() {
            let ch_id = ch.get("id").and_then(|v| v.as_str()).unwrap_or("").to_string();
            if !ch_id.is_empty() && existing.contains(&ch_id) {
                continue;
            }
            let ch_num = ch
                .get("chapter")
                .and_then(|v| v.as_str().map(|s| s.to_string()).or_else(|| v.as_f64().map(|n| n.to_string())))
                .unwrap_or_default();
            self.items.push(QueueItem {
                id: gen_id(i + self.items.len()),
                kind: "mangadex_chapter".to_string(),
                title: title.to_string(),
                chapter: ch_num,
                manga_id: manga_id.to_string(),
                chapter_id: ch_id.clone(),
                lang: lang.to_string(),
                source: source.to_string(),
                dest_dir: dest_dir.to_string(),
                url: String::new(),
                auto_upscale,
                auto_cbz,
                auto_cbz_dupla,
                auto_pdf,
                delete_original,
                skip_existing,
                status: "pending".to_string(),
                error_message: String::new(),
                created_at: now,
            });
            if !ch_id.is_empty() {
                existing.insert(ch_id);
            }
            added += 1;
        }
        self.save();
        added
    }

    pub fn remove_item(&mut self, id: &str) {
        self.items.retain(|it| it.id != id);
        self.save();
    }

    pub fn move_item(&mut self, id: &str, delta: i32) {
        if let Some(idx) = self.items.iter().position(|it| it.id == id) {
            let new_idx = (idx as i32 + delta).clamp(0, self.items.len().saturating_sub(1) as i32) as usize;
            if new_idx != idx {
                let it = self.items.remove(idx);
                self.items.insert(new_idx, it);
                self.save();
            }
        }
    }

    pub fn clear_completed_or_all(&mut self, all: bool) {
        if all {
            self.items.clear();
        } else {
            self.items.retain(|it| it.status == "pending" || it.status == "running");
        }
        self.save();
    }

    pub fn next_pending(&mut self) -> Option<QueueItem> {
        for it in &mut self.items {
            if it.status == "pending" {
                it.status = "running".to_string();
                let cloned = it.clone();
                self.save();
                return Some(cloned);
            }
        }
        None
    }

    pub fn mark_status(&mut self, id: &str, status: &str, error_message: &str) {
        if let Some(it) = self.items.iter_mut().find(|it| it.id == id) {
            it.status = status.to_string();
            it.error_message = error_message.to_string();
        }
        self.save();
    }
}
