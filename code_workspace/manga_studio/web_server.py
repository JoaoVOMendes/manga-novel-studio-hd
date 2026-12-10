"""Local 127.0.0.1 HTTP API & static SPA server for Manga Studio HD Web UI."""

import concurrent.futures
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from PIL import Image, ImageOps

from manga_studio import __version__
from manga_studio.config import (
    COVER_CACHE_DIR,
    DOWNLOADS_DIR,
    FAVORITES_FILE,
    HTTP_SESSION,
    IMAGE_EXTS,
    TOOLS_DIR,
    clean_filename,
    load_download_dir,
    load_online_sources,
    load_reader_prefs,
    pad_chapter_label,
    save_download_dir,
    save_online_sources,
    save_reader_prefs,
)
from manga_studio.core.download_queue import DownloadQueueManager
from manga_studio.core.exporter import (
    ReaderSource,
    export_to_cbz,
    export_to_pdf,
    find_sibling_chapters,
    iter_image_files,
)
from manga_studio.core.history import ReadingHistoryManager
from manga_studio.core.organizer import (
    apply_organization_plan,
    find_work_cover,
    plan_organization,
    save_work_cover,
    scan_library,
    scan_work_chapters,
)
from manga_studio.core.pipeline import (
    ensure_realcugan,
    ensure_realesrgan,
    ensure_waifu2x,
    upscale_single_folder,
)
from manga_studio.providers.mangadex import MangaDexProvider
from manga_studio.providers.mangalivre import (
    MANGALIVRE_HEADERS,
    MangaLivreProvider,
    extract_chapter_num_from_url,
    is_mangalivre_url,
    sanitize_url,
)

WEB_UI_DIR = Path(__file__).resolve().parent / "web_ui"
THUMB_CACHE_DIR = TOOLS_DIR / "thumb_cache"
THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
SERVER_LOCK_FILE = TOOLS_DIR / "web_server.lock.json"


def _parse_chap_num(raw: str) -> float | None:
    """Extract leading float chapter number for safe numeric comparisons."""
    m = re.search(r"(\d+(?:\.\d+)?)", str(raw or ""))
    return float(m.group(1)) if m else None


class StudioBackend:
    """Thread-safe stateful backend shared across HTTP request handler threads."""

    def __init__(self):
        self.download_dir: Path = load_download_dir()
        self.download_queue = DownloadQueueManager()
        self.reading_history = ReadingHistoryManager()
        self.stop_event = threading.Event()
        self.active_process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._reader_cache_lock = threading.Lock()
        self._cached_reader_path: str | None = None
        self._cached_reader: ReaderSource | None = None
        self._popular_cache: dict[tuple[str, str, str], tuple[float, list[dict]]] = {}

        self.task_state = {
            "running": False,
            "kind": "",
            "status": "Pronto",
            "progress": 0.0,
            "url_logs": ["[INFO] Motor Gallery-DL e MangaLivre prontos."],
            "upscale_logs": ["[INFO] Waifu2x, Real-CUGAN e Real-ESRGAN prontos."],
        }

    def set_task(self, running: bool, kind: str = "", status: str = "Pronto", progress: float = 0.0) -> None:
        with self._lock:
            self.task_state["running"] = running
            self.task_state["kind"] = kind
            self.task_state["status"] = status
            self.task_state["progress"] = max(0.0, min(1.0, float(progress)))

    def append_log(self, bucket: str, line: str) -> None:
        with self._lock:
            logs = self.task_state[bucket]
            logs.append(line.rstrip("\r\n"))
            if len(logs) > 350:
                del logs[: len(logs) - 350]

    def get_state_snapshot(self, lightweight: bool = False) -> dict:
        with self._lock:
            task_copy = {
                "running": self.task_state["running"],
                "kind": self.task_state["kind"],
                "status": self.task_state["status"],
                "progress": self.task_state["progress"],
                "url_logs": list(self.task_state["url_logs"]),
                "upscale_logs": list(self.task_state["upscale_logs"]),
            }
            if lightweight:
                return {
                    "download_dir": str(self.download_dir),
                    "queue_count": self.download_queue.pending_count(),
                    "task": task_copy,
                }
            latest = self.reading_history.get_latest()
            return {
                "version": __version__,
                "download_dir": str(self.download_dir),
                "reader_prefs": load_reader_prefs(),
                "queue_count": self.download_queue.pending_count(),
                "sources": load_online_sources(),
                "history_latest": {
                    "source_path": latest.source_path,
                    "title": latest.title,
                    "page_index": latest.page_index,
                    "total_pages": latest.total_pages,
                } if latest else None,
                "task": task_copy,
            }

    def cancel_active(self) -> None:
        self.stop_event.set()
        proc = self.active_process
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self.set_task(self.task_state["running"], self.task_state["kind"], "Cancelando...", self.task_state["progress"])

    def get_reader(self, path: Path) -> ReaderSource:
        resolved = str(Path(path).resolve())
        with self._reader_cache_lock:
            if self._cached_reader is not None and self._cached_reader_path == resolved:
                return self._cached_reader
        # Construct ReaderSource outside lock so directory/archive walks do not block worker threads
        src = ReaderSource(Path(path))
        old_reader = None
        with self._reader_cache_lock:
            if self._cached_reader is not None and self._cached_reader_path == resolved:
                src.close()
                return self._cached_reader
            old_reader = self._cached_reader
            self._cached_reader = src
            self._cached_reader_path = resolved
        if old_reader is not None:
            old_reader.close()
        return src

    def chapter_dir_for(self, manga_title: str, ch_num: str, lang_upper: str, dest_root: Path | None = None) -> Path:
        root = Path(dest_root) if dest_root else self.download_dir
        return root / clean_filename(manga_title) / f"Capitulo {pad_chapter_label(ch_num, 3)} ({lang_upper})"

    def chapter_exists_locally(self, manga_title: str, ch_num: str, lang_upper: str, dest_root: Path | None = None) -> bool:
        root = Path(dest_root) if dest_root else self.download_dir
        manga_dir = root / clean_filename(manga_title)
        c_pad3 = pad_chapter_label(ch_num, 3)
        c_pad2 = ch_num.zfill(2) if ch_num.isdigit() else ch_num
        candidates = [
            manga_dir / f"Capitulo {c_pad3} ({lang_upper})",
            manga_dir / f"Capitulo {c_pad2} ({lang_upper})",
            manga_dir / f"Capitulo {c_pad3} ({lang_upper}) [HD-Upscaled]",
            manga_dir / f"Capitulo {c_pad2} ({lang_upper}) [HD-Upscaled]",
        ]
        return any(c.is_dir() and (bool(iter_image_files(c)) or any(c.glob("*.cbz"))) for c in candidates)

    def download_single_chapter(
        self,
        manga_title: str,
        ch_num: str,
        ch_id: str,
        lang_upper: str,
        auto_cbz: bool,
        auto_cbz_dupla: bool,
        auto_pdf: bool,
        skip_existing: bool,
        source: str = "mangadex",
        dest_root: Path | None = None,
    ) -> tuple[Path | None, bool]:
        if skip_existing and self.chapter_exists_locally(manga_title, ch_num, lang_upper, dest_root):
            return None, True

        is_ml = source == "mangalivre" or is_mangalivre_url(ch_id)
        pages = MangaLivreProvider.get_pages(ch_id) if is_ml else MangaDexProvider.get_pages(ch_id)
        if not pages:
            raise RuntimeError(f"Nenhuma página encontrada para Cap. {ch_num}.")

        ch_dir = self.chapter_dir_for(manga_title, ch_num, lang_upper, dest_root)
        ch_dir.mkdir(parents=True, exist_ok=True)
        headers = MANGALIVRE_HEADERS if is_ml else None

        import concurrent.futures

        def dl_page(idx: int, page_url: str):
            if self.stop_event.is_set():
                return
            ext = os.path.splitext(page_url.split("?")[0])[1] or ".jpg"
            out_path = ch_dir / f"{(idx + 1):03d}{ext}"
            for _ in range(3):
                try:
                    r = HTTP_SESSION.get(page_url, headers=headers, timeout=20)
                    if r.status_code == 200 and len(r.content) > 500:
                        out_path.write_bytes(r.content)
                        return
                except Exception:
                    pass

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for f in concurrent.futures.as_completed([ex.submit(dl_page, i, u) for i, u in enumerate(pages)]):
                f.result()

        if auto_cbz or auto_cbz_dupla:
            export_to_cbz(ch_dir, two_pages=bool(auto_cbz_dupla), stitch_pages=bool(auto_cbz_dupla))
        if auto_pdf:
            export_to_pdf(ch_dir)

        return ch_dir, False

    def resolve_compare_pair(self, target_path: Path, page_index: int = 0) -> dict:
        """Auto-detect matching Original and [HD-Upscaled] chapter pair for target_path."""
        target_path = Path(target_path)
        if not target_path.exists():
            return {"found": False}

        hd_tag = " [HD-Upscaled]"
        orig_cand: Path | None = None
        hd_cand: Path | None = None

        if target_path.is_dir():
            if target_path.name.endswith(hd_tag):
                hd_cand = target_path
                orig_cand = target_path.parent / target_path.name[: -len(hd_tag)]
            else:
                orig_cand = target_path
                hd_cand = target_path.parent / f"{target_path.name}{hd_tag}"
        else:
            stem = target_path.stem
            suf = target_path.suffix
            if stem.endswith(hd_tag):
                hd_cand = target_path
                base_name = stem[: -len(hd_tag)]
                for p in (target_path.parent / f"{base_name}{suf}", target_path.parent / base_name):
                    if p.exists():
                        orig_cand = p
                        break
            else:
                orig_cand = target_path
                for p in (target_path.parent / f"{stem}{hd_tag}{suf}", target_path.parent / f"{stem}{hd_tag}"):
                    if p.exists():
                        hd_cand = p
                        break

        if not orig_cand or not hd_cand or not orig_cand.exists() or not hd_cand.exists():
            return {"found": False}

        s_orig = ReaderSource(orig_cand)
        s_hd = ReaderSource(hd_cand)
        try:
            orig_len = len(s_orig)
            hd_len = len(s_hd)
        finally:
            s_orig.close()
            s_hd.close()
        if orig_len <= 0 or hd_len <= 0:
            return {"found": False}

        idx = max(0, int(page_index))
        return {
            "found": True,
            "orig_path": str(orig_cand),
            "hd_path": str(hd_cand),
            "orig_index": min(idx, orig_len - 1),
            "hd_index": min(idx, hd_len - 1),
        }

    def start_chapters_download(
        self,
        chapters: list[dict],
        m_title: str,
        m_id: str,
        m_cover: str,
        source: str,
        lang_upper: str,
        dest_root: Path,
        skip_existing: bool = True,
        auto_upscale: bool = False,
        auto_cbz: bool = False,
        auto_cbz_dupla: bool = False,
        auto_pdf: bool = False,
        delete_original: bool = False,
        engine: str = "Waifu2x CUNet (Traços Mangá)",
        scale: str = "2",
        denoise: str = "1",
    ) -> None:
        """Download a batch of chapters in a background worker thread."""

        def run():
            self.stop_event.clear()
            total = max(1, len(chapters))
            self.set_task(True, "download", f"Iniciando {m_title}...", 0.0)
            work_dir = dest_root / clean_filename(m_title)
            save_work_cover(
                work_dir,
                cover_url=m_cover,
                manga_id=m_id if source == "mangadex" else "",
                extra_headers=MANGALIVRE_HEADERS if source == "mangalivre" else None,
                overwrite_from_search=True,
            )
            dl_folders: list[Path] = []
            skipped = 0
            failed: list[str] = []
            try:
                for idx, ch in enumerate(chapters):
                    if self.stop_event.is_set():
                        break
                    c_num = str(ch["chapter"])
                    self.set_task(True, "download", f"[{idx + 1}/{total}] Baixando Cap. {c_num}...", idx / total)
                    try:
                        ch_dir, was_skipped = self.download_single_chapter(
                            m_title,
                            c_num,
                            ch["id"],
                            lang_upper,
                            (auto_cbz and not auto_upscale),
                            (auto_cbz_dupla and not auto_upscale),
                            (auto_pdf and not auto_upscale),
                            skip_existing,
                            source=source,
                            dest_root=dest_root,
                        )
                        if was_skipped:
                            skipped += 1
                        elif ch_dir:
                            dl_folders.append(ch_dir)
                            save_work_cover(work_dir, fallback_image_dir=ch_dir)
                            if idx + 1 < total and not self.stop_event.is_set():
                                time.sleep(0.35)
                    except Exception as ch_exc:
                        failed.append(c_num)
                        self.append_log("url_logs", f"[ERRO] {m_title} Cap. {c_num}: {str(ch_exc)[:160]}")
                if auto_upscale and dl_folders and not self.stop_event.is_set():
                    self.run_upscale_batch(
                        dl_folders,
                        engine,
                        scale,
                        denoise,
                        False,
                        False,
                        True,
                        False,
                        (auto_cbz or auto_cbz_dupla),
                        auto_pdf,
                        auto_cbz_dupla,
                        delete_original,
                    )
                else:
                    if self.stop_event.is_set():
                        msg = "Download cancelado."
                    elif failed and not dl_folders:
                        msg = f"Falha ao baixar {len(failed)} cap(s). Verifique a conexão/MangaDex."
                    elif failed:
                        msg = f"Concluído: {len(dl_folders)} baixados, {skipped} pulados, {len(failed)} falha(s)."
                    else:
                        msg = f"Concluído: {len(dl_folders)} baixados, {skipped} pulados."
                    self.set_task(False, "download", msg, 1.0 if not self.stop_event.is_set() and not failed else 0.0)
            except Exception as exc:
                self.set_task(False, "download", f"Erro: {str(exc)[:140]}", 0.0)

        threading.Thread(target=run, daemon=True).start()

    def start_queue_processing(self) -> int:
        """Process all pending items in download_queue in a background thread."""
        total = self.download_queue.pending_count()
        if total == 0:
            return 0

        def run_q():
            self.stop_event.clear()
            processed = 0
            upscale_targets = []
            while not self.stop_event.is_set():
                it = self.download_queue.next_pending()
                if it is None:
                    break
                self.set_task(
                    True,
                    "queue",
                    f"Fila [{processed + 1}/{total}]: {it.title} Cap. {it.chapter}",
                    processed / max(1, total),
                )
                try:
                    item_dest = Path(it.dest_dir) if it.dest_dir else self.download_dir
                    ch_dir, was_skipped = self.download_single_chapter(
                        it.title,
                        it.chapter,
                        it.chapter_id,
                        it.lang,
                        (it.auto_cbz and not it.auto_upscale),
                        (it.auto_cbz_dupla and not it.auto_upscale),
                        (it.auto_pdf and not it.auto_upscale),
                        it.skip_existing,
                        source=getattr(it, "source", "mangadex"),
                        dest_root=item_dest,
                    )
                    self.download_queue.mark_status(it.id, "skipped" if was_skipped else "done")
                    if ch_dir:
                        save_work_cover(
                            item_dest / clean_filename(it.title),
                            manga_id=it.manga_id if it.source == "mangadex" else "",
                            fallback_image_dir=ch_dir,
                        )
                        if not was_skipped and not self.stop_event.is_set():
                            time.sleep(0.35)
                    if it.auto_upscale and ch_dir:
                        upscale_targets.append((ch_dir, it))
                except Exception as exc:
                    self.download_queue.mark_status(it.id, "error", str(exc)[:160])
                processed += 1
            self.download_queue.clear_finished()
            if upscale_targets and not self.stop_event.is_set():
                first = upscale_targets[0][1]
                self.run_upscale_batch(
                    [t[0] for t in upscale_targets],
                    "Waifu2x CUNet (Traços Mangá)",
                    "2",
                    "1",
                    False,
                    False,
                    True,
                    False,
                    (first.auto_cbz or first.auto_cbz_dupla),
                    first.auto_pdf,
                    first.auto_cbz_dupla,
                    first.delete_original,
                )
            else:
                self.set_task(False, "queue", f"Fila finalizada ({processed} itens)", 1.0)

        threading.Thread(target=run_q, daemon=True).start()
        return total

    def start_url_download(
        self,
        raw_url: str,
        dest_root: Path,
        auto_upscale: bool = False,
        auto_cbz: bool = False,
        auto_cbz_dupla: bool = False,
        auto_pdf: bool = False,
    ) -> None:
        """Download a direct URL via MangaLivre native provider or gallery-dl."""
        clean_u = sanitize_url(raw_url)
        self.download_dir = save_download_dir(dest_root)

        def run_url():
            self.stop_event.clear()
            try:
                if is_mangalivre_url(clean_u):
                    self.append_log("url_logs", f"\n[MANGALIVRE] Analisando {clean_u}")
                    cover_url = ""
                    if "/capitulo/" in clean_u:
                        ch_num = extract_chapter_num_from_url(clean_u)
                        slug_part = clean_u.rstrip("/").split("/")[-1].split("-capitulo-")[0]
                        m_title = slug_part.replace("-", " ").title() or "MangaLivre"
                        chapters = [{"chapter": ch_num, "id": clean_u}]
                    else:
                        m_title, chapters, cover_url = MangaLivreProvider.parse_manga_page(clean_u)
                    work_dir = dest_root / clean_filename(m_title)
                    save_work_cover(work_dir, cover_url=cover_url, extra_headers=MANGALIVRE_HEADERS, overwrite_from_search=True)
                    total = max(1, len(chapters))
                    dl_folders = []
                    for i, ch in enumerate(chapters, 1):
                        if self.stop_event.is_set():
                            break
                        c_num = ch["chapter"]
                        self.set_task(True, "url", f"MangaLivre [{i}/{total}] Cap. {c_num}", (i - 1) / total)
                        self.append_log("url_logs", f" -> [{i}/{total}] Cap. {c_num}")
                        ch_dir, _skipped = self.download_single_chapter(
                            m_title,
                            c_num,
                            ch["id"],
                            "PT-BR",
                            (auto_cbz and not auto_upscale),
                            (auto_cbz_dupla and not auto_upscale),
                            (auto_pdf and not auto_upscale),
                            True,
                            source="mangalivre",
                            dest_root=dest_root,
                        )
                        if ch_dir:
                            dl_folders.append(ch_dir)
                            save_work_cover(work_dir, fallback_image_dir=ch_dir)
                    if auto_upscale and dl_folders and not self.stop_event.is_set():
                        self.run_upscale_batch(
                            dl_folders,
                            "Waifu2x CUNet (Traços Mangá)",
                            "2",
                            "1",
                            False,
                            False,
                            True,
                            False,
                            (auto_cbz or auto_cbz_dupla),
                            auto_pdf,
                            auto_cbz_dupla,
                            False,
                        )
                    else:
                        self.set_task(False, "url", f"MangaLivre concluído ({len(dl_folders)} caps)", 1.0)
                    return

                started = time.time() - 1.0
                dest_dir = dest_root / "Manga_Downloads_Universal"
                dest_dir.mkdir(parents=True, exist_ok=True)
                self.set_task(True, "url", "Baixando via Gallery-DL...", 0.2)
                self.append_log("url_logs", f"\n[INICIANDO] {clean_u}")
                cmd = [sys.executable, "-m", "gallery_dl", "--directory", str(dest_dir), clean_u]
                creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=creationflags)
                self.active_process = proc
                if proc.stdout:
                    for line in proc.stdout:
                        if self.stop_event.is_set():
                            break
                        self.append_log("url_logs", line)
                proc.wait()
                self.active_process = None
                if proc.returncode == 0 and not self.stop_event.is_set():
                    self.append_log("url_logs", "[SUCESSO] Download concluído.")
                    new_folders = [
                        p
                        for p in dest_dir.rglob("*")
                        if p.is_dir() and any(f.is_file() and f.suffix.lower() in IMAGE_EXTS and f.stat().st_mtime >= started for f in p.iterdir())
                    ]
                    if auto_upscale and new_folders:
                        self.run_upscale_batch(
                            sorted(new_folders),
                            "Waifu2x CUNet (Traços Mangá)",
                            "2",
                            "1",
                            False,
                            False,
                            True,
                            False,
                            (auto_cbz or auto_cbz_dupla),
                            auto_pdf,
                            auto_cbz_dupla,
                            False,
                        )
                    else:
                        for f in sorted(new_folders):
                            if auto_cbz or auto_cbz_dupla:
                                export_to_cbz(f, two_pages=auto_cbz_dupla, stitch_pages=auto_cbz_dupla)
                            if auto_pdf:
                                export_to_pdf(f)
                        self.set_task(False, "url", "Download universal concluído!", 1.0)
                else:
                    self.set_task(False, "url", f"Finalizado (código {proc.returncode})", 0.0)
            except Exception as exc:
                self.append_log("url_logs", f"[FALHA] {exc}")
                self.set_task(False, "url", f"Erro: {str(exc)[:140]}", 0.0)
            finally:
                self.active_process = None

        threading.Thread(target=run_url, daemon=True).start()

    def run_upscale_batch(
        self,
        folders: list[Path],
        engine_choice: str,
        scale: str,
        denoise: str,
        use_crop: bool,
        use_split: bool,
        use_slice: bool,
        use_eink: bool,
        convert_cbz: bool,
        convert_pdf: bool,
        two_pages_cbz: bool,
        delete_original: bool,
    ) -> None:
        self.stop_event.clear()
        self.set_task(True, "upscale", "Preparando motor IA...", 0.0)
        try:
            setup_cb = lambda m: self.append_log("upscale_logs", f"[SETUP] {m}")
            if "Real-ESRGAN" in engine_choice:
                exe = ensure_realesrgan(setup_cb)
            elif "Real-CUGAN" in engine_choice:
                exe = ensure_realcugan(setup_cb)
            else:
                exe = ensure_waifu2x(setup_cb)

            total = len(folders)
            for idx, folder in enumerate(folders):
                if self.stop_event.is_set():
                    self.append_log("upscale_logs", "[AVISO] Remasterização cancelada.")
                    break
                self.append_log("upscale_logs", f"\n[INICIANDO] {folder.name} ({engine_choice})")
                self.set_task(True, "upscale", f"Upscale [{idx + 1}/{total}]: {folder.name}", idx / max(1, total))

                def on_page(done_p: int, total_p: int, i=idx, fname=folder.name):
                    frac = (i + (done_p / max(1, total_p))) / max(1, total)
                    self.set_task(True, "upscale", f"[{i + 1}/{total}] {fname} — Pág {done_p}/{total_p}", frac)

                upscale_single_folder(
                    folder=folder,
                    exe=exe,
                    engine_choice=engine_choice,
                    scale=scale,
                    denoise=denoise,
                    use_crop=use_crop,
                    use_split=use_split,
                    use_slice=use_slice,
                    use_eink=use_eink,
                    convert_cbz=convert_cbz,
                    convert_pdf=convert_pdf,
                    two_pages_cbz=two_pages_cbz,
                    delete_original=delete_original,
                    on_log=lambda m: self.append_log("upscale_logs", m),
                    on_process_start=lambda p: setattr(self, "active_process", p),
                    on_page_progress=on_page,
                )
                self.active_process = None
            if not self.stop_event.is_set():
                self.append_log("upscale_logs", "\n[FINALIZADO] Remasterização concluída!")
                self.set_task(False, "upscale", "Concluído!", 1.0)
            else:
                self.set_task(False, "upscale", "Cancelado", 0.0)
        except Exception as exc:
            self.append_log("upscale_logs", f"[ERRO] {exc}")
            self.set_task(False, "upscale", f"Erro: {exc}", 0.0)
        finally:
            self.active_process = None


def _pick_folder_native(initial_dir: str) -> str:
    """Open native Windows folder selection dialog via Tkinter on a short-lived root."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        chosen = filedialog.askdirectory(initialdir=initial_dir or str(DOWNLOADS_DIR), title="Selecione a pasta")
        return chosen or ""
    finally:
        root.destroy()


def _load_favorites() -> dict:
    if FAVORITES_FILE.exists():
        try:
            return json.loads(FAVORITES_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_favorites(data: dict) -> None:
    FAVORITES_FILE.parent.mkdir(parents=True, exist_ok=True)
    FAVORITES_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _pick_best_cover_hit(work_name: str, hits: list[dict]) -> dict | None:
    """Pick the catalog search result whose title best matches work_name, preferring official originals."""
    from difflib import SequenceMatcher

    with_cover = [h for h in hits if h.get("cover_url")]
    if not with_cover:
        return None
    target = clean_filename(work_name).lower().strip()
    for h in with_cover:
        if clean_filename(h.get("title", "")).lower().strip() == target:
            return h

    def _score(h: dict) -> float:
        cand = clean_filename(h.get("title", "")).lower().strip()
        ratio = SequenceMatcher(None, target, cand).ratio()
        orig_bonus = 0.25 if h.get("is_original") else 0.0
        return ratio + orig_bonus

    return max(with_cover, key=_score)


def refresh_library_covers(root: Path, force_search: bool = True) -> int:
    """Update work covers in root from catalog search/cache, falling back to first page only when missing."""
    entries = scan_library(root)
    favs = _load_favorites()
    fav_by_title = {
        clean_filename(v.get("title", "")).lower().strip(): k
        for k, v in favs.items()
        if isinstance(v, dict) and v.get("title")
    }
    updated = 0
    for ent in entries:
        has_existing = bool(ent.cover_path and ent.cover_path.is_file())
        if force_search or not has_existing:
            fav_id = fav_by_title.get(clean_filename(ent.name).lower().strip(), "")
            if fav_id and not is_mangalivre_url(fav_id):
                cached = COVER_CACHE_DIR / f"{clean_filename(fav_id)}.jpg"
                if cached.is_file() and save_work_cover(ent.path, manga_id=fav_id, overwrite_from_search=True):
                    updated += 1
                    continue
            try:
                hits = MangaDexProvider.search(ent.name)
                best = _pick_best_cover_hit(ent.name, hits)
                if best and save_work_cover(
                    ent.path,
                    cover_url=best["cover_url"],
                    manga_id=best["id"],
                    overwrite_from_search=True,
                ):
                    updated += 1
                    continue
            except Exception:
                pass
            if fav_id and is_mangalivre_url(fav_id):
                try:
                    _, _, ml_cov = MangaLivreProvider.parse_manga_page(fav_id)
                    if ml_cov and save_work_cover(
                        ent.path,
                        cover_url=ml_cov,
                        extra_headers=MANGALIVRE_HEADERS,
                        overwrite_from_search=True,
                    ):
                        updated += 1
                        continue
                except Exception:
                    pass
        if has_existing:
            continue
        if ent.chapter_dirs and save_work_cover(ent.path, fallback_image_dir=ent.chapter_dirs[0]):
            updated += 1
            continue
        if ent.sample_reader_path and ent.sample_reader_path.exists():
            try:
                src = ReaderSource(ent.sample_reader_path)
                try:
                    if len(src) > 0:
                        src.open_page(0).convert("RGB").save(ent.path / "cover.jpg", format="JPEG", quality=90)
                        updated += 1
                finally:
                    src.close()
            except Exception:
                pass
    return updated


def make_handler(backend: StudioBackend):
    """Create a ThreadingHTTPServer request handler bound to backend."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            return

        def _send_json(self, payload, status: int = HTTPStatus.OK):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, data: bytes, content_type: str, cache_seconds: int = 0):
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header(
                "Cache-Control",
                f"public, max-age={cache_seconds}" if cache_seconds > 0 else "no-store",
            )
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            try:
                if path in ("/", "/index.html", "/styles.css", "/app.js"):
                    rel = "index.html" if path == "/" else path.lstrip("/")
                    file_path = WEB_UI_DIR / rel
                    if not file_path.is_file():
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    ctype, _ = mimetypes.guess_type(str(file_path))
                    self._send_bytes(file_path.read_bytes(), ctype or "application/octet-stream", cache_seconds=0)
                    return

                if path == "/api/state":
                    self._send_json(backend.get_state_snapshot())
                    return

                if path == "/api/search":
                    q = qs.get("q", [""])[0].strip()
                    source = qs.get("source", ["mangadex"])[0]
                    rating = qs.get("rating", ["Todas Faixas"])[0]
                    if not q:
                        self._send_json({"results": []})
                        return
                    if source == "mangalivre" or is_mangalivre_url(q):
                        results = MangaLivreProvider.search(q)
                    else:
                        ratings = None if rating == "Todas Faixas" else [rating.lower()]
                        results = MangaDexProvider.search(q, content_ratings=ratings)
                    self._send_json({"results": results})
                    return

                if path == "/api/catalog/popular":
                    source = qs.get("source", ["mangadex"])[0]
                    rating = qs.get("rating", ["Todas Faixas"])[0]
                    mode = qs.get("mode", ["popular"])[0]
                    refresh = qs.get("refresh", ["0"])[0] == "1"
                    cache_key = (source, rating, mode)
                    now = time.time()
                    cached = None if refresh else backend._popular_cache.get(cache_key)
                    if cached and (now - cached[0]) < 300:
                        self._send_json({"results": cached[1]})
                        return
                    if source == "mangalivre":
                        results = MangaLivreProvider.get_popular(limit=20)
                    else:
                        ratings = None if rating == "Todas Faixas" else [rating.lower()]
                        results = MangaDexProvider.get_popular(content_ratings=ratings, limit=20, mode=mode)
                    backend._popular_cache[cache_key] = (now, results)
                    self._send_json({"results": results})
                    return

                if path == "/api/chapters":
                    source = qs.get("source", ["mangadex"])[0]
                    m_id = qs.get("id", [""])[0]
                    lang = qs.get("lang", ["pt-br"])[0]
                    if source == "mangalivre" or is_mangalivre_url(m_id):
                        chaps, used_lang, is_fb = MangaLivreProvider.get_chapters(m_id)
                    else:
                        chaps, used_lang, is_fb = MangaDexProvider.get_chapters_smart(m_id, primary_lang=lang)
                    m_title = qs.get("title", [""])[0]
                    lang_upper = used_lang.upper()
                    for ch in chaps:
                        ch["local"] = bool(
                            m_title and backend.chapter_exists_locally(m_title, ch["chapter"], lang_upper)
                        )
                    self._send_json({"chapters": chaps, "used_lang": used_lang, "is_fallback": is_fb})
                    return

                if path == "/api/cover-proxy":
                    url = qs.get("url", [""])[0]
                    m_id = qs.get("id", [""])[0]
                    if not url and not m_id:
                        self.send_error(HTTPStatus.BAD_REQUEST)
                        return
                    cache_name = clean_filename(m_id or url) + ".jpg"
                    cache_file = COVER_CACHE_DIR / cache_name
                    if cache_file.is_file():
                        self._send_bytes(cache_file.read_bytes(), "image/jpeg", cache_seconds=86400)
                        return
                    headers = MANGALIVRE_HEADERS if "mangalivre" in url or "slimeread" in url or "c5wx58dnej" in url else None
                    r = HTTP_SESSION.get(url, headers=headers, timeout=12)
                    if r.status_code != 200:
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    with Image.open(io.BytesIO(r.content)) as im:
                        buf = io.BytesIO()
                        im.convert("RGB").save(buf, format="JPEG", quality=88)
                        raw = buf.getvalue()
                    cache_file.write_bytes(raw)
                    self._send_bytes(raw, "image/jpeg", cache_seconds=86400)
                    return

                if path == "/api/queue":
                    items = [vars(it) for it in backend.download_queue.snapshot()]
                    self._send_json({"items": items})
                    return

                if path == "/api/library/scan":
                    root = Path(qs.get("root", [str(backend.download_dir)])[0])
                    entries = scan_library(root)
                    payload = []
                    for e in entries:
                        cover_src = str(e.cover_path or "")
                        fallback = str(e.sample_reader_path or "")
                        v_ts = int(e.cover_path.stat().st_mtime) if (e.cover_path and e.cover_path.exists()) else 0
                        thumb_q = urllib.parse.urlencode({"path": cover_src, "fallback": fallback, "v": v_ts})
                        hist = backend.reading_history.get_for_work(e.path)
                        payload.append({
                            "name": e.name,
                            "path": str(e.path),
                            "kind": e.kind,
                            "chapters_count": e.chapters_count,
                            "status_label": e.status_label,
                            "size_mb": round(e.size_mb, 1),
                            "sample_reader_path": fallback,
                            "thumb_url": f"/api/thumb?{thumb_q}" if (cover_src or fallback) else "",
                            "history": {
                                "source_path": hist.source_path,
                                "page_index": hist.page_index,
                                "total_pages": hist.total_pages,
                                "title": hist.title,
                                "updated_at": hist.updated_at,
                            } if hist else None,
                        })
                    self._send_json({"root": str(root), "entries": payload})
                    return

                if path == "/api/library/chapters":
                    work_path = Path(qs.get("work_path", [""])[0])
                    chaps = scan_work_chapters(work_path)
                    work_hist = backend.reading_history.get_for_work(work_path)
                    last_chap_resolved = str(Path(work_hist.source_path).resolve()).lower() if work_hist else ""
                    payload = []
                    for c in chaps:
                        cov = str(c.cover_image_path or "")
                        fb = str(c.path)
                        v_ts = int(c.cover_image_path.stat().st_mtime) if (c.cover_image_path and c.cover_image_path.exists()) else 0
                        thumb_q = urllib.parse.urlencode({"path": cov, "fallback": fb, "v": v_ts})
                        ch_hist = backend.reading_history.get_for_chapter(c.path)
                        is_last = bool(last_chap_resolved and str(c.path.resolve()).lower() == last_chap_resolved)
                        payload.append({
                            "name": c.name,
                            "path": str(c.path),
                            "pages_count": c.pages_count,
                            "is_hd": c.is_hd,
                            "has_cbz": c.has_cbz,
                            "has_pdf": c.has_pdf,
                            "badge_label": c.badge_label,
                            "thumb_url": f"/api/thumb?{thumb_q}",
                            "is_last_read": is_last,
                            "read_progress": {
                                "page_index": ch_hist.page_index,
                                "total_pages": ch_hist.total_pages,
                            } if ch_hist else None,
                        })
                    self._send_json({
                        "chapters": payload,
                        "work_history": {
                            "source_path": work_hist.source_path,
                            "page_index": work_hist.page_index,
                            "total_pages": work_hist.total_pages,
                            "title": work_hist.title,
                        } if work_hist else None,
                    })
                    return

                if path == "/api/thumb":
                    img_p = qs.get("path", [""])[0]
                    fb_p = qs.get("fallback", [""])[0]
                    key_raw = img_p or fb_p
                    if not key_raw:
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    import hashlib

                    target_p = Path(img_p) if img_p else Path(fb_p)
                    mtime = int(target_p.stat().st_mtime) if target_p.exists() else 0
                    digest = hashlib.sha1(f"{img_p}|{fb_p}|{mtime}".encode("utf-8")).hexdigest()[:20]
                    cache_file = THUMB_CACHE_DIR / f"{digest}.jpg"
                    if cache_file.is_file():
                        self._send_bytes(cache_file.read_bytes(), "image/jpeg", cache_seconds=86400)
                        return

                    pil_img = None
                    if img_p and Path(img_p).is_file():
                        with Image.open(img_p) as im:
                            pil_img = ImageOps.fit(im.convert("RGB"), (240, 336), method=Image.Resampling.LANCZOS)
                    elif fb_p and Path(fb_p).exists():
                        src = ReaderSource(Path(fb_p))
                        try:
                            if len(src) > 0:
                                raw_im = src.open_page(0).convert("RGB")
                                pil_img = ImageOps.fit(raw_im, (240, 336), method=Image.Resampling.LANCZOS)
                        finally:
                            src.close()

                    if pil_img is None:
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    buf = io.BytesIO()
                    pil_img.save(buf, format="JPEG", quality=86)
                    data = buf.getvalue()
                    cache_file.write_bytes(data)
                    self._send_bytes(data, "image/jpeg", cache_seconds=86400)
                    return

                if path == "/api/reader/page":
                    src_path = Path(qs.get("path", [""])[0])
                    idx = int(qs.get("index", ["0"])[0])
                    src = backend.get_reader(src_path)
                    if idx < 0 or idx >= len(src):
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    if not src.is_archive and not src.is_pdf:
                        f = src.files[idx]
                        ctype, _ = mimetypes.guess_type(str(f))
                        self._send_bytes(f.read_bytes(), ctype or "image/jpeg", cache_seconds=3600)
                        return
                    im = src.open_page(idx).convert("RGB")
                    buf = io.BytesIO()
                    im.save(buf, format="JPEG", quality=92)
                    self._send_bytes(buf.getvalue(), "image/jpeg", cache_seconds=3600)
                    return

                if path == "/api/compare/image":
                    img_path = Path(qs.get("path", [""])[0])
                    if not img_path.is_file() or img_path.suffix.lower() not in IMAGE_EXTS:
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    ctype, _ = mimetypes.guess_type(str(img_path))
                    self._send_bytes(img_path.read_bytes(), ctype or "image/jpeg", cache_seconds=60)
                    return

                if path == "/api/reader/compare-pair":
                    target_path = Path(qs.get("path", [""])[0])
                    idx = int(qs.get("index", ["0"])[0])
                    self._send_json(backend.resolve_compare_pair(target_path, idx))
                    return

                if path == "/api/favorites":
                    self._send_json({"favorites": _load_favorites()})
                    return

                self.send_error(HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()

                if path == "/api/pick-folder":
                    chosen = _pick_folder_native(body.get("initial_dir") or str(backend.download_dir))
                    self._send_json({"path": chosen})
                    return

                if path == "/api/pick-file":
                    import tkinter as tk
                    from tkinter import filedialog

                    root = tk.Tk()
                    root.withdraw()
                    root.attributes("-topmost", True)
                    try:
                        kind = body.get("kind", "reader")
                        if kind == "image":
                            ft = [("Imagens", "*.jpg *.jpeg *.png *.webp"), ("Todos", "*.*")]
                        else:
                            ft = [("Quadrinhos (CBZ/ZIP/PDF)", "*.cbz *.zip *.pdf"), ("Todos", "*.*")]
                        chosen = filedialog.askopenfilename(initialdir=str(backend.download_dir), filetypes=ft)
                    finally:
                        root.destroy()
                    self._send_json({"path": chosen or ""})
                    return

                if path == "/api/open-explorer":
                    target = Path(body.get("path", ""))
                    if target.exists() and os.name == "nt":
                        os.startfile(str(target))
                    self._send_json({"ok": True})
                    return

                if path == "/api/settings/download-dir":
                    new_dir = Path(body.get("path", "").strip() or DOWNLOADS_DIR)
                    backend.download_dir = save_download_dir(new_dir)
                    self._send_json({"download_dir": str(backend.download_dir)})
                    return

                if path == "/api/settings/reader":
                    prefs = save_reader_prefs(body)
                    self._send_json({"reader_prefs": prefs})
                    return

                if path == "/api/download/cancel":
                    backend.cancel_active()
                    self._send_json({"ok": True})
                    return

                if path == "/api/download/start":
                    if backend.task_state["running"]:
                        self._send_json({"error": "Já existe uma tarefa em andamento."}, status=409)
                        return
                    dest_root = Path(body.get("dest_dir") or backend.download_dir)
                    backend.download_dir = save_download_dir(dest_root)
                    backend.start_chapters_download(
                        chapters=body.get("chapters", []),
                        m_title=body.get("title", "Manga"),
                        m_id=body.get("manga_id", ""),
                        m_cover=body.get("cover_url", ""),
                        source=body.get("source", "mangadex"),
                        lang_upper=str(body.get("lang", "pt-br")).upper(),
                        dest_root=dest_root,
                        skip_existing=bool(body.get("skip_existing", True)),
                        auto_upscale=bool(body.get("auto_upscale", False)),
                        auto_cbz=bool(body.get("auto_cbz", False)),
                        auto_cbz_dupla=bool(body.get("auto_cbz_dupla", False)),
                        auto_pdf=bool(body.get("auto_pdf", False)),
                        delete_original=bool(body.get("delete_original", False)),
                        engine=body.get("engine", "Waifu2x CUNet (Traços Mangá)"),
                        scale=str(body.get("scale", "2")),
                        denoise=str(body.get("denoise", "1")),
                    )
                    self._send_json({"ok": True})
                    return

                if path == "/api/queue/enqueue":
                    dest_root = str(Path(body.get("dest_dir") or backend.download_dir))
                    m_title = body.get("title", "Manga")
                    m_id = body.get("manga_id", "")
                    m_cover = body.get("cover_url", "")
                    source = body.get("source", "mangadex")
                    if m_cover or (m_id and source == "mangadex"):
                        save_work_cover(
                            Path(dest_root) / clean_filename(m_title),
                            cover_url=m_cover,
                            manga_id=m_id if source == "mangadex" else "",
                            extra_headers=MANGALIVRE_HEADERS if source == "mangalivre" else None,
                            overwrite_from_search=True,
                        )
                    added = backend.download_queue.enqueue_mangadex_chapters(
                        manga_title=m_title,
                        manga_id=m_id,
                        chapters=body.get("chapters", []),
                        lang=str(body.get("lang", "pt-br")).upper(),
                        source=source,
                        dest_dir=dest_root,
                        auto_upscale=bool(body.get("auto_upscale", False)),
                        auto_cbz=bool(body.get("auto_cbz", False)),
                        auto_cbz_dupla=bool(body.get("auto_cbz_dupla", False)),
                        auto_pdf=bool(body.get("auto_pdf", False)),
                        delete_original=bool(body.get("delete_original", False)),
                        skip_existing=bool(body.get("skip_existing", True)),
                    )
                    self._send_json({"added": added, "queue_count": backend.download_queue.pending_count()})
                    return

                if path == "/api/queue/process":
                    if backend.task_state["running"]:
                        self._send_json({"error": "Já existe uma tarefa em andamento."}, status=409)
                        return
                    total = backend.download_queue.pending_count()
                    if total == 0:
                        self._send_json({"ok": True, "processed": 0})
                        return

                    def run_q():
                        backend.stop_event.clear()
                        processed = 0
                        upscale_targets = []
                        while not backend.stop_event.is_set():
                            it = backend.download_queue.next_pending()
                            if it is None:
                                break
                            backend.set_task(True, "queue", f"Fila [{processed + 1}/{total}]: {it.title} Cap. {it.chapter}", processed / max(1, total))
                            try:
                                item_dest = Path(it.dest_dir) if it.dest_dir else backend.download_dir
                                ch_dir, was_skipped = backend.download_single_chapter(
                                    it.title, it.chapter, it.chapter_id, it.lang,
                                    (it.auto_cbz and not it.auto_upscale),
                                    (it.auto_cbz_dupla and not it.auto_upscale),
                                    (it.auto_pdf and not it.auto_upscale),
                                    it.skip_existing,
                                    source=getattr(it, "source", "mangadex"),
                                    dest_root=item_dest,
                                )
                                backend.download_queue.mark_status(it.id, "skipped" if was_skipped else "done")
                                if ch_dir:
                                    save_work_cover(
                                        item_dest / clean_filename(it.title),
                                        manga_id=it.manga_id if it.source == "mangadex" else "",
                                        fallback_image_dir=ch_dir,
                                    )
                                if it.auto_upscale and ch_dir:
                                    upscale_targets.append((ch_dir, it))
                            except Exception as exc:
                                backend.download_queue.mark_status(it.id, "error", str(exc))
                            processed += 1
                        backend.download_queue.clear_finished()
                        if upscale_targets and not backend.stop_event.is_set():
                            first = upscale_targets[0][1]
                            backend.run_upscale_batch(
                                [t[0] for t in upscale_targets],
                                "Waifu2x CUNet (Traços Mangá)", "2", "1",
                                False, False, True, False,
                                (first.auto_cbz or first.auto_cbz_dupla), first.auto_pdf,
                                first.auto_cbz_dupla, first.delete_original,
                            )
                        else:
                            backend.set_task(False, "queue", f"Fila finalizada ({processed} itens)", 1.0)

                    threading.Thread(target=run_q, daemon=True).start()
                    self._send_json({"ok": True})
                    return

                if path == "/api/queue/move":
                    ok = backend.download_queue.move_item(body.get("id", ""), int(body.get("direction", 0)))
                    self._send_json({"ok": ok})
                    return

                if path == "/api/queue/remove":
                    ok = backend.download_queue.remove_item(body.get("id", ""))
                    self._send_json({"ok": ok})
                    return

                if path == "/api/queue/clear":
                    backend.download_queue.clear_all()
                    self._send_json({"ok": True})
                    return

                if path == "/api/sources/add":
                    sources = load_online_sources()
                    sources.append({
                        "name": body.get("name", "Fonte").strip(),
                        "url": body.get("url", "").strip(),
                        "search_tpl": body.get("search_tpl", "").strip() or body.get("url", "").strip(),
                    })
                    save_online_sources(sources)
                    self._send_json({"sources": sources})
                    return

                if path == "/api/sources/remove":
                    idx = int(body.get("index", -1))
                    sources = load_online_sources()
                    if 0 <= idx < len(sources):
                        sources.pop(idx)
                        save_online_sources(sources)
                    self._send_json({"sources": sources})
                    return

                if path == "/api/url/download":
                    if backend.task_state["running"]:
                        self._send_json({"error": "Já existe uma tarefa em andamento."}, status=409)
                        return
                    raw_url = sanitize_url(body.get("url", ""))
                    if not raw_url:
                        self._send_json({"error": "Informe uma URL."}, status=400)
                        return
                    dest_root = Path(body.get("dest_dir") or backend.download_dir)
                    backend.download_dir = save_download_dir(dest_root)
                    auto_upscale = bool(body.get("auto_upscale", False))
                    auto_cbz = bool(body.get("auto_cbz", False))
                    auto_cbz_dupla = bool(body.get("auto_cbz_dupla", False))
                    auto_pdf = bool(body.get("auto_pdf", False))

                    def run_url():
                        backend.stop_event.clear()
                        try:
                            if is_mangalivre_url(raw_url):
                                backend.append_log("url_logs", f"\n[MANGALIVRE] Analisando {raw_url}")
                                cover_url = ""
                                if "/capitulo/" in raw_url:
                                    ch_num = extract_chapter_num_from_url(raw_url)
                                    slug_part = raw_url.rstrip("/").split("/")[-1].split("-capitulo-")[0]
                                    m_title = slug_part.replace("-", " ").title() or "MangaLivre"
                                    chapters = [{"chapter": ch_num, "id": raw_url}]
                                else:
                                    m_title, chapters, cover_url = MangaLivreProvider.parse_manga_page(raw_url)
                                work_dir = dest_root / clean_filename(m_title)
                                save_work_cover(work_dir, cover_url=cover_url, extra_headers=MANGALIVRE_HEADERS, overwrite_from_search=True)
                                total = max(1, len(chapters))
                                dl_folders = []
                                for i, ch in enumerate(chapters, 1):
                                    if backend.stop_event.is_set():
                                        break
                                    c_num = ch["chapter"]
                                    backend.set_task(True, "url", f"MangaLivre [{i}/{total}] Cap. {c_num}", (i - 1) / total)
                                    backend.append_log("url_logs", f" -> [{i}/{total}] Cap. {c_num}")
                                    ch_dir, skipped = backend.download_single_chapter(
                                        m_title, c_num, ch["id"], "PT-BR",
                                        (auto_cbz and not auto_upscale),
                                        (auto_cbz_dupla and not auto_upscale),
                                        (auto_pdf and not auto_upscale),
                                        True, source="mangalivre", dest_root=dest_root,
                                    )
                                    if ch_dir:
                                        dl_folders.append(ch_dir)
                                        save_work_cover(work_dir, fallback_image_dir=ch_dir)
                                if auto_upscale and dl_folders and not backend.stop_event.is_set():
                                    backend.run_upscale_batch(
                                        dl_folders, "Waifu2x CUNet (Traços Mangá)", "2", "1",
                                        False, False, True, False,
                                        (auto_cbz or auto_cbz_dupla), auto_pdf, auto_cbz_dupla, False,
                                    )
                                else:
                                    backend.set_task(False, "url", f"MangaLivre concluído ({len(dl_folders)} caps)", 1.0)
                                return

                            started = time.time() - 1.0
                            dest_dir = dest_root / "Manga_Downloads_Universal"
                            dest_dir.mkdir(parents=True, exist_ok=True)
                            backend.set_task(True, "url", "Baixando via Gallery-DL...", 0.2)
                            backend.append_log("url_logs", f"\n[INICIANDO] {raw_url}")
                            cmd = [sys.executable, "-m", "gallery_dl", "--directory", str(dest_dir), raw_url]
                            creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=creationflags)
                            backend.active_process = proc
                            if proc.stdout:
                                for line in proc.stdout:
                                    if backend.stop_event.is_set():
                                        break
                                    backend.append_log("url_logs", line)
                            proc.wait()
                            backend.active_process = None
                            if proc.returncode == 0 and not backend.stop_event.is_set():
                                backend.append_log("url_logs", "[SUCESSO] Download concluído.")
                                new_folders = [
                                    p for p in dest_dir.rglob("*")
                                    if p.is_dir() and any(f.is_file() and f.suffix.lower() in IMAGE_EXTS and f.stat().st_mtime >= started for f in p.iterdir())
                                ]
                                if auto_upscale and new_folders:
                                    backend.run_upscale_batch(
                                        sorted(new_folders), "Waifu2x CUNet (Traços Mangá)", "2", "1",
                                        False, False, True, False,
                                        (auto_cbz or auto_cbz_dupla), auto_pdf, auto_cbz_dupla, False,
                                    )
                                else:
                                    for f in sorted(new_folders):
                                        if auto_cbz or auto_cbz_dupla:
                                            export_to_cbz(f, two_pages=auto_cbz_dupla, stitch_pages=auto_cbz_dupla)
                                        if auto_pdf:
                                            export_to_pdf(f)
                                    backend.set_task(False, "url", "Download universal concluído!", 1.0)
                            else:
                                backend.set_task(False, "url", f"Finalizado (código {proc.returncode})", 0.0)
                        except Exception as exc:
                            backend.append_log("url_logs", f"[FALHA] {exc}")
                            backend.set_task(False, "url", f"Erro: {exc}", 0.0)
                        finally:
                            backend.active_process = None

                    threading.Thread(target=run_url, daemon=True).start()
                    self._send_json({"ok": True})
                    return

                if path == "/api/upscale/start":
                    if backend.task_state["running"]:
                        self._send_json({"error": "Já existe uma tarefa em andamento."}, status=409)
                        return
                    target = Path(body.get("path", "").strip())
                    if not target.is_dir():
                        self._send_json({"error": "Selecione uma pasta válida."}, status=400)
                        return
                    direct = [p for p in target.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
                    folders = [target] if direct else [
                        sub for sub in sorted(target.iterdir(), key=lambda p: p.name.lower())
                        if sub.is_dir() and not sub.name.endswith("[HD-Upscaled]") and not sub.name.endswith("[Preprocessed]")
                        and any(p.suffix.lower() in IMAGE_EXTS for p in sub.iterdir() if p.is_file())
                    ]
                    if not folders:
                        self._send_json({"error": "Nenhuma imagem encontrada nesta pasta."}, status=400)
                        return

                    if body.get("convert_only"):
                        cbz = bool(body.get("cbz"))
                        cbz_dupla = bool(body.get("cbz_dupla"))
                        pdf = bool(body.get("pdf"))
                        for f in folders:
                            if cbz or cbz_dupla:
                                p = export_to_cbz(f, two_pages=cbz_dupla, stitch_pages=cbz_dupla)
                                if p:
                                    backend.append_log("upscale_logs", f" -> CBZ: {p.name}")
                            if pdf:
                                p = export_to_pdf(f)
                                if p:
                                    backend.append_log("upscale_logs", f" -> PDF: {p.name}")
                        self._send_json({"ok": True, "converted": len(folders)})
                        return

                    threading.Thread(
                        target=backend.run_upscale_batch,
                        args=(
                            folders,
                            body.get("engine", "Waifu2x CUNet (Traços Mangá)"),
                            str(body.get("scale", "2")),
                            str(body.get("denoise", "1")),
                            bool(body.get("crop", False)),
                            bool(body.get("split", False)),
                            bool(body.get("slice", True)),
                            bool(body.get("eink", False)),
                            bool(body.get("cbz", False) or body.get("cbz_dupla", True)),
                            bool(body.get("pdf", False)),
                            bool(body.get("cbz_dupla", True)),
                            bool(body.get("delete_original", False)),
                        ),
                        daemon=True,
                    ).start()
                    self._send_json({"ok": True})
                    return

                if path == "/api/reader/open":
                    target_path = Path(body.get("path", ""))
                    if not target_path.exists():
                        self._send_json({"error": "Arquivo ou pasta não encontrado."}, status=404)
                        return
                    src = backend.get_reader(target_path)
                    siblings = find_sibling_chapters(src.source_path)
                    try:
                        sib_idx = [s.resolve() for s in siblings].index(src.source_path.resolve())
                    except ValueError:
                        sib_idx = -1

                    raw_idx = body.get("page_index")
                    resume = bool(body.get("resume", raw_idx is None))
                    if raw_idx is not None and not resume:
                        req_idx = int(raw_idx)
                    else:
                        saved = backend.reading_history.get_for_chapter(src.source_path)
                        req_idx = saved.page_index if saved else (int(raw_idx) if raw_idx is not None else 0)

                    p_idx = max(0, min(req_idx, max(0, len(src) - 1)))
                    if len(src) > 0:
                        backend.reading_history.record_progress(
                            src.source_path, src.title, p_idx, len(src), root_dir=backend.download_dir
                        )
                    self._send_json({
                        "title": src.title,
                        "path": str(src.source_path),
                        "total_pages": len(src),
                        "page_index": p_idx,
                        "siblings": [str(s) for s in siblings],
                        "sibling_idx": sib_idx,
                    })
                    return

                if path == "/api/reader/progress":
                    src_path = Path(body.get("path", ""))
                    if src_path.exists():
                        entry = backend.reading_history.record_progress(
                            src_path,
                            body.get("title", src_path.name),
                            int(body.get("page_index", 0)),
                            int(body.get("total_pages", 1)),
                            root_dir=backend.download_dir,
                        )
                        self._send_json({"ok": True, "page_index": entry.page_index, "work_key": entry.work_key})
                        return
                    self._send_json({"ok": False})
                    return

                if path == "/api/library/generate-covers":
                    root = Path(body.get("root") or backend.download_dir)
                    created = refresh_library_covers(root, force_search=bool(body.get("force_search", True)))
                    self._send_json({"created": created})
                    return

                if path == "/api/library/set-cover":
                    work_dir = Path(body.get("work_path", "").strip())
                    if not work_dir.is_dir():
                        self._send_json({"error": "Pasta da obra inválida."}, status=400)
                        return
                    img_path_raw = body.get("image_path", "").strip()
                    cover_url = body.get("cover_url", "").strip()
                    if not img_path_raw and not cover_url:
                        self._send_json({"error": "Informe uma imagem local ou URL da capa."}, status=400)
                        return

                    if img_path_raw:
                        src_img = Path(img_path_raw)
                        if not src_img.is_file():
                            self._send_json({"error": "Arquivo de imagem não encontrado."}, status=400)
                            return
                        raw_bytes = src_img.read_bytes()
                    else:
                        r = HTTP_SESSION.get(cover_url, timeout=15)
                        if r.status_code != 200 or len(r.content) < 500:
                            self._send_json({"error": f"Falha ao baixar imagem (HTTP {r.status_code})."}, status=400)
                            return
                        raw_bytes = r.content

                    for ext in (".jpg", ".jpeg", ".png", ".webp"):
                        old_cov = work_dir / f"cover{ext}"
                        if old_cov.is_file():
                            old_cov.unlink(missing_ok=True)
                    target = work_dir / "cover.jpg"
                    with Image.open(io.BytesIO(raw_bytes)) as im:
                        im.convert("RGB").save(target, format="JPEG", quality=92)
                    self._send_json({"ok": True, "cover_path": str(target), "v": int(target.stat().st_mtime)})
                    return

                if path == "/api/organizer/preview":
                    root = Path(body.get("root") or backend.download_dir)
                    actions = plan_organization(
                        root_dir=root,
                        normalize_names=bool(body.get("normalize", True)),
                        consolidate_universal=bool(body.get("universal", True)),
                        collect_exports=bool(body.get("collect_exports", False)),
                        cleanup_temp=bool(body.get("cleanup_temp", True)),
                        cleanup_originals_with_hd=bool(body.get("cleanup_orig", False)),
                    )
                    reclaim_mb = round(sum(a.reclaim_bytes for a in actions) / (1024 * 1024), 1)
                    self._send_json({
                        "count": len(actions),
                        "reclaim_mb": reclaim_mb,
                        "actions": [{"kind": a.kind, "description": a.description} for a in actions],
                    })
                    return

                if path == "/api/organizer/apply":
                    root = Path(body.get("root") or backend.download_dir)
                    actions = plan_organization(
                        root_dir=root,
                        normalize_names=bool(body.get("normalize", True)),
                        consolidate_universal=bool(body.get("universal", True)),
                        collect_exports=bool(body.get("collect_exports", False)),
                        cleanup_temp=bool(body.get("cleanup_temp", True)),
                        cleanup_originals_with_hd=bool(body.get("cleanup_orig", False)),
                    )
                    applied, errors = apply_organization_plan(actions)
                    self._send_json({"applied": applied, "errors": errors})
                    return

                if path == "/api/favorites/add":
                    favs = _load_favorites()
                    m_id = body.get("id", "")
                    if not m_id:
                        self._send_json({"error": "ID inválido"}, status=400)
                        return
                    src = body.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
                    favs[m_id] = {
                        "title": body.get("title", "Obra"),
                        "last_known_chapter": body.get("last_known_chapter", "?"),
                        "prev_known_chapter": body.get("last_known_chapter", "?"),
                        "source": src,
                        "cover_url": body.get("cover_url", ""),
                        "has_new": False,
                        "saved_at": time.strftime("%d/%m/%Y %H:%M"),
                    }
                    _save_favorites(favs)
                    self._send_json({"favorites": favs})
                    return

                if path == "/api/favorites/remove":
                    favs = _load_favorites()
                    favs.pop(body.get("id", ""), None)
                    _save_favorites(favs)
                    self._send_json({"favorites": favs})
                    return

                if path == "/api/favorites/check":
                    favs = _load_favorites()
                    updates: list[str] = []

                    def _check_one(item: tuple[str, dict]):
                        m_id, info = item
                        try:
                            src = info.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
                            chaps, _, _ = (
                                MangaLivreProvider.get_chapters(m_id)
                                if src == "mangalivre"
                                else MangaDexProvider.get_chapters_smart(m_id)
                            )
                            return m_id, chaps[-1]["chapter"] if chaps else None
                        except Exception:
                            return m_id, None

                    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                        for m_id, latest in ex.map(_check_one, list(favs.items())):
                            if not latest:
                                continue
                            info = favs[m_id]
                            prev = info.get("last_known_chapter")
                            if latest != prev:
                                if not info.get("has_new"):
                                    info["prev_known_chapter"] = prev
                                updates.append(f"{info['title']}: Cap. {latest} (anterior: {prev})")
                                info["last_known_chapter"] = latest
                                info["has_new"] = True

                    _save_favorites(favs)
                    self._send_json({"favorites": favs, "updates": updates})
                    return

                if path == "/api/favorites/download-new":
                    if backend.task_state["running"]:
                        self._send_json({"error": "Já existe uma tarefa em andamento."}, status=409)
                        return
                    favs = _load_favorites()
                    m_id = body.get("id", "")
                    if not m_id or m_id not in favs:
                        self._send_json({"error": "Favorito não encontrado."}, status=404)
                        return
                    info = favs[m_id]
                    src = info.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
                    chaps, used_lang, _ = (
                        MangaLivreProvider.get_chapters(m_id)
                        if src == "mangalivre"
                        else MangaDexProvider.get_chapters_smart(m_id)
                    )
                    if not chaps:
                        self._send_json({"error": "Nenhum capítulo encontrado na fonte."}, status=404)
                        return
                    lang_upper = (used_lang or "pt-br").upper()
                    baseline = info.get("prev_known_chapter") if info.get("has_new") else info.get("last_known_chapter")
                    base_num = _parse_chap_num(str(baseline or ""))
                    if base_num is not None:
                        candidates = [
                            c for c in chaps
                            if (_parse_chap_num(str(c.get("chapter", ""))) or -1.0) > base_num
                        ]
                    else:
                        candidates = [chaps[-1]]
                    if not candidates:
                        candidates = [chaps[-1]]
                    to_download = [
                        c for c in candidates
                        if not backend.chapter_exists_locally(info["title"], str(c["chapter"]), lang_upper, backend.download_dir)
                    ]
                    latest = chaps[-1]["chapter"]
                    info["last_known_chapter"] = latest
                    info["prev_known_chapter"] = latest
                    info["has_new"] = False
                    _save_favorites(favs)
                    if not to_download:
                        self._send_json({"ok": True, "count": 0, "favorites": favs, "message": "Capítulos já baixados."})
                        return
                    backend.start_chapters_download(
                        chapters=to_download,
                        m_title=info["title"],
                        m_id=m_id,
                        m_cover=info.get("cover_url", ""),
                        source=src,
                        lang_upper=lang_upper,
                        dest_root=backend.download_dir,
                        skip_existing=True,
                    )
                    self._send_json({"ok": True, "count": len(to_download), "favorites": favs})
                    return

                self.send_error(HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    return Handler


def find_app_browser() -> str | None:
    """Locate Microsoft Edge or Google Chrome on Windows for frameless --app mode."""
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LocalAppData", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    for name in ("msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _probe_active_instance(lock_file: Path = SERVER_LOCK_FILE) -> str | None:
    """Return active base URL (e.g. 'http://127.0.0.1:12345') if an instance is alive."""
    if not lock_file.is_file():
        return None
    try:
        info = json.loads(lock_file.read_text(encoding="utf-8"))
        port = int(info.get("port", 0))
        if port <= 0:
            return None
        url = f"http://127.0.0.1:{port}/api/state"
        with urllib.request.urlopen(url, timeout=0.8) as resp:
            if resp.status == 200:
                return f"http://127.0.0.1:{port}/"
    except Exception:
        pass
    return None


def _open_app_browser_window(url: str) -> subprocess.Popen | None:
    """Open url in Edge/Chrome --app mode or default browser fallback."""
    browser = find_app_browser()
    if browser:
        user_data = TOOLS_DIR / "webview_profile"
        user_data.mkdir(parents=True, exist_ok=True)
        return subprocess.Popen(
            [
                browser,
                f"--app={url}",
                f"--user-data-dir={user_data}",
                "--window-size=1280,860",
            ]
        )
    webbrowser.open(url)
    return None


def start_server(port: int = 0) -> tuple[ThreadingHTTPServer, StudioBackend, int]:
    """Start the local 127.0.0.1 HTTP server in a daemon thread."""
    backend = StudioBackend()
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(backend))
    actual_port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, backend, actual_port


def launch_web_app(lock_file: Path = SERVER_LOCK_FILE, allow_multiple: bool = False) -> None:
    """Launch Manga Studio HD Web UI in native Edge/Chrome --app window with single-instance lock."""
    if not allow_multiple:
        existing_url = _probe_active_instance(lock_file)
        if existing_url:
            _open_app_browser_window(existing_url)
            return

    server, _, port = start_server(port=0)
    url = f"http://127.0.0.1:{port}/"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file.write_text(
        json.dumps({"pid": os.getpid(), "port": port, "version": __version__}, indent=2),
        encoding="utf-8",
    )
    proc = _open_app_browser_window(url)

    try:
        if proc is not None:
            proc.wait()
        else:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if lock_file.is_file():
                info = json.loads(lock_file.read_text(encoding="utf-8"))
                if int(info.get("pid", 0)) == os.getpid():
                    lock_file.unlink(missing_ok=True)
        except Exception:
            pass
        server.shutdown()
        server.server_close()
