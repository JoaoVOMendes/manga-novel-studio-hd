use serde::Serialize;
use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};
use zip::ZipArchive;

use crate::config::{is_image_ext, natural_cmp, HD_SUFFIX};
use crate::library::iter_image_files;

#[derive(Debug, Clone, Serialize)]
pub struct OpenedReaderDto {
    pub path: String,
    pub title: String,
    pub total_pages: usize,
    pub page_index: usize,
    pub siblings: Vec<String>,
    pub sibling_idx: isize,
}

#[derive(Debug, Clone, Serialize)]
pub struct ComparePairDto {
    pub found: bool,
    pub orig_path: String,
    pub orig_index: usize,
    pub hd_path: String,
    pub hd_index: usize,
}

pub fn find_sibling_chapters(source_path: &Path) -> Vec<PathBuf> {
    let Some(parent) = source_path.parent() else {
        return Vec::new();
    };
    let Ok(rd) = fs::read_dir(parent) else {
        return Vec::new();
    };
    let mut items: Vec<PathBuf> = if source_path.is_file() {
        let ext = source_path
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        rd.flatten()
            .map(|e| e.path())
            .filter(|p| {
                p.is_file()
                    && p.extension()
                        .and_then(|s| s.to_str())
                        .map(|s| s.to_ascii_lowercase())
                        .unwrap_or_default()
                        == ext
            })
            .collect()
    } else {
        rd.flatten()
            .map(|e| e.path())
            .filter(|p| {
                if !p.is_dir() {
                    return false;
                }
                let name = p.file_name().and_then(|s| s.to_str()).unwrap_or("");
                if name.ends_with(" [Preprocessed]") || name == "_temp_stitched_cbz" {
                    return false;
                }
                !iter_image_files(p).is_empty()
            })
            .collect()
    };
    items.sort_by(|a, b| {
        let na = a.file_name().and_then(|s| s.to_str()).unwrap_or("");
        let nb = b.file_name().and_then(|s| s.to_str()).unwrap_or("");
        natural_cmp(na, nb)
    });
    items
}

pub fn count_source_pages(source_path: &Path) -> anyhow::Result<(PathBuf, String, usize)> {
    if source_path.is_file() {
        let ext = source_path
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        let title = source_path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("Capítulo")
            .to_string();
        if ext == "cbz" || ext == "zip" {
            let f = File::open(source_path)?;
            let mut zf = ZipArchive::new(f)?;
            let count = (0..zf.len())
                .filter(|&i| {
                    zf.by_index(i)
                        .ok()
                        .map(|e| !e.name().ends_with('/') && is_image_ext(Path::new(e.name())))
                        .unwrap_or(false)
                })
                .count();
            return Ok((source_path.to_path_buf(), title, count));
        }
        if ext == "pdf" {
            let count = pdf_page_count(source_path)?;
            return Ok((source_path.to_path_buf(), title, count));
        }
        anyhow::bail!("Formato não suportado para leitura.");
    }

    let mut target = source_path.to_path_buf();
    let mut imgs = iter_image_files(&target);
    if imgs.is_empty() && target.is_dir() {
        if let Ok(rd) = fs::read_dir(&target) {
            let mut subs: Vec<PathBuf> = rd.flatten().map(|e| e.path()).filter(|p| p.is_dir()).collect();
            subs.sort_by(|a, b| {
                natural_cmp(
                    a.file_name().and_then(|s| s.to_str()).unwrap_or(""),
                    b.file_name().and_then(|s| s.to_str()).unwrap_or(""),
                )
            });
            for sub in subs {
                let s_imgs = iter_image_files(&sub);
                if !s_imgs.is_empty() {
                    target = sub;
                    imgs = s_imgs;
                    break;
                }
            }
        }
    }
    let title = target
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("Capítulo")
        .to_string();
    Ok((target, title, imgs.len()))
}

pub fn mime_for_name(path_str: &str) -> &'static str {
    let ext = Path::new(path_str)
        .extension()
        .and_then(|s| s.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "png" => "image/png",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "bmp" => "image/bmp",
        "avif" => "image/avif",
        _ => "image/jpeg",
    }
}

pub fn read_page_bytes(source_path: &Path, index: usize) -> anyhow::Result<(Vec<u8>, &'static str)> {
    if source_path.is_file() {
        let ext = source_path
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_ascii_lowercase())
            .unwrap_or_default();
        if ext == "cbz" || ext == "zip" {
            let f = File::open(source_path)?;
            let mut zf = ZipArchive::new(f)?;
            let mut names: Vec<String> = (0..zf.len())
                .filter_map(|i| {
                    let e = zf.by_index(i).ok()?;
                    let n = e.name().to_string();
                    if !n.ends_with('/') && is_image_ext(Path::new(&n)) {
                        Some(n)
                    } else {
                        None
                    }
                })
                .collect();
            names.sort_by(|a, b| natural_cmp(a, b));
            let name = names
                .get(index)
                .ok_or_else(|| anyhow::anyhow!("Página fora do intervalo"))?
                .clone();
            let mut entry = zf.by_name(&name)?;
            let mut bytes = Vec::new();
            entry.read_to_end(&mut bytes)?;
            return Ok((bytes, mime_for_name(&name)));
        }
        if ext == "pdf" {
            let bytes = render_pdf_page_png(source_path, index as u32)?;
            return Ok((bytes, "image/png"));
        }
        anyhow::bail!("Arquivo não suportado");
    }

    let imgs = iter_image_files(source_path);
    let page_file = imgs
        .get(index)
        .ok_or_else(|| anyhow::anyhow!("Página fora do intervalo"))?;
    let bytes = fs::read(page_file)?;
    Ok((bytes, mime_for_name(&page_file.to_string_lossy())))
}

pub fn resolve_compare_pair(current_path: &Path, page_index: usize) -> ComparePairDto {
    let Some(parent) = current_path.parent() else {
        return ComparePairDto {
            found: false,
            orig_path: String::new(),
            orig_index: 0,
            hd_path: String::new(),
            hd_index: 0,
        };
    };
    let name = current_path.file_name().and_then(|s| s.to_str()).unwrap_or("");
    let (orig, hd) = if name.ends_with(HD_SUFFIX) {
        let orig_name = name.trim_end_matches(HD_SUFFIX);
        (parent.join(orig_name), current_path.to_path_buf())
    } else {
        (current_path.to_path_buf(), parent.join(format!("{name}{HD_SUFFIX}")))
    };

    if !orig.exists() || !hd.exists() {
        return ComparePairDto {
            found: false,
            orig_path: String::new(),
            orig_index: 0,
            hd_path: String::new(),
            hd_index: 0,
        };
    }

    let orig_len = count_source_pages(&orig).map(|x| x.2).unwrap_or(0);
    let hd_len = count_source_pages(&hd).map(|x| x.2).unwrap_or(0);
    if orig_len == 0 || hd_len == 0 {
        return ComparePairDto {
            found: false,
            orig_path: String::new(),
            orig_index: 0,
            hd_path: String::new(),
            hd_index: 0,
        };
    }
    let idx = page_index.min(orig_len - 1).min(hd_len - 1);
    ComparePairDto {
        found: true,
        orig_path: orig.to_string_lossy().to_string(),
        orig_index: idx,
        hd_path: hd.to_string_lossy().to_string(),
        hd_index: idx,
    }
}

fn pdf_page_count(path: &Path) -> anyhow::Result<usize> {
    use windows::core::HSTRING;
    use windows::Data::Pdf::PdfDocument;
    use windows::Storage::StorageFile;
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};

    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
    }
    let hpath = HSTRING::from(path.to_string_lossy().as_ref());
    let file = StorageFile::GetFileFromPathAsync(&hpath)?.get()?;
    let doc = PdfDocument::LoadFromFileAsync(&file)?.get()?;
    Ok(doc.PageCount()? as usize)
}

fn render_pdf_page_png(path: &Path, page_index: u32) -> anyhow::Result<Vec<u8>> {
    use windows::core::HSTRING;
    use windows::Data::Pdf::{PdfDocument, PdfPageRenderOptions};
    use windows::Storage::StorageFile;
    use windows::Storage::Streams::{DataReader, InMemoryRandomAccessStream};
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};

    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
    }
    let hpath = HSTRING::from(path.to_string_lossy().as_ref());
    let file = StorageFile::GetFileFromPathAsync(&hpath)?.get()?;
    let doc = PdfDocument::LoadFromFileAsync(&file)?.get()?;
    let page = doc.GetPage(page_index)?;
    let sz = page.Size()?;
    let opts = PdfPageRenderOptions::new()?;
    opts.SetDestinationWidth((sz.Width * 2.0).max(100.0) as u32)?;
    let stream = InMemoryRandomAccessStream::new()?;
    page.RenderWithOptionsToStreamAsync(&stream, &opts)?.get()?;
    let size = stream.Size()? as u32;
    let input = stream.GetInputStreamAt(0)?;
    let reader = DataReader::CreateDataReader(&input)?;
    reader.LoadAsync(size)?.get()?;
    let mut buf = vec![0u8; size as usize];
    reader.ReadBytes(&mut buf)?;
    Ok(buf)
}
