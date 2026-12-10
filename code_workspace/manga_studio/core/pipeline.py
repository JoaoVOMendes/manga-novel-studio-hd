"""AI upscaling engines and image preprocessing pipeline."""

import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from PIL import Image, ImageChops

from manga_studio.config import (
    HTTP_SESSION,
    REALCUGAN_EXE,
    REALCUGAN_URL,
    REALESRGAN_EXE,
    REALESRGAN_URL,
    TOOLS_DIR,
    WAIFU2X_EXE,
    WAIFU2X_URL,
)
from manga_studio.core.exporter import export_to_cbz, export_to_pdf, iter_image_files


def _download_and_extract_tool(url: str, zip_name: str, extract_dir: Path, exe_path: Path, label: str, progress_callback=None) -> str:
    """Download and extract a Vulkan AI binary if missing."""
    if exe_path.exists():
        return str(exe_path)

    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = TOOLS_DIR / zip_name
    if progress_callback:
        progress_callback(f"Baixando motor de IA {label}...")

    r = HTTP_SESSION.get(url, timeout=45)
    if r.status_code != 200:
        raise RuntimeError(f"Falha ao baixar {label}: HTTP {r.status_code}")
    zip_path.write_bytes(r.content)

    if progress_callback:
        progress_callback(f"Extraindo {label}...")

    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)

    if exe_path.exists():
        return str(exe_path)
    raise FileNotFoundError(f"Não foi possível inicializar {label}.")


def ensure_waifu2x(progress_callback=None) -> str:
    """Ensure waifu2x-ncnn-vulkan.exe exists locally and return its path."""
    return _download_and_extract_tool(
        WAIFU2X_URL,
        "waifu2x.zip",
        TOOLS_DIR,
        WAIFU2X_EXE,
        "waifu2x-ncnn-vulkan (15MB)",
        progress_callback,
    )


def ensure_realesrgan(progress_callback=None) -> str:
    """Ensure realesrgan-ncnn-vulkan.exe exists locally and return its path."""
    return _download_and_extract_tool(
        REALESRGAN_URL,
        "realesrgan.zip",
        TOOLS_DIR / "realesrgan-ncnn-vulkan-20220424-windows",
        REALESRGAN_EXE,
        "Real-ESRGAN Vulkan Anime (30MB)",
        progress_callback,
    )


def ensure_realcugan(progress_callback=None) -> str:
    """Ensure realcugan-ncnn-vulkan.exe exists locally and return its path."""
    return _download_and_extract_tool(
        REALCUGAN_URL,
        "realcugan.zip",
        TOOLS_DIR,
        REALCUGAN_EXE,
        "Real-CUGAN Vulkan (25MB)",
        progress_callback,
    )


def auto_crop_borders(im: Image.Image, tol: int = 25) -> Image.Image:
    """Trim uniform black or white scanner borders around a manga page."""
    try:
        bg = Image.new(im.mode, im.size, im.getpixel((0, 0)))
        diff = ImageChops.difference(im, bg)
        diff = ImageChops.add(diff, diff, 2.0, -tol)
        bbox = diff.getbbox()
        if bbox:
            return im.crop(bbox)
    except Exception:
        pass
    return im


def split_double_pages_if_needed(im: Image.Image, rtl: bool = True) -> list[Image.Image]:
    """Split landscape double-page scans into two single pages."""
    try:
        w, h = im.size
        if w > h * 1.15:
            mid = w // 2
            p_left = im.crop((0, 0, mid, h))
            p_right = im.crop((mid, 0, w, h))
            return [p_right, p_left] if rtl else [p_left, p_right]
    except Exception:
        pass
    return [im]


def slice_webtoon_strip(im: Image.Image, max_height: int = 3500) -> list[Image.Image]:
    """Slice tall vertical webtoon strips into GPU-safe segments."""
    w, h = im.size
    if h <= max_height:
        return [im]
    slices = []
    y = 0
    while y < h:
        slice_h = min(max_height, h - y)
        slices.append(im.crop((0, y, w, y + slice_h)))
        y += slice_h
    return slices


def optimize_for_eink(im: Image.Image, target_res: tuple[int, int] = (1404, 1872)) -> Image.Image:
    """Convert image to grayscale and fit target e-reader dimensions."""
    im_gray = im.convert("L")
    w, h = im_gray.size
    scale = min(target_res[0] / w, target_res[1] / h)
    new_w, new_h = max(1, int(w * scale)), max(1, int(h * scale))
    return im_gray.resize((new_w, new_h), Image.Resampling.LANCZOS)


def _preprocess_folder(
    folder: Path,
    use_crop: bool,
    use_split: bool,
    use_slice: bool,
) -> Path:
    """Generate preprocessed images in a temporary sibling folder when filters are enabled."""
    raw_images = iter_image_files(folder)
    if not (use_crop or use_split or use_slice) or not raw_images:
        return folder

    prep_dir = folder.parent / f"{folder.name} [Preprocessed]"
    prep_dir.mkdir(parents=True, exist_ok=True)
    page_counter = 1
    for img_p in raw_images:
        try:
            with Image.open(img_p) as im_raw:
                im_work = im_raw.copy()
                if use_crop:
                    im_work = auto_crop_borders(im_work)
                splits = split_double_pages_if_needed(im_work) if use_split else [im_work]
                for sp in splits:
                    slices = slice_webtoon_strip(sp) if use_slice else [sp]
                    for sl in slices:
                        target_ext = ".png" if sl.mode in ("RGBA", "LA") else ".jpg"
                        out_prep = prep_dir / f"p{page_counter:04d}{target_ext}"
                        sl.convert("RGB").save(out_prep, quality=95)
                        page_counter += 1
        except Exception as err:
            print(f"Erro no pré-processamento de {img_p}: {err}")
    return prep_dir


def upscale_single_folder(
    folder: Path,
    exe: str,
    engine_choice: str,
    scale: str,
    denoise: str,
    use_crop: bool = False,
    use_split: bool = False,
    use_slice: bool = False,
    use_eink: bool = False,
    convert_cbz: bool = False,
    convert_pdf: bool = False,
    two_pages_cbz: bool = False,
    delete_original: bool = False,
    on_log=None,
    on_process_start=None,
    on_page_progress=None,
) -> Path | None:
    """Upscale a single chapter folder with optional preprocessing, live page progress, and packaging."""
    folder = Path(folder)
    is_realesrgan = "Real-ESRGAN" in engine_choice
    is_realcugan = "Real-CUGAN" in engine_choice
    source_folder = _preprocess_folder(folder, use_crop, use_split, use_slice)
    total_input_pages = max(1, len(iter_image_files(source_folder)))
    out_dir = folder.parent / f"{folder.name} [HD-Upscaled]"
    out_dir.mkdir(parents=True, exist_ok=True)

    if is_realesrgan:
        model_name = "realesrgan-x4plus-anime" if scale == "4" else "realesr-animevideov3-x2"
        cmd = [
            exe,
            "-i", str(source_folder),
            "-o", str(out_dir),
            "-n", model_name,
            "-s", scale if scale in ("2", "4") else "2",
            "-f", "png",
        ]
    elif is_realcugan:
        cugan_scale = scale if scale in ("2", "3", "4") else "2"
        cugan_noise = denoise if denoise in ("0", "1", "2", "3") else "1"
        cmd = [
            exe,
            "-i", str(source_folder),
            "-o", str(out_dir),
            "-m", "models-se",
            "-s", cugan_scale,
            "-n", cugan_noise,
            "-f", "png",
        ]
    else:
        model_dir = "models-upconv_7_anime_style_art_rgb" if "AnimeStyle" in engine_choice else "models-cunet"
        cmd = [
            exe,
            "-i", str(source_folder),
            "-o", str(out_dir),
            "-m", model_dir,
            "-s", scale,
            "-n", denoise,
            "-f", "png",
        ]

    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    start_t = time.time()
    proc = subprocess.Popen(
        cmd,
        cwd=os.path.dirname(exe),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=creationflags,
    )
    if on_process_start:
        on_process_start(proc)

    last_count = -1
    while proc.poll() is None:
        if on_page_progress:
            done_now = len(list(out_dir.glob("*.png")))
            if done_now != last_count:
                last_count = done_now
                on_page_progress(min(done_now, total_input_pages), total_input_pages)
        time.sleep(0.25)

    _, stderr = proc.communicate()
    elapsed = time.time() - start_t
    if on_page_progress:
        on_page_progress(total_input_pages, total_input_pages)

    prep_tmp = folder.parent / f"{folder.name} [Preprocessed]"
    if prep_tmp.exists():
        shutil.rmtree(prep_tmp, ignore_errors=True)

    if proc.returncode != 0:
        if on_log:
            on_log(f"[ERRO] Falha: {stderr}")
        return None

    count = len(list(out_dir.glob("*.png")))
    if on_log:
        on_log(f"[SUCESSO] {count} páginas geradas em {elapsed:.1f}s!")

    if use_eink and count > 0:
        if on_log:
            on_log(" -> [E-INK] Otimizando tons de cinza e contraste para Kindle/Kobo...")
        for f_hd in sorted(out_dir.glob("*.png")):
            try:
                with Image.open(f_hd) as im_hd:
                    optimize_for_eink(im_hd).save(f_hd)
            except Exception:
                pass

    if convert_cbz:
        cbz_p = export_to_cbz(out_dir, two_pages=two_pages_cbz, stitch_pages=two_pages_cbz)
        if cbz_p and on_log:
            on_log(f" -> Arquivo CBZ criado: {cbz_p.name}")
    if convert_pdf:
        pdf_p = export_to_pdf(out_dir)
        if pdf_p and on_log:
            on_log(f" -> Arquivo PDF criado: {pdf_p.name}")

    if delete_original and count > 0 and folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
        if on_log:
            on_log(f" -> [LIMPEZA] Pasta original '{folder.name}' excluída para liberar espaço.")

    return out_dir
