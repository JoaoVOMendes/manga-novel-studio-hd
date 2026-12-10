"""Native Qt 6 HD Manga Reader (Single, Double RTL, Virtualized Webtoon) & Orig-vs-HD Split Comparator."""

from collections import OrderedDict
import os
from pathlib import Path
import time

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QKeyEvent, QPainter, QPainterPath, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from manga_studio.config import load_reader_prefs, save_reader_prefs
from manga_studio.core.exporter import ReaderSource, find_sibling_chapters
from manga_studio.qt_ui.theme import AsyncWorker, pil_to_qimage, pil_to_qpixmap
from manga_studio.web_server import StudioBackend

READER_MODES = ["single", "double_rtl", "webtoon"]
READER_MODE_LABELS = {
    "single": "Página Única",
    "double_rtl": "Dupla (RTL)",
    "webtoon": "Scroll Contínuo",
}


class CompareSplitWidget(QWidget):
    """Interactive Before (Original) vs After (HD) split-slider image comparator."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.orig_pix: QPixmap | None = None
        self.hd_pix: QPixmap | None = None
        self.ratio: float = 0.5
        self._dragging = False
        self.setMinimumHeight(300)
        self.setMouseTracking(True)

    def set_images(self, orig: QPixmap, hd: QPixmap) -> None:
        self.orig_pix = orig
        self.hd_pix = hd
        self.ratio = 0.5
        self.update()

    def set_ratio(self, ratio: float) -> None:
        self.ratio = max(0.0, min(1.0, ratio))
        self.update()

    def _target_rect(self) -> QRect:
        ref = self.hd_pix or self.orig_pix
        if not ref or ref.isNull():
            return self.rect()
        scaled = ref.size().scaled(self.width() - 24, self.height() - 24, Qt.AspectRatioMode.KeepAspectRatio)
        x = (self.width() - scaled.width()) // 2
        y = (self.height() - scaled.height()) // 2
        return QRect(x, y, scaled.width(), scaled.height())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0E1117"))
        if not self.orig_pix or not self.hd_pix:
            painter.setPen(QColor("#64748B"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Selecione imagens para comparar.")
            return

        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        dst = self._target_rect()
        hd_scaled = self.hd_pix.scaled(dst.size(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        orig_scaled = self.orig_pix.scaled(dst.size(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

        painter.drawPixmap(dst, hd_scaled)

        split_x = dst.left() + int(dst.width() * self.ratio)
        left_w = max(0, split_x - dst.left())
        if left_w > 0:
            painter.drawPixmap(
                QRect(dst.left(), dst.top(), left_w, dst.height()),
                orig_scaled,
                QRect(0, 0, left_w, dst.height()),
            )

        painter.setPen(QPen(QColor("#22D3EE"), 2))
        painter.drawLine(split_x, dst.top(), split_x, dst.bottom())

        painter.fillRect(QRect(dst.left() + 8, dst.top() + 8, 72, 20), QColor(11, 13, 16, 210))
        painter.setPen(QColor("#F8FAFC"))
        painter.drawText(QRect(dst.left() + 8, dst.top() + 8, 72, 20), Qt.AlignmentFlag.AlignCenter, "ORIGINAL")

        painter.fillRect(QRect(dst.right() - 62, dst.top() + 8, 54, 20), QColor(11, 13, 16, 210))
        painter.setPen(QColor("#22D3EE"))
        painter.drawText(QRect(dst.right() - 62, dst.top() + 8, 54, 20), Qt.AlignmentFlag.AlignCenter, "HD IA")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_from_x(event.position().x())

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._update_from_x(event.position().x())

    def mouseReleaseEvent(self, _event) -> None:
        self._dragging = False

    def _update_from_x(self, x: float) -> None:
        dst = self._target_rect()
        if dst.width() > 0:
            self.set_ratio((x - dst.left()) / dst.width())


class SinglePageScrollArea(QScrollArea):
    """Scrollable page viewport supporting edge wheel page-flip, Ctrl+wheel zoom, drag pan, and click zones."""

    step_page = Signal(int)
    zoom_delta = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("QScrollArea { background: #0E1117; border: 1px solid #273142; border-radius: 8px; }")
        self.fit_mode = "contain"
        self.zoom = 1.0
        self._last_edge_flip = 0.0
        self._panning = False
        self._pan_start = QPoint()
        self._pan_h0 = 0
        self._pan_v0 = 0
        self._press_pos = QPoint()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta_y = event.angleDelta().y()
        if delta_y == 0:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_delta.emit(0.15 if delta_y > 0 else -0.15)
            event.accept()
            return

        now = time.monotonic()
        if now - self._last_edge_flip < 0.32:
            # Absorb brief wheel inertia right after flipping a page
            event.accept()
            return

        if self.fit_mode == "contain" and self.zoom <= 1.01:
            self._last_edge_flip = now
            self.step_page.emit(-1 if delta_y > 0 else 1)
            event.accept()
            return

        vbar = self.verticalScrollBar()
        at_bottom = vbar.value() >= vbar.maximum() - 4
        at_top = vbar.value() <= vbar.minimum() + 2
        if (delta_y < 0 and at_bottom) or (delta_y > 0 and at_top):
            self._last_edge_flip = now
            self.step_page.emit(1 if delta_y < 0 else -1)
            event.accept()
            return

        super().wheelEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            self._press_pos = pos
            if self.horizontalScrollBar().maximum() > 0 or self.verticalScrollBar().maximum() > 0:
                self._panning = True
                self._pan_start = pos
                self._pan_h0 = self.horizontalScrollBar().value()
                self._pan_v0 = self.verticalScrollBar().value()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._panning:
            delta = event.position().toPoint() - self._pan_start
            self.horizontalScrollBar().setValue(self._pan_h0 - delta.x())
            self.verticalScrollBar().setValue(self._pan_v0 - delta.y())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        was_click = (event.position().toPoint() - self._press_pos).manhattanLength() < 8
        self._panning = False
        if event.button() == Qt.MouseButton.LeftButton and was_click:
            w = max(1, self.viewport().width())
            x = event.position().x()
            if x < w * 0.22:
                self.step_page.emit(-1)
                return
            if x > w * 0.78:
                self.step_page.emit(1)
                return
        super().mouseReleaseEvent(event)


class WebtoonListModel(QAbstractListModel):
    """Model holding natural page aspect ratios so Webtoon rows have stable geometry without jump/flicker."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.total_pages: int = 0
        self.page_sizes: list[tuple[int, int]] = []
        self.has_next_chap: bool = False

    def reset_chapter(self, total_pages: int, has_next_chap: bool, sizes: list[tuple[int, int]] | None = None) -> None:
        self.beginResetModel()
        self.total_pages = max(0, total_pages)
        self.has_next_chap = bool(has_next_chap and total_pages > 0)
        if sizes and len(sizes) == self.total_pages:
            self.page_sizes = list(sizes)
        else:
            self.page_sizes = [(900, 1300)] * self.total_pages
        self.endResetModel()

    def update_sizes(self, sizes: list[tuple[int, int]]) -> None:
        if len(sizes) != self.total_pages:
            return
        self.page_sizes = list(sizes)
        self.layoutChanged.emit()

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.isValid() or self.total_pages <= 0:
            return 0
        return self.total_pages + (1 if self.has_next_chap else 0)

    def is_footer_row(self, row: int) -> bool:
        return self.has_next_chap and row == self.total_pages

    def page_size_at(self, row: int) -> tuple[int, int]:
        if 0 <= row < len(self.page_sizes):
            return self.page_sizes[row]
        return (900, 1300)


class WebtoonDelegate(QStyledItemDelegate):
    """Zero-flicker virtualized painter for continuous Webtoon pages + end-of-chapter button."""

    next_chap_clicked = Signal()

    def __init__(self, reader_view: "ReaderView", parent=None):
        super().__init__(parent)
        self.reader = reader_view
        self._font_btn = QFont("Segoe UI", 10, QFont.Weight.Bold)
        self._font_loading = QFont("Segoe UI", 10, QFont.Weight.DemiBold)

    def sizeHint(self, option, index: QModelIndex) -> QSize:
        model: WebtoonListModel = index.model()
        row = index.row()
        vw = max(240, self.reader.webtoon_view.viewport().width() - 16)
        if model.is_footer_row(row):
            return QSize(vw, 62)
        nat_w, nat_h = model.page_size_at(row)
        tw = self.reader._webtoon_target_width(nat_w)
        th = max(120, round(tw * nat_h / max(1, nat_w)))
        return QSize(max(vw, tw + 16), th + 8)

    @staticmethod
    def _next_btn_rect(row_rect: QRect) -> QRect:
        bw = 210
        bh = 36
        return QRect(
            row_rect.left() + (row_rect.width() - bw) // 2,
            row_rect.top() + (row_rect.height() - bh) // 2,
            bw,
            bh,
        )

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        model: WebtoonListModel = index.model()
        row = index.row()
        rect = option.rect

        painter.save()
        painter.fillRect(rect, QColor("#0E1117"))

        if model.is_footer_row(row):
            btn_rect = self._next_btn_rect(rect)
            bp = QPainterPath()
            bp.addRoundedRect(btn_rect, 6, 6)
            painter.fillPath(bp, QColor("#059669"))
            painter.setFont(self._font_btn)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, "Próximo Capítulo →")
            painter.restore()
            return

        nat_w, nat_h = model.page_size_at(row)
        tw = self.reader._webtoon_target_width(nat_w)
        th = max(120, round(tw * nat_h / max(1, nat_w)))
        x = rect.left() + max(0, (rect.width() - tw) // 2)
        y = rect.top() + 4
        dst = QRect(x, y, tw, th)

        scaled = self.reader._get_webtoon_scaled_pixmap(row, tw)
        if scaled is not None and not scaled.isNull():
            painter.drawPixmap(dst.topLeft(), scaled)
        else:
            painter.fillRect(dst, QColor("#11141B"))
            painter.setPen(QColor("#64748B"))
            painter.setFont(self._font_loading)
            painter.drawText(dst, Qt.AlignmentFlag.AlignCenter, f"Carregando página {row + 1}...")
            self.reader._schedule_webtoon_window(row)

        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
            and isinstance(model, WebtoonListModel)
            and model.is_footer_row(index.row())
        ):
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            if self._next_btn_rect(option.rect).contains(pos):
                self.next_chap_clicked.emit()
                return True
        return super().editorEvent(event, model, option, index)


class WebtoonListView(QListView):
    """Virtualized vertical QListView for tear-free continuous Webtoon scrolling."""

    zoom_delta = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(52)
        self.setUniformItemSizes(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("QListView { background: #0E1117; border: 1px solid #273142; border-radius: 8px; }")

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            dy = event.angleDelta().y()
            if dy:
                self.zoom_delta.emit(0.15 if dy > 0 else -0.15)
            event.accept()
            return
        super().wheelEvent(event)


class ReaderView(QWidget):
    """Full-featured native Qt 6 Manga Reader + Orig vs HD Comparator."""

    fullscreen_toggled = Signal(bool)
    toast_requested = Signal(str, bool)

    def __init__(self, backend: StudioBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self._io_pool = QThreadPool(self)
        self._io_pool.setMaxThreadCount(1)
        self._save_pool = QThreadPool(self)
        self._save_pool.setMaxThreadCount(1)
        self._decode_pool = QThreadPool(self)
        self._decode_pool.setMaxThreadCount(2)

        prefs = load_reader_prefs()
        self.mode: str = prefs.get("mode", "single")
        self.fit_mode: str = prefs.get("fit_mode", "contain")
        self.zoom: float = float(prefs.get("zoom", 1.0))

        self.current_path: str = ""
        self.current_title: str = ""
        self.total_pages: int = 0
        self.page_index: int = 0
        self.siblings: list[str] = []
        self._combo_siblings: list[str] = []
        self.sibling_idx: int = -1
        self.is_compare: bool = False
        self.is_fullscreen: bool = False
        self.pending_next_chap: bool = False
        self._pending_scroll_top: bool = False
        self._scroll_lock_webtoon: bool = False
        self._thumbs_dirty: bool = False
        self._save_in_flight: bool = False
        self._save_dirty: bool = False
        self._open_seq: int = 0
        self._last_webtoon_req_center: int = -999
        self._pending_webtoon_req_row: int | None = None

        self._page_cache: OrderedDict[tuple[str, int], QImage] = OrderedDict()
        self._scaled_cache: OrderedDict[tuple[str, int, int], QPixmap] = OrderedDict()
        self._loading_pages: set[tuple[str, int]] = set()
        self._failed_pages: set[tuple[str, int]] = set()
        self._webtoon_loaded_path: str = ""

        self._prefs_timer = QTimer(self)
        self._prefs_timer.setSingleShot(True)
        self._prefs_timer.setInterval(250)
        self._prefs_timer.timeout.connect(self._flush_reader_prefs)

        self._progress_timer = QTimer(self)
        self._progress_timer.setSingleShot(True)
        self._progress_timer.setInterval(350)
        self._progress_timer.timeout.connect(self._flush_progress)

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(65)
        self._resize_timer.timeout.connect(self._on_debounced_resize)

        self._build_ui()
        self._sync_pref_controls()

    def wait_for_done(self, msecs: int = 1000) -> None:
        if self._prefs_timer.isActive():
            self._prefs_timer.stop()
            self._flush_reader_prefs()
        if self._progress_timer.isActive():
            self._progress_timer.stop()
            self._flush_progress()
        self._io_pool.waitForDone(msecs)
        self._decode_pool.waitForDone(msecs)
        self._save_pool.waitForDone(msecs)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # Header
        hdr = QHBoxLayout()
        h1 = QLabel("Leitor & Comparador HD")
        h1.setProperty("role", "h1")
        hdr.addWidget(h1, 1)

        btn_folder = QPushButton("Pasta")
        btn_file = QPushButton("CBZ / PDF")
        btn_file.setProperty("variant", "primary")
        btn_bm = QPushButton("Marcar Página")
        btn_bm.setProperty("variant", "amber")
        btn_res = QPushButton("Continuar Lendo")
        btn_res.setProperty("variant", "success")
        self.btn_compare = QPushButton("Comparar Orig vs HD")
        self.btn_compare.setProperty("variant", "accent")
        self.btn_full = QPushButton("Tela Cheia (F11)")

        btn_folder.clicked.connect(self._open_folder_dialog)
        btn_file.clicked.connect(self._open_file_dialog)
        btn_bm.clicked.connect(self._bookmark_current)
        btn_res.clicked.connect(self._resume_latest)
        self.btn_compare.clicked.connect(self._toggle_compare)
        self.btn_full.clicked.connect(lambda: self.set_fullscreen(not self.is_fullscreen))

        for b in (btn_folder, btn_file, btn_bm, btn_res, self.btn_compare, self.btn_full):
            hdr.addWidget(b)
        root.addLayout(hdr)

        # Reader toolbar
        tbar = QFrame()
        tbar.setProperty("card", True)
        tl = QHBoxLayout(tbar)
        tl.setContentsMargins(10, 6, 10, 6)
        tl.setSpacing(6)

        self.chap_combo = QComboBox()
        self.chap_combo.setMinimumWidth(190)
        self.chap_combo.addItem("Nenhum capítulo aberto", "")
        self.chap_combo.currentIndexChanged.connect(self._on_chap_combo_changed)
        tl.addWidget(self.chap_combo, 1)

        self.btn_prev_chap = QPushButton("<< Cap")
        self.btn_prev_chap.setEnabled(False)
        self.btn_prev_chap.clicked.connect(lambda: self._step_chapter(-1))
        btn_prev_p = QPushButton("Anterior")
        btn_prev_p.clicked.connect(lambda: self.step_page(-1))
        self.lbl_page = QLabel("0 / 0")
        self.lbl_page.setProperty("role", "cyan")
        self.lbl_page.setMinimumWidth(56)
        self.lbl_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        btn_next_p = QPushButton("Próxima")
        btn_next_p.clicked.connect(lambda: self.step_page(1))
        self.btn_next_chap = QPushButton("Cap >>")
        self.btn_next_chap.setEnabled(False)
        self.btn_next_chap.clicked.connect(lambda: self._step_chapter(1))

        self.fit_combo = QComboBox()
        self.fit_combo.addItem("Ajustar Tela", "contain")
        self.fit_combo.addItem("Ajustar Largura", "width")
        self.fit_combo.addItem("65% Largura", "65")
        self.fit_combo.addItem("100% Real", "original")
        self.fit_combo.currentIndexChanged.connect(self._on_fit_changed)

        btn_zout = QPushButton("-")
        btn_zout.setFixedWidth(28)
        btn_zout.clicked.connect(lambda: self.adjust_zoom(-0.15))
        self.lbl_zoom = QLabel("100%")
        self.lbl_zoom.setMinimumWidth(42)
        self.lbl_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        btn_zin = QPushButton("+")
        btn_zin.setFixedWidth(28)
        btn_zin.clicked.connect(lambda: self.adjust_zoom(0.15))
        btn_zrst = QPushButton("Reset")
        btn_zrst.clicked.connect(self.reset_zoom)

        self.btn_mode = QPushButton("Página Única")
        self.btn_mode.setProperty("variant", "primary")
        self.btn_mode.clicked.connect(self._cycle_mode)

        self.btn_thumbs = QPushButton("Miniaturas")
        self.btn_thumbs.clicked.connect(self._toggle_thumbs)

        for w in (
            self.btn_prev_chap,
            btn_prev_p,
            self.lbl_page,
            btn_next_p,
            self.btn_next_chap,
            self.fit_combo,
            btn_zout,
            self.lbl_zoom,
            btn_zin,
            btn_zrst,
            self.btn_mode,
            self.btn_thumbs,
        ):
            tl.addWidget(w)
        root.addWidget(tbar)

        # Viewport stack: 0=empty, 1=single/double, 2=webtoon, 3=compare
        self.view_stack = QStackedWidget()

        # Page 0: Empty
        empty_lbl = QLabel("Abra um capítulo pela Biblioteca ou selecione uma pasta / .CBZ / .PDF acima.")
        empty_lbl.setProperty("role", "muted")
        empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_lbl.setStyleSheet("background:#0E1117; border:1px solid #273142; border-radius:8px;")
        self.view_stack.addWidget(empty_lbl)

        # Page 1: Single / Double RTL
        self.single_scroll = SinglePageScrollArea()
        self.single_scroll.step_page.connect(self.step_page)
        self.single_scroll.zoom_delta.connect(self.adjust_zoom)
        single_inner = QWidget()
        single_inner.setStyleSheet("background:#0E1117;")
        sl = QHBoxLayout(single_inner)
        sl.setContentsMargins(8, 8, 8, 8)
        sl.setSpacing(6)
        sl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_img2 = QLabel()
        self.lbl_img2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_img2.setVisible(False)
        self.lbl_img1 = QLabel()
        self.lbl_img1.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sl.addWidget(self.lbl_img2)
        sl.addWidget(self.lbl_img1)
        self.single_scroll.setWidget(single_inner)
        self.view_stack.addWidget(self.single_scroll)

        # Page 2: Virtualized Webtoon continuous
        self.webtoon_model = WebtoonListModel(self)
        self.webtoon_delegate = WebtoonDelegate(self, self)
        self.webtoon_delegate.next_chap_clicked.connect(lambda: self._step_chapter(1))
        self.webtoon_view = WebtoonListView()
        self.webtoon_view.setModel(self.webtoon_model)
        self.webtoon_view.setItemDelegate(self.webtoon_delegate)
        self.webtoon_view.zoom_delta.connect(self.adjust_zoom)
        self.webtoon_view.verticalScrollBar().valueChanged.connect(self._on_webtoon_scroll)
        self.view_stack.addWidget(self.webtoon_view)

        # Page 3: Comparator
        cmp_wrap = QWidget()
        cl = QVBoxLayout(cmp_wrap)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(6)
        self.compare_widget = CompareSplitWidget()
        self.cmp_slider = QSlider(Qt.Orientation.Horizontal)
        self.cmp_slider.setRange(0, 100)
        self.cmp_slider.setValue(50)
        self.cmp_slider.valueChanged.connect(lambda v: self.compare_widget.set_ratio(v / 100.0))
        cl.addWidget(self.compare_widget, 1)
        cl.addWidget(self.cmp_slider)
        self.view_stack.addWidget(cmp_wrap)

        root.addWidget(self.view_stack, 1)

        # Next-chapter banner
        self.next_chap_banner = QFrame()
        self.next_chap_banner.setProperty("subbar", True)
        self.next_chap_banner.setVisible(False)
        nbl = QHBoxLayout(self.next_chap_banner)
        nbl.setContentsMargins(12, 6, 12, 6)
        self.lbl_next_banner = QLabel("Fim do capítulo")
        self.lbl_next_banner.setProperty("role", "muted")
        btn_banner_next = QPushButton("Próximo Capítulo →")
        btn_banner_next.setProperty("variant", "success")
        btn_banner_next.clicked.connect(lambda: self._step_chapter(1))
        nbl.addWidget(self.lbl_next_banner, 1)
        nbl.addWidget(btn_banner_next)
        root.addWidget(self.next_chap_banner)

        # Thumbnail drawer
        self.thumbs_list = QListWidget()
        self.thumbs_list.setFlow(QListWidget.Flow.LeftToRight)
        self.thumbs_list.setWrapping(False)
        self.thumbs_list.setIconSize(QSize(58, 82))
        self.thumbs_list.setGridSize(QSize(72, 104))
        self.thumbs_list.setFixedHeight(118)
        self.thumbs_list.setVisible(False)
        self.thumbs_list.itemClicked.connect(self._on_thumb_item_clicked)
        root.addWidget(self.thumbs_list)

        # Bottom Scrubber
        self.scrubber_bar = QFrame()
        self.scrubber_bar.setProperty("card", True)
        self.scrubber_bar.setVisible(False)
        sbl = QHBoxLayout(self.scrubber_bar)
        sbl.setContentsMargins(12, 6, 12, 6)
        sbl.setSpacing(10)
        self.lbl_scrub_pos = QLabel("Pág 1 / 1")
        self.lbl_scrub_pos.setProperty("role", "muted")
        self.scrubber = QSlider(Qt.Orientation.Horizontal)
        self.scrubber.setMinimum(1)
        self.scrubber.valueChanged.connect(self._on_scrubber_changed)
        self.lbl_scrub_pct = QLabel("100%")
        self.lbl_scrub_pct.setProperty("role", "cyan")
        self.lbl_scrub_pct.setMinimumWidth(42)
        sbl.addWidget(self.lbl_scrub_pos)
        sbl.addWidget(self.scrubber, 1)
        sbl.addWidget(self.lbl_scrub_pct)
        root.addWidget(self.scrubber_bar)

    def _sync_pref_controls(self) -> None:
        self.btn_mode.setText(READER_MODE_LABELS.get(self.mode, "Página Única"))
        idx = self.fit_combo.findData(self.fit_mode)
        if idx >= 0:
            self.fit_combo.blockSignals(True)
            self.fit_combo.setCurrentIndex(idx)
            self.fit_combo.blockSignals(False)
        self.lbl_zoom.setText(f"{round(self.zoom * 100)}%")
        self.single_scroll.fit_mode = self.fit_mode
        self.single_scroll.zoom = self.zoom

    def _schedule_save_prefs(self) -> None:
        self._prefs_timer.start()

    def _flush_reader_prefs(self) -> None:
        prefs = {"mode": self.mode, "fit_mode": self.fit_mode, "zoom": self.zoom}
        self._save_pool.start(AsyncWorker(save_reader_prefs, prefs))

    def _queue_history_save(self) -> None:
        """Coalesce disk saves of reading history without dropping newer page updates."""
        if self._save_in_flight:
            self._save_dirty = True
            return
        self._save_in_flight = True
        self._save_dirty = False
        worker = AsyncWorker(self.backend.reading_history.save)
        worker.signals.finished.connect(self._on_history_saved)
        worker.signals.error.connect(self._on_history_saved)
        self._save_pool.start(worker)

    def _on_history_saved(self, *_args) -> None:
        self._save_in_flight = False
        if self._save_dirty:
            self._queue_history_save()

    @staticmethod
    def _norm_path(p: Path | str) -> str:
        return os.path.normcase(os.path.abspath(str(p)))

    def _apply_opened_chapter(
        self,
        src: ReaderSource,
        siblings: list[Path],
        sizes: list[tuple[int, int]] | None,
        page_index: int | None,
        resume: bool,
    ) -> None:
        self._progress_timer.stop()
        cur_norm = self._norm_path(src.source_path)
        sib_strs = [str(s) for s in siblings]
        sib_idx = -1
        for i, s in enumerate(sib_strs):
            if self._norm_path(s) == cur_norm:
                sib_idx = i
                break

        if page_index is not None and not resume:
            req_idx = int(page_index)
        else:
            saved = self.backend.reading_history.get_for_chapter(src.source_path)
            req_idx = saved.page_index if saved else (int(page_index) if page_index is not None else 0)

        self.current_path = str(src.source_path)
        self.current_title = src.title
        self.total_pages = len(src)
        self.page_index = max(0, min(req_idx, max(0, self.total_pages - 1)))
        self.siblings = sib_strs
        self.sibling_idx = sib_idx
        self.is_compare = False
        self.pending_next_chap = False
        self._pending_scroll_top = True
        self._webtoon_loaded_path = ""
        self._last_webtoon_req_center = -999
        self._loading_pages.clear()
        self._page_cache.clear()
        self._scaled_cache.clear()
        self._failed_pages.clear()
        if sizes and len(sizes) == self.total_pages:
            self.webtoon_model.page_sizes = list(sizes)

        if self.total_pages > 0:
            self.backend.reading_history.record_progress(
                src.source_path, src.title, self.page_index, self.total_pages, root_dir=self.backend.download_dir, persist=False
            )
            self._queue_history_save()
            if not sizes:
                self._probe_sizes_async(self.current_path)

        self._populate_chapter_combo()
        self._thumbs_dirty = True
        if self.thumbs_list.isVisible():
            self._rebuild_thumbs_drawer()
        self.btn_prev_chap.setEnabled(self.sibling_idx > 0)
        self.btn_next_chap.setEnabled(0 <= self.sibling_idx < len(self.siblings) - 1)
        self.render_current()

    def open_source(self, path_str: str, page_index: int | None = None, resume: bool = False) -> None:
        target = Path(path_str)
        if not target.exists():
            self.toast_requested.emit("Arquivo ou pasta não encontrado.", True)
            return
        self._open_seq += 1
        src = self.backend.get_reader(target)
        siblings = find_sibling_chapters(src.source_path)
        self._apply_opened_chapter(src, siblings, None, page_index, resume)

    def open_source_async(
        self,
        path_str: str,
        page_index: int | None = None,
        resume: bool = False,
        known_siblings: list[Path] | None = None,
    ) -> None:
        """Open chapter without blocking the GUI thread on filesystem walks or image header reads."""
        target = Path(path_str)
        if not target.exists():
            self.toast_requested.emit("Arquivo ou pasta não encontrado.", True)
            return
        self._open_seq += 1
        seq = self._open_seq

        def _prepare():
            if seq != self._open_seq:
                return None
            src = self.backend.get_reader(target)
            if seq != self._open_seq:
                return None
            siblings = list(known_siblings) if known_siblings else find_sibling_chapters(src.source_path)
            if seq != self._open_seq:
                return None
            sizes = src.probe_page_sizes() if len(src) > 0 else []
            return src, siblings, sizes

        worker = AsyncWorker(_prepare)
        worker.signals.finished.connect(
            lambda res, s=seq, pi=page_index, r=resume: self._on_async_opened(s, res, pi, r)
        )
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self._io_pool.start(worker)

    def _on_async_opened(self, seq: int, res, page_index: int | None, resume: bool) -> None:
        if seq != self._open_seq or res is None:
            return
        src, siblings, sizes = res
        self._apply_opened_chapter(src, siblings, sizes, page_index, resume)

    def _probe_sizes_async(self, path_str: str) -> None:
        def _probe():
            src = self.backend.get_reader(Path(path_str))
            return path_str, src.probe_page_sizes()

        worker = AsyncWorker(_probe)
        worker.signals.finished.connect(self._on_sizes_probed)
        self._io_pool.start(worker)

    def _on_sizes_probed(self, res: tuple[str, list[tuple[int, int]]]) -> None:
        path_str, sizes = res
        if path_str != self.current_path:
            return
        if self._webtoon_loaded_path == path_str:
            sb = self.webtoon_view.verticalScrollBar()
            if sb.value() <= 2 and self.page_index > 0:
                anchor_idx, anchor_frac = self.page_index, 0.0
            else:
                anchor_idx, anchor_frac = self._capture_webtoon_anchor()
            self.webtoon_model.update_sizes(sizes)
            if self.mode == "webtoon":
                QTimer.singleShot(0, lambda: self._restore_webtoon_anchor(anchor_idx, anchor_frac))
        else:
            self.webtoon_model.page_sizes = sizes

    def _populate_chapter_combo(self) -> None:
        self.chap_combo.blockSignals(True)
        try:
            if self.siblings and self._combo_siblings == self.siblings:
                if 0 <= self.sibling_idx < self.chap_combo.count():
                    self.chap_combo.setCurrentIndex(self.sibling_idx)
                return
            self.chap_combo.setUpdatesEnabled(False)
            try:
                self.chap_combo.clear()
                if self.siblings:
                    self._combo_siblings = list(self.siblings)
                    for p in self.siblings:
                        path_obj = Path(p)
                        name = path_obj.stem if path_obj.suffix.lower() in (".cbz", ".zip", ".pdf") else path_obj.name
                        self.chap_combo.addItem(name, p)
                    if 0 <= self.sibling_idx < len(self.siblings):
                        self.chap_combo.setCurrentIndex(self.sibling_idx)
                elif self.current_title:
                    self._combo_siblings = []
                    self.chap_combo.addItem(self.current_title, self.current_path)
                else:
                    self._combo_siblings = []
                    self.chap_combo.addItem("Nenhum capítulo aberto", "")
            finally:
                self.chap_combo.setUpdatesEnabled(True)
        finally:
            self.chap_combo.blockSignals(False)

    def _rebuild_thumbs_drawer(self) -> None:
        self._thumbs_dirty = False
        self.thumbs_list.clear()
        if not self.total_pages:
            return
        for i in range(self.total_pages):
            it = QListWidgetItem(f"{i + 1}")
            it.setData(Qt.ItemDataRole.UserRole, i)
            it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.thumbs_list.addItem(it)
        if self.thumbs_list.isVisible():
            self._load_visible_thumbs()

    def _load_visible_thumbs(self) -> None:
        path = self.current_path
        if not path or not self.total_pages:
            return
        start = max(0, self.page_index - 8)
        end = min(self.total_pages, self.page_index + 16)
        for idx in range(start, end):
            it = self.thumbs_list.item(idx)
            if it and it.icon().isNull():
                self._request_page_pixmap(path, idx, for_thumb=True)

    def _request_page_pixmap(self, path_str: str, idx: int, for_thumb: bool = False) -> QImage | None:
        key = (path_str, idx)
        img = self._page_cache.get(key)
        if img is not None:
            self._page_cache.move_to_end(key)
            if for_thumb:
                self._apply_thumb_icon(path_str, idx, img)
            return img
        if key in self._loading_pages or key in self._failed_pages:
            return None
        self._loading_pages.add(key)

        req_tw = 0
        if self.mode == "webtoon":
            nat_w, _ = self.webtoon_model.page_size_at(idx)
            req_tw = self._webtoon_target_width(nat_w)

        def _decode():
            if path_str != self.current_path:
                return None
            src = self.backend.get_reader(Path(path_str))
            if idx < 0 or idx >= len(src):
                return None
            qimg = pil_to_qimage(src.open_page(idx))
            scaled_qimg = (
                qimg.scaledToWidth(req_tw, Qt.TransformationMode.SmoothTransformation)
                if req_tw > 0
                else None
            )
            return qimg, scaled_qimg, req_tw

        worker = AsyncWorker(_decode)
        worker.signals.finished.connect(lambda p, k=key: self._on_page_decoded(k, p))
        worker.signals.error.connect(lambda _e, k=key: self._on_page_error(k))
        self._decode_pool.start(worker)
        return None

    def _on_page_error(self, key: tuple[str, int]) -> None:
        self._loading_pages.discard(key)
        self._failed_pages.add(key)

    def _on_page_decoded(self, key: tuple[str, int], payload) -> None:
        self._loading_pages.discard(key)
        path_str, idx = key
        if path_str != self.current_path:
            return
        if not payload:
            self._failed_pages.add(key)
            return
        qimg, scaled_qimg, req_tw = payload
        if qimg is None or qimg.isNull():
            self._failed_pages.add(key)
            return
        page_cap = 28
        self._page_cache[key] = qimg
        self._page_cache.move_to_end(key)
        while len(self._page_cache) > page_cap:
            self._page_cache.popitem(last=False)

        if scaled_qimg is not None and not scaled_qimg.isNull() and req_tw > 0:
            scaled_cap = 48
            s_key = (path_str, idx, req_tw)
            self._scaled_cache[s_key] = QPixmap.fromImage(scaled_qimg)
            self._scaled_cache.move_to_end(s_key)
            while len(self._scaled_cache) > scaled_cap:
                self._scaled_cache.popitem(last=False)

        self._apply_thumb_icon(path_str, idx, qimg)
        if self.is_compare:
            return
        if self.mode == "webtoon":
            if 0 <= idx < self.webtoon_model.total_pages:
                cur_w, cur_h = self.webtoon_model.page_size_at(idx)
                if cur_w == 900 and cur_h == 1300 and (qimg.width(), qimg.height()) != (900, 1300):
                    self.webtoon_model.page_sizes[idx] = (qimg.width(), qimg.height())
                mi = self.webtoon_model.index(idx)
                self.webtoon_model.dataChanged.emit(mi, mi)
        elif idx in (self.page_index, self.page_index + 1):
            self._render_single_or_double()

    def _apply_thumb_icon(self, path_str: str, idx: int, img: QImage) -> None:
        if not self.thumbs_list.isVisible() or path_str != self.current_path or not (0 <= idx < self.thumbs_list.count()):
            return
        it = self.thumbs_list.item(idx)
        if it and it.icon().isNull():
            thumb = img.scaled(58, 82, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            it.setIcon(QIcon(QPixmap.fromImage(thumb)))

    def _sync_hud(self) -> None:
        self.lbl_page.setText(f"{self.page_index + 1} / {self.total_pages}" if self.total_pages else "0 / 0")
        self.lbl_zoom.setText(f"{round(self.zoom * 100)}%")
        self.btn_compare.setText("Sair Comparador" if self.is_compare else "Comparar Orig vs HD")

        show_scrub = bool(self.total_pages and not self.is_compare)
        self.scrubber_bar.setVisible(show_scrub)
        if show_scrub:
            self.scrubber.blockSignals(True)
            self.scrubber.setMaximum(max(1, self.total_pages))
            self.scrubber.setValue(self.page_index + 1)
            self.scrubber.blockSignals(False)
            pct = round(((self.page_index + 1) / max(1, self.total_pages)) * 100)
            self.lbl_scrub_pos.setText(f"Pág {self.page_index + 1} / {self.total_pages}")
            self.lbl_scrub_pct.setText(f"{pct}%")

        has_next = 0 <= self.sibling_idx < len(self.siblings) - 1
        show_banner = bool(
            show_scrub and self.mode != "webtoon" and self.page_index >= self.total_pages - 1 and has_next
        )
        self.next_chap_banner.setVisible(show_banner)
        if show_banner:
            nxt_name = Path(self.siblings[self.sibling_idx + 1]).name
            self.lbl_next_banner.setText(f"Fim de {self.current_title} · Próximo: {nxt_name}")

        if self.thumbs_list.isVisible() and 0 <= self.page_index < self.thumbs_list.count():
            self.thumbs_list.setCurrentRow(self.page_index)
            self._load_visible_thumbs()

    def render_current(self) -> None:
        self._sync_hud()
        if self.is_compare:
            self.view_stack.setCurrentIndex(3)
            return
        if not self.total_pages:
            self.view_stack.setCurrentIndex(0)
            return
        if self.mode == "webtoon":
            self.view_stack.setCurrentIndex(2)
            self._ensure_webtoon_built()
            return
        self.view_stack.setCurrentIndex(1)
        self._render_single_or_double()

    def _scroll_single_to_top(self) -> None:
        inner = self.single_scroll.widget()
        if inner and inner.layout():
            inner.layout().activate()
            inner.adjustSize()
        self.single_scroll.verticalScrollBar().setValue(0)
        self.single_scroll.horizontalScrollBar().setValue(
            (self.single_scroll.horizontalScrollBar().minimum() + self.single_scroll.horizontalScrollBar().maximum()) // 2
            if self.single_scroll.horizontalScrollBar().maximum() > 0
            else 0
        )

    def _compute_single_target_width(self, nat_w: int, nat_h: int, is_double: bool) -> QSize:
        vw = max(200, self.single_scroll.viewport().width() - 28)
        vh = max(200, self.single_scroll.viewport().height() - 24)
        avail_w = (vw // 2 - 6) if is_double else vw

        if self.fit_mode == "contain":
            base = QSize(nat_w, nat_h).scaled(avail_w, vh, Qt.AspectRatioMode.KeepAspectRatio)
        elif self.fit_mode == "width":
            scale = avail_w / max(1, nat_w)
            base = QSize(int(nat_w * scale), int(nat_h * scale))
        elif self.fit_mode == "65":
            target_w = int(avail_w * 0.65)
            scale = target_w / max(1, nat_w)
            base = QSize(int(nat_w * scale), int(nat_h * scale))
        else:
            base = QSize(nat_w, nat_h)

        return QSize(max(20, int(base.width() * self.zoom)), max(20, int(base.height() * self.zoom)))

    def _render_single_or_double(self) -> None:
        if not self.total_pages or self.mode == "webtoon" or self.is_compare:
            return
        is_double = self.mode == "double_rtl" and self.page_index + 1 < self.total_pages
        p1 = self._request_page_pixmap(self.current_path, self.page_index)
        p2 = self._request_page_pixmap(self.current_path, self.page_index + 1) if is_double else None

        if p1 is not None:
            self.lbl_img1.setMinimumSize(0, 0)
            sz = self._compute_single_target_width(p1.width(), p1.height(), is_double)
            self.lbl_img1.setPixmap(
                QPixmap.fromImage(p1.scaled(sz, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            )
        else:
            # Keep stable viewport-sized placeholder so layout doesn't collapse and flicker
            vp = self.single_scroll.viewport().size() - QSize(24, 24)
            self.lbl_img1.setMinimumSize(max(200, vp.width()), max(200, vp.height()))
            self.lbl_img1.setText("Carregando página...")

        if is_double:
            self.lbl_img2.setVisible(True)
            if p2 is not None:
                self.lbl_img2.setMinimumSize(0, 0)
                sz2 = self._compute_single_target_width(p2.width(), p2.height(), True)
                self.lbl_img2.setPixmap(
                    QPixmap.fromImage(p2.scaled(sz2, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                )
            else:
                self.lbl_img2.setText("...")
        else:
            self.lbl_img2.setVisible(False)
            self.lbl_img2.clear()

        if self._pending_scroll_top and p1 is not None and (not is_double or p2 is not None):
            self._pending_scroll_top = False
            self._scroll_single_to_top()
            QTimer.singleShot(0, self._scroll_single_to_top)
        elif self._pending_scroll_top:
            self._scroll_single_to_top()

        # Prefetch next 3 pages + previous 1 page in background
        for nxt in (self.page_index + 1, self.page_index + 2, self.page_index + 3, self.page_index - 1):
            if 0 <= nxt < self.total_pages:
                self._request_page_pixmap(self.current_path, nxt)

    def _webtoon_target_width(self, nat_w: int) -> int:
        vw = max(240, self.webtoon_view.viewport().width() - 32)
        if self.fit_mode == "width":
            return max(120, int(vw * self.zoom))
        if self.fit_mode == "65":
            return max(120, int(vw * 0.65 * self.zoom))
        if self.fit_mode == "original":
            return max(120, int(nat_w * self.zoom))
        return max(120, int(min(vw, 860) * self.zoom))

    def _get_webtoon_scaled_pixmap(self, idx: int, target_w: int) -> QPixmap | None:
        s_key = (self.current_path, idx, target_w)
        spix = self._scaled_cache.get(s_key)
        if spix is not None:
            self._scaled_cache.move_to_end(s_key)
            return spix
        raw = self._page_cache.get((self.current_path, idx))
        if raw is None or raw.isNull():
            return None
        # Fast scale on paint thread to avoid UI stalls; smooth-scale is done in worker when decoded
        spix = QPixmap.fromImage(raw.scaledToWidth(target_w, Qt.TransformationMode.FastTransformation))
        scaled_cap = 48
        self._scaled_cache[s_key] = spix
        self._scaled_cache.move_to_end(s_key)
        while len(self._scaled_cache) > scaled_cap:
            self._scaled_cache.popitem(last=False)
        return spix

    def _schedule_webtoon_window(self, row: int) -> None:
        """Defer Webtoon page prefetch outside QAbstractItemView::paintEvent."""
        if self._pending_webtoon_req_row is None:
            self._pending_webtoon_req_row = row
            QTimer.singleShot(0, self._flush_scheduled_webtoon_window)
        else:
            self._pending_webtoon_req_row = row

    def _flush_scheduled_webtoon_window(self) -> None:
        row = self._pending_webtoon_req_row
        self._pending_webtoon_req_row = None
        if row is not None and self.mode == "webtoon" and self.total_pages > 0:
            self._request_webtoon_window(row)

    def _request_webtoon_window(self, center_idx: int) -> None:
        if abs(center_idx - self._last_webtoon_req_center) < 1 and (self.current_path, center_idx) in self._page_cache:
            return
        self._last_webtoon_req_center = center_idx
        for i in range(max(0, center_idx - 2), min(self.total_pages, center_idx + 8)):
            self._request_page_pixmap(self.current_path, i)

    def _ensure_webtoon_built(self) -> None:
        has_next = 0 <= self.sibling_idx < len(self.siblings) - 1
        if self._webtoon_loaded_path == self.current_path and self.webtoon_model.total_pages == self.total_pages:
            self._rescale_webtoon_in_place()
            return

        self._webtoon_loaded_path = self.current_path
        target = self.page_index
        self._scroll_lock_webtoon = True
        try:
            self.webtoon_model.reset_chapter(
                self.total_pages,
                has_next,
                self.webtoon_model.page_sizes if len(self.webtoon_model.page_sizes) == self.total_pages else None,
            )
            self.webtoon_view.verticalScrollBar().setValue(0)
        finally:
            if target <= 0:
                self._scroll_lock_webtoon = False
        self._request_webtoon_window(target)
        if 0 <= target < self.total_pages:
            QTimer.singleShot(0, lambda t=target: self._scroll_webtoon_to_page(t))

    def _scroll_webtoon_to_page(self, idx: int) -> None:
        if not (0 <= idx < self.webtoon_model.total_pages):
            return
        self._scroll_lock_webtoon = True
        try:
            self.webtoon_view.scrollTo(self.webtoon_model.index(idx), QAbstractItemView.ScrollHint.PositionAtTop)
        finally:
            self._scroll_lock_webtoon = False

    def _capture_webtoon_anchor(self) -> tuple[int, float]:
        if self.webtoon_model.total_pages <= 0:
            return 0, 0.0
        top_idx = self.webtoon_view.indexAt(QPoint(20, 12))
        if not top_idx.isValid():
            return self.page_index, 0.0
        row = min(top_idx.row(), self.webtoon_model.total_pages - 1)
        vr = self.webtoon_view.visualRect(top_idx)
        frac = max(0.0, min(1.0, -vr.top() / max(1, vr.height())))
        return row, frac

    def _restore_webtoon_anchor(self, row: int, frac: float) -> None:
        if not (0 <= row < self.webtoon_model.total_pages):
            return
        self._scroll_lock_webtoon = True
        try:
            mi = self.webtoon_model.index(row)
            self.webtoon_view.scrollTo(mi, QAbstractItemView.ScrollHint.PositionAtTop)
            vr = self.webtoon_view.visualRect(mi)
            if vr.height() > 0 and frac > 0.0:
                sb = self.webtoon_view.verticalScrollBar()
                sb.setValue(sb.value() + int(vr.height() * frac))
        finally:
            self._scroll_lock_webtoon = False

    def _rescale_webtoon_in_place(self) -> None:
        """Update Webtoon zoom/fit without resetting scroll position or rebuilding items."""
        if self.webtoon_model.total_pages <= 0:
            return
        anchor_row, anchor_frac = self._capture_webtoon_anchor()
        self._scaled_cache.clear()
        self.webtoon_model.layoutChanged.emit()
        QTimer.singleShot(0, lambda: self._restore_webtoon_anchor(anchor_row, anchor_frac))

    def _on_webtoon_scroll(self) -> None:
        if self.mode != "webtoon" or self._scroll_lock_webtoon or self.webtoon_model.total_pages <= 0:
            return
        mid_pt = QPoint(24, int(self.webtoon_view.viewport().height() * 0.4))
        mid_idx = self.webtoon_view.indexAt(mid_pt)
        if not mid_idx.isValid():
            # Fallback if near footer row
            active = self.webtoon_model.total_pages - 1 if self.webtoon_view.verticalScrollBar().value() > 0 else 0
        else:
            active = min(mid_idx.row(), self.webtoon_model.total_pages - 1)

        self._request_webtoon_window(active)
        if active != self.page_index:
            self.page_index = active
            self._sync_hud()
            self._progress_timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.total_pages and not self.is_compare:
            self._resize_timer.start()

    def _on_debounced_resize(self) -> None:
        if not self.total_pages or self.is_compare:
            return
        if self.mode == "webtoon":
            self._rescale_webtoon_in_place()
        else:
            self._render_single_or_double()

    def step_page(self, delta: int) -> None:
        if not self.total_pages or self.is_compare:
            return
        has_next = 0 <= self.sibling_idx < len(self.siblings) - 1
        if delta > 0 and self.page_index >= self.total_pages - 1:
            if has_next:
                if self.pending_next_chap:
                    self._step_chapter(1)
                else:
                    self.pending_next_chap = True
                    self.toast_requested.emit("Última página! Pressione Próxima (→) novamente para avançar ao próximo capítulo.", False)
            return
        if delta < 0 and self.page_index <= 0 and self.sibling_idx > 0:
            self.toast_requested.emit("Primeira página. Use << Cap para voltar ao capítulo anterior.", False)
            return

        mult = 2 if self.mode == "double_rtl" else 1
        nxt = max(0, min(self.total_pages - 1, self.page_index + delta * mult))
        if nxt == self.page_index:
            return
        self.page_index = nxt
        self.pending_next_chap = False
        self._pending_scroll_top = True
        self._flush_progress()
        if self.mode == "webtoon":
            self._sync_hud()
            self._request_webtoon_window(nxt)
            self._scroll_webtoon_to_page(nxt)
            return
        self.render_current()

    def _step_chapter(self, delta: int) -> None:
        target = self.sibling_idx + delta
        if 0 <= target < len(self.siblings):
            known = [Path(s) for s in self.siblings]
            self.open_source_async(self.siblings[target], 0, resume=False, known_siblings=known)

    def _on_chap_combo_changed(self, idx: int) -> None:
        p = self.chap_combo.itemData(idx)
        if p and p != self.current_path:
            known = [Path(s) for s in self.siblings] if self.siblings else None
            self.open_source_async(p, 0, resume=False, known_siblings=known)

    def _on_fit_changed(self) -> None:
        self.fit_mode = self.fit_combo.currentData()
        self.single_scroll.fit_mode = self.fit_mode
        self._schedule_save_prefs()
        if self.mode == "webtoon" and self.total_pages and not self.is_compare:
            self._rescale_webtoon_in_place()
            return
        self._render_single_or_double()

    def adjust_zoom(self, delta: float) -> None:
        self.zoom = round(max(0.4, min(3.5, self.zoom + delta)), 2)
        self.single_scroll.zoom = self.zoom
        self.lbl_zoom.setText(f"{round(self.zoom * 100)}%")
        self._schedule_save_prefs()
        if self.mode == "webtoon":
            self._rescale_webtoon_in_place()
        else:
            self._render_single_or_double()

    def reset_zoom(self) -> None:
        self.zoom = 1.0
        self.single_scroll.zoom = 1.0
        self.lbl_zoom.setText("100%")
        self._schedule_save_prefs()
        if self.mode == "webtoon":
            self._rescale_webtoon_in_place()
        else:
            self._render_single_or_double()

    def _cycle_mode(self) -> None:
        nxt = (READER_MODES.index(self.mode) + 1) % len(READER_MODES)
        self.mode = READER_MODES[nxt]
        self.btn_mode.setText(READER_MODE_LABELS[self.mode])
        self._schedule_save_prefs()
        self.render_current()

    def _toggle_thumbs(self) -> None:
        vis = not self.thumbs_list.isVisible()
        self.thumbs_list.setVisible(vis)
        self.btn_thumbs.setProperty("variant", "primary" if vis else "")
        self.btn_thumbs.style().unpolish(self.btn_thumbs)
        self.btn_thumbs.style().polish(self.btn_thumbs)
        if vis:
            if self._thumbs_dirty:
                self._rebuild_thumbs_drawer()
            else:
                self._load_visible_thumbs()

    def _on_thumb_item_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int):
            self.jump_to_page(idx)

    def _on_scrubber_changed(self, value: int) -> None:
        self.jump_to_page(value - 1)

    def jump_to_page(self, idx: int) -> None:
        if not self.total_pages or self.is_compare:
            return
        clamped = max(0, min(self.total_pages - 1, idx))
        if clamped == self.page_index:
            return
        self.page_index = clamped
        self.pending_next_chap = False
        self._pending_scroll_top = True
        self._progress_timer.start()
        if self.mode == "webtoon":
            self._sync_hud()
            self._request_webtoon_window(clamped)
            self._scroll_webtoon_to_page(clamped)
            return
        self.render_current()

    def _flush_progress(self) -> None:
        if self.current_path and self.total_pages > 0:
            self.backend.reading_history.record_progress(
                Path(self.current_path),
                self.current_title,
                self.page_index,
                self.total_pages,
                root_dir=self.backend.download_dir,
                persist=False,
            )
            self._queue_history_save()

    def _bookmark_current(self) -> None:
        if not self.current_path or not self.total_pages:
            self.toast_requested.emit("Abra um capítulo primeiro para marcar a página.", True)
            return
        self._flush_progress()
        self.toast_requested.emit(
            f"Marcado: {self.current_title} — Pág {self.page_index + 1}/{self.total_pages}",
            False,
        )

    def _resume_latest(self) -> None:
        latest = self.backend.reading_history.get_latest()
        if not latest:
            self.toast_requested.emit("Nenhuma leitura recente registrada.", False)
            return
        self.open_source_async(latest.source_path, latest.page_index, resume=False)

    def _open_folder_dialog(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Abrir Pasta de Capítulo", str(self.backend.download_dir))
        if chosen:
            self.open_source_async(chosen, 0, resume=False)

    def _open_file_dialog(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Abrir Arquivo CBZ ou PDF", str(self.backend.download_dir), "Mangás (*.cbz *.zip *.pdf)"
        )
        if chosen:
            self.open_source_async(chosen, 0, resume=False)

    def _toggle_compare(self) -> None:
        if self.is_compare:
            self.is_compare = False
            self.render_current()
            return

        if self.current_path and self.total_pages:
            pair = self.backend.resolve_compare_pair(Path(self.current_path), self.page_index)
            if pair.get("found"):
                s1 = ReaderSource(Path(pair["orig_path"]))
                s2 = ReaderSource(Path(pair["hd_path"]))
                try:
                    p1 = pil_to_qpixmap(s1.open_page(pair["orig_index"]))
                    p2 = pil_to_qpixmap(s2.open_page(pair["hd_index"]))
                finally:
                    s1.close()
                    s2.close()
                self.compare_widget.set_images(p1, p2)
                self.cmp_slider.setValue(50)
                self.is_compare = True
                self.render_current()
                return

        f1, _ = QFileDialog.getOpenFileName(self, "1. Selecionar Imagem ORIGINAL", str(self.backend.download_dir), "Imagens (*.jpg *.jpeg *.png *.webp)")
        if not f1:
            return
        f2, _ = QFileDialog.getOpenFileName(self, "2. Selecionar Imagem HD (Remasterizada)", str(Path(f1).parent), "Imagens (*.jpg *.jpeg *.png *.webp)")
        if not f2:
            return
        self.compare_widget.set_images(QPixmap(f1), QPixmap(f2))
        self.cmp_slider.setValue(50)
        self.is_compare = True
        self.render_current()

    def set_fullscreen(self, enabled: bool) -> None:
        self.is_fullscreen = enabled
        self.btn_full.setText("Sair Tela Cheia" if enabled else "Tela Cheia (F11)")
        self.fullscreen_toggled.emit(enabled)

    def handle_key(self, event: QKeyEvent) -> bool:
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.step_page(-1)
            return True
        if key == Qt.Key.Key_Right:
            self.step_page(1)
            return True
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.adjust_zoom(0.15)
            return True
        if key == Qt.Key.Key_Minus:
            self.adjust_zoom(-0.15)
            return True
        if key == Qt.Key.Key_0:
            self.reset_zoom()
            return True
        return False
