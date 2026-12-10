"""CBZ/PDF export and archive/folder image reader helpers."""

import io
import re
import shutil
import threading
import zipfile
from pathlib import Path
from PIL import Image

from manga_studio.config import IMAGE_EXTS

try:
    import img2pdf
    HAS_IMG2PDF = True
except ImportError:
    HAS_IMG2PDF = False

try:
    import pypdfium2 as pdfium
    HAS_PDFIUM = True
except ImportError:
    HAS_PDFIUM = False


def natural_sort_key(text: str):
    """Sort strings naturally so '2.jpg' precedes '10.jpg'."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(text))]


def iter_image_files(folder_path: Path) -> list[Path]:
    """Return naturally sorted image files directly inside folder_path."""
    folder = Path(folder_path)
    if not folder.is_dir():
        return []
    files = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS]
    files.sort(key=lambda p: natural_sort_key(p.name))
    return files


def _stitch_pages_rtl(images: list[Path], stitched_dir: Path, rtl: bool) -> list[Path]:
    """Create physically stitched double-page spreads in stitched_dir."""
    stitched_dir.mkdir(parents=True, exist_ok=True)
    stitched_images: list[Path] = []

    with Image.open(images[0]) as first_img:
        first_target = stitched_dir / f"p001_cover{images[0].suffix}"
        first_img.save(first_target)
        stitched_images.append(first_target)

    idx = 1
    pair_num = 2
    while idx < len(images):
        img1_path = images[idx]
        if idx + 1 >= len(images):
            with Image.open(img1_path) as img_single:
                single_target = stitched_dir / f"p{pair_num:03d}_single{img1_path.suffix}"
                img_single.save(single_target)
                stitched_images.append(single_target)
            break

        img2_path = images[idx + 1]
        try:
            with Image.open(img1_path) as im1, Image.open(img2_path) as im2:
                w1, h1 = im1.size
                w2, h2 = im2.size
                if w1 > h1 or w2 > h2:
                    t1 = stitched_dir / f"p{pair_num:03d}_wide_{img1_path.name}"
                    im1.save(t1)
                    stitched_images.append(t1)
                    pair_num += 1
                    idx += 1
                    continue

                target_h = max(h1, h2)
                new_w1 = int(w1 * (target_h / h1))
                new_w2 = int(w2 * (target_h / h2))
                im1_res = im1.resize((new_w1, target_h), Image.Resampling.LANCZOS)
                im2_res = im2.resize((new_w2, target_h), Image.Resampling.LANCZOS)

                combined = Image.new("RGB", (new_w1 + new_w2, target_h), (255, 255, 255))
                if rtl:
                    combined.paste(im2_res, (0, 0))
                    combined.paste(im1_res, (new_w2, 0))
                else:
                    combined.paste(im1_res, (0, 0))
                    combined.paste(im2_res, (new_w1, 0))

                pair_target = stitched_dir / f"p{pair_num:03d}_double.jpg"
                combined.save(pair_target, quality=95)
                stitched_images.append(pair_target)
                pair_num += 1
                idx += 2
        except Exception:
            with Image.open(img1_path) as fallback_im:
                t_fallback = stitched_dir / f"p{pair_num:03d}_{img1_path.name}"
                fallback_im.save(t_fallback)
                stitched_images.append(t_fallback)
            pair_num += 1
            idx += 1

    return stitched_images


def export_to_cbz(
    folder_path,
    output_path=None,
    two_pages: bool = False,
    stitch_pages: bool = False,
    rtl: bool = True,
) -> Path | None:
    """Package folder images into a .cbz archive inside folder_path (or output_path)."""
    folder = Path(folder_path)
    out = Path(output_path) if output_path else folder / f"{folder.name}.cbz"
    images = iter_image_files(folder)
    if not images:
        return None

    stitched_tmp = folder / "_temp_stitched_cbz"
    if stitch_pages and len(images) > 1:
        try:
            images = _stitch_pages_rtl(images, stitched_tmp, rtl=rtl)
        except Exception as e:
            print(f"[AVISO] Falha ao costurar páginas lado a lado: {e}. Usando originais.")

    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for img in images:
                zf.write(img, arcname=img.name)

            if two_pages:
                manga_mode = "YesAndRightToLeft" if rtl else "No"
                page_layout = "TwoPageRightToLeft" if rtl else "TwoPageLeftToRight"
                comic_info_xml = (
                    '<?xml version="1.0" encoding="utf-8"?>\n'
                    '<ComicInfo xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
                    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
                    f"  <Title>{folder.name}</Title>\n"
                    f"  <Manga>{manga_mode}</Manga>\n"
                    f"  <PageLayout>{page_layout}</PageLayout>\n"
                    f"  <PageCount>{len(images)}</PageCount>\n"
                    "</ComicInfo>"
                )
                zf.writestr("ComicInfo.xml", comic_info_xml.encode("utf-8"))
    finally:
        if stitched_tmp.exists():
            shutil.rmtree(stitched_tmp, ignore_errors=True)

    return out


def export_to_pdf(folder_path, output_path=None) -> Path | None:
    """Export folder images into a lossless PDF inside folder_path (or output_path)."""
    folder = Path(folder_path)
    out = Path(output_path) if output_path else folder / f"{folder.name}.pdf"
    images = iter_image_files(folder)
    if not images:
        return None

    if HAS_IMG2PDF:
        with open(out, "wb") as f:
            f.write(img2pdf.convert([str(img) for img in images]))
        return out

    pil_images = []
    for img in images:
        with Image.open(img) as im:
            pil_images.append(im.convert("RGB"))
    if pil_images:
        pil_images[0].save(out, save_all=True, append_images=pil_images[1:])
    return out


class ReaderSource:
    """Unified page source supporting image directories, .cbz/.zip archives, and .pdf files."""

    def __init__(self, source_path: Path):
        self.source_path = Path(source_path)
        suf = self.source_path.suffix.lower()
        self.is_archive = self.source_path.is_file() and suf in {".cbz", ".zip"}
        self.is_pdf = self.source_path.is_file() and suf == ".pdf"
        self.entries: list[str] = []
        self.files: list[Path] = []
        self._pdf_doc = None
        self._pdf_len = 0
        self._pdf_lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if self.is_pdf:
            if not HAS_PDFIUM:
                raise RuntimeError("Biblioteca pypdfium2 não instalada para leitura de PDF.")
            self._pdf_doc = pdfium.PdfDocument(str(self.source_path))
            self._pdf_len = len(self._pdf_doc)
            return

        if self.is_archive:
            with zipfile.ZipFile(self.source_path, "r") as zf:
                names = [
                    n for n in zf.namelist()
                    if not n.endswith("/") and Path(n).suffix.lower() in IMAGE_EXTS
                ]
            names.sort(key=natural_sort_key)
            self.entries = names
            return

        imgs = iter_image_files(self.source_path)
        if not imgs and self.source_path.is_dir():
            for sub in sorted(self.source_path.iterdir(), key=lambda p: natural_sort_key(p.name)):
                if sub.is_dir():
                    sub_imgs = iter_image_files(sub)
                    if sub_imgs:
                        imgs = sub_imgs
                        self.source_path = sub
                        break
        self.files = imgs

    @property
    def title(self) -> str:
        return self.source_path.stem if (self.is_archive or self.is_pdf) else self.source_path.name

    def __len__(self) -> int:
        if self.is_pdf:
            return self._pdf_len
        return len(self.entries) if self.is_archive else len(self.files)

    def probe_page_sizes(self) -> list[tuple[int, int]]:
        """Read natural (width, height) dimensions for all pages without full pixel decoding."""
        sizes: list[tuple[int, int]] = []
        if self.is_pdf:
            with self._pdf_lock:
                if self._pdf_doc is None:
                    return []
                for i in range(self._pdf_len):
                    try:
                        w, h = self._pdf_doc[i].get_size()
                        sizes.append((max(100, int(w * 2)), max(100, int(h * 2))))
                    except Exception:
                        sizes.append((900, 1300))
            return sizes
        if self.is_archive:
            try:
                with zipfile.ZipFile(self.source_path, "r") as zf:
                    for name in self.entries:
                        try:
                            with Image.open(io.BytesIO(zf.read(name))) as im:
                                sizes.append((max(1, im.width), max(1, im.height)))
                        except Exception:
                            sizes.append((900, 1300))
            except Exception:
                return [(900, 1300)] * len(self.entries)
            return sizes
        for f in self.files:
            try:
                with Image.open(f) as im:
                    sizes.append((max(1, im.width), max(1, im.height)))
            except Exception:
                sizes.append((900, 1300))
        return sizes

    def open_page(self, index: int) -> Image.Image:
        """Return a copied RGB/RGBA PIL Image for page index."""
        if self.is_pdf:
            with self._pdf_lock:
                if self._pdf_doc is None:
                    raise RuntimeError("Documento PDF já fechado.")
                page = self._pdf_doc[index]
                bitmap = page.render(scale=2.0)
                return bitmap.to_pil().convert("RGB")
        if self.is_archive:
            with zipfile.ZipFile(self.source_path, "r") as zf:
                raw = zf.read(self.entries[index])
            with Image.open(io.BytesIO(raw)) as im:
                return im.copy()
        with Image.open(self.files[index]) as im:
            return im.copy()

    def close(self) -> None:
        """Release underlying PDF file handle if open."""
        with self._pdf_lock:
            if self._pdf_doc is not None:
                try:
                    self._pdf_doc.close()
                except Exception:
                    pass
                self._pdf_doc = None

    def __del__(self):
        self.close()


def find_sibling_chapters(source_path: Path) -> list[Path]:
    """Find naturally sorted sibling chapter folders or CBZ/PDF files in the same directory."""
    p = Path(source_path)
    parent = p.parent
    if not parent.is_dir():
        return []
    if p.is_file():
        items = [
            f for f in parent.iterdir()
            if f.is_file() and f.suffix.lower() == p.suffix.lower()
        ]
    else:
        items = [
            d for d in parent.iterdir()
            if d.is_dir() and not d.name.endswith("[Preprocessed]") and d.name != "_temp_stitched_cbz" and iter_image_files(d)
        ]
    items.sort(key=lambda item: natural_sort_key(item.name))
    return items
