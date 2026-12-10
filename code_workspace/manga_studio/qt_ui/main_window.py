"""Main PySide6 window with fixed Studio Editorial dark sidebar, toast overlay, and single-instance lock."""

import faulthandler
import os
from pathlib import Path
import sys
import threading
import time

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtGui import QIcon, QKeyEvent
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from manga_studio import __version__
from manga_studio.config import TOOLS_DIR
from manga_studio.qt_ui.theme import STUDIO_QSS, ThumbLoader, apply_dark_titlebar
from manga_studio.qt_ui.view_catalog import CatalogView
from manga_studio.qt_ui.view_favorites import FavoritesView
from manga_studio.qt_ui.view_library import LibraryView
from manga_studio.qt_ui.view_reader import ReaderView
from manga_studio.qt_ui.view_upscale import UpscaleView
from manga_studio.qt_ui.view_url import UrlView
from manga_studio.web_server import StudioBackend

INSTANCE_SOCKET_NAME = "MangaStudioHD_Qt6_SingleInstance"

NAV_SPECS = [
    ("library", "Biblioteca && Capas"),
    ("catalog", "Catálogo && Fila"),
    ("url", "Fontes && URL"),
    ("upscale", "Remasterizador IA"),
    ("reader", "Leitor HD"),
    ("favorites", "Favoritos"),
]


class MangaStudioQtWindow(QMainWindow):
    """Native Qt 6 workstation window for Manga Studio HD."""

    def __init__(self, backend: StudioBackend | None = None):
        super().__init__()
        self.backend = backend or StudioBackend()
        QThreadPool.globalInstance().setMaxThreadCount(min(4, max(2, (os.cpu_count() or 4) // 2)))
        self.thumbs = ThumbLoader(parent=self)
        self.active_view_key = "library"
        self._nav_buttons: dict[str, QPushButton] = {}
        self._views: dict[str, QWidget] = {}
        self._last_poll_sig: tuple | None = None

        self.setWindowTitle("Manga Studio HD — Studio Workstation")
        self.resize(1280, 860)
        self.setMinimumSize(1020, 680)
        self._apply_window_icon()

        self._build_ui()
        self._wire_signals()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1000)
        self._poll_timer.timeout.connect(self._poll_backend_state)
        self._poll_timer.start()

        # Toast auto-hide timer
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(3200)
        self._toast_timer.timeout.connect(lambda: self.toast_label.setVisible(False))

        # Lightweight GUI hang watchdog writing stack traces if UI stalls > 3s
        self._wd_beat = time.monotonic()
        self._wd_stop = threading.Event()
        self._wd_timer = QTimer(self)
        self._wd_timer.setInterval(500)
        self._wd_timer.timeout.connect(self._on_watchdog_beat)
        self._wd_timer.start()
        self._wd_thread = threading.Thread(target=self._watchdog_loop, daemon=True, name="QtWatchdog")
        self._wd_thread.start()

        # Initial library scan on boot
        QTimer.singleShot(50, self.view_library.scan_library)

    def _apply_window_icon(self) -> None:
        candidates = [
            TOOLS_DIR / "manga_icon.ico",
            Path(__file__).resolve().parents[2] / "manga_icon.ico",
            Path(__file__).resolve().parents[3] / "manga_icon.ico",
        ]
        for cand in candidates:
            if cand.is_file():
                self.setWindowIcon(QIcon(str(cand)))
                return

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Sidebar
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(220)
        sb_lay = QVBoxLayout(self.sidebar)
        sb_lay.setContentsMargins(12, 16, 12, 14)
        sb_lay.setSpacing(10)

        # Brand
        brand_row = QHBoxLayout()
        brand_row.setSpacing(6)
        lbl_brand = QLabel("MANGA STUDIO")
        lbl_brand.setObjectName("brandTitle")
        lbl_hd = QLabel("HD")
        lbl_hd.setObjectName("brandBadge")
        brand_row.addWidget(lbl_brand)
        brand_row.addWidget(lbl_hd)
        brand_row.addStretch(1)
        sb_lay.addLayout(brand_row)

        lbl_ver = QLabel(f"Workstation v{__version__} · Qt6")
        lbl_ver.setObjectName("brandSub")
        sb_lay.addWidget(lbl_ver)

        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet("background-color:#232B3A;")
        sb_lay.addWidget(div)

        # Navigation buttons
        for key, label in NAV_SPECS:
            btn = QPushButton(label)
            btn.setProperty("navItem", True)
            btn.setProperty("active", key == "library")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self.navigate_to(k))
            sb_lay.addWidget(btn)
            self._nav_buttons[key] = btn

        sb_lay.addStretch(1)

        # Bottom Status Card
        status_card = QFrame()
        status_card.setProperty("statusCard", True)
        sc_lay = QVBoxLayout(status_card)
        sc_lay.setContentsMargins(10, 10, 10, 10)
        sc_lay.setSpacing(6)

        kicker = QLabel("STATUS ATUAL")
        kicker.setProperty("role", "kicker")
        self.lbl_sidebar_status = QLabel("Pronto")
        self.lbl_sidebar_status.setProperty("role", "cyan")
        self.lbl_sidebar_status.setWordWrap(True)
        self.lbl_sidebar_status.setMaximumHeight(64)

        self.sidebar_progress = QProgressBar()
        self.sidebar_progress.setRange(0, 100)
        self.sidebar_progress.setValue(0)
        self.sidebar_progress.setTextVisible(False)

        self.btn_global_cancel = QPushButton("Parar Tarefa")
        self.btn_global_cancel.setProperty("variant", "danger")
        self.btn_global_cancel.setVisible(False)
        self.btn_global_cancel.clicked.connect(self._cancel_active_task)

        sc_lay.addWidget(kicker)
        sc_lay.addWidget(self.lbl_sidebar_status)
        sc_lay.addWidget(self.sidebar_progress)
        sc_lay.addWidget(self.btn_global_cancel)
        sb_lay.addWidget(status_card)

        shell.addWidget(self.sidebar)

        # Stage
        self.stage = QStackedWidget()
        self.view_library = LibraryView(self.backend, self.thumbs, self)
        self.view_catalog = CatalogView(self.backend, self.thumbs, self)
        self.view_url = UrlView(self.backend, self)
        self.view_upscale = UpscaleView(self.backend, self)
        self.view_reader = ReaderView(self.backend, self)
        self.view_favorites = FavoritesView(self.backend, self)

        for key, widget in (
            ("library", self.view_library),
            ("catalog", self.view_catalog),
            ("url", self.view_url),
            ("upscale", self.view_upscale),
            ("reader", self.view_reader),
            ("favorites", self.view_favorites),
        ):
            self._views[key] = widget
            self.stage.addWidget(widget)

        shell.addWidget(self.stage, 1)

        # Floating Toast label
        self.toast_label = QLabel("", self)
        self.toast_label.setVisible(False)
        self.toast_label.setStyleSheet(
            "background:#1E2533; color:#F8FAFC; border:1px solid #22D3EE;"
            "border-radius:6px; padding:8px 14px; font-size:12px; font-weight:600;"
        )

    def _wire_signals(self) -> None:
        self.view_library.open_in_reader.connect(self._open_in_reader)
        self.view_library.send_to_upscale.connect(self._send_to_upscale)
        self.view_library.download_dir_changed.connect(self._sync_download_dir_all)
        self.view_library.toast_requested.connect(self.show_toast)

        self.view_catalog.download_dir_changed.connect(self._sync_download_dir_all)
        self.view_catalog.toast_requested.connect(self.show_toast)

        self.view_url.download_dir_changed.connect(self._sync_download_dir_all)
        self.view_url.toast_requested.connect(self.show_toast)

        self.view_upscale.toast_requested.connect(self.show_toast)

        self.view_reader.fullscreen_toggled.connect(self._set_fullscreen_mode)
        self.view_reader.toast_requested.connect(self.show_toast)

        self.view_favorites.open_in_catalog.connect(self._open_favorite_in_catalog)
        self.view_favorites.toast_requested.connect(self.show_toast)

    def navigate_to(self, key: str) -> None:
        if key not in self._views:
            return
        self.active_view_key = key
        self.stage.setCurrentWidget(self._views[key])
        for k, btn in self._nav_buttons.items():
            btn.setProperty("active", k == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        if key == "catalog":
            self.view_catalog.ensure_initial_trending()
        elif key == "favorites":
            self.view_favorites.reload()
        elif key == "library":
            self.view_library.refresh_history_only()

    def _open_in_reader(self, path_str: str, page_idx: object, resume: bool) -> None:
        self.navigate_to("reader")
        self.view_reader.open_source_async(path_str, page_idx if isinstance(page_idx, int) else None, resume=resume)

    def _send_to_upscale(self, work_path: str) -> None:
        self.view_upscale.set_target_path(work_path)
        self.navigate_to("upscale")

    def _open_favorite_in_catalog(self, work_obj: dict, select_latest: bool) -> None:
        self.navigate_to("catalog")
        self.view_catalog.load_work_chapters(work_obj, select_latest=select_latest)

    def _sync_download_dir_all(self, path_str: str) -> None:
        self.view_library.sync_download_dir(path_str)
        self.view_catalog.sync_download_dir(path_str)
        self.view_url.sync_download_dir(path_str)
        self.view_upscale.sync_download_dir(path_str)

    def _set_fullscreen_mode(self, enabled: bool) -> None:
        self.sidebar.setVisible(not enabled)
        if enabled:
            self.showFullScreen()
        else:
            self.showNormal()

    def _cancel_active_task(self) -> None:
        self.backend.cancel_active()
        self.show_toast("Cancelamento solicitado.", False)

    def _poll_backend_state(self) -> None:
        snap = self.backend.get_state_snapshot(lightweight=True)
        task = snap.get("task", {})
        running = bool(task.get("running"))
        status = task.get("status", "Pronto")
        pct = int(round(float(task.get("progress", 0.0)) * 100))
        q_count = int(snap.get("queue_count", 0))

        target_ms = 250 if running else 1000
        if self._poll_timer.interval() != target_ms:
            self._poll_timer.setInterval(target_ms)

        sig = (running, task.get("kind", ""), status, pct, q_count)
        if sig != self._last_poll_sig:
            self._last_poll_sig = sig
            self.lbl_sidebar_status.setText(status)
            self.lbl_sidebar_status.setToolTip(status)
            self.sidebar_progress.setValue(pct)
            self.btn_global_cancel.setVisible(running)
            self.view_catalog.update_queue_badge()

            kind = task.get("kind", "")
            if kind in ("download", "queue"):
                self.view_catalog.set_status_text(status)
            elif kind == "upscale":
                self.view_upscale.set_status_text(status)

        self.view_url.sync_logs(task.get("url_logs", []))
        self.view_upscale.sync_logs(task.get("upscale_logs", []))

    def show_toast(self, message: str, is_error: bool = False) -> None:
        border = "#EF4444" if is_error else "#22D3EE"
        self.toast_label.setStyleSheet(
            f"background:#1E2533; color:#F8FAFC; border:1px solid {border};"
            "border-radius:6px; padding:8px 14px; font-size:12px; font-weight:600;"
        )
        self.toast_label.setText(message)
        self.toast_label.adjustSize()
        self._position_toast()
        self.toast_label.setVisible(True)
        self.toast_label.raise_()
        self._toast_timer.start()

    def _position_toast(self) -> None:
        if not self.toast_label.text():
            return
        w = self.toast_label.width()
        h = self.toast_label.height()
        self.toast_label.move(max(16, self.width() - w - 20), max(16, self.height() - h - 20))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_toast()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_F11:
            self.view_reader.set_fullscreen(not self.view_reader.is_fullscreen)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.view_reader.is_fullscreen:
            self.view_reader.set_fullscreen(False)
            event.accept()
            return
        if self.active_view_key == "reader":
            focus = QApplication.focusWidget()
            if not isinstance(focus, (QLineEdit, QPlainTextEdit)):
                if self.view_reader.handle_key(event):
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _on_watchdog_beat(self) -> None:
        self._wd_beat = time.monotonic()

    def _watchdog_loop(self) -> None:
        last_dump = 0.0
        log_path = TOOLS_DIR / "qt_watchdog.log"
        while not self._wd_stop.wait(1.0):
            now = time.monotonic()
            gap = now - self._wd_beat
            if gap < 3.0 or (now - last_dump) < 12.0:
                continue
            last_dump = now
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                if log_path.exists() and log_path.stat().st_size > 262144:
                    log_path.unlink(missing_ok=True)
                with log_path.open("a", encoding="utf-8", errors="replace") as fh:
                    fh.write(
                        f"\n=== GUI STALL {gap:.2f}s | view={self.active_view_key} "
                        f"| chap={self.view_reader.current_title!r} p={self.view_reader.page_index} "
                        f"| mode={self.view_reader.mode} ===\n"
                    )
                    faulthandler.dump_traceback(file=fh, all_threads=True)
            except Exception:
                pass

    def closeEvent(self, event) -> None:
        self._wd_stop.set()
        self._wd_timer.stop()
        self._poll_timer.stop()
        self.backend.cancel_active()
        self.view_reader.wait_for_done(800)
        self.thumbs.wait_for_done(800)
        QThreadPool.globalInstance().waitForDone(800)
        if self.backend._cached_reader is not None:
            try:
                self.backend._cached_reader.close()
            except Exception:
                pass
        super().closeEvent(event)


def _try_focus_existing_instance(socket_name: str = INSTANCE_SOCKET_NAME) -> bool:
    """Connect to an existing Qt instance and ask it to raise its window."""
    sock = QLocalSocket()
    sock.connectToServer(socket_name)
    if sock.waitForConnected(250):
        sock.write(b"RAISE")
        sock.flush()
        sock.waitForBytesWritten(250)
        sock.disconnectFromServer()
        return True
    return False


def launch_qt_app(allow_multiple: bool = False) -> int:
    """Launch Manga Studio HD native Qt 6 desktop application with single-instance guard."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(STUDIO_QSS)

    server: QLocalServer | None = None
    if not allow_multiple:
        if _try_focus_existing_instance():
            return 0
        QLocalServer.removeServer(INSTANCE_SOCKET_NAME)
        server = QLocalServer()
        server.listen(INSTANCE_SOCKET_NAME)

    win = MangaStudioQtWindow()

    if server is not None:
        def _on_new_conn():
            conn = server.nextPendingConnection()
            if conn:
                conn.readyRead.connect(lambda: conn.readAll())
                win.showNormal()
                win.raise_()
                win.activateWindow()
                conn.close()

        server.newConnection.connect(_on_new_conn)

    win.show()
    code = app.exec()
    if server is not None:
        server.close()
    return code
