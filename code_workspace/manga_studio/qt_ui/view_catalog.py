"""Catalog search, Trending Most-Read horizontal shelf, chapters selection, and Download Queue view."""

from pathlib import Path
import time
from typing import Any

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
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from manga_studio.config import clean_filename, save_download_dir
from manga_studio.core.organizer import save_work_cover
from manga_studio.providers.mangadex import MangaDexProvider
from manga_studio.providers.mangalivre import MANGALIVRE_HEADERS, MangaLivreProvider, is_mangalivre_url
from manga_studio.qt_ui.theme import AsyncWorker, ThumbLoader, make_placeholder_pixmap
from manga_studio.web_server import StudioBackend, _load_favorites, _save_favorites

TREND_W = 86
TREND_H = 128


class TrendingModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.works: list[dict[str, Any]] = []
        self.selected_id: str = ""

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.works)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self.works)):
            return None
        w = self.works[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return w
        if role == Qt.ItemDataRole.ToolTipRole:
            return w.get("title", "")
        return None

    def set_works(self, works: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self.works = list(works)
        self.endResetModel()

    def notify_key(self, key: str) -> None:
        for row, w in enumerate(self.works):
            if w.get("_thumb_key") == key:
                idx = self.index(row)
                self.dataChanged.emit(idx, idx)


class TrendingDelegate(QStyledItemDelegate):
    work_clicked = Signal(dict)

    def __init__(self, thumbs: ThumbLoader, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs
        self._ph = make_placeholder_pixmap(74, 102, "CAPA")

    def sizeHint(self, option, index) -> QSize:
        return QSize(TREND_W, TREND_H)

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        w = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(w, dict):
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = option.rect.adjusted(3, 3, -3, -3)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.fillPath(path, QBrush(QColor("#273142") if hovered else QColor("#1E2533")))
        painter.setPen(QPen(QColor("#22D3EE") if (hovered or selected) else QColor("#273142"), 1.0))
        painter.drawPath(path)

        thumb_rect = QRect(rect.left() + 4, rect.top() + 4, rect.width() - 8, 96)
        key = w.get("_thumb_key", "")
        pix = self.thumbs.request_remote(key, w.get("cover_url", ""), w.get("id", ""), size=(150, 210)) if key else None

        clip = QPainterPath()
        clip.addRoundedRect(thumb_rect, 4, 4)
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
            painter.drawPixmap(thumb_rect, self._ph)

        # Rank pill
        rank_rect = QRect(thumb_rect.left() + 3, thumb_rect.top() + 3, 24, 15)
        rp = QPainterPath()
        rp.addRoundedRect(rank_rect, 3, 3)
        painter.fillPath(rp, QBrush(QColor(11, 13, 16, 224)))
        rf = QFont("Segoe UI", 7, QFont.Weight.Bold)
        painter.setFont(rf)
        painter.setPen(QColor("#22D3EE"))
        painter.drawText(rank_rect, Qt.AlignmentFlag.AlignCenter, f"#{index.row() + 1}")
        painter.restore()

        tf = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        painter.setFont(tf)
        painter.setPen(QColor("#F8FAFC"))
        t_rect = QRect(rect.left() + 4, thumb_rect.bottom() + 3, rect.width() - 8, 16)
        elided = QFontMetrics(tf).elidedText(w.get("title", ""), Qt.TextElideMode.ElideRight, t_rect.width())
        painter.drawText(t_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            w = index.data(Qt.ItemDataRole.UserRole)
            if isinstance(w, dict):
                self.work_clicked.emit(w)
                return True
        return super().editorEvent(event, model, option, index)


class QueueDialog(QDialog):
    """Modal dialog to inspect, reorder, remove, clear, and execute the persistent download queue."""

    run_requested = Signal()

    def __init__(self, backend: StudioBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.setWindowTitle("Gerenciador da Fila de Downloads")
        self.resize(700, 420)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Obra", "Capítulo", "Fonte", "Status", "Ações"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        lay.addWidget(self.table, 1)

        foot = QHBoxLayout()
        btn_clear = QPushButton("Limpar Tudo")
        btn_clear.setProperty("variant", "danger")
        btn_clear.clicked.connect(self._clear_all)
        foot.addWidget(btn_clear)
        foot.addStretch(1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        btn_run = QPushButton("Processar Fila")
        btn_run.setProperty("variant", "success")
        btn_run.clicked.connect(self._run_queue)
        foot.addWidget(btn_close)
        foot.addWidget(btn_run)
        lay.addLayout(foot)

        self.reload()

    def reload(self) -> None:
        items = self.backend.download_queue.snapshot()
        self.table.setRowCount(len(items))
        for r, it in enumerate(items):
            self.table.setItem(r, 0, QTableWidgetItem(it.title))
            self.table.setItem(r, 1, QTableWidgetItem(f"Cap. {it.chapter}"))
            self.table.setItem(r, 2, QTableWidgetItem((it.source or "mangadex").upper()))
            self.table.setItem(r, 3, QTableWidgetItem(it.status))

            act = QWidget()
            hl = QHBoxLayout(act)
            hl.setContentsMargins(4, 2, 4, 2)
            hl.setSpacing(4)
            b_up = QPushButton("↑")
            b_dn = QPushButton("↓")
            b_rm = QPushButton("×")
            b_rm.setProperty("variant", "danger")
            for b in (b_up, b_dn, b_rm):
                b.setFixedSize(26, 22)
            b_up.clicked.connect(lambda _=False, iid=it.id: self._move(iid, -1))
            b_dn.clicked.connect(lambda _=False, iid=it.id: self._move(iid, 1))
            b_rm.clicked.connect(lambda _=False, iid=it.id: self._remove(iid))
            hl.addWidget(b_up)
            hl.addWidget(b_dn)
            hl.addWidget(b_rm)
            self.table.setCellWidget(r, 4, act)

    def _move(self, item_id: str, direction: int) -> None:
        self.backend.download_queue.move_item(item_id, direction)
        self.reload()

    def _remove(self, item_id: str) -> None:
        self.backend.download_queue.remove_item(item_id)
        self.reload()

    def _clear_all(self) -> None:
        self.backend.download_queue.clear_all()
        self.reload()

    def _run_queue(self) -> None:
        self.run_requested.emit()
        self.accept()


class CatalogView(QWidget):
    """Catalog search, Most-Read Trending shelf, chapter selector, and download queue."""

    download_dir_changed = Signal(str)
    toast_requested = Signal(str, bool)

    def __init__(self, backend: StudioBackend, thumbs: ThumbLoader, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.thumbs = thumbs
        self.pool = QThreadPool.globalInstance()

        self.catalog_works: list[dict[str, Any]] = []
        self.visible_works: list[dict[str, Any]] = []
        self.trending_works: list[dict[str, Any]] = []
        self.trending_mode: str = "popular"
        self.selected_work: dict[str, Any] | None = None
        self.chapters: list[dict[str, Any]] = []
        self.used_lang: str = "pt-br"
        self.selected_indices: set[int] = set()

        self._build_ui()
        self.thumbs.loaded.connect(self._on_thumb_loaded)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        # Header
        h1 = QLabel("Catálogo & Fila de Downloads")
        h1.setProperty("role", "h1")
        sub = QLabel("Busque no MangaDex ou MangaLivre, explore os mais lidos e monte sua fila.")
        sub.setProperty("role", "subtitle")
        root.addWidget(h1)
        root.addWidget(sub)

        # Search toolbar (single crisp row)
        tbar = QFrame()
        tbar.setProperty("card", True)
        tl = QHBoxLayout(tbar)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(6)
        self.query_input = QLineEdit()
        self.query_input.setMinimumWidth(220)
        self.query_input.setPlaceholderText("Buscar título ou colar URL (MangaDex / MangaLivre)...")
        self.query_input.returnPressed.connect(self.search_catalog)

        self.source_combo = QComboBox()
        self.source_combo.setMaximumWidth(145)
        self.source_combo.addItem("MangaDex", "mangadex")
        self.source_combo.addItem("MangaLivre (PT-BR)", "mangalivre")
        self.source_combo.currentIndexChanged.connect(
            lambda: self.load_trending(apply_to_table=not self.query_input.text().strip())
        )

        self.lang_combo = QComboBox()
        self.lang_combo.setMaximumWidth(74)
        for l in ("pt-br", "en", "es", "ja"):
            self.lang_combo.addItem(l, l)

        self.rating_combo = QComboBox()
        self.rating_combo.setMaximumWidth(120)
        for r in ("Todas Faixas", "Safe", "Suggestive", "Erotica", "Pornographic"):
            self.rating_combo.addItem(r, r)

        self.btn_search = QPushButton("Buscar")
        self.btn_search.setProperty("variant", "primary")
        self.btn_search.clicked.connect(self.search_catalog)

        btn_pop = QPushButton("Mais Lidos")
        btn_pop.setProperty("variant", "cyan")
        btn_pop.clicked.connect(lambda: self.load_trending(apply_to_table=True))

        btn_fav = QPushButton("★ Favoritar")
        btn_fav.setProperty("variant", "amber")
        btn_fav.clicked.connect(self._favorite_current)

        tl.addWidget(self.query_input, 1)
        tl.addWidget(self.source_combo)
        tl.addWidget(self.lang_combo)
        tl.addWidget(self.rating_combo)
        tl.addWidget(self.btn_search)
        tl.addWidget(btn_pop)
        tl.addWidget(btn_fav)
        root.addWidget(tbar)

        # Main 2-column split
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # LEFT COLUMN: Trending shelf + Results table
        left_col = QWidget()
        left_lay = QVBoxLayout(left_col)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(8)

        trend_card = QFrame()
        trend_card.setProperty("card", True)
        tr_lay = QVBoxLayout(trend_card)
        tr_lay.setContentsMargins(10, 8, 10, 8)
        tr_lay.setSpacing(6)

        tr_head = QHBoxLayout()
        tr_head.setSpacing(6)
        tr_title = QLabel("Mais Lidos")
        tr_title.setProperty("role", "cyan")
        tr_head.addWidget(tr_title)

        seg = QFrame()
        seg.setStyleSheet("QFrame { background:#0E1117; border:1px solid #273142; border-radius:6px; }")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(2, 2, 2, 2)
        sl.setSpacing(2)
        self.btn_tr_pop = QPushButton("Populares")
        self.btn_tr_pop.setProperty("seg", True)
        self.btn_tr_pop.setProperty("active", True)
        self.btn_tr_rec = QPushButton("Recentes")
        self.btn_tr_rec.setProperty("seg", True)
        self.btn_tr_rec.setProperty("active", False)
        self.btn_tr_pop.clicked.connect(lambda: self._set_trending_mode("popular"))
        self.btn_tr_rec.clicked.connect(lambda: self._set_trending_mode("recent"))
        sl.addWidget(self.btn_tr_pop)
        sl.addWidget(self.btn_tr_rec)
        tr_head.addWidget(seg)
        tr_head.addStretch(1)

        btn_ref = QPushButton("Atualizar")
        btn_ref.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        btn_ref.clicked.connect(lambda: self.load_trending(apply_to_table=False, refresh=True))
        self.btn_toggle_tr = QPushButton("Ocultar")
        self.btn_toggle_tr.setStyleSheet("padding: 4px 8px; font-size: 11px;")
        self.btn_toggle_tr.clicked.connect(self._toggle_trending)
        tr_head.addWidget(btn_ref)
        tr_head.addWidget(self.btn_toggle_tr)
        tr_lay.addLayout(tr_head)

        self.trend_model = TrendingModel(self)
        self.trend_delegate = TrendingDelegate(self.thumbs, self)
        self.trend_delegate.work_clicked.connect(self._on_trending_clicked)
        self.trend_view = QListView()
        self.trend_view.setModel(self.trend_model)
        self.trend_view.setItemDelegate(self.trend_delegate)
        self.trend_view.setFlow(QListView.Flow.LeftToRight)
        self.trend_view.setWrapping(False)
        self.trend_view.setUniformItemSizes(True)
        self.trend_view.setHorizontalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.trend_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.trend_view.setFixedHeight(TREND_H + 14)
        self.trend_view.setMouseTracking(True)
        self.trend_view.setFrameShape(QFrame.Shape.NoFrame)
        self.trend_view.setStyleSheet("QListView { background: transparent; border: none; }")
        tr_lay.addWidget(self.trend_view)
        left_lay.addWidget(trend_card)

        res_card = QFrame()
        res_card.setProperty("card", True)
        rl = QVBoxLayout(res_card)
        rl.setContentsMargins(10, 10, 10, 10)
        rl.setSpacing(8)
        rh = QHBoxLayout()
        self.lbl_catalog_count = QLabel("Resultados da Busca")
        self.lbl_catalog_count.setProperty("role", "section")
        self.chk_only_orig = QCheckBox("Apenas Originais")
        self.chk_only_orig.toggled.connect(self._render_works_table)
        rh.addWidget(self.lbl_catalog_count, 1)
        rh.addWidget(self.chk_only_orig)
        rl.addLayout(rh)

        self.works_table = QTableWidget(0, 4)
        self.works_table.setHorizontalHeaderLabels(["Título", "Tipo", "Ano", "Status"])
        self.works_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.works_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.works_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.works_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.works_table.verticalHeader().setVisible(False)
        self.works_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.works_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.works_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.works_table.cellClicked.connect(self._on_work_row_clicked)
        rl.addWidget(self.works_table, 1)
        left_lay.addWidget(res_card, 1)

        # RIGHT COLUMN: Work preview + Chapters + Options + Dest
        right_card = QFrame()
        right_card.setProperty("card", True)
        rg = QVBoxLayout(right_card)
        rg.setContentsMargins(10, 10, 10, 10)
        rg.setSpacing(8)

        prev_box = QFrame()
        prev_box.setProperty("subbar", True)
        pl = QHBoxLayout(prev_box)
        pl.setContentsMargins(8, 8, 8, 8)
        pl.setSpacing(10)
        self.lbl_work_cover = QLabel("CAPA")
        self.lbl_work_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_work_cover.setFixedSize(58, 82)
        self.lbl_work_cover.setStyleSheet("background:#0E1117; border-radius:4px; color:#64748B; font-size:10px; font-weight:700;")
        meta_lay = QVBoxLayout()
        meta_lay.setSpacing(4)
        title_row = QHBoxLayout()
        self.lbl_work_title = QLabel("Selecione uma obra à esquerda.")
        self.lbl_work_title.setProperty("role", "cyan")
        self.lbl_lang_badge = QLabel("")
        self.lbl_lang_badge.setVisible(False)
        self.lbl_lang_badge.setStyleSheet("background:#059669; color:#fff; border-radius:4px; padding:2px 6px; font-size:10px; font-weight:700;")
        title_row.addWidget(self.lbl_work_title, 1)
        title_row.addWidget(self.lbl_lang_badge)
        self.lbl_work_desc = QLabel("Capa, tipo e sinopse aparecem aqui automaticamente.")
        self.lbl_work_desc.setProperty("role", "muted")
        self.lbl_work_desc.setWordWrap(True)
        self.lbl_work_desc.setMaximumHeight(48)
        meta_lay.addLayout(title_row)
        meta_lay.addWidget(self.lbl_work_desc)
        pl.addWidget(self.lbl_work_cover)
        pl.addLayout(meta_lay, 1)
        rg.addWidget(prev_box)

        # Chapter selection tools
        ctools = QHBoxLayout()
        ctools.setSpacing(6)
        btn_all = QPushButton("Todos")
        btn_none = QPushButton("Limpar")
        self.range_input = QLineEdit()
        self.range_input.setPlaceholderText("Ex: 1-20, 45")
        self.range_input.setMaximumWidth(150)
        btn_flt = QPushButton("Filtrar")
        btn_flt.setProperty("variant", "primary")
        self.lbl_sel_chaps = QLabel("0 selecionados")
        self.lbl_sel_chaps.setProperty("role", "cyan")
        btn_all.clicked.connect(self._select_all_chaps)
        btn_none.clicked.connect(self._clear_chap_selection)
        btn_flt.clicked.connect(self._filter_chap_range)
        self.range_input.returnPressed.connect(self._filter_chap_range)
        ctools.addWidget(btn_all)
        ctools.addWidget(btn_none)
        ctools.addWidget(self.range_input)
        ctools.addWidget(btn_flt)
        ctools.addStretch(1)
        ctools.addWidget(self.lbl_sel_chaps)
        rg.addLayout(ctools)

        # Chapters table
        self.chaps_table = QTableWidget(0, 5)
        self.chaps_table.setHorizontalHeaderLabels(["", "Capítulo", "Volume", "Idioma", "Local"])
        self.chaps_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.chaps_table.setColumnWidth(0, 32)
        self.chaps_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.chaps_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.chaps_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.chaps_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.chaps_table.verticalHeader().setVisible(False)
        self.chaps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.chaps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.chaps_table.cellClicked.connect(self._toggle_chap_row)
        rg.addWidget(self.chaps_table, 1)

        # Options strip
        opts = QHBoxLayout()
        opts.setSpacing(10)
        self.chk_upscale = QCheckBox("Upscale HD")
        self.chk_cbz = QCheckBox("CBZ")
        self.chk_cbz2 = QCheckBox("CBZ 2 Pág")
        self.chk_pdf = QCheckBox("PDF")
        self.chk_skip = QCheckBox("Pular já baixados")
        self.chk_skip.setChecked(True)
        self.chk_del_orig = QCheckBox("Apagar originais pós-HD")
        self.chk_del_orig.setStyleSheet("QCheckBox { color: #F87171; }")
        for c in (self.chk_upscale, self.chk_cbz, self.chk_cbz2, self.chk_pdf, self.chk_skip, self.chk_del_orig):
            opts.addWidget(c)
        opts.addStretch(1)
        rg.addLayout(opts)

        # Destino strip
        dest_row = QHBoxLayout()
        lbl_dest = QLabel("Destino")
        lbl_dest.setProperty("role", "muted")
        self.dest_input = QLineEdit(str(self.backend.download_dir))
        self.dest_input.editingFinished.connect(self._on_dest_changed)
        btn_dest = QPushButton("Pasta...")
        btn_dest.clicked.connect(self._pick_dest)
        dest_row.addWidget(lbl_dest)
        dest_row.addWidget(self.dest_input, 1)
        dest_row.addWidget(btn_dest)
        rg.addLayout(dest_row)

        splitter.addWidget(left_col)
        splitter.addWidget(right_card)
        splitter.setSizes([520, 520])
        root.addWidget(splitter, 1)

        # Action footer
        foot = QFrame()
        foot.setProperty("card", True)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(12, 8, 12, 8)
        self.lbl_status = QLabel("Pronto para pesquisar.")
        self.lbl_status.setProperty("role", "muted")
        btn_view_q = QPushButton("Ver Fila")
        btn_view_q.clicked.connect(self._open_queue_dialog)
        self.btn_enqueue = QPushButton(f"+ Fila ({self.backend.download_queue.pending_count()})")
        self.btn_enqueue.setProperty("variant", "primary")
        self.btn_enqueue.clicked.connect(self._enqueue_selected)
        btn_run_q = QPushButton("Processar Fila")
        btn_run_q.setProperty("variant", "accent")
        btn_run_q.clicked.connect(self._process_queue)
        btn_dl_now = QPushButton("Baixar Agora")
        btn_dl_now.setProperty("variant", "success")
        btn_dl_now.clicked.connect(self._download_now)

        fl.addWidget(self.lbl_status, 1)
        fl.addWidget(btn_view_q)
        fl.addWidget(self.btn_enqueue)
        fl.addWidget(btn_run_q)
        fl.addWidget(btn_dl_now)
        root.addWidget(foot)

    def sync_download_dir(self, path_str: str) -> None:
        self.dest_input.setText(path_str)

    def update_queue_badge(self) -> None:
        self.btn_enqueue.setText(f"+ Fila ({self.backend.download_queue.pending_count()})")

    def set_status_text(self, text: str) -> None:
        self.lbl_status.setText(text)

    def ensure_initial_trending(self) -> None:
        if not self.trending_works:
            self.load_trending(apply_to_table=not self.catalog_works)

    def _set_trending_mode(self, mode: str) -> None:
        self.trending_mode = mode
        self.btn_tr_pop.setProperty("active", mode == "popular")
        self.btn_tr_rec.setProperty("active", mode == "recent")
        for b in (self.btn_tr_pop, self.btn_tr_rec):
            b.style().unpolish(b)
            b.style().polish(b)
        self.load_trending(apply_to_table=not self.query_input.text().strip())

    def _toggle_trending(self) -> None:
        vis = not self.trend_view.isVisible()
        self.trend_view.setVisible(vis)
        self.btn_toggle_tr.setText("Ocultar" if vis else "Mostrar")

    def load_trending(self, apply_to_table: bool = False, refresh: bool = False) -> None:
        source = self.source_combo.currentData()
        rating = self.rating_combo.currentData()
        mode = self.trending_mode
        cache_key = (source, rating, mode)

        def _fetch():
            now = time.time()
            cached = None if refresh else self.backend._popular_cache.get(cache_key)
            if cached and (now - cached[0]) < 300:
                return cached[1]
            if source == "mangalivre":
                res = MangaLivreProvider.get_popular(limit=20)
            else:
                ratings = None if rating == "Todas Faixas" else [rating.lower()]
                res = MangaDexProvider.get_popular(content_ratings=ratings, limit=20, mode=mode)
            self.backend._popular_cache[cache_key] = (now, res)
            return res

        worker = AsyncWorker(_fetch)
        worker.signals.finished.connect(lambda res: self._on_trending_loaded(res, apply_to_table))
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self.pool.start(worker)

    def _on_trending_loaded(self, works: list[dict[str, Any]], apply_to_table: bool) -> None:
        enriched = []
        for w in works:
            item = dict(w)
            item["_thumb_key"] = f"trend|{item.get('id', '')}|{item.get('cover_url', '')}"
            enriched.append(item)
        self.trending_works = enriched
        self.trend_model.set_works(enriched)
        if apply_to_table or not self.catalog_works:
            self.catalog_works = list(enriched)
            self._render_works_table()

    def _on_trending_clicked(self, work: dict[str, Any]) -> None:
        if not any(w["id"] == work["id"] for w in self.catalog_works):
            self.catalog_works = list(self.trending_works)
            self._render_works_table()
        self.load_work_chapters(work)

    def search_catalog(self) -> None:
        q = self.query_input.text().strip()
        if not q:
            self.toast_requested.emit("Digite o nome de um mangá ou cole uma URL.", True)
            return
        source = self.source_combo.currentData()
        rating = self.rating_combo.currentData()
        self.btn_search.setEnabled(False)
        self.lbl_status.setText(f"Buscando '{q}'...")

        def _search():
            if source == "mangalivre" or is_mangalivre_url(q):
                return MangaLivreProvider.search(q)
            ratings = None if rating == "Todas Faixas" else [rating.lower()]
            return MangaDexProvider.search(q, content_ratings=ratings)

        worker = AsyncWorker(_search)
        worker.signals.finished.connect(self._on_search_done)
        worker.signals.error.connect(self._on_search_err)
        self.pool.start(worker)

    def _on_search_done(self, results: list[dict[str, Any]]) -> None:
        self.btn_search.setEnabled(True)
        self.catalog_works = results or []
        self._render_works_table()

    def _on_search_err(self, err: str) -> None:
        self.btn_search.setEnabled(True)
        self.toast_requested.emit(err, True)

    def _render_works_table(self) -> None:
        only_orig = self.chk_only_orig.isChecked()
        self.visible_works = [w for w in self.catalog_works if w.get("is_original", True)] if only_orig else list(self.catalog_works)
        orig_count = sum(1 for w in self.catalog_works if w.get("is_original", True))
        self.lbl_catalog_count.setText(f"Resultados ({len(self.visible_works)} / {orig_count} originais)")
        self.lbl_status.setText(
            f"{len(self.visible_works)} obra(s) exibida(s). Clique para carregar capítulos."
            if self.visible_works
            else "Nenhum resultado encontrado."
        )

        self.works_table.setRowCount(len(self.visible_works))
        for r, w in enumerate(self.visible_works):
            is_orig = w.get("is_original", True)
            vals = [w.get("title", ""), w.get("work_type", "Original"), str(w.get("year", "-")), str(w.get("status", "-"))]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if not is_orig:
                    it.setForeground(QColor("#64748B"))
                self.works_table.setItem(r, c, it)
            if self.selected_work and self.selected_work.get("id") == w.get("id"):
                self.works_table.selectRow(r)

    def _on_work_row_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self.visible_works):
            self.load_work_chapters(self.visible_works[row])

    def load_work_chapters(self, work: dict[str, Any], select_latest: bool = False) -> None:
        self.selected_work = work
        self.selected_indices.clear()
        self.lbl_work_title.setText(work.get("title", "Obra"))
        self.lbl_work_desc.setText(f"[{work.get('work_type', 'Original')} · {work.get('rating', 'SAFE')}] {work.get('desc', '')}")
        self.lbl_lang_badge.setVisible(False)

        cov_url = work.get("cover_url", "")
        if cov_url:
            key = f"preview|{work.get('id', '')}|{cov_url}"
            self._preview_key = key
            pix = self.thumbs.request_remote(key, cov_url, work.get("id", ""), size=(120, 170))
            if pix:
                self.lbl_work_cover.setPixmap(pix.scaled(58, 82, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
            else:
                self.lbl_work_cover.setPixmap(QPixmap())
                self.lbl_work_cover.setText("...")
        else:
            self._preview_key = ""
            self.lbl_work_cover.setPixmap(QPixmap())
            self.lbl_work_cover.setText("CAPA")

        self.chaps_table.setRowCount(0)
        self.lbl_sel_chaps.setText("Carregando...")

        src = work.get("source") or ("mangalivre" if is_mangalivre_url(work.get("id", "")) else "mangadex")
        lang = self.lang_combo.currentData()
        title = work.get("title", "")

        def _load():
            if src == "mangalivre":
                chaps, used_lang, is_fb = MangaLivreProvider.get_chapters(work["id"])
            else:
                chaps, used_lang, is_fb = MangaDexProvider.get_chapters_smart(work["id"], primary_lang=lang)
            lu = (used_lang or "pt-br").upper()
            for ch in chaps:
                ch["local"] = bool(title and self.backend.chapter_exists_locally(title, ch["chapter"], lu))
            return chaps, used_lang, is_fb

        worker = AsyncWorker(_load)
        worker.signals.finished.connect(lambda res: self._on_chapters_loaded(res, select_latest))
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self.pool.start(worker)

    def _on_chapters_loaded(self, res: tuple[list[dict], str, bool], select_latest: bool) -> None:
        chaps, used_lang, is_fb = res
        self.chapters = chaps
        self.used_lang = used_lang or "pt-br"
        self.selected_indices.clear()
        if select_latest and chaps:
            self.selected_indices.add(len(chaps) - 1)

        self.lbl_lang_badge.setText(f"{self.used_lang.upper()} (Fallback)" if is_fb else self.used_lang.upper())
        self.lbl_lang_badge.setStyleSheet(
            "background:#F59E0B; color:#0B0D10; border-radius:4px; padding:2px 6px; font-size:10px; font-weight:700;"
            if is_fb
            else "background:#059669; color:#fff; border-radius:4px; padding:2px 6px; font-size:10px; font-weight:700;"
        )
        self.lbl_lang_badge.setVisible(True)
        self._render_chapters_table()

    def _render_chapters_table(self) -> None:
        self.chaps_table.setRowCount(len(self.chapters))
        for i, ch in enumerate(self.chapters):
            chk_item = QTableWidgetItem("☑" if i in self.selected_indices else "☐")
            chk_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if i in self.selected_indices:
                chk_item.setForeground(QColor("#22D3EE"))
            self.chaps_table.setItem(i, 0, chk_item)
            self.chaps_table.setItem(i, 1, QTableWidgetItem(f"Cap. {ch['chapter']}"))
            self.chaps_table.setItem(i, 2, QTableWidgetItem(str(ch.get("volume", "-"))))
            self.chaps_table.setItem(i, 3, QTableWidgetItem((ch.get("lang") or self.used_lang).upper()))
            loc = QTableWidgetItem("Baixado" if ch.get("local") else "-")
            if ch.get("local"):
                loc.setForeground(QColor("#34D399"))
            self.chaps_table.setItem(i, 4, loc)
        self.lbl_sel_chaps.setText(f"{len(self.selected_indices)} selecionados")

    def _toggle_chap_row(self, row: int, _col: int) -> None:
        if row in self.selected_indices:
            self.selected_indices.remove(row)
        else:
            self.selected_indices.add(row)
        item = self.chaps_table.item(row, 0)
        if item:
            sel = row in self.selected_indices
            item.setText("☑" if sel else "☐")
            item.setForeground(QColor("#22D3EE") if sel else QColor("#F8FAFC"))
        self.lbl_sel_chaps.setText(f"{len(self.selected_indices)} selecionados")

    def _select_all_chaps(self) -> None:
        self.selected_indices = set(range(len(self.chapters)))
        self._render_chapters_table()

    def _clear_chap_selection(self) -> None:
        self.selected_indices.clear()
        self._render_chapters_table()

    def _filter_chap_range(self) -> None:
        raw = self.range_input.text().strip()
        if not raw:
            return
        targets: set[float] = set()
        ranges: list[tuple[float, float]] = []
        for part in raw.split(","):
            part = part.strip()
            if "-" in part:
                a, b = part.split("-", 1)
                try:
                    ranges.append((float(a), float(b)))
                except ValueError:
                    pass
            else:
                try:
                    targets.add(float(part))
                except ValueError:
                    pass
        self.selected_indices.clear()
        for i, ch in enumerate(self.chapters):
            try:
                num = float(ch["chapter"])
            except ValueError:
                continue
            if num in targets or any(lo <= num <= hi for lo, hi in ranges):
                self.selected_indices.add(i)
        self._render_chapters_table()

    def _pick_dest(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Selecionar Pasta de Destino", self.dest_input.text())
        if chosen:
            self.dest_input.setText(chosen)
            self._on_dest_changed()

    def _on_dest_changed(self) -> None:
        raw = self.dest_input.text().strip()
        if raw and raw != str(self.backend.download_dir):
            self.backend.download_dir = save_download_dir(Path(raw))
            self.download_dir_changed.emit(str(self.backend.download_dir))

    def _selected_chaps_list(self) -> list[dict]:
        return [self.chapters[i] for i in sorted(self.selected_indices) if 0 <= i < len(self.chapters)]

    def _enqueue_selected(self) -> None:
        if not self.selected_work:
            self.toast_requested.emit("Selecione uma obra primeiro.", True)
            return
        chaps = self._selected_chaps_list()
        if not chaps:
            self.toast_requested.emit("Selecione pelo menos um capítulo.", True)
            return
        dest_root = Path(self.dest_input.text().strip() or self.backend.download_dir)
        work = dict(self.selected_work)
        src = work.get("source") or ("mangalivre" if is_mangalivre_url(work.get("id", "")) else "mangadex")
        worker = AsyncWorker(
            save_work_cover,
            dest_root / clean_filename(work["title"]),
            cover_url=work.get("cover_url", ""),
            manga_id=work["id"] if src == "mangadex" else "",
            extra_headers=MANGALIVRE_HEADERS if src == "mangalivre" else None,
            overwrite_from_search=True,
        )
        self.pool.start(worker)
        added = self.backend.download_queue.enqueue_mangadex_chapters(
            manga_title=self.selected_work["title"],
            manga_id=self.selected_work["id"],
            chapters=chaps,
            lang=self.used_lang.upper(),
            source=src,
            dest_dir=str(dest_root),
            auto_upscale=self.chk_upscale.isChecked(),
            auto_cbz=self.chk_cbz.isChecked(),
            auto_cbz_dupla=self.chk_cbz2.isChecked(),
            auto_pdf=self.chk_pdf.isChecked(),
            delete_original=self.chk_del_orig.isChecked(),
            skip_existing=self.chk_skip.isChecked(),
        )
        self.update_queue_badge()
        self.toast_requested.emit(f"{added} capítulo(s) adicionado(s) à fila!", False)

    def _download_now(self) -> None:
        if self.backend.task_state["running"]:
            self.toast_requested.emit("Já existe uma tarefa em andamento.", True)
            return
        if not self.selected_work:
            self.toast_requested.emit("Selecione uma obra primeiro.", True)
            return
        chaps = self._selected_chaps_list()
        if not chaps:
            self.toast_requested.emit("Selecione pelo menos um capítulo.", True)
            return
        dest_root = Path(self.dest_input.text().strip() or self.backend.download_dir)
        self.backend.download_dir = save_download_dir(dest_root)
        src = self.selected_work.get("source") or ("mangalivre" if is_mangalivre_url(self.selected_work.get("id", "")) else "mangadex")
        self.backend.start_chapters_download(
            chapters=chaps,
            m_title=self.selected_work["title"],
            m_id=self.selected_work["id"],
            m_cover=self.selected_work.get("cover_url", ""),
            source=src,
            lang_upper=self.used_lang.upper(),
            dest_root=dest_root,
            skip_existing=self.chk_skip.isChecked(),
            auto_upscale=self.chk_upscale.isChecked(),
            auto_cbz=self.chk_cbz.isChecked(),
            auto_cbz_dupla=self.chk_cbz2.isChecked(),
            auto_pdf=self.chk_pdf.isChecked(),
            delete_original=self.chk_del_orig.isChecked(),
        )
        self.toast_requested.emit(f"Download iniciado ({len(chaps)} capítulos)!", False)

    def _process_queue(self) -> None:
        if self.backend.task_state["running"]:
            self.toast_requested.emit("Já existe uma tarefa em andamento.", True)
            return
        n = self.backend.start_queue_processing()
        if n == 0:
            self.toast_requested.emit("A fila está vazia.", False)
        else:
            self.toast_requested.emit(f"Processando {n} item(ns) da fila...", False)

    def _open_queue_dialog(self) -> None:
        dlg = QueueDialog(self.backend, self)
        dlg.run_requested.connect(self._process_queue)
        dlg.exec()
        self.update_queue_badge()

    def _favorite_current(self) -> None:
        if not self.selected_work:
            self.toast_requested.emit("Selecione uma obra primeiro.", True)
            return
        favs = _load_favorites()
        m_id = self.selected_work["id"]
        src = self.selected_work.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
        last_ch = self.chapters[-1]["chapter"] if self.chapters else "?"
        favs[m_id] = {
            "title": self.selected_work["title"],
            "last_known_chapter": last_ch,
            "prev_known_chapter": last_ch,
            "source": src,
            "cover_url": self.selected_work.get("cover_url", ""),
            "has_new": False,
            "saved_at": time.strftime("%d/%m/%Y %H:%M"),
        }
        _save_favorites(favs)
        self.toast_requested.emit(f"'{self.selected_work['title']}' favoritado!", False)

    def _on_thumb_loaded(self, key: str, pix: QPixmap) -> None:
        self.trend_model.notify_key(key)
        if getattr(self, "_preview_key", "") == key:
            self.lbl_work_cover.setPixmap(
                pix.scaled(58, 82, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            )
