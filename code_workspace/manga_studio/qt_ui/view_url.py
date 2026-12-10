"""Online sources launcher and direct URL download (MangaLivre + Gallery-DL) view."""

from pathlib import Path
import webbrowser

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from manga_studio.config import load_online_sources, save_download_dir, save_online_sources
from manga_studio.web_server import StudioBackend


class AddSourceDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Adicionar Fonte Online")
        self.setMinimumWidth(400)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        for lbl_txt, attr, ph in (
            ("Nome da Fonte", "name_input", "Ex: Meu Site PT-BR"),
            ("URL Principal", "url_input", "https://exemplo.com"),
            ("Template de Busca (opcional, use {q})", "tpl_input", "https://exemplo.com/search?q={q}"),
        ):
            lbl = QLabel(lbl_txt)
            lbl.setProperty("role", "muted")
            edit = QLineEdit()
            edit.setPlaceholderText(ph)
            setattr(self, attr, edit)
            lay.addWidget(lbl)
            lay.addWidget(edit)

        foot = QHBoxLayout()
        foot.addStretch(1)
        b_cancel = QPushButton("Cancelar")
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Salvar Fonte")
        b_ok.setProperty("variant", "success")
        b_ok.clicked.connect(self.accept)
        foot.addWidget(b_cancel)
        foot.addWidget(b_ok)
        lay.addLayout(foot)


class UrlView(QWidget):
    download_dir_changed = Signal(str)
    toast_requested = Signal(str, bool)

    def __init__(self, backend: StudioBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self._last_log_len = 0
        self._build_ui()
        self._render_sources()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        h1 = QLabel("Fontes Online & Link Direto")
        h1.setProperty("role", "h1")
        sub = QLabel("Abra sites rapidamente ou baixe capítulos via MangaLivre e Gallery-DL (+300 sites).")
        sub.setProperty("role", "subtitle")
        root.addWidget(h1)
        root.addWidget(sub)

        # Sources card
        src_card = QFrame()
        src_card.setProperty("card", True)
        sl = QVBoxLayout(src_card)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(8)
        sh = QHBoxLayout()
        st = QLabel("Fontes Configuradas")
        st.setProperty("role", "section")
        btn_add = QPushButton("+ Adicionar Fonte")
        btn_add.setProperty("variant", "primary")
        btn_add.clicked.connect(self._add_source)
        sh.addWidget(st, 1)
        sh.addWidget(btn_add)
        sl.addLayout(sh)

        self.pills_container = QWidget()
        self.pills_layout = QHBoxLayout(self.pills_container)
        self.pills_layout.setContentsMargins(0, 0, 0, 0)
        self.pills_layout.setSpacing(6)
        sl.addWidget(self.pills_container)
        root.addWidget(src_card)

        # Direct download card
        dl_card = QFrame()
        dl_card.setProperty("card", True)
        dl = QVBoxLayout(dl_card)
        dl.setContentsMargins(12, 10, 12, 10)
        dl.setSpacing(8)

        row1 = QHBoxLayout()
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Cole a URL da obra ou capítulo (MangaLivre, MangaDex, etc.)...")
        self.url_input.returnPressed.connect(self._start_download)
        btn_dl = QPushButton("Baixar Link")
        btn_dl.setProperty("variant", "success")
        btn_dl.clicked.connect(self._start_download)
        row1.addWidget(self.url_input, 1)
        row1.addWidget(btn_dl)
        dl.addLayout(row1)

        opts = QHBoxLayout()
        opts.setSpacing(12)
        self.chk_upscale = QCheckBox("Upscale HD")
        self.chk_cbz = QCheckBox("Gerar CBZ")
        self.chk_cbz2 = QCheckBox("CBZ Duas Páginas")
        self.chk_pdf = QCheckBox("Gerar PDF")
        for c in (self.chk_upscale, self.chk_cbz, self.chk_cbz2, self.chk_pdf):
            opts.addWidget(c)
        opts.addStretch(1)
        dl.addLayout(opts)

        dest_row = QHBoxLayout()
        lbl_d = QLabel("Destino")
        lbl_d.setProperty("role", "muted")
        self.dest_input = QLineEdit(str(self.backend.download_dir))
        self.dest_input.editingFinished.connect(self._on_dest_changed)
        btn_dest = QPushButton("Pasta...")
        btn_dest.clicked.connect(self._pick_dest)
        dest_row.addWidget(lbl_d)
        dest_row.addWidget(self.dest_input, 1)
        dest_row.addWidget(btn_dest)
        dl.addLayout(dest_row)
        root.addWidget(dl_card)

        # Console card
        log_card = QFrame()
        log_card.setProperty("card", True)
        ll = QVBoxLayout(log_card)
        ll.setContentsMargins(12, 10, 12, 10)
        ll.setSpacing(6)
        lt = QLabel("Console de Download")
        lt.setProperty("role", "section")
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        ll.addWidget(lt)
        ll.addWidget(self.console, 1)
        root.addWidget(log_card, 1)

    def sync_download_dir(self, path_str: str) -> None:
        self.dest_input.setText(path_str)

    def sync_logs(self, logs: list[str]) -> None:
        if len(logs) != self._last_log_len:
            self._last_log_len = len(logs)
            self.console.setPlainText("\n".join(logs))
            sb = self.console.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _render_sources(self) -> None:
        while self.pills_layout.count():
            child = self.pills_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        sources = load_online_sources()
        for idx, s in enumerate(sources):
            wrap = QFrame()
            wrap.setStyleSheet("QFrame { background:#1E2533; border:1px solid #273142; border-radius:6px; }")
            hl = QHBoxLayout(wrap)
            hl.setContentsMargins(2, 2, 2, 2)
            hl.setSpacing(0)
            b_open = QPushButton(s.get("name", "Fonte"))
            b_open.setStyleSheet("QPushButton { background:transparent; border:none; padding:4px 8px; font-size:11px; } QPushButton:hover { background:#273142; }")
            b_open.clicked.connect(lambda _=False, u=s.get("url", ""): webbrowser.open(u) if u else None)
            b_del = QPushButton("×")
            b_del.setFixedWidth(22)
            b_del.setStyleSheet("QPushButton { background:transparent; border:none; color:#94A3B8; padding:2px; } QPushButton:hover { background:#DC2626; color:#fff; }")
            b_del.clicked.connect(lambda _=False, i=idx: self._remove_source(i))
            hl.addWidget(b_open)
            hl.addWidget(b_del)
            self.pills_layout.addWidget(wrap)
        self.pills_layout.addStretch(1)

    def _add_source(self) -> None:
        dlg = AddSourceDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name = dlg.name_input.text().strip()
        url = dlg.url_input.text().strip()
        tpl = dlg.tpl_input.text().strip() or url
        if not name or not url:
            self.toast_requested.emit("Preencha o nome e a URL da fonte.", True)
            return
        sources = load_online_sources()
        sources.append({"name": name, "url": url, "search_tpl": tpl})
        save_online_sources(sources)
        self._render_sources()
        self.toast_requested.emit(f"Fonte '{name}' adicionada!", False)

    def _remove_source(self, idx: int) -> None:
        sources = load_online_sources()
        if 0 <= idx < len(sources):
            sources.pop(idx)
            save_online_sources(sources)
            self._render_sources()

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

    def _start_download(self) -> None:
        if self.backend.task_state["running"]:
            self.toast_requested.emit("Já existe uma tarefa em andamento.", True)
            return
        url = self.url_input.text().strip()
        if not url:
            self.toast_requested.emit("Cole uma URL para baixar.", True)
            return
        dest_root = Path(self.dest_input.text().strip() or self.backend.download_dir)
        self.backend.start_url_download(
            raw_url=url,
            dest_root=dest_root,
            auto_upscale=self.chk_upscale.isChecked(),
            auto_cbz=self.chk_cbz.isChecked(),
            auto_cbz_dupla=self.chk_cbz2.isChecked(),
            auto_pdf=self.chk_pdf.isChecked(),
        )
        self.toast_requested.emit("Download direto iniciado!", False)
