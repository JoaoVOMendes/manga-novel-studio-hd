use image::{DynamicImage, ImageFormat};
use reqwest::Client;
use std::fs::{self, File};
use std::io::{Cursor, Write};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::Command;
use zip::write::SimpleFileOptions;
use zip::ZipArchive;
use zip::ZipWriter;

use crate::config::{tools_dir, HD_SUFFIX};
use crate::library::iter_image_files;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn waifu2x_exe() -> PathBuf {
    tools_dir().join("waifu2x-ncnn-vulkan-20250915-windows").join("waifu2x-ncnn-vulkan.exe")
}
fn realesrgan_exe() -> PathBuf {
    tools_dir().join("realesrgan-ncnn-vulkan-20220424-windows").join("realesrgan-ncnn-vulkan.exe")
}
fn realcugan_exe() -> PathBuf {
    tools_dir().join("realcugan-ncnn-vulkan-20220728-windows").join("realcugan-ncnn-vulkan.exe")
}

pub async fn ensure_upscaler_exe(
    client: &Client,
    engine: &str,
    mut log_cb: impl FnMut(String),
) -> anyhow::Result<PathBuf> {
    let (exe, url, dir_name, label) = if engine.contains("Real-ESRGAN") {
        (
            realesrgan_exe(),
            "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip",
            "realesrgan-ncnn-vulkan-20220424-windows",
            "Real-ESRGAN",
        )
    } else if engine.contains("Real-CUGAN") {
        (
            realcugan_exe(),
            "https://github.com/nihui/realcugan-ncnn-vulkan/releases/download/20220728/realcugan-ncnn-vulkan-20220728-windows.zip",
            "realcugan-ncnn-vulkan-20220728-windows",
            "Real-CUGAN",
        )
    } else {
        (
            waifu2x_exe(),
            "https://github.com/nihui/waifu2x-ncnn-vulkan/releases/download/20250915/waifu2x-ncnn-vulkan-20250915-windows.zip",
            "waifu2x-ncnn-vulkan-20250915-windows",
            "Waifu2x",
        )
    };
    if exe.is_file() {
        return Ok(exe);
    }
    log_cb(format!("[SETUP] Baixando {label} GPU Vulkan (~40 MB)..."));
    let resp = client.get(url).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("Falha ao baixar {label}: HTTP {}", resp.status());
    }
    let bytes = resp.bytes().await?.to_vec();
    let extract_dir = tools_dir().join(dir_name);
    let _ = fs::create_dir_all(&extract_dir);
    let mut zf = ZipArchive::new(Cursor::new(bytes))?;
    for i in 0..zf.len() {
        let mut entry = zf.by_index(i)?;
        let Some(rel) = entry.enclosed_name().map(|p| p.to_path_buf()) else { continue };
        let out_path = extract_dir.join(rel);
        if entry.is_dir() {
            let _ = fs::create_dir_all(&out_path);
        } else {
            if let Some(par) = out_path.parent() {
                let _ = fs::create_dir_all(par);
            }
            let mut f = File::create(&out_path)?;
            std::io::copy(&mut entry, &mut f)?;
        }
    }
    if exe.is_file() {
        Ok(exe)
    } else {
        // Fallback search nested folder
        for ent in fs::read_dir(&extract_dir)? {
            let p = ent?.path();
            if p.is_dir() {
                let cand = p.join(exe.file_name().unwrap());
                if cand.is_file() {
                    return Ok(cand);
                }
            }
        }
        anyhow::bail!("Executável de {label} não encontrado após extração.");
    }
}

fn auto_crop_borders(im: &DynamicImage) -> DynamicImage {
    let rgb = im.to_rgb8();
    let (w, h) = rgb.dimensions();
    if w < 20 || h < 20 {
        return im.clone();
    }
    let is_border = |x: u32, y: u32| -> bool {
        let p = rgb.get_pixel(x, y).0;
        let maxc = p[0].max(p[1]).max(p[2]);
        let minc = p[0].min(p[1]).min(p[2]);
        (maxc < 25 || minc > 230) && (maxc - minc < 25)
    };
    let mut top = 0;
    while top < h / 3 && (0..w).step_by(4).all(|x| is_border(x, top)) {
        top += 1;
    }
    let mut bottom = h - 1;
    while bottom > (h * 2) / 3 && (0..w).step_by(4).all(|x| is_border(x, bottom)) {
        bottom -= 1;
    }
    let mut left = 0;
    while left < w / 4 && (top..=bottom).step_by(4).all(|y| is_border(left, y)) {
        left += 1;
    }
    let mut right = w - 1;
    while right > (w * 3) / 4 && (top..=bottom).step_by(4).all(|y| is_border(right, y)) {
        right -= 1;
    }
    let cw = right.saturating_sub(left) + 1;
    let ch = bottom.saturating_sub(top) + 1;
    if cw < 50 || ch < 50 {
        return im.clone();
    }
    im.crop_imm(left, top, cw, ch)
}

fn preprocess_folder(folder: &Path, crop: bool, split: bool, slice: bool) -> PathBuf {
    if !crop && !split && !slice {
        return folder.to_path_buf();
    }
    let imgs = iter_image_files(folder);
    if imgs.is_empty() {
        return folder.to_path_buf();
    }
    let mut needs_work = crop;
    if !needs_work {
        for p in &imgs {
            if let Ok((w, h)) = image::image_dimensions(p) {
                if (split && w > h) || (slice && h > 3500) {
                    needs_work = true;
                    break;
                }
            }
        }
    }
    if !needs_work {
        return folder.to_path_buf();
    }
    let tmp = folder.parent().unwrap_or(folder).join(format!(
        "{} [Preprocessed]",
        folder.file_name().and_then(|s| s.to_str()).unwrap_or("cap")
    ));
    let _ = fs::create_dir_all(&tmp);
    let mut idx = 1usize;
    for p in imgs {
        let Ok(mut im) = image::open(&p) else { continue };
        if crop {
            im = auto_crop_borders(&im);
        }
        let mut parts = if split && im.width() > im.height() {
            let half = im.width() / 2;
            let r = im.crop_imm(half, 0, im.width() - half, im.height());
            let l = im.crop_imm(0, 0, half, im.height());
            vec![r, l]
        } else {
            vec![im]
        };
        let mut final_parts = Vec::new();
        for part in parts.drain(..) {
            if slice && part.height() > 3500 {
                let mut y = 0;
                while y < part.height() {
                    let h = 3500.min(part.height() - y);
                    final_parts.push(part.crop_imm(0, y, part.width(), h));
                    y += h;
                }
            } else {
                final_parts.push(part);
            }
        }
        for fp in final_parts {
            let out_f = tmp.join(format!("p{idx:04}.png"));
            let _ = fp.save_with_format(&out_f, ImageFormat::Png);
            idx += 1;
        }
    }
    tmp
}

pub fn export_to_cbz(folder: &Path, two_pages: bool) -> Option<PathBuf> {
    let imgs = iter_image_files(folder);
    if imgs.is_empty() {
        return None;
    }
    let name = folder.file_name().and_then(|s| s.to_str()).unwrap_or("Capitulo");
    let suffix = if two_pages { " [2-Paginas].cbz" } else { ".cbz" };
    let out_path = folder.parent().unwrap_or(folder).join(format!("{name}{suffix}"));
    let file = File::create(&out_path).ok()?;
    let mut zip = ZipWriter::new(file);
    let opts = SimpleFileOptions::default().compression_method(zip::CompressionMethod::Stored);
    for (i, img_path) in imgs.iter().enumerate() {
        let ext = img_path.extension().and_then(|s| s.to_str()).unwrap_or("jpg");
        let entry_name = format!("{:04}.{ext}", i + 1);
        if zip.start_file(entry_name, opts).is_ok() {
            if let Ok(bytes) = fs::read(img_path) {
                let _ = zip.write_all(&bytes);
            }
        }
    }
    zip.finish().ok()?;
    Some(out_path)
}

/// Write a clean standalone PDF with each page embedded as JPEG (native Rust, zero external tool needed).
pub fn export_to_pdf(folder: &Path) -> Option<PathBuf> {
    let imgs = iter_image_files(folder);
    if imgs.is_empty() {
        return None;
    }
    let name = folder.file_name().and_then(|s| s.to_str()).unwrap_or("Capitulo");
    let out_path = folder.parent().unwrap_or(folder).join(format!("{name}.pdf"));

    struct PdfPageData {
        w: u32,
        h: u32,
        jpeg: Vec<u8>,
    }
    let mut pages = Vec::new();
    for p in &imgs {
        let Ok(im) = image::open(p) else { continue };
        let rgb = im.to_rgb8();
        let (w, h) = rgb.dimensions();
        let mut jpeg = Vec::new();
        let mut enc = image::codecs::jpeg::JpegEncoder::new_with_quality(&mut jpeg, 90);
        if enc.encode_image(&rgb).is_ok() {
            pages.push(PdfPageData { w, h, jpeg });
        }
    }
    if pages.is_empty() {
        return None;
    }

    let mut pdf = Vec::<u8>::new();
    let mut offsets = Vec::<usize>::new();
    pdf.extend_from_slice(b"%PDF-1.4\n%\xE2\xE3\xCF\xD3\n");

    let n = pages.len();
    // Object 1: Catalog, Object 2: Pages
    offsets.push(pdf.len());
    pdf.extend_from_slice(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n");

    offsets.push(pdf.len());
    let kids: String = (0..n).map(|i| format!("{} 0 R", 3 + i * 3)).collect::<Vec<_>>().join(" ");
    pdf.extend_from_slice(format!("2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {n} >>\nendobj\n").as_bytes());

    for (i, pg) in pages.iter().enumerate() {
        let page_id = 3 + i * 3;
        let cont_id = page_id + 1;
        let img_id = page_id + 2;
        let pw = pg.w as f64 * 0.75;
        let ph = pg.h as f64 * 0.75;

        offsets.push(pdf.len());
        pdf.extend_from_slice(
            format!(
                "{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw:.2} {ph:.2}] /Resources << /XObject << /Im0 {img_id} 0 R >> >> /Contents {cont_id} 0 R >>\nendobj\n"
            )
            .as_bytes(),
        );

        let stream_cmd = format!("q\n{pw:.2} 0 0 {ph:.2} 0 0 cm\n/Im0 Do\nQ\n");
        offsets.push(pdf.len());
        pdf.extend_from_slice(
            format!(
                "{cont_id} 0 obj\n<< /Length {} >>\nstream\n{stream_cmd}endstream\nendobj\n",
                stream_cmd.len()
            )
            .as_bytes(),
        );

        offsets.push(pdf.len());
        pdf.extend_from_slice(
            format!(
                "{img_id} 0 obj\n<< /Type /XObject /Subtype /Image /Width {} /Height {} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {} >>\nstream\n",
                pg.w, pg.h, pg.jpeg.len()
            )
            .as_bytes(),
        );
        pdf.extend_from_slice(&pg.jpeg);
        pdf.extend_from_slice(b"\nendstream\nendobj\n");
    }

    let xref_pos = pdf.len();
    let total_objs = offsets.len() + 1;
    pdf.extend_from_slice(format!("xref\n0 {total_objs}\n0000000000 65535 f \n").as_bytes());
    for off in &offsets {
        pdf.extend_from_slice(format!("{off:010} 00000 n \n").as_bytes());
    }
    pdf.extend_from_slice(
        format!("trailer\n<< /Size {total_objs} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n").as_bytes(),
    );
    fs::write(&out_path, &pdf).ok()?;
    Some(out_path)
}

#[allow(clippy::too_many_arguments)]
pub async fn upscale_single_folder(
    folder: &Path,
    exe: &Path,
    engine: &str,
    scale: &str,
    denoise: &str,
    use_crop: bool,
    use_split: bool,
    use_slice: bool,
    use_eink: bool,
    convert_cbz: bool,
    convert_pdf: bool,
    two_pages_cbz: bool,
    delete_original: bool,
    stop_flag: Arc<AtomicBool>,
    mut on_log: impl FnMut(String),
    mut on_page: impl FnMut(usize, usize),
) -> Option<PathBuf> {
    let source_folder = preprocess_folder(folder, use_crop, use_split, use_slice);
    let total_pages = iter_image_files(&source_folder).len().max(1);
    let cname = folder.file_name().and_then(|s| s.to_str()).unwrap_or("Capitulo");
    let out_dir = folder.parent().unwrap_or(folder).join(format!("{cname}{HD_SUFFIX}"));
    let _ = fs::create_dir_all(&out_dir);

    let mut args = vec![
        "-i".to_string(),
        source_folder.to_string_lossy().to_string(),
        "-o".to_string(),
        out_dir.to_string_lossy().to_string(),
    ];
    if engine.contains("Real-ESRGAN") {
        let model = if scale == "4" { "realesrgan-x4plus-anime" } else { "realesr-animevideov3-x2" };
        let sc = if scale == "4" { "4" } else { "2" };
        args.extend(["-n".into(), model.into(), "-s".into(), sc.into(), "-f".into(), "png".into()]);
    } else if engine.contains("Real-CUGAN") {
        let sc = if matches!(scale, "2" | "3" | "4") { scale } else { "2" };
        let dn = if matches!(denoise, "0" | "1" | "2" | "3") { denoise } else { "1" };
        args.extend(["-m".into(), "models-se".into(), "-s".into(), sc.into(), "-n".into(), dn.into(), "-f".into(), "png".into()]);
    } else {
        let model = if engine.contains("AnimeStyle") { "models-upconv_7_anime_style_art_rgb" } else { "models-cunet" };
        args.extend(["-m".into(), model.into(), "-s".into(), scale.into(), "-n".into(), denoise.into(), "-f".into(), "png".into()]);
    }

    let mut cmd = Command::new(exe);
    cmd.args(&args)
        .current_dir(exe.parent().unwrap_or(Path::new(".")))
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW);

    let Ok(mut child) = cmd.spawn() else {
        on_log("[ERRO] Falha ao iniciar processo GPU.".into());
        return None;
    };

    // Drain stderr continuously so verbose ncnn-vulkan logs never fill the pipe and deadlock the subprocess.
    let stderr_handle = child.stderr.take().map(|stderr| {
        tokio::spawn(async move {
            let mut tail: Vec<String> = Vec::new();
            let mut lines = BufReader::new(stderr).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                if !line.trim().is_empty() {
                    tail.push(line);
                    if tail.len() > 8 {
                        tail.remove(0);
                    }
                }
            }
            tail
        })
    });

    let mut last_count = 0usize;
    let start = std::time::Instant::now();
    loop {
        if stop_flag.load(Ordering::Relaxed) {
            let _ = child.kill().await;
            on_log("[AVISO] Upscale interrompido pelo usuário.".into());
            return None;
        }
        match child.try_wait() {
            Ok(Some(status)) => {
                on_page(total_pages, total_pages);
                if source_folder != folder {
                    let _ = fs::remove_dir_all(&source_folder);
                }
                if !status.success() {
                    if let Some(h) = stderr_handle {
                        if let Ok(tail) = h.await {
                            for line in tail {
                                on_log(format!("[GPU] {line}"));
                            }
                        }
                    }
                    on_log(format!("[ERRO] Processo encerrou com código {:?}", status.code()));
                    return None;
                }
                break;
            }
            Ok(None) => {
                let done = iter_image_files(&out_dir).len();
                if done != last_count {
                    last_count = done;
                    on_page(done.min(total_pages), total_pages);
                }
                tokio::time::sleep(std::time::Duration::from_millis(250)).await;
            }
            Err(e) => {
                on_log(format!("[ERRO] {e}"));
                return None;
            }
        }
    }

    let count = iter_image_files(&out_dir).len();
    on_log(format!("[SUCESSO] {count} páginas geradas em {:.1}s!", start.elapsed().as_secs_f64()));

    if use_eink && count > 0 {
        on_log(" -> [E-INK] Otimizando tons de cinza e contraste...".into());
        for f in iter_image_files(&out_dir) {
            if let Ok(im) = image::open(&f) {
                let gray = im.grayscale().adjust_contrast(25.0);
                let _ = gray.save_with_format(&f, ImageFormat::Png);
            }
        }
    }
    if convert_cbz {
        if let Some(p) = export_to_cbz(&out_dir, two_pages_cbz) {
            on_log(format!(" -> Arquivo CBZ criado: {}", p.file_name().unwrap().to_string_lossy()));
        }
    }
    if convert_pdf {
        if let Some(p) = export_to_pdf(&out_dir) {
            on_log(format!(" -> Arquivo PDF criado: {}", p.file_name().unwrap().to_string_lossy()));
        }
    }
    if delete_original && count > 0 && folder.exists() {
        let _ = fs::remove_dir_all(folder);
        on_log(format!(" -> [LIMPEZA] Pasta original '{cname}' removida."));
    }
    Some(out_dir)
}

pub async fn run_gallery_dl(
    url: &str,
    dest_dir: &Path,
    stop_flag: Arc<AtomicBool>,
    mut on_log: impl FnMut(String),
) -> anyhow::Result<()> {
    let _ = fs::create_dir_all(dest_dir);
    let mut cmd = Command::new("gallery-dl");
    cmd.args(["-d", &dest_dir.to_string_lossy(), url])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW);
    let mut child = cmd.spawn().map_err(|e| anyhow::anyhow!("gallery-dl não encontrado no PATH: {e}"))?;
    if let Some(stdout) = child.stdout.take() {
        let mut lines = BufReader::new(stdout).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            if stop_flag.load(Ordering::Relaxed) {
                let _ = child.kill().await;
                on_log("[AVISO] Download cancelado.".into());
                return Ok(());
            }
            on_log(line);
        }
    }
    let st = child.wait().await?;
    if !st.success() {
        anyhow::bail!("gallery-dl saiu com código {:?}", st.code());
    }
    Ok(())
}
