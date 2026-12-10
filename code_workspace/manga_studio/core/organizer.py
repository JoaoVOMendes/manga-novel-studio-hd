"""Downloaded folders scanner, name normalizer, universal consolidator, and safe cleaner."""

from dataclasses import dataclass, field
import io
from pathlib import Path
import re
import shutil
from PIL import Image

from manga_studio.config import COVER_CACHE_DIR, HTTP_SESSION, IMAGE_EXTS, clean_filename, pad_chapter_label
from manga_studio.core.exporter import iter_image_files, natural_sort_key

TEMP_SUFFIXES = (" [Preprocessed]", "_temp_stitched_cbz")
HD_SUFFIX = " [HD-Upscaled]"
UNIVERSAL_ROOT_NAME = "Manga_Downloads_Universal"
READER_EXPORT_DIR = "_Leitura (CBZ-PDF)"


@dataclass
class LibraryEntry:
    """Summary of a manga work folder or standalone folder in the downloads library."""

    name: str
    path: Path
    kind: str  # "obra", "universal", "solta"
    chapters_count: int = 0
    hd_count: int = 0
    cbz_count: int = 0
    pdf_count: int = 0
    temp_count: int = 0
    total_bytes: int = 0
    sample_reader_path: Path | None = None
    cover_path: Path | None = None
    chapter_dirs: list[Path] = field(default_factory=list)

    @property
    def size_mb(self) -> float:
        return self.total_bytes / (1024 * 1024)

    @property
    def status_label(self) -> str:
        parts = []
        if self.hd_count:
            parts.append(f"{self.hd_count} HD")
        if self.cbz_count:
            parts.append(f"{self.cbz_count} CBZ")
        if self.pdf_count:
            parts.append(f"{self.pdf_count} PDF")
        if self.temp_count:
            parts.append(f"{self.temp_count} Temp")
        return " | ".join(parts) if parts else "Somente Imagens"


@dataclass
class ChapterEntry:
    """Summary of an individual chapter inside a manga work directory."""

    name: str
    path: Path
    cover_image_path: Path | None = None
    pages_count: int = 0
    is_hd: bool = False
    has_cbz: bool = False
    has_pdf: bool = False
    total_bytes: int = 0

    @property
    def size_mb(self) -> float:
        return self.total_bytes / (1024 * 1024)

    @property
    def badge_label(self) -> str:
        tags = []
        if self.is_hd:
            tags.append("HD")
        if self.has_cbz:
            tags.append("CBZ")
        if self.has_pdf:
            tags.append("PDF")
        if self.pages_count:
            tags.append(f"{self.pages_count} pág")
        return " · ".join(tags) if tags else f"{self.size_mb:.1f} MB"


@dataclass
class OrganizationAction:
    """Single planned filesystem change for preview before execution."""

    kind: str  # "rename", "move_universal", "collect_exports", "cleanup_temp", "cleanup_original"
    source: Path
    target: Path | None
    description: str
    reclaim_bytes: int = 0


def folder_size_bytes(path: Path) -> int:
    """Compute total byte size recursively for a file or directory."""
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def _has_direct_images(folder: Path, ignore_cover: bool = False) -> bool:
    return any(
        p.is_file()
        and p.suffix.lower() in IMAGE_EXTS
        and (not ignore_cover or p.stem.lower() != "cover")
        for p in folder.iterdir()
    )


def find_work_cover(work_dir: Path) -> Path | None:
    """Locate cover.(jpg|jpeg|png|webp) inside work_dir if present."""
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        cand = work_dir / f"cover{ext}"
        if cand.is_file():
            return cand
    return None


def save_work_cover(
    work_dir: Path,
    cover_url: str = "",
    manga_id: str = "",
    extra_headers: dict | None = None,
    fallback_image_dir: Path | None = None,
    overwrite_from_search: bool = False,
) -> Path | None:
    """Persist cover.jpg inside work_dir from cache, cover_url, or first chapter image."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    existing = find_work_cover(work_dir)
    target = work_dir / "cover.jpg"

    if not (overwrite_from_search and (manga_id or cover_url)) and existing:
        return existing

    if manga_id:
        cached = COVER_CACHE_DIR / f"{clean_filename(manga_id)}.jpg"
        if cached.is_file():
            shutil.copy2(cached, target)
            return target

    if cover_url:
        try:
            r = HTTP_SESSION.get(cover_url, headers=extra_headers, timeout=12)
            if r.status_code == 200 and len(r.content) > 500:
                with Image.open(io.BytesIO(r.content)) as im:
                    im.convert("RGB").save(target, format="JPEG", quality=92)
                return target
        except Exception:
            pass

    if existing:
        return existing

    if fallback_image_dir and fallback_image_dir.is_dir():
        imgs = sorted(
            [p for p in fallback_image_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS],
            key=lambda p: p.name.lower(),
        )
        if imgs:
            try:
                with Image.open(imgs[0]) as im:
                    im.convert("RGB").save(target, format="JPEG", quality=90)
                return target
            except Exception:
                pass
    return None


def _has_manga_content(folder: Path) -> bool:
    """Detect whether a root subfolder holds manga chapters, images, CBZs, or PDFs."""
    for p in folder.iterdir():
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS | {".cbz", ".pdf"}:
            return True
        if p.is_dir():
            if any(
                c.is_file() and c.suffix.lower() in IMAGE_EXTS | {".cbz", ".pdf"}
                for c in p.rglob("*")
            ):
                return True
    return False


def scan_library(root_dir: Path) -> list[LibraryEntry]:
    """Scan root_dir for manga folders, universal downloads, CBZs, and temporary folders."""
    root = Path(root_dir)
    if not root.is_dir():
        return []

    entries: list[LibraryEntry] = []
    for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not item.is_dir():
            continue
        if item.name == UNIVERSAL_ROOT_NAME:
            entry = _analyze_work_dir(item, kind="universal")
            if entry.total_bytes > 0 or entry.chapters_count > 0:
                entries.append(entry)
            continue
        if not _has_manga_content(item):
            continue
        kind = "solta" if _has_direct_images(item, ignore_cover=True) else "obra"
        entries.append(_analyze_work_dir(item, kind=kind))

    return entries


def _analyze_work_dir(work_dir: Path, kind: str) -> LibraryEntry:
    entry = LibraryEntry(name=work_dir.name, path=work_dir, kind=kind, cover_path=find_work_cover(work_dir))
    first_cbz: Path | None = None
    first_img_dir: Path | None = None

    for p in work_dir.rglob("*"):
        if p.is_file():
            try:
                entry.total_bytes += p.stat().st_size
            except OSError:
                pass
            suf = p.suffix.lower()
            if suf == ".cbz":
                entry.cbz_count += 1
                if first_cbz is None:
                    first_cbz = p
            elif suf == ".pdf":
                entry.pdf_count += 1
        elif p.is_dir():
            if p.name.endswith("[Preprocessed]") or p.name == "_temp_stitched_cbz":
                entry.temp_count += 1
            elif p.name != READER_EXPORT_DIR and _has_direct_images(p):
                entry.chapter_dirs.append(p)
                if p.name.endswith(HD_SUFFIX):
                    entry.hd_count += 1
                if first_img_dir is None:
                    first_img_dir = p

    if _has_direct_images(work_dir, ignore_cover=True):
        entry.chapter_dirs.insert(0, work_dir)
        if first_img_dir is None:
            first_img_dir = work_dir

    entry.chapters_count = len(entry.chapter_dirs) or max(entry.cbz_count, entry.pdf_count)
    entry.sample_reader_path = first_cbz or first_img_dir
    return entry


def scan_work_chapters(work_dir: Path) -> list[ChapterEntry]:
    """Scan a manga work directory and return sorted ChapterEntry items using the work search cover when available."""
    work = Path(work_dir)
    if not work.is_dir():
        return []

    work_cover = find_work_cover(work)
    chapters: list[ChapterEntry] = []
    seen_stems: set[str] = set()

    for item in work.rglob("*"):
        if not item.is_dir():
            continue
        if item.name.endswith("[Preprocessed]") or item.name in ("_temp_stitched_cbz", READER_EXPORT_DIR):
            continue
        imgs = iter_image_files(item)
        if not imgs:
            continue
        seen_stems.add(item.name.lower())
        chap_cover = work_cover or find_work_cover(item) or imgs[0]
        chapters.append(
            ChapterEntry(
                name=item.name,
                path=item,
                cover_image_path=chap_cover,
                pages_count=len(imgs),
                is_hd=item.name.endswith(HD_SUFFIX),
                has_cbz=any(item.glob("*.cbz")),
                has_pdf=any(item.glob("*.pdf")),
                total_bytes=folder_size_bytes(item),
            )
        )

    # Also include loose images directly in work_dir (excluding cover.*)
    loose_imgs = [p for p in iter_image_files(work) if p.stem.lower() != "cover"]
    if loose_imgs and not chapters:
        chapters.append(
            ChapterEntry(
                name=work.name,
                path=work,
                cover_image_path=work_cover or loose_imgs[0],
                pages_count=len(loose_imgs),
                is_hd=work.name.endswith(HD_SUFFIX),
                has_cbz=any(work.glob("*.cbz")),
                has_pdf=any(work.glob("*.pdf")),
                total_bytes=folder_size_bytes(work),
            )
        )

    # Include standalone CBZ/PDF files whose chapter folder was removed
    for archive_root in (work, work / READER_EXPORT_DIR):
        if not archive_root.is_dir():
            continue
        for f in archive_root.iterdir():
            if not f.is_file() or f.suffix.lower() not in {".cbz", ".pdf"}:
                continue
            if f.stem.lower() in seen_stems:
                continue
            seen_stems.add(f.stem.lower())
            chapters.append(
                ChapterEntry(
                    name=f.stem,
                    path=f,
                    cover_image_path=work_cover,
                    pages_count=0,
                    is_hd=HD_SUFFIX in f.stem,
                    has_cbz=(f.suffix.lower() == ".cbz"),
                    has_pdf=(f.suffix.lower() == ".pdf"),
                    total_bytes=f.stat().st_size,
                )
            )

    chapters.sort(key=lambda c: natural_sort_key(c.name))
    return chapters


def normalize_chapter_dirname(dirname: str) -> str:
    """Standardize chapter folder names while preserving language tags and [HD-Upscaled] suffix."""
    hd_tag = ""
    base = dirname.strip()
    if base.endswith(HD_SUFFIX):
        hd_tag = HD_SUFFIX
        base = base[: -len(HD_SUFFIX)].strip()

    lang_tag = ""
    lang_match = re.search(r"\(([^)]+)\)\s*$", base)
    if lang_match:
        lang_tag = f" ({lang_match.group(1).upper().strip()})"
        base = base[: lang_match.start()].strip()

    ch_match = re.match(
        r"^(?:cap[ií]tulo|cap\.?|chapter|ch\.?|c)?[\s_-]*0*(\d+(?:[._-]\d+)?)\b(.*)$",
        base,
        flags=re.IGNORECASE,
    )
    if ch_match:
        padded = pad_chapter_label(ch_match.group(1), width=3)
        tail = clean_filename(ch_match.group(2)) if ch_match.group(2).strip() else ""
        tail_str = f" - {tail}" if tail and tail != "Manga" else ""
        return f"Capitulo {padded}{tail_str}{lang_tag}{hd_tag}"

    return f"{clean_filename(base)}{lang_tag}{hd_tag}"


def _unique_target(target: Path) -> Path:
    if not target.exists():
        return target
    idx = 2
    while True:
        cand = target.parent / f"{target.name} ({idx})"
        if not cand.exists():
            return cand
        idx += 1


def plan_organization(
    root_dir: Path,
    normalize_names: bool = True,
    consolidate_universal: bool = True,
    collect_exports: bool = False,
    cleanup_temp: bool = True,
    cleanup_originals_with_hd: bool = False,
) -> list[OrganizationAction]:
    """Build a dry-run list of organization and cleanup actions inside root_dir."""
    root = Path(root_dir)
    if not root.is_dir():
        return []

    actions: list[OrganizationAction] = []

    if cleanup_temp:
        for p in sorted(root.rglob("*")):
            if p.is_dir() and (p.name.endswith("[Preprocessed]") or p.name == "_temp_stitched_cbz"):
                actions.append(
                    OrganizationAction(
                        kind="cleanup_temp",
                        source=p,
                        target=None,
                        description=f"Remover pasta temporária: {p.relative_to(root)}",
                        reclaim_bytes=folder_size_bytes(p),
                    )
                )

    if consolidate_universal:
        univ = root / UNIVERSAL_ROOT_NAME
        if univ.is_dir():
            for p in sorted(univ.rglob("*")):
                if not p.is_dir() or not _has_direct_images(p):
                    continue
                rel_parts = p.relative_to(univ).parts
                if len(rel_parts) >= 2:
                    work_name = clean_filename(rel_parts[-2])
                    chap_name = normalize_chapter_dirname(rel_parts[-1]) if normalize_names else clean_filename(rel_parts[-1])
                else:
                    work_name = clean_filename(rel_parts[0])
                    chap_name = "Capitulo 001"
                dest = root / work_name / chap_name
                if p.resolve() != dest.resolve():
                    actions.append(
                        OrganizationAction(
                            kind="move_universal",
                            source=p,
                            target=dest,
                            description=f"Mover Universal -> {work_name}/{chap_name}",
                        )
                    )

    for work_dir in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if not work_dir.is_dir() or work_dir.name == UNIVERSAL_ROOT_NAME:
            continue
        if not _has_manga_content(work_dir):
            continue

        for sub in sorted(work_dir.iterdir(), key=lambda x: x.name.lower()):
            if not sub.is_dir() or sub.name in (READER_EXPORT_DIR, "_temp_stitched_cbz") or sub.name.endswith("[Preprocessed]"):
                continue

            if cleanup_originals_with_hd and not sub.name.endswith(HD_SUFFIX):
                hd_sibling = work_dir / f"{sub.name}{HD_SUFFIX}"
                if hd_sibling.is_dir() and _has_direct_images(hd_sibling):
                    actions.append(
                        OrganizationAction(
                            kind="cleanup_original",
                            source=sub,
                            target=None,
                            description=f"Remover original (HD pronto): {work_dir.name}/{sub.name}",
                            reclaim_bytes=folder_size_bytes(sub),
                        )
                    )
                    continue

            if normalize_names and _has_direct_images(sub):
                new_name = normalize_chapter_dirname(sub.name)
                if new_name != sub.name:
                    actions.append(
                        OrganizationAction(
                            kind="rename",
                            source=sub,
                            target=sub.parent / new_name,
                            description=f"Padronizar: {work_dir.name}/{sub.name} -> {new_name}",
                        )
                    )

        if collect_exports:
            export_bucket = work_dir / READER_EXPORT_DIR
            for f in sorted(work_dir.rglob("*")):
                if f.is_file() and f.suffix.lower() in {".cbz", ".pdf"} and f.parent != export_bucket:
                    dest_file = export_bucket / f.name
                    if f.resolve() != dest_file.resolve():
                        actions.append(
                            OrganizationAction(
                                kind="collect_exports",
                                source=f,
                                target=dest_file,
                                description=f"Agrupar leitura: {work_dir.name}/{READER_EXPORT_DIR}/{f.name}",
                            )
                        )

    return actions


def apply_organization_plan(actions: list[OrganizationAction]) -> tuple[int, list[str]]:
    """Execute planned organization actions safely and return (applied_count, errors)."""
    applied = 0
    errors: list[str] = []

    for act in actions:
        try:
            if not act.source.exists():
                continue
            if act.kind in ("cleanup_temp", "cleanup_original"):
                shutil.rmtree(act.source, ignore_errors=False)
                applied += 1
            elif act.target is not None:
                act.target.parent.mkdir(parents=True, exist_ok=True)
                dest = _unique_target(act.target) if act.target.exists() else act.target
                shutil.move(str(act.source), str(dest))
                applied += 1
        except Exception as err:
            errors.append(f"{act.description}: {err}")

    return applied, errors
