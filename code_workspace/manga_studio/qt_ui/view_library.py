"""Library cover grid (virtualized QListView + custom delegate) and Folder Organizer view."""

import io
import os
from pathlib import Path
from typing import Any
from PIL import Image

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QRect,
    QSize,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from manga_studio.config import HTTP_SESSION, save_download_dir
from manga_studio.core.organizer import (
    apply_organization_plan,
    plan_organization,
    scan_library,
    scan_work_chapters,
)
from manga_studio.qt_ui.theme import AsyncWorker, ThumbLoader, make_placeholder_pixmap
from manga_studio.web_server import StudioBackend, refresh_library_covers

CARD_W = 166
CARD_H = 296
THUMB_W = 150
THUMB_H = 210


class CoverGridModel(QAbstractListModel):
    """Lightweight model backing the virtualized work/chapter cover grid."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: list[dict[str, Any]] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self.items)):
            return None
        item = self.items[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return item
        if role == Qt.ItemDataRole.DisplayRole:
            return item.get("name", "")
        if role == Qt.ItemDataRole.ToolTipRole:
            return item.get("tooltip", item.get("name", ""))
        return None

    def set_items(self, items: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self.items = list(items)
        self.endResetModel()

    def notify_thumb_key(self, thumb_key: str) -> None:
        for row, item in enumerate(self.items):
            if item.get("thumb_key") == thumb_key:
                idx = self.index(row)
                self.dataChanged.emit(idx, idx)


class CoverCardDelegate(QStyledItemDelegate):
    """GPU-friendly painted card delegate for works and chapters."""

    continue_clicked = Signal(dict)
    card_clicked = Signal(dict)

    def __init__(self, thumbs: ThumbLoader, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs
        self._placeholder = make_placeholder_pixmap(THUMB_W, THUMB_H, "SEM CAPA")

    def sizeHint(self, option, index) -> QSize:
        return QSize(CARD_W, CARD_H)

    @staticmethod
    def _continue_btn_rect(card_rect: QRect) -> QRect:
        return QRect(card_rect.left() + 8, card_rect.bottom() - 30, card_rect.width() - 16, 22)

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        item = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(item, dict):
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = option.rect.adjusted(4, 4, -4, -4)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        is_last = bool(item.get("is_last_read"))

        # Card background & border
        bg_color = QColor("#273142") if hovered else QColor("#1E2533")
        border_color = QColor("#22D3EE") if (hovered or is_last) else QColor("#273142")
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.fillPath(path, QBrush(bg_color))
        painter.setPen(QPen(border_color, 1.2 if (hovered or is_last) else 1.0))
        painter.drawPath(path)

        # Cover thumbnail
        thumb_rect = QRect(rect.left() + 8, rect.top() + 8, rect.width() - 16, THUMB_H)
        t_key = item.get("thumb_key", "")
        pix = self.thumbs.request_local(
            t_key,
            image_path=item.get("cover_path", ""),
            fallback_source=item.get("fallback_path", ""),
            size=(240, 336),
        ) if t_key else None

        clip = QPainterPath()
        clip.addRoundedRect(thumb_rect, 5, 5)
        painter.save()
        painter.setClipPath(clip)
        if pix is not None and not pix.isNull():
            scaled = pix.scaled(
                thumb_rect.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - thumb_rect.width()) // 2)
            sy = max(0, (scaled.height() - thumb_rect.height()) // 2)
            painter.drawPixmap(thumb_rect, scaled, QRect(sx, sy, thumb_rect.width(), thumb_rect.height()))
        else:
            painter.drawPixmap(thumb_rect, self._placeholder)

        # Progress pill + bar
        pill_text = item.get("pill_text", "")
        if pill_text:
            is_done = bool(item.get("pill_done"))
            pill_color = QColor("#34D399") if is_done else QColor("#22D3EE")
            f_pill = QFont("Segoe UI", 8, QFont.Weight.Bold)
            painter.setFont(f_pill)
            fm = QFontMetrics(f_pill)
            elided_pill = fm.elidedText(pill_text, Qt.TextElideMode.ElideRight, thumb_rect.width() - 20)
            pw = min(thumb_rect.width() - 12, fm.horizontalAdvance(elided_pill) + 12)
            pill_rect = QRect(thumb_rect.left() + 6, thumb_rect.top() + 6, pw, 18)
            pill_path = QPainterPath()
            pill_path.addRoundedRect(pill_rect, 4, 4)
            painter.fillPath(pill_path, QBrush(QColor(11, 13, 16, 224)))
            painter.setPen(QPen(pill_color, 1.0))
            painter.drawPath(pill_path)
            painter.setPen(pill_color)
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, elided_pill)

        pct = item.get("progress_pct")
        if pct is not None:
            bar_bg = QRect(thumb_rect.left(), thumb_rect.bottom() - 4, thumb_rect.width(), 4)
            painter.fillRect(bar_bg, QColor(11, 13, 16, 195))
            fill_w = max(2, int(thumb_rect.width() * max(0, min(100, pct)) / 100.0))
            painter.fillRect(QRect(bar_bg.left(), bar_bg.top(), fill_w, 4), QColor("#22D3EE"))
        painter.restore()

        # Title
        title_font = QFont("Segoe UI", 9, QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(QColor("#F8FAFC"))
        title_rect = QRect(rect.left() + 8, thumb_rect.bottom() + 6, rect.width() - 16, 18)
        elided_title = QFontMetrics(title_font).elidedText(
            item.get("name", ""), Qt.TextElideMode.ElideRight, title_rect.width()
        )
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_title)

        # Subtitle
        sub_font = QFont("Segoe UI", 8, QFont.Weight.DemiBold if item.get("is_hd") else QFont.Weight.Normal)
        painter.setFont(sub_font)
        painter.setPen(QColor("#22D3EE") if item.get("is_hd") else QColor("#94A3B8"))
        sub_rect = QRect(rect.left() + 8, title_rect.bottom() + 2, rect.width() - 16, 16)
        elided_sub = QFontMetrics(sub_font).elidedText(
            item.get("subtitle", ""), Qt.TextElideMode.ElideRight, sub_rect.width()
        )
        painter.drawText(sub_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_sub)

        # Optional Continue button on work cards with history
        cont_label = item.get("continue_label", "")
        if cont_label:
            btn_rect = self._continue_btn_rect(rect)
            bpath = QPainterPath()
            bpath.addRoundedRect(btn_rect, 4, 4)
            painter.fillPath(bpath, QBrush(QColor("#059669")))
            bf = QFont("Segoe UI", 8, QFont.Weight.Bold)
            painter.setFont(bf)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(btn_rect, Qt.AlignmentFlag.AlignCenter, cont_label)

        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            item = index.data(Qt.ItemDataRole.UserRole)
            if isinstance(item, dict):
                rect = option.rect.adjusted(4, 4, -4, -4)
                pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
                if item.get("continue_label") and self._continue_btn_rect(rect).contains(pos):
                    self.continue_clicked.emit(item)
                    return True
                self.card_clicked.emit(item)
                return True
        return super().editorEvent(event, model, option, index)


class SetCoverDialog(QDialog):
    """Dialog to replace a work's cover from a local image file or remote URL."""

    def __init__(self, work_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Trocar Capa — {work_name}")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        lbl_local = QLabel("Imagem Local")
        lbl_local.setProperty("role", "muted")
        lay.addWidget(lbl_local)

        row = QHBoxLayout()
        self.file_input = QLineEdit()
        self.file_input.setPlaceholderText("Selecione uma imagem JPG/PNG/WEBP...")
        btn_pick = QPushButton("Arquivo...")
        btn_pick.clicked.connect(self._pick_file)
        row.addWidget(self.file_input, 1)
        row.addWidget(btn_pick)
        lay.addLayout(row)

        lbl_url = QLabel("Ou URL da Imagem")
        lbl_url.setProperty("role", "muted")
        lay.addWidget(lbl_url)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://exemplo.com/capa.jpg")
        lay.addWidget(self.url_input)

        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_cancel = QPushButton("Cancelar")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("Aplicar Capa")
        btn_ok.setProperty("variant", "success")
        btn_ok.clicked.connect(self.accept)
        foot.addWidget(btn_cancel)
        foot.addWidget(btn_ok)
        lay.addLayout(foot)

    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Selecionar Imagem de Capa", "", "Imagens (*.jpg *.jpeg *.png *.webp)"
        )
        if path:
            self.file_input.setText(path)


class LibraryView(QWidget):
    """Main Library cover grid + Folder Organizer view."""

    open_in_reader = Signal(str, object, bool)  # (path, page_index_or_None, resume)
    send_to_upscale = Signal(str)
    download_dir_changed = Signal(str)
    toast_requested = Signal(str, bool)

    def __init__(self, backend: StudioBackend, thumbs: ThumbLoader, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.thumbs = thumbs
        self.pool = QThreadPool.globalInstance()

        self.library_entries: list[dict[str, Any]] = []
        self.active_work: dict[str, Any] | None = None
        self.active_chapters: list[dict[str, Any]] = []
        self._scanning: bool = False

        self._build_ui()
        self.thumbs.loaded.connect(self._on_thumb_loaded)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        h1 = QLabel("Biblioteca & Organizador")
        h1.setProperty("role", "h1")
        sub = QLabel("Navegue pelas capas das obras e capítulos baixados ou organize pastas em lote.")
        sub.setProperty("role", "subtitle")
        title_box.addWidget(h1)
        title_box.addWidget(sub)
        hdr.addLayout(title_box, 1)

        seg_frame = QFrame()
        seg_frame.setStyleSheet("QFrame { background:#0E1117; border:1px solid #273142; border-radius:6px; }")
        seg_lay = QHBoxLayout(seg_frame)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)
        self.btn_mode_grid = QPushButton("Grade de Capas")
        self.btn_mode_grid.setProperty("seg", True)
        self.btn_mode_grid.setProperty("active", True)
        self.btn_mode_org = QPushButton("Organizador")
        self.btn_mode_org.setProperty("seg", True)
        self.btn_mode_org.setProperty("active", False)
        self.btn_mode_grid.clicked.connect(lambda: self._set_mode(0))
        self.btn_mode_org.clicked.connect(lambda: self._set_mode(1))
        seg_lay.addWidget(self.btn_mode_grid)
        seg_lay.addWidget(self.btn_mode_org)
        hdr.addWidget(seg_frame)
        root.addLayout(hdr)

        # Root folder bar
        bar = QFrame()
        bar.setProperty("card", True)
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(12, 8, 12, 8)
        bar_lay.setSpacing(8)
        lbl = QLabel("Biblioteca")
        lbl.setProperty("role", "muted")
        self.root_input = QLineEdit(str(self.backend.download_dir))
        self.root_input.returnPressed.connect(self._on_root_submitted)
        btn_pick = QPushButton("Pasta...")
        btn_pick.clicked.connect(self._pick_root_folder)
        btn_scan = QPushButton("Escanear")
        btn_scan.setProperty("variant", "primary")
        btn_scan.clicked.connect(self._on_root_submitted)
        self.btn_gen_covers = QPushButton("Gerar Capas")
        self.btn_gen_covers.setProperty("variant", "cyan")
        self.btn_gen_covers.clicked.connect(self._generate_covers)
        bar_lay.addWidget(lbl)
        bar_lay.addWidget(self.root_input, 1)
        bar_lay.addWidget(btn_pick)
        bar_lay.addWidget(btn_scan)
        bar_lay.addWidget(self.btn_gen_covers)
        root.addWidget(bar)

        # Stacked subviews
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_grid_pane())
        self.stack.addWidget(self._build_organizer_pane())
        root.addWidget(self.stack, 1)

    def _build_grid_pane(self) -> QWidget:
        pane = QFrame()
        pane.setProperty("card", True)
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        # Subbar
        subbar = QFrame()
        subbar.setProperty("subbar", True)
        sub_lay = QHBoxLayout(subbar)
        sub_lay.setContentsMargins(10, 6, 10, 6)
        sub_lay.setSpacing(8)

        self.btn_back = QPushButton("← Voltar")
        self.btn_back.setVisible(False)
        self.btn_back.clicked.connect(self._go_back_to_works)
        self.lbl_mini_cover = QLabel()
        self.lbl_mini_cover.setFixedSize(36, 50)
        self.lbl_mini_cover.setScaledContents(True)
        self.lbl_mini_cover.setVisible(False)
        self.lbl_summary = QLabel("Escaneando biblioteca...")
        self.lbl_summary.setProperty("role", "section")

        sub_lay.addWidget(self.btn_back)
        sub_lay.addWidget(self.lbl_mini_cover)
        sub_lay.addWidget(self.lbl_summary, 1)

        self.work_actions = QWidget()
        act_lay = QHBoxLayout(self.work_actions)
        act_lay.setContentsMargins(0, 0, 0, 0)
        act_lay.setSpacing(6)
        self.btn_work_continue = QPushButton("Continuar")
        self.btn_work_continue.setProperty("variant", "success")
        self.btn_work_continue.clicked.connect(self._continue_active_work)
        self.btn_work_cover = QPushButton("Trocar Capa")
        self.btn_work_cover.setProperty("variant", "cyan")
        self.btn_work_cover.clicked.connect(self._change_active_work_cover)
        self.btn_work_upscale = QPushButton("Remasterizar IA")
        self.btn_work_upscale.setProperty("variant", "accent")
        self.btn_work_upscale.clicked.connect(self._upscale_active_work)
        self.btn_work_explorer = QPushButton("Abrir Pasta")
        self.btn_work_explorer.clicked.connect(self._open_active_work_explorer)
        for b in (self.btn_work_continue, self.btn_work_cover, self.btn_work_upscale, self.btn_work_explorer):
            act_lay.addWidget(b)
        self.work_actions.setVisible(False)
        sub_lay.addWidget(self.work_actions)
        lay.addWidget(subbar)

        # Filter bar
        flt_lay = QHBoxLayout()
        flt_lay.setSpacing(8)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Buscar obra ou capítulo...")
        self.search_input.textChanged.connect(self._refresh_visible_grid)
        self.status_combo = QComboBox()
        self.status_combo.addItem("Todos", "all")
        self.status_combo.addItem("Lendo", "reading")
        self.status_combo.addItem("Não lidos", "unread")
        self.status_combo.addItem("Página final", "done")
        self.status_combo.currentIndexChanged.connect(self._refresh_visible_grid)
        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Nome (A-Z)", "name")
        self.sort_combo.addItem("Mais recentes", "recent")
        self.sort_combo.addItem("Mais capítulos", "chapters")
        self.sort_combo.addItem("Maior tamanho", "size")
        self.sort_combo.currentIndexChanged.connect(self._refresh_visible_grid)
        flt_lay.addWidget(self.search_input, 1)
        flt_lay.addWidget(self.status_combo)
        flt_lay.addWidget(self.sort_combo)
        lay.addLayout(flt_lay)

        # Virtualized GPU cover grid
        self.model = CoverGridModel(self)
        self.delegate = CoverCardDelegate(self.thumbs, self)
        self.delegate.card_clicked.connect(self._on_card_clicked)
        self.delegate.continue_clicked.connect(self._on_continue_clicked)

        self.grid_view = QListView()
        self.grid_view.setModel(self.model)
        self.grid_view.setItemDelegate(self.delegate)
        self.grid_view.setViewMode(QListView.ViewMode.IconMode)
        self.grid_view.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid_view.setMovement(QListView.Movement.Static)
        self.grid_view.setUniformItemSizes(True)
        self.grid_view.setSpacing(6)
        self.grid_view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.grid_view.setMouseTracking(True)
        self.grid_view.setFrameShape(QFrame.Shape.NoFrame)
        self.grid_view.setStyleSheet("QListView { background: transparent; border: none; }")
        lay.addWidget(self.grid_view, 1)

        return pane

    def _build_organizer_pane(self) -> QWidget:
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QFrame()
        left.setProperty("card", True)
        left.setMinimumWidth(330)
        left.setMaximumWidth(390)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 14, 14, 14)
        ll.setSpacing(10)
        t1 = QLabel("Regras de Organização")
        t1.setProperty("role", "section")
        ll.addWidget(t1)

        self.chk_org_norm = QCheckBox("Padronizar capítulos (Capitulo 001 (PT-BR))")
        self.chk_org_norm.setChecked(True)
        self.chk_org_univ = QCheckBox("Consolidar Manga_Downloads_Universal")
        self.chk_org_univ.setChecked(True)
        self.chk_org_collect = QCheckBox("Agrupar .CBZ e .PDF em _Leitura (CBZ-PDF)")
        self.chk_org_temp = QCheckBox("Limpar temporárias ([Preprocessed], _temp)")
        self.chk_org_temp.setChecked(True)
        self.chk_org_orig = QCheckBox("Remover originais que já possuem [HD-Upscaled]")
        self.chk_org_orig.setStyleSheet("QCheckBox { color: #F87171; }")

        for chk in (self.chk_org_norm, self.chk_org_univ, self.chk_org_collect, self.chk_org_temp, self.chk_org_orig):
            ll.addWidget(chk)

        ll.addStretch(1)
        btn_prev = QPushButton("Simular (Preview)")
        btn_prev.setProperty("variant", "primary")
        btn_prev.clicked.connect(self._run_org_preview)
        self.btn_org_apply = QPushButton("Aplicar Organização")
        self.btn_org_apply.setProperty("variant", "success")
        self.btn_org_apply.setEnabled(False)
        self.btn_org_apply.clicked.connect(self._run_org_apply)
        ll.addWidget(btn_prev)
        ll.addWidget(self.btn_org_apply)

        right = QFrame()
        right.setProperty("card", True)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 14, 14, 14)
        rl.setSpacing(8)
        t2 = QLabel("Prévia das Ações (Dry-Run)")
        t2.setProperty("role", "section")
        self.org_log = QPlainTextEdit()
        self.org_log.setReadOnly(True)
        self.org_log.setPlainText('Clique em "Simular (Preview)" para visualizar as ações antes de aplicá-las.')
        rl.addWidget(t2)
        rl.addWidget(self.org_log, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        return splitter

    def _set_mode(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self.btn_mode_grid.setProperty("active", idx == 0)
        self.btn_mode_org.setProperty("active", idx == 1)
        for b in (self.btn_mode_grid, self.btn_mode_org):
            b.style().unpolish(b)
            b.style().polish(b)

    def sync_download_dir(self, path_str: str) -> None:
        self.root_input.setText(path_str)

    def _pick_root_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Selecionar Pasta Principal da Biblioteca", self.root_input.text())
        if chosen:
            self.root_input.setText(chosen)
            self._apply_root_dir(chosen)

    def _on_root_submitted(self) -> None:
        raw = self.root_input.text().strip()
        if raw and raw != str(self.backend.download_dir):
            self._apply_root_dir(raw)
        else:
            self.scan_library()

    def _apply_root_dir(self, path_str: str) -> None:
        self.backend.download_dir = save_download_dir(Path(path_str))
        self.download_dir_changed.emit(str(self.backend.download_dir))
        self.toast_requested.emit(f"Pasta principal definida: {self.backend.download_dir}", False)
        self.scan_library()

    def scan_library(self) -> None:
        if self._scanning:
            return
        self._scanning = True
        root_dir = Path(self.root_input.text().strip() or self.backend.download_dir)
        if not self.library_entries:
            self.lbl_summary.setText("Escaneando biblioteca...")

        def _work():
            entries = scan_library(root_dir)
            payload = []
            for e in entries:
                cov = str(e.cover_path or "")
                fb = str(e.sample_reader_path or "")
                mtime = int(e.cover_path.stat().st_mtime) if (e.cover_path and e.cover_path.exists()) else 0
                hist = self.backend.reading_history.get_for_work(e.path)
                payload.append({
                    "kind": "work",
                    "name": e.name,
                    "path": str(e.path),
                    "chapters_count": e.chapters_count,
                    "size_mb": round(e.size_mb, 1),
                    "cover_path": cov,
                    "fallback_path": fb,
                    "thumb_key": f"work|{cov}|{fb}|{mtime}" if (cov or fb) else "",
                    "history": {
                        "source_path": hist.source_path,
                        "page_index": hist.page_index,
                        "total_pages": hist.total_pages,
                        "title": hist.title,
                        "updated_at": hist.updated_at,
                    } if hist else None,
                })
            return payload

        worker = AsyncWorker(_work)
        worker.signals.finished.connect(self._on_scan_finished)
        worker.signals.error.connect(self._on_scan_error)
        self.pool.start(worker)

    def _on_scan_error(self, err: str) -> None:
        self._scanning = False
        self.toast_requested.emit(err, True)

    def _on_scan_finished(self, entries: list[dict[str, Any]]) -> None:
        self._scanning = False
        self.library_entries = entries
        if self.active_work:
            match = next((e for e in entries if e["path"] == self.active_work["path"]), None)
            if match:
                self.open_work_chapters(match, silent=True)
                return
        self._show_works_grid()

    def refresh_history_only(self) -> None:
        """Update reading progress badges in memory without re-walking disk directories."""
        if not self.library_entries:
            self.scan_library()
            return
        for e in self.library_entries:
            hist = self.backend.reading_history.get_for_work(Path(e["path"]))
            e["history"] = {
                "source_path": hist.source_path,
                "page_index": hist.page_index,
                "total_pages": hist.total_pages,
                "title": hist.title,
                "updated_at": hist.updated_at,
            } if hist else None
        if self.active_work:
            wh = self.backend.reading_history.get_for_work(Path(self.active_work["path"]))
            self.active_work["history"] = {
                "source_path": wh.source_path,
                "page_index": wh.page_index,
                "total_pages": wh.total_pages,
                "title": wh.title,
                "updated_at": wh.updated_at,
            } if wh else None
            last_resolved = os.path.normcase(os.path.abspath(wh.source_path)) if wh else ""
            for ch in self.active_chapters:
                ch_hist = self.backend.reading_history.get_for_chapter(Path(ch["path"]))
                ch["is_last_read"] = bool(last_resolved and os.path.normcase(os.path.abspath(ch["path"])) == last_resolved)
                ch["read_progress"] = {
                    "page_index": ch_hist.page_index,
                    "total_pages": ch_hist.total_pages,
                } if ch_hist else None
            self._render_chapters_grid()
        else:
            self._show_works_grid()

    @staticmethod
    def _read_status(item: dict[str, Any], is_chapter: bool) -> str:
        h = item.get("read_progress") if is_chapter else item.get("history")
        if not h:
            return "unread"
        total = max(1, h.get("total_pages") or item.get("pages_count") or 1)
        return "done" if h.get("page_index", 0) >= total - 1 else "reading"

    def _show_works_grid(self) -> None:
        self.active_work = None
        self.active_chapters = []
        self.btn_back.setVisible(False)
        self.lbl_mini_cover.setVisible(False)
        self.work_actions.setVisible(False)
        self.sort_combo.setVisible(True)

        q = self.search_input.text().strip().lower()
        st = self.status_combo.currentData()
        sort_by = self.sort_combo.currentData()

        filtered = [
            e for e in self.library_entries
            if (not q or q in e["name"].lower())
            and (st == "all" or self._read_status(e, False) == st)
        ]

        if sort_by == "recent":
            filtered.sort(key=lambda x: (-(x["history"]["updated_at"] if x["history"] else 0.0), x["name"].lower()))
        elif sort_by == "chapters":
            filtered.sort(key=lambda x: (-x["chapters_count"], x["name"].lower()))
        elif sort_by == "size":
            filtered.sort(key=lambda x: (-x["size_mb"], x["name"].lower()))
        else:
            filtered.sort(key=lambda x: x["name"].lower())

        total_mb = sum(e["size_mb"] for e in self.library_entries)
        extra = f" · {len(filtered)} exibida(s)" if len(filtered) != len(self.library_entries) else ""
        self.lbl_summary.setText(f"Biblioteca: {len(self.library_entries)} obra(s) ({total_mb:.1f} MB){extra}")

        cards = []
        for e in filtered:
            h = e.get("history")
            pill = ""
            pct = None
            cont_label = ""
            if h:
                total = max(1, h.get("total_pages") or 1)
                pct = min(100, round(((h["page_index"] + 1) / total) * 100))
                short_t = (h["title"][:12] + "…") if len(h["title"]) > 14 else h["title"]
                pill = f"{short_t} · Pág {h['page_index'] + 1}"
                cont_label = f"▶ Continuar (Pág {h['page_index'] + 1})"
            cards.append({
                **e,
                "subtitle": f"{e['chapters_count']} caps · {e['size_mb']} MB",
                "pill_text": pill,
                "pill_done": False,
                "progress_pct": pct,
                "continue_label": cont_label,
                "is_hd": False,
                "is_last_read": False,
            })
        self.model.set_items(cards)

    def _go_back_to_works(self) -> None:
        self.search_input.blockSignals(True)
        self.search_input.clear()
        self.search_input.blockSignals(False)
        self.status_combo.blockSignals(True)
        self.status_combo.setCurrentIndex(0)
        self.status_combo.blockSignals(False)
        self.active_work = None
        self.scan_library()

    def open_work_chapters(self, entry: dict[str, Any], silent: bool = False) -> None:
        self.active_work = entry
        self.btn_back.setVisible(True)
        self.work_actions.setVisible(True)
        self.sort_combo.setVisible(False)

        cov_pix = self.thumbs.request_local(
            entry.get("thumb_key", ""),
            image_path=entry.get("cover_path", ""),
            fallback_source=entry.get("fallback_path", ""),
        ) if entry.get("thumb_key") else None
        if cov_pix:
            self.lbl_mini_cover.setPixmap(cov_pix)
            self.lbl_mini_cover.setVisible(True)
        else:
            self.lbl_mini_cover.setVisible(False)

        if not silent:
            self.lbl_summary.setText(f"{entry['name']} — carregando capítulos...")

        work_path = Path(entry["path"])

        def _scan_chaps():
            chaps = scan_work_chapters(work_path)
            wh = self.backend.reading_history.get_for_work(work_path)
            last_resolved = os.path.normcase(os.path.abspath(wh.source_path)) if wh else ""
            out = []
            for c in chaps:
                cov = str(c.cover_image_path or "")
                fb = str(c.path)
                mtime = int(c.cover_image_path.stat().st_mtime) if (c.cover_image_path and c.cover_image_path.exists()) else 0
                ch_hist = self.backend.reading_history.get_for_chapter(c.path)
                is_last = bool(last_resolved and os.path.normcase(os.path.abspath(c.path)) == last_resolved)
                out.append({
                    "kind": "chapter",
                    "name": c.name,
                    "path": str(c.path),
                    "pages_count": c.pages_count,
                    "is_hd": c.is_hd,
                    "subtitle": c.badge_label,
                    "cover_path": cov,
                    "fallback_path": fb,
                    "thumb_key": f"img|{cov}|{mtime}" if cov else f"chap|{fb}|{mtime}",
                    "is_last_read": is_last,
                    "read_progress": {
                        "page_index": ch_hist.page_index,
                        "total_pages": ch_hist.total_pages,
                    } if ch_hist else None,
                })
            wh_dict = {
                "source_path": wh.source_path,
                "page_index": wh.page_index,
                "total_pages": wh.total_pages,
                "title": wh.title,
                "updated_at": wh.updated_at,
            } if wh else None
            return out, wh_dict

        worker = AsyncWorker(_scan_chaps)
        worker.signals.finished.connect(self._on_chapters_loaded)
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self.pool.start(worker)

    def _on_chapters_loaded(self, result: tuple[list[dict[str, Any]], dict | None]) -> None:
        chaps, wh_dict = result
        if not self.active_work:
            return
        if wh_dict:
            self.active_work["history"] = wh_dict
        self.active_chapters = chaps
        self._render_chapters_grid()

    def _render_chapters_grid(self) -> None:
        entry = self.active_work
        if not entry:
            return
        q = self.search_input.text().strip().lower()
        st = self.status_combo.currentData()
        filtered = [
            ch for ch in self.active_chapters
            if (not q or q in ch["name"].lower())
            and (st == "all" or self._read_status(ch, True) == st)
        ]

        h = entry.get("history")
        h_label = f" · Última lida: {h['title']} (Pág {h['page_index'] + 1})" if h else ""
        self.lbl_summary.setText(
            f"{entry['name']} — {len(filtered)}/{len(self.active_chapters)} capítulo(s) ({entry['size_mb']} MB){h_label}"
        )

        cards = []
        for ch in filtered:
            rp = ch.get("read_progress")
            pill = ""
            pill_done = False
            pct = None
            if rp:
                total = max(1, rp.get("total_pages") or ch.get("pages_count") or 1)
                pct = min(100, round(((rp["page_index"] + 1) / total) * 100))
                is_done = rp["page_index"] >= total - 1
                if ch["is_last_read"]:
                    pill = f"Último · Pág {rp['page_index'] + 1}/{total}"
                elif is_done:
                    pill = f"✓ Lido ({total})"
                    pill_done = True
                else:
                    pill = f"Pág {rp['page_index'] + 1}/{total}"
            cards.append({
                **ch,
                "pill_text": pill,
                "pill_done": pill_done,
                "progress_pct": pct,
                "continue_label": "",
            })
        self.model.set_items(cards)

    def _refresh_visible_grid(self) -> None:
        if self.active_work:
            self._render_chapters_grid()
        else:
            self._show_works_grid()

    def _on_card_clicked(self, item: dict[str, Any]) -> None:
        if item.get("kind") == "work":
            self.search_input.blockSignals(True)
            self.search_input.clear()
            self.search_input.blockSignals(False)
            self.status_combo.blockSignals(True)
            self.status_combo.setCurrentIndex(0)
            self.status_combo.blockSignals(False)
            self.open_work_chapters(item)
        elif item.get("kind") == "chapter":
            self.open_in_reader.emit(item["path"], None, True)

    def _on_continue_clicked(self, item: dict[str, Any]) -> None:
        h = item.get("history")
        if h:
            self.open_in_reader.emit(h["source_path"], h.get("page_index", 0), False)

    def _continue_active_work(self) -> None:
        if not self.active_work:
            return
        h = self.active_work.get("history")
        if h:
            self.open_in_reader.emit(h["source_path"], h.get("page_index", 0), False)
        elif self.active_chapters:
            self.open_in_reader.emit(self.active_chapters[0]["path"], 0, False)

    def _change_active_work_cover(self) -> None:
        if not self.active_work:
            return
        dlg = SetCoverDialog(self.active_work["name"], self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        img_path = dlg.file_input.text().strip()
        cov_url = dlg.url_input.text().strip()
        if not img_path and not cov_url:
            self.toast_requested.emit("Selecione um arquivo ou informe uma URL de imagem.", True)
            return

        work_dir = Path(self.active_work["path"])

        def _save_cov():
            if img_path:
                src = Path(img_path)
                if not src.is_file():
                    raise RuntimeError("Arquivo de imagem não encontrado.")
                raw = src.read_bytes()
            else:
                r = HTTP_SESSION.get(cov_url, timeout=15)
                if r.status_code != 200 or len(r.content) < 500:
                    raise RuntimeError(f"Falha ao baixar imagem (HTTP {r.status_code}).")
                raw = r.content
            for ext in (".jpg", ".jpeg", ".png", ".webp"):
                old = work_dir / f"cover{ext}"
                if old.is_file():
                    old.unlink(missing_ok=True)
            target = work_dir / "cover.jpg"
            with Image.open(io.BytesIO(raw)) as im:
                im.convert("RGB").save(target, format="JPEG", quality=92)
            return str(target)

        worker = AsyncWorker(_save_cov)
        worker.signals.finished.connect(self._on_custom_cover_saved)
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self.pool.start(worker)

    def _on_custom_cover_saved(self, _path: str) -> None:
        self.toast_requested.emit("Capa da obra atualizada!", False)
        self.scan_library()

    def _upscale_active_work(self) -> None:
        if self.active_work:
            self.send_to_upscale.emit(self.active_work["path"])

    def _open_active_work_explorer(self) -> None:
        if self.active_work and os.name == "nt":
            p = Path(self.active_work["path"])
            if p.exists():
                os.startfile(str(p))

    def _generate_covers(self) -> None:
        self.btn_gen_covers.setEnabled(False)
        self.btn_gen_covers.setText("Buscando Capas...")
        root_dir = Path(self.root_input.text().strip() or self.backend.download_dir)

        worker = AsyncWorker(refresh_library_covers, root_dir, True)
        worker.signals.finished.connect(self._on_covers_generated)
        worker.signals.error.connect(self._on_covers_error)
        self.pool.start(worker)

    def _on_covers_generated(self, count: int) -> None:
        self.btn_gen_covers.setEnabled(True)
        self.btn_gen_covers.setText("Gerar Capas")
        self.toast_requested.emit(f"{count} capa(s) atualizada(s)!", False)
        self.scan_library()

    def _on_covers_error(self, err: str) -> None:
        self.btn_gen_covers.setEnabled(True)
        self.btn_gen_covers.setText("Gerar Capas")
        self.toast_requested.emit(err, True)

    def _on_thumb_loaded(self, key: str, pix: QPixmap) -> None:
        self.model.notify_thumb_key(key)
        if self.active_work and self.active_work.get("thumb_key") == key:
            self.lbl_mini_cover.setPixmap(pix)
            self.lbl_mini_cover.setVisible(True)

    # Organizer actions
    def _org_kwargs(self) -> dict:
        return {
            "root_dir": Path(self.root_input.text().strip() or self.backend.download_dir),
            "normalize_names": self.chk_org_norm.isChecked(),
            "consolidate_universal": self.chk_org_univ.isChecked(),
            "collect_exports": self.chk_org_collect.isChecked(),
            "cleanup_temp": self.chk_org_temp.isChecked(),
            "cleanup_originals_with_hd": self.chk_org_orig.isChecked(),
        }

    def _run_org_preview(self) -> None:
        kw = self._org_kwargs()

        def _plan():
            actions = plan_organization(**kw)
            reclaim_mb = round(sum(a.reclaim_bytes for a in actions) / (1024 * 1024), 1)
            return actions, reclaim_mb

        worker = AsyncWorker(_plan)
        worker.signals.finished.connect(self._on_org_preview_done)
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self.pool.start(worker)

    def _on_org_preview_done(self, res: tuple[list, float]) -> None:
        actions, reclaim_mb = res
        if not actions:
            self.org_log.setPlainText("Tudo organizado! Nenhuma alteração necessária.")
            self.btn_org_apply.setEnabled(False)
            return
        lines = [f"[PREVIEW] {len(actions)} ação(ões) | Espaço a liberar: {reclaim_mb} MB\n"]
        lines.extend(f"{i:02d}. {a.description}" for i, a in enumerate(actions, 1))
        self.org_log.setPlainText("\n".join(lines))
        self.btn_org_apply.setEnabled(True)

    def _run_org_apply(self) -> None:
        ans = QMessageBox.question(
            self,
            "Aplicar Organização",
            "Aplicar todas as alterações listadas na prévia?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        kw = self._org_kwargs()

        def _apply():
            actions = plan_organization(**kw)
            return apply_organization_plan(actions)

        worker = AsyncWorker(_apply)
        worker.signals.finished.connect(self._on_org_apply_done)
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self.pool.start(worker)

    def _on_org_apply_done(self, res: tuple[int, list[str]]) -> None:
        applied, errors = res
        self.btn_org_apply.setEnabled(False)
        self.org_log.appendPlainText(f"\n[CONCLUÍDO] {applied} alteração(ões) aplicada(s).")
        if errors:
            self.org_log.appendPlainText("[ERROS]\n" + "\n".join(errors))
        self.toast_requested.emit(f"{applied} alteração(ões) aplicada(s)!", False)
        self.scan_library()
