"""Studio Editorial Dark QSS theme, Windows dark titlebar helper, AsyncWorker, and ThumbLoader."""

from collections import OrderedDict
import ctypes
import hashlib
import io
from pathlib import Path
import sys
from typing import Any, Callable
from PIL import Image, ImageOps
import requests

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from manga_studio.config import API_HEADERS, COVER_CACHE_DIR, clean_filename
from manga_studio.core.exporter import ReaderSource
from manga_studio.providers.mangalivre import MANGALIVRE_HEADERS
from manga_studio.web_server import THUMB_CACHE_DIR

STUDIO_QSS = """
* {
  font-family: "Segoe UI", "Inter", sans-serif;
  outline: none;
}

QMainWindow, QDialog {
  background-color: #0B0D10;
  color: #F8FAFC;
}

QWidget {
  color: #F8FAFC;
}

/* Sidebar */
#sidebar {
  background-color: #11141B;
  border-right: 1px solid #232B3A;
}

#brandTitle {
  font-size: 15px;
  font-weight: 700;
  color: #F8FAFC;
}

#brandBadge {
  background-color: #0E7490;
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 4px;
}

#brandSub {
  font-size: 11px;
  color: #64748B;
}

QPushButton[navItem="true"] {
  background-color: transparent;
  color: #94A3B8;
  border: none;
  border-left: 3px solid transparent;
  border-radius: 6px;
  padding: 8px 12px;
  text-align: left;
  font-size: 13px;
  font-weight: 600;
}

QPushButton[navItem="true"]:hover {
  background-color: #1E2533;
  color: #F8FAFC;
}

QPushButton[navItem="true"][active="true"] {
  background-color: #1E2533;
  color: #F8FAFC;
  border-left: 3px solid #22D3EE;
}

/* Cards & Surfaces */
QFrame[card="true"] {
  background-color: #161B24;
  border: 1px solid #273142;
  border-radius: 8px;
}

QFrame[subbar="true"] {
  background-color: #1E2533;
  border: 1px solid #273142;
  border-radius: 6px;
}

QFrame[statusCard="true"] {
  background-color: #161B24;
  border: 1px solid #273142;
  border-radius: 8px;
}

QLabel[role="h1"] {
  font-size: 18px;
  font-weight: 700;
  color: #F8FAFC;
}

QLabel[role="subtitle"] {
  font-size: 12px;
  color: #94A3B8;
}

QLabel[role="section"] {
  font-size: 13px;
  font-weight: 700;
  color: #F8FAFC;
}

QLabel[role="muted"] {
  font-size: 11px;
  color: #94A3B8;
}

QLabel[role="cyan"] {
  font-size: 12px;
  font-weight: 700;
  color: #22D3EE;
}

QLabel[role="kicker"] {
  font-size: 10px;
  font-weight: 700;
  color: #64748B;
}

/* Inputs & Combos */
QLineEdit, QComboBox {
  background-color: #0E1117;
  color: #F8FAFC;
  border: 1px solid #273142;
  border-radius: 6px;
  padding: 5px 10px;
  min-height: 22px;
  font-size: 12px;
}

QLineEdit:focus, QComboBox:focus {
  border-color: #22D3EE;
}

QComboBox::drop-down {
  border: none;
  width: 20px;
}

QComboBox QAbstractItemView {
  background-color: #161B24;
  color: #F8FAFC;
  border: 1px solid #273142;
  selection-background-color: #0E7490;
  selection-color: #FFFFFF;
}

/* Buttons */
QPushButton {
  background-color: #1E2533;
  color: #F8FAFC;
  border: 1px solid #273142;
  border-radius: 6px;
  padding: 6px 12px;
  font-size: 12px;
  font-weight: 600;
}

QPushButton:hover:enabled {
  background-color: #273142;
}

QPushButton:disabled {
  color: #64748B;
  background-color: #141922;
}

QPushButton[variant="primary"] {
  background-color: #0E7490;
  border-color: #0E7490;
  color: #FFFFFF;
}
QPushButton[variant="primary"]:hover:enabled {
  background-color: #0891B2;
}

QPushButton[variant="success"] {
  background-color: #059669;
  border-color: #059669;
  color: #FFFFFF;
}
QPushButton[variant="success"]:hover:enabled {
  background-color: #10B981;
}

QPushButton[variant="accent"] {
  background-color: #7C3AED;
  border-color: #7C3AED;
  color: #FFFFFF;
}
QPushButton[variant="accent"]:hover:enabled {
  background-color: #6D28D9;
}

QPushButton[variant="danger"] {
  background-color: #DC2626;
  border-color: #DC2626;
  color: #FFFFFF;
}
QPushButton[variant="danger"]:hover:enabled {
  background-color: #EF4444;
}

QPushButton[variant="amber"] {
  background-color: #1E2533;
  border-color: #273142;
  color: #F59E0B;
}
QPushButton[variant="amber"]:hover:enabled {
  background-color: #273142;
}

QPushButton[variant="cyan"] {
  background-color: #1E2533;
  border-color: #273142;
  color: #22D3EE;
}
QPushButton[variant="cyan"]:hover:enabled {
  background-color: #273142;
}

QPushButton[seg="true"] {
  background-color: transparent;
  border: none;
  color: #94A3B8;
  padding: 5px 12px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
}
QPushButton[seg="true"][active="true"] {
  background-color: #0E7490;
  color: #FFFFFF;
}

/* Checkboxes */
QCheckBox {
  spacing: 6px;
  font-size: 12px;
  color: #E2E8F0;
}
QCheckBox::indicator {
  width: 15px;
  height: 15px;
  border-radius: 3px;
  border: 1px solid #334155;
  background-color: #0E1117;
}
QCheckBox::indicator:checked {
  background-color: #0E7490;
  border-color: #22D3EE;
}

/* Tables & Lists */
QTableWidget, QListView, QListWidget {
  background-color: #0E1117;
  color: #F8FAFC;
  border: 1px solid #273142;
  border-radius: 6px;
  gridline-color: #1A202C;
  selection-background-color: rgba(14, 116, 144, 0.45);
  selection-color: #FFFFFF;
}

QListWidget::item {
  padding: 4px 6px;
}

QListWidget::indicator {
  width: 14px;
  height: 14px;
  border-radius: 3px;
  border: 1px solid #334155;
  background-color: #0E1117;
}

QListWidget::indicator:checked {
  background-color: #0E7490;
  border-color: #22D3EE;
}

QHeaderView::section {
  background-color: #1E2533;
  color: #F8FAFC;
  padding: 6px 8px;
  border: none;
  border-bottom: 1px solid #273142;
  font-size: 11px;
  font-weight: 700;
}

/* Text console */
QPlainTextEdit {
  background-color: #0E1117;
  color: #D4D4D8;
  border: 1px solid #273142;
  border-radius: 6px;
  font-family: "Consolas", "Cascadia Mono", monospace;
  font-size: 11px;
  padding: 6px;
}

/* Progress bar & Sliders */
QProgressBar {
  background-color: #0E1117;
  border: none;
  border-radius: 2px;
  max-height: 5px;
  text-align: center;
}
QProgressBar::chunk {
  background-color: #22D3EE;
  border-radius: 2px;
}

QSlider::groove:horizontal {
  height: 5px;
  background: #1E2533;
  border-radius: 2px;
}
QSlider::sub-page:horizontal {
  background: #22D3EE;
  border-radius: 2px;
}
QSlider::handle:horizontal {
  background: #22D3EE;
  width: 14px;
  height: 14px;
  margin: -5px 0;
  border-radius: 7px;
}

/* Scrollbars */
QScrollBar:vertical {
  background: #0E1117;
  width: 9px;
  border-radius: 4px;
}
QScrollBar::handle:vertical {
  background: #273142;
  min-height: 28px;
  border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
  background: #3B4963;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
  height: 0px;
}

QScrollBar:horizontal {
  background: #0E1117;
  height: 9px;
  border-radius: 4px;
}
QScrollBar::handle:horizontal {
  background: #273142;
  min-width: 28px;
  border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
  background: #3B4963;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
  width: 0px;
}

QScrollArea {
  background: transparent;
  border: none;
}

QSplitter::handle {
  background: transparent;
  width: 8px;
}
"""


def apply_dark_titlebar(widget: QWidget) -> None:
    """Enable Windows 10/11 immersive dark mode on the native window titlebar."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        val = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 1903+)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:
        pass


def pil_to_qimage(pil_img: Image.Image) -> QImage:
    """Convert a PIL Image into a thread-safe detached QImage."""
    rgb = pil_img.convert("RGB")
    data = rgb.tobytes("raw", "RGB")
    qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888)
    return qimg.copy()


def pil_to_qpixmap(pil_img: Image.Image) -> QPixmap:
    """Convert a PIL Image into a QPixmap (GUI thread only)."""
    return QPixmap.fromImage(pil_to_qimage(pil_img))


class WorkerSignals(QObject):
    """Qt signals emitted by AsyncWorker tasks on completion or error."""

    finished = Signal(object)
    error = Signal(str)
    _done = Signal(object)


_LIVE_WORKERS: set["AsyncWorker"] = set()


class AsyncWorker(QRunnable):
    """Run any Python callable in QThreadPool while keeping Python wrapper & signals alive."""

    def __init__(self, fn: Callable[..., Any], *args: Any, **kwargs: Any):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()
        self.setAutoDelete(False)
        _LIVE_WORKERS.add(self)
        self.signals._done.connect(lambda w: _LIVE_WORKERS.discard(w))

    def run(self) -> None:
        try:
            res = self.fn(*self.args, **self.kwargs)
            try:
                self.signals.finished.emit(res)
            except RuntimeError:
                pass
        except Exception as exc:
            try:
                self.signals.error.emit(str(exc))
            except RuntimeError:
                pass
        finally:
            try:
                self.signals._done.emit(self)
            except RuntimeError:
                _LIVE_WORKERS.discard(self)


class ThumbLoader(QObject):
    """Asynchronous thumbnail & remote cover loader with LRU QPixmap cache and disk cache."""

    loaded = Signal(str, QPixmap)

    def __init__(self, max_items: int = 450, parent: QObject | None = None):
        super().__init__(parent)
        self._cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._max_items = max_items
        self._pending: set[str] = set()
        self._local_pool = QThreadPool(self)
        self._local_pool.setMaxThreadCount(2)
        self._net_pool = QThreadPool(self)
        self._net_pool.setMaxThreadCount(4)

    def wait_for_done(self, msecs: int = 1000) -> None:
        self._local_pool.waitForDone(msecs)
        self._net_pool.waitForDone(msecs)

    def get_cached(self, key: str) -> QPixmap | None:
        pix = self._cache.get(key)
        if pix is not None:
            self._cache.move_to_end(key)
        return pix

    def clear_key(self, key: str) -> None:
        self._cache.pop(key, None)

    def request_local(
        self,
        key: str,
        image_path: str = "",
        fallback_source: str = "",
        size: tuple[int, int] = (240, 336),
    ) -> QPixmap | None:
        pix = self.get_cached(key)
        if pix is not None:
            return pix
        if key in self._pending:
            return None
        self._pending.add(key)

        def _load() -> bytes | None:
            target = Path(image_path) if image_path else (Path(fallback_source) if fallback_source else None)
            mtime = int(target.stat().st_mtime) if (target and target.exists()) else 0
            digest = hashlib.sha1(f"{image_path}|{fallback_source}|{mtime}|{size[0]}x{size[1]}".encode("utf-8")).hexdigest()[:20]
            cache_file = THUMB_CACHE_DIR / f"{digest}.jpg"
            if cache_file.is_file():
                return cache_file.read_bytes()

            pil_img = None
            if image_path and Path(image_path).is_file():
                with Image.open(image_path) as im:
                    pil_img = ImageOps.fit(im.convert("RGB"), size, method=Image.Resampling.LANCZOS)
            elif fallback_source and Path(fallback_source).exists():
                src = ReaderSource(Path(fallback_source))
                try:
                    if len(src) > 0:
                        raw = src.open_page(0).convert("RGB")
                        pil_img = ImageOps.fit(raw, size, method=Image.Resampling.LANCZOS)
                finally:
                    src.close()
            if pil_img is None:
                return None
            buf = io.BytesIO()
            pil_img.save(buf, format="JPEG", quality=86)
            raw_bytes = buf.getvalue()
            cache_file.write_bytes(raw_bytes)
            return raw_bytes

        worker = AsyncWorker(_load)
        worker.signals.finished.connect(lambda raw, k=key: self._on_bytes_ready(k, raw))
        worker.signals.error.connect(lambda _err, k=key: self._pending.discard(k))
        self._local_pool.start(worker)
        return None

    def request_remote(
        self,
        key: str,
        url: str,
        manga_id: str = "",
        size: tuple[int, int] = (180, 252),
    ) -> QPixmap | None:
        pix = self.get_cached(key)
        if pix is not None:
            return pix
        if not url or key in self._pending:
            return None
        self._pending.add(key)

        def _fetch() -> bytes | None:
            cache_name = clean_filename(manga_id or url) + ".jpg"
            cache_file = COVER_CACHE_DIR / cache_name
            if cache_file.is_file():
                raw_bytes = cache_file.read_bytes()
            else:
                headers = dict(MANGALIVRE_HEADERS) if any(h in url for h in ("mangalivre", "slimeread", "c5wx58dnej")) else dict(API_HEADERS)
                r = requests.get(url, headers=headers, timeout=(4, 8))
                if r.status_code != 200 or len(r.content) < 200:
                    return None
                raw_bytes = r.content
                cache_file.write_bytes(raw_bytes)
            with Image.open(io.BytesIO(raw_bytes)) as im:
                fitted = ImageOps.fit(im.convert("RGB"), size, method=Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                fitted.save(buf, format="JPEG", quality=86)
                return buf.getvalue()

        worker = AsyncWorker(_fetch)
        worker.signals.finished.connect(lambda raw, k=key: self._on_bytes_ready(k, raw))
        worker.signals.error.connect(lambda _err, k=key: self._pending.discard(k))
        self._net_pool.start(worker)
        return None

    def _on_bytes_ready(self, key: str, raw: bytes | None) -> None:
        self._pending.discard(key)
        if not raw:
            return
        pix = QPixmap()
        if not pix.loadFromData(raw):
            return
        self._cache[key] = pix
        self._cache.move_to_end(key)
        while len(self._cache) > self._max_items:
            self._cache.popitem(last=False)
        self.loaded.emit(key, pix)


def make_placeholder_pixmap(width: int = 160, height: int = 224, text: str = "CAPA") -> QPixmap:
    """Create a dark placeholder pixmap for missing or loading covers."""
    pix = QPixmap(width, height)
    pix.fill(QColor("#0E1117"))
    painter = QPainter(pix)
    painter.setPen(QColor("#475569"))
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return pix
