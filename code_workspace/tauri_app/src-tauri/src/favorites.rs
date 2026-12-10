use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;

use crate::config::{atomic_write_text, favorites_file};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FavoriteEntry {
    pub title: String,
    #[serde(default = "def_src")]
    pub source: String,
    #[serde(default)]
    pub cover_url: String,
    #[serde(default)]
    pub last_known_chapter: String,
    #[serde(default)]
    pub has_new: bool,
}

fn def_src() -> String {
    "mangadex".to_string()
}

pub fn load_favorites() -> HashMap<String, FavoriteEntry> {
    let Ok(raw) = fs::read_to_string(favorites_file()) else {
        return HashMap::new();
    };
    serde_json::from_str(&raw).unwrap_or_default()
}

pub fn save_favorites(favs: &HashMap<String, FavoriteEntry>) {
    if let Ok(json) = serde_json::to_string_pretty(favs) {
        let _ = atomic_write_text(&favorites_file(), &json);
    }
}
