use image::imageops::FilterType;
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use zip::ZipArchive;

use crate::config::{
    clean_filename, is_image_ext, natural_cmp, pad_chapter_label, sha1_short, thumb_cache_dir,
    HD_SUFFIX, READER_EXPORT_DIR, UNIVERSAL_ROOT_NAME,
};

const TEMP_SUFFIXES: &[&str] = &[" [Preprocessed]", "_temp_stitched_cbz"];

#[derive(Debug, Clone, Serialize)]
pub struct WorkEntryDto {
    pub name: String,
    pub path: String,
    pub kind: String,
    pub chapters_count: usize,
    pub hd_count: usize,
    pub cbz_count: usize,
    pub pdf_count: usize,
    pub temp_count: usize,
    pub size_mb: f64,
    pub status_label: String,
    pub cover_path: String,
    pub sample_reader_path: String,
    pub thumb_url: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ChapterEntryDto {
    pub name: String,
    pub path: String,
    pub cover_image_path: String,
    pub pages_count: usize,
    pub is_hd: bool,
    pub has_cbz: bool,
    pub has_pdf: bool,
    pub size_mb: f64,
    pub badge_label: String,
    pub thumb_url: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct UpscaleTargetDto {
    pub path: String,
    pub work: String,
    pub name: String,
    pub pages: usize,
    pub already_hd: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OrgActionDto {
    pub kind: String,
    pub source: String,
    pub target: String,
    pub description: String,
    pub reclaim_bytes: u64,
}

pub fn find_work_cover(work_dir: &Path) -> Option<PathBuf> {
    for ext in ["jpg", "jpeg", "png", "webp"] {
        let p = work_dir.join(format!("cover.{ext}"));
        if p.is_file() {
            return Some(p);
        }
    }
    None
}

pub fn iter_image_files(folder: &Path) -> Vec<PathBuf> {
    let Ok(rd) = fs::read_dir(folder) else {
        return Vec::new();
    };
    let mut files: Vec<PathBuf> = rd
        .filter_map(|e| e.ok())
        .map(|e| e.path())
        .filter(|p| p.is_file() && is_image_ext(p))
        .collect();
    files.sort_by(|a, b| {
        let na = a.file_name().and_then(|s| s.to_str()).unwrap_or("");
        let nb = b.file_name().and_then(|s| s.to_str()).unwrap_or("");
        natural_cmp(na, nb)
    });
    files
}

fn has_direct_images(folder: &Path, ignore_cover: bool) -> bool {
    let Ok(rd) = fs::read_dir(folder) else {
        return false;
    };
    for ent in rd.flatten() {
        let p = ent.path();
        if p.is_file() && is_image_ext(&p) {
            if ignore_cover {
                let stem = p.file_stem().and_then(|s| s.to_str()).unwrap_or("");
                if stem.eq_ignore_ascii_case("cover") {
                    continue;
                }
            }
            return true;
        }
    }
    false
}

fn has_manga_content(folder: &Path) -> bool {
    if has_direct_images(folder, true) {
        return true;
    }
    let Ok(rd) = fs::read_dir(folder) else {
        return false;
    };
    for ent in rd.flatten() {
        let p = ent.path();
        if p.is_dir() && has_direct_images(&p, false) {
            return true;
        }
        if p.is_file() {
            if let Some(ext) = p.extension().and_then(|s| s.to_str()).map(|s| s.to_ascii_lowercase()) {
                if ext == "cbz" || ext == "pdf" {
                    return true;
                }
            }
        }
    }
    false
}

pub fn make_thumb_url(image_path: Option<&Path>, fallback_source: Option<&Path>) -> String {
    let img = image_path.map(|p| p.to_string_lossy().to_string()).unwrap_or_default();
    let fb = fallback_source.map(|p| p.to_string_lossy().to_string()).unwrap_or_default();
    if img.is_empty() && fb.is_empty() {
        return String::new();
    }
    format!(
        "http://manga.localhost/thumb?image={}&fallback={}",
        urlencoding::encode(&img),
        urlencoding::encode(&fb)
    )
}

fn analyze_work_dir(work_dir: &Path, kind: &str) -> WorkEntryDto {
    let mut total_bytes: u64 = 0;
    let mut cbz_count = 0usize;
    let mut pdf_count = 0usize;
    let mut temp_count = 0usize;
    let mut hd_count = 0usize;
    let mut chapters_dirs = 0usize;
    let mut first_cbz: Option<PathBuf> = None;
    let mut first_img_dir: Option<PathBuf> = None;

    let mut stack = vec![work_dir.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(rd) = fs::read_dir(&dir) else {
            continue;
        };
        for ent in rd.flatten() {
            let p = ent.path();
            let Ok(md) = ent.metadata() else {
                continue;
            };
            if md.is_file() {
                total_bytes += md.len();
                if let Some(ext) = p.extension().and_then(|s| s.to_str()).map(|s| s.to_ascii_lowercase()) {
                    if ext == "cbz" {
                        cbz_count += 1;
                        if first_cbz.is_none() {
                            first_cbz = Some(p);
                        }
                    } else if ext == "pdf" {
                        pdf_count += 1;
                    }
                }
            } else if md.is_dir() {
                let name = ent.file_name().to_string_lossy().to_string();
                if TEMP_SUFFIXES.iter().any(|s| name.ends_with(s)) {
                    temp_count += 1;
                } else {
                    if name != READER_EXPORT_DIR && has_direct_images(&p, false) {
                        chapters_dirs += 1;
                        if name.ends_with(HD_SUFFIX) {
                            hd_count += 1;
                        }
                        if first_img_dir.is_none() {
                            first_img_dir = Some(p.clone());
                        }
                    }
                    stack.push(p);
                }
            }
        }
    }

    if has_direct_images(work_dir, true) {
        chapters_dirs += 1;
        if first_img_dir.is_none() {
            first_img_dir = Some(work_dir.to_path_buf());
        }
    }

    let cover_path = find_work_cover(work_dir);
    let sample = first_cbz.or(first_img_dir);
    let chapters_count = if chapters_dirs > 0 { chapters_dirs } else { cbz_count.max(pdf_count) };
    let mut status_parts = Vec::new();
    if hd_count > 0 {
        status_parts.push(format!("{hd_count} HD"));
    }
    if cbz_count > 0 {
        status_parts.push(format!("{cbz_count} CBZ"));
    }
    if pdf_count > 0 {
        status_parts.push(format!("{pdf_count} PDF"));
    }
    if temp_count > 0 {
        status_parts.push(format!("{temp_count} Temp"));
    }
    let status_label = if status_parts.is_empty() {
        "Somente Imagens".to_string()
    } else {
        status_parts.join(" | ")
    };

    let thumb_url = make_thumb_url(cover_path.as_deref(), sample.as_deref());
    WorkEntryDto {
        name: work_dir.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default(),
        path: work_dir.to_string_lossy().to_string(),
        kind: kind.to_string(),
        chapters_count,
        hd_count,
        cbz_count,
        pdf_count,
        temp_count,
        size_mb: ((total_bytes as f64 / (1024.0 * 1024.0)) * 10.0).round() / 10.0,
        status_label,
        cover_path: cover_path.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        sample_reader_path: sample.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        thumb_url,
    }
}

pub fn scan_library(root: &Path) -> Vec<WorkEntryDto> {
    if !root.is_dir() {
        return Vec::new();
    }
    let Ok(rd) = fs::read_dir(root) else {
        return Vec::new();
    };
    let mut dirs: Vec<PathBuf> = rd
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_dir())
        .collect();
    dirs.sort_by(|a, b| {
        let na = a.file_name().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
        let nb = b.file_name().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
        na.cmp(&nb)
    });

    let mut entries: Vec<WorkEntryDto> = dirs
        .par_iter()
        .filter_map(|item| {
            let name = item.file_name().and_then(|s| s.to_str()).unwrap_or("");
            if name == UNIVERSAL_ROOT_NAME {
                let ent = analyze_work_dir(item, "universal");
                if ent.size_mb > 0.0 || ent.chapters_count > 0 {
                    return Some(ent);
                }
                return None;
            }
            if !has_manga_content(item) {
                return None;
            }
            let kind = if has_direct_images(item, true) { "solta" } else { "obra" };
            Some(analyze_work_dir(item, kind))
        })
        .collect();

    entries.sort_by(|a, b| a.name.to_lowercase().cmp(&b.name.to_lowercase()));
    entries
}

pub fn scan_work_chapters(work_dir: &Path) -> Vec<ChapterEntryDto> {
    if !work_dir.is_dir() {
        return Vec::new();
    }
    let work_cover = find_work_cover(work_dir);
    let mut chapters: Vec<ChapterEntryDto> = Vec::new();
    let mut seen_stems: HashSet<String> = HashSet::new();

    let mut all_items = Vec::new();
    let mut stack = vec![work_dir.to_path_buf()];
    while let Some(d) = stack.pop() {
        if let Ok(rd) = fs::read_dir(&d) {
            for ent in rd.flatten() {
                let p = ent.path();
                if p.is_dir() {
                    stack.push(p.clone());
                }
                all_items.push(p);
            }
        }
    }

    for item in &all_items {
        if !item.is_dir() {
            continue;
        }
        let name = item.file_name().and_then(|s| s.to_str()).unwrap_or("");
        if name == READER_EXPORT_DIR || TEMP_SUFFIXES.iter().any(|s| name.ends_with(s)) {
            continue;
        }
        let imgs = iter_image_files(item);
        if imgs.is_empty() {
            continue;
        }
        seen_stems.insert(name.to_lowercase());
        let total_bytes: u64 = imgs.iter().filter_map(|f| fs::metadata(f).ok().map(|m| m.len())).sum();
        let has_cbz = work_dir.join(format!("{name}.cbz")).is_file()
            || item.join(format!("{name}.cbz")).is_file()
            || work_dir.join(READER_EXPORT_DIR).join(format!("{name}.cbz")).is_file();
        let has_pdf = work_dir.join(format!("{name}.pdf")).is_file()
            || item.join(format!("{name}.pdf")).is_file()
            || work_dir.join(READER_EXPORT_DIR).join(format!("{name}.pdf")).is_file();
        let cov = work_cover.as_ref().or_else(|| imgs.first()).cloned();
        let is_hd = name.ends_with(HD_SUFFIX);
        let mut tags = Vec::new();
        if is_hd {
            tags.push("HD".to_string());
        }
        if has_cbz {
            tags.push("CBZ".to_string());
        }
        if has_pdf {
            tags.push("PDF".to_string());
        }
        tags.push(format!("{} pág", imgs.len()));
        let badge_label = tags.join(" · ");
        let thumb_url = make_thumb_url(cov.as_deref(), Some(item.as_path()));
        chapters.push(ChapterEntryDto {
            name: name.to_string(),
            path: item.to_string_lossy().to_string(),
            cover_image_path: cov.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
            pages_count: imgs.len(),
            is_hd,
            has_cbz,
            has_pdf,
            size_mb: ((total_bytes as f64 / (1024.0 * 1024.0)) * 10.0).round() / 10.0,
            badge_label,
            thumb_url,
        });
    }

    if has_direct_images(work_dir, true) {
        let imgs: Vec<PathBuf> = iter_image_files(work_dir)
            .into_iter()
            .filter(|f| !f.file_stem().and_then(|s| s.to_str()).unwrap_or("").eq_ignore_ascii_case("cover"))
            .collect();
        if !imgs.is_empty() {
            let total_bytes: u64 = imgs.iter().filter_map(|f| fs::metadata(f).ok().map(|m| m.len())).sum();
            let cov = work_cover.as_ref().or_else(|| imgs.first()).cloned();
            let name = work_dir.file_name().and_then(|s| s.to_str()).unwrap_or("Imagens").to_string();
            chapters.push(ChapterEntryDto {
                name,
                path: work_dir.to_string_lossy().to_string(),
                cover_image_path: cov.as_deref().map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
                pages_count: imgs.len(),
                is_hd: false,
                has_cbz: false,
                has_pdf: false,
                size_mb: ((total_bytes as f64 / (1024.0 * 1024.0)) * 10.0).round() / 10.0,
                badge_label: format!("{} pág", imgs.len()),
                thumb_url: make_thumb_url(cov.as_deref(), Some(work_dir)),
            });
        }
    }

    for item in &all_items {
        if !item.is_file() {
            continue;
        }
        let ext = item.extension().and_then(|s| s.to_str()).map(|s| s.to_ascii_lowercase()).unwrap_or_default();
        if ext != "cbz" && ext != "pdf" {
            continue;
        }
        let stem = item.file_stem().and_then(|s| s.to_str()).unwrap_or("").to_string();
        if seen_stems.contains(&stem.to_lowercase()) {
            continue;
        }
        let sz = fs::metadata(item).map(|m| m.len()).unwrap_or(0);
        let size_mb = ((sz as f64 / (1024.0 * 1024.0)) * 10.0).round() / 10.0;
        let is_hd = stem.ends_with(HD_SUFFIX);
        let mut tags = Vec::new();
        if is_hd {
            tags.push("HD".to_string());
        }
        tags.push(ext.to_ascii_uppercase());
        tags.push(format!("{size_mb:.1} MB"));
        chapters.push(ChapterEntryDto {
            name: stem,
            path: item.to_string_lossy().to_string(),
            cover_image_path: work_cover.as_deref().map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
            pages_count: 0,
            is_hd,
            has_cbz: ext == "cbz",
            has_pdf: ext == "pdf",
            size_mb,
            badge_label: tags.join(" · "),
            thumb_url: make_thumb_url(work_cover.as_deref(), Some(item.as_path())),
        });
    }

    chapters.sort_by(|a, b| natural_cmp(&a.name, &b.name));
    chapters
}

pub fn discover_upscale_targets(root: &Path) -> Vec<UpscaleTargetDto> {
    if !root.is_dir() {
        return Vec::new();
    }
    let mut found = Vec::new();
    fn walk(root: &Path, cur: &Path, depth: usize, found: &mut Vec<UpscaleTargetDto>) {
        let Ok(rd) = fs::read_dir(cur) else {
            return;
        };
        let mut img_count = 0usize;
        let mut subdirs = Vec::new();
        for ent in rd.flatten() {
            let p = ent.path();
            if p.is_file() && is_image_ext(&p) {
                let stem = p.file_stem().and_then(|s| s.to_str()).unwrap_or("");
                if !stem.eq_ignore_ascii_case("cover") {
                    img_count += 1;
                }
            } else if p.is_dir() {
                let name = ent.file_name().to_string_lossy().to_string();
                if name != READER_EXPORT_DIR
                    && !name.ends_with(HD_SUFFIX)
                    && !TEMP_SUFFIXES.iter().any(|s| name.ends_with(s))
                {
                    subdirs.push(p);
                }
            }
        }
        if img_count > 0 {
            let work = match cur.strip_prefix(root) {
                Ok(rel) if rel.components().count() > 1 => rel
                    .components()
                    .next()
                    .map(|c| c.as_os_str().to_string_lossy().to_string())
                    .unwrap_or_default(),
                _ => {
                    if cur == root {
                        root.file_name().and_then(|s| s.to_str()).unwrap_or("Capítulo").to_string()
                    } else {
                        cur.parent()
                            .and_then(|p| p.file_name())
                            .and_then(|s| s.to_str())
                            .unwrap_or("Obra")
                            .to_string()
                    }
                }
            };
            let cname = cur.file_name().and_then(|s| s.to_str()).unwrap_or("Capítulo").to_string();
            let hd_exists = cur
                .parent()
                .map(|p| p.join(format!("{cname}{HD_SUFFIX}")).is_dir())
                .unwrap_or(false);
            found.push(UpscaleTargetDto {
                path: cur.to_string_lossy().to_string(),
                work,
                name: cname,
                pages: img_count,
                already_hd: hd_exists,
            });
            return;
        }
        if depth < 4 {
            for sub in subdirs {
                walk(root, &sub, depth + 1, found);
            }
        }
    }
    walk(root, root, 0, &mut found);
    found.sort_by(|a, b| {
        a.work
            .to_lowercase()
            .cmp(&b.work.to_lowercase())
            .then_with(|| natural_cmp(&a.name, &b.name))
    });
    found
}

pub fn render_thumb_jpeg(image_path: &str, fallback_source: &str, max_w: u32, max_h: u32) -> Option<Vec<u8>> {
    let target_str = if !image_path.is_empty() { image_path } else { fallback_source };
    if target_str.is_empty() {
        return None;
    }
    let mtime = fs::metadata(target_str)
        .ok()
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let key = sha1_short(&format!("{image_path}|{fallback_source}|{mtime}|{max_w}x{max_h}"));
    let cache_file = thumb_cache_dir().join(format!("{key}.jpg"));
    if let Ok(bytes) = fs::read(&cache_file) {
        return Some(bytes);
    }

    let img = if !image_path.is_empty() && Path::new(image_path).is_file() {
        image::open(image_path).ok()?
    } else if !fallback_source.is_empty() {
        let fb = Path::new(fallback_source);
        if fb.is_dir() {
            let first = iter_image_files(fb).into_iter().next()?;
            image::open(first).ok()?
        } else if fb.is_file()
            && fb
                .extension()
                .and_then(|s| s.to_str())
                .map(|s| s.eq_ignore_ascii_case("cbz") || s.eq_ignore_ascii_case("zip"))
                .unwrap_or(false)
        {
            let file = fs::File::open(fb).ok()?;
            let mut archive = ZipArchive::new(file).ok()?;
            let mut names: Vec<String> = (0..archive.len())
                .filter_map(|i| {
                    let entry = archive.by_index(i).ok()?;
                    let n = entry.name().to_string();
                    if !n.ends_with('/') && is_image_ext(Path::new(&n)) {
                        Some(n)
                    } else {
                        None
                    }
                })
                .collect();
            names.sort_by(|a, b| natural_cmp(a, b));
            let first_name = names.into_iter().next()?;
            let mut entry = archive.by_name(&first_name).ok()?;
            let mut buf = Vec::new();
            entry.read_to_end(&mut buf).ok()?;
            image::load_from_memory(&buf).ok()?
        } else {
            return None;
        }
    } else {
        return None;
    };

    let thumb = img.resize_to_fill(max_w, max_h, FilterType::Triangle);
    let rgb = thumb.to_rgb8();
    let mut out = Vec::new();
    let mut enc = image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 85);
    enc.encode_image(&rgb).ok()?;
    let _ = fs::write(&cache_file, &out);
    Some(out)
}

pub fn normalize_chapter_dirname(name: &str) -> String {
    let re_hd = regex::Regex::new(r"(?i)\s*\[HD-Upscaled\]\s*$").unwrap();
    let is_hd = re_hd.is_match(name);
    let base = re_hd.replace(name, "").trim().to_string();
    let re_ch = regex::Regex::new(r"(?i)^(?:cap[ií]tulo|cap\.?|ch\.?|chapter)\s*0*(\d+(?:[._-]\d+)?)(.*)$").unwrap();
    let norm = if let Some(cap) = re_ch.captures(&base) {
        let num = cap.get(1).map(|m| m.as_str()).unwrap_or("0");
        let rest = cap.get(2).map(|m| m.as_str()).unwrap_or("").trim();
        let lang = regex::Regex::new(r"\(([^)]+)\)").unwrap().captures(rest).and_then(|c| c.get(1)).map(|m| m.as_str().to_uppercase());
        let suffix = if let Some(l) = lang { format!(" ({l})") } else if !rest.is_empty() { format!(" {rest}") } else { String::new() };
        format!("Capitulo {}{suffix}", pad_chapter_label(num, 3))
    } else {
        base
    };
    if is_hd { format!("{norm}{HD_SUFFIX}") } else { norm }
}

fn dir_size_bytes(path: &Path) -> u64 {
    if path.is_file() {
        return fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    }
    let mut total = 0u64;
    let mut stack = vec![path.to_path_buf()];
    while let Some(d) = stack.pop() {
        if let Ok(rd) = fs::read_dir(&d) {
            for ent in rd.flatten() {
                let p = ent.path();
                if let Ok(md) = ent.metadata() {
                    if md.is_file() {
                        total += md.len();
                    } else if md.is_dir() {
                        stack.push(p);
                    }
                }
            }
        }
    }
    total
}

pub fn plan_organization(
    root_dir: &Path,
    normalize_names: bool,
    consolidate_universal: bool,
    collect_exports: bool,
    cleanup_temp: bool,
    cleanup_original_if_hd: bool,
) -> Vec<OrgActionDto> {
    if !root_dir.is_dir() {
        return Vec::new();
    }
    let mut actions = Vec::new();
    let Ok(rd) = fs::read_dir(root_dir) else {
        return actions;
    };
    let mut top_dirs: Vec<PathBuf> = rd.flatten().map(|e| e.path()).filter(|p| p.is_dir()).collect();
    top_dirs.sort();

    if consolidate_universal {
        let univ = root_dir.join(UNIVERSAL_ROOT_NAME);
        if univ.is_dir() {
            if let Ok(urd) = fs::read_dir(&univ) {
                for ent in urd.flatten() {
                    let p = ent.path();
                    if p.is_dir() {
                        let name = p.file_name().and_then(|s| s.to_str()).unwrap_or("");
                        let dest = root_dir.join(clean_filename(name));
                        if !dest.exists() {
                            actions.push(OrgActionDto {
                                kind: "move_universal".into(),
                                source: p.to_string_lossy().into(),
                                target: dest.to_string_lossy().into(),
                                description: format!("Consolidar '{name}' para pasta principal"),
                                reclaim_bytes: 0,
                            });
                        }
                    }
                }
            }
        }
    }

    for work in top_dirs {
        let wname = work.file_name().and_then(|s| s.to_str()).unwrap_or("");
        if wname == UNIVERSAL_ROOT_NAME {
            continue;
        }
        let Ok(crd) = fs::read_dir(&work) else {
            continue;
        };
        for ent in crd.flatten() {
            let p = ent.path();
            let name = ent.file_name().to_string_lossy().to_string();
            if p.is_dir() {
                if cleanup_temp && TEMP_SUFFIXES.iter().any(|s| name.ends_with(s)) {
                    actions.push(OrgActionDto {
                        kind: "cleanup_temp".into(),
                        source: p.to_string_lossy().into(),
                        target: String::new(),
                        description: format!("Apagar temporária {wname}/{name}"),
                        reclaim_bytes: dir_size_bytes(&p),
                    });
                    continue;
                }
                if cleanup_original_if_hd && !name.ends_with(HD_SUFFIX) {
                    let hd_sib = work.join(format!("{name}{HD_SUFFIX}"));
                    if hd_sib.is_dir() && has_direct_images(&hd_sib, false) {
                        actions.push(OrgActionDto {
                            kind: "cleanup_original".into(),
                            source: p.to_string_lossy().into(),
                            target: String::new(),
                            description: format!("Remover original já remasterizado: {wname}/{name}"),
                            reclaim_bytes: dir_size_bytes(&p),
                        });
                        continue;
                    }
                }
                if normalize_names && name != READER_EXPORT_DIR {
                    let norm = normalize_chapter_dirname(&name);
                    if norm != name {
                        let dst = work.join(&norm);
                        if !dst.exists() {
                            actions.push(OrgActionDto {
                                kind: "rename".into(),
                                source: p.to_string_lossy().into(),
                                target: dst.to_string_lossy().into(),
                                description: format!("Renomear {wname}/{name} → {norm}"),
                                reclaim_bytes: 0,
                            });
                        }
                    }
                }
            } else if collect_exports && p.is_file() {
                let ext = p.extension().and_then(|s| s.to_str()).unwrap_or("").to_ascii_lowercase();
                if ext == "cbz" || ext == "pdf" {
                    let dst = work.join(READER_EXPORT_DIR).join(&name);
                    if !dst.exists() {
                        actions.push(OrgActionDto {
                            kind: "collect_exports".into(),
                            source: p.to_string_lossy().into(),
                            target: dst.to_string_lossy().into(),
                            description: format!("Mover {wname}/{name} → {READER_EXPORT_DIR}/"),
                            reclaim_bytes: 0,
                        });
                    }
                }
            }
        }
    }
    actions
}

pub fn apply_organization(actions: &[OrgActionDto]) -> (usize, Vec<String>) {
    let mut applied = 0usize;
    let mut errors = Vec::new();
    for act in actions {
        let src = Path::new(&act.source);
        if !src.exists() {
            continue;
        }
        let res = match act.kind.as_str() {
            "cleanup_temp" | "cleanup_original" => fs::remove_dir_all(src),
            "rename" | "move_universal" => fs::rename(src, Path::new(&act.target)),
            "collect_exports" => {
                let dst = Path::new(&act.target);
                if let Some(par) = dst.parent() {
                    let _ = fs::create_dir_all(par);
                }
                fs::rename(src, dst)
            }
            _ => Ok(()),
        };
        match res {
            Ok(_) => applied += 1,
            Err(e) => errors.push(format!("{}: {e}", act.description)),
        }
    }
    (applied, errors)
}
