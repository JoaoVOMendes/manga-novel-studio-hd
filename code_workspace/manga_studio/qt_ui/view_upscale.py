"""AI Vulkan Upscaler (Waifu2x / Real-CUGAN / Real-ESRGAN) and CBZ/PDF converter view."""

import os
from pathlib import Path
import threading
from typing import Any

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from manga_studio.config import IMAGE_EXTS
from manga_studio.core.exporter import export_to_cbz, export_to_pdf, natural_sort_key
from manga_studio.core.organizer import HD_SUFFIX, READER_EXPORT_DIR, TEMP_SUFFIXES
from manga_studio.qt_ui.theme import AsyncWorker
from manga_studio.web_server import StudioBackend

_SKIP_DIR_NAMES = {READER_EXPORT_DIR, "_temp_stitched_cbz"}


def discover_upscale_targets(root_path: Path) -> list[dict[str, Any]]:
    """Discover remasterable chapter folders recursively while ignoring cover.* and HD/temp folders."""
    root = Path(root_path)
    if not root.is_dir():
        return []

    found: list[dict[str, Any]] = []

    def _walk(cur: Path, depth: int) -> None:
        img_count = 0
        subdirs: list[Path] = []
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    name = entry.name
                    if entry.is_file(follow_symlinks=False):
                        stem, ext = os.path.splitext(name)
                        if ext.lower() in IMAGE_EXTS and stem.lower() != "cover":
                            img_count += 1
                    elif entry.is_dir(follow_symlinks=False):
                        if (
                            name not in _SKIP_DIR_NAMES
                            and not name.endswith(HD_SUFFIX)
                            and not any(name.endswith(s) for s in TEMP_SUFFIXES)
                        ):
                            subdirs.append(Path(entry.path))
        except OSError:
            return

        if img_count > 0:
            try:
                rel = cur.relative_to(root)
                work = rel.parts[0] if len(rel.parts) > 1 else (root.name if cur == root else cur.parent.name)
            except ValueError:
                work = cur.parent.name
            hd_dir = cur.parent / f"{cur.name}{HD_SUFFIX}"
            found.append({
                "path": cur,
                "work": work,
                "name": cur.name,
                "pages": img_count,
                "already_hd": hd_dir.is_dir(),
                "checked": False,
            })
            return

        if depth < 4:
            for sub in subdirs:
                _walk(sub, depth + 1)

    _walk(root, 0)
    found.sort(key=lambda t: (t["work"].lower(), natural_sort_key(t["name"])))
    return found


class UpscaleView(QWidget):
    toast_requested = Signal(str, bool)

    def __init__(self, backend: StudioBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.pool = QThreadPool.globalInstance()
        self._last_log_len = 0
        self._targets: list[dict[str, Any]] = []
        self._scan_seq = 0
        self._has_scanned = False
        self._build_ui()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._has_scanned:
            self._has_scanned = True
            self.scan_targets()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        h1 = QLabel("Remasterizador IA & Conversor")
        h1.setProperty("role", "h1")
        sub = QLabel("Super-resolução Vulkan na GPU com seleção múltipla de capítulos/obras e empacotamento CBZ/PDF.")
        sub.setProperty("role", "subtitle")
        root.addWidget(h1)
        root.addWidget(sub)

        # Target path bar
        tbar = QFrame()
        tbar.setProperty("card", True)
        tl = QHBoxLayout(tbar)
        tl.setContentsMargins(12, 8, 12, 8)
        lbl = QLabel("Pasta Alvo")
        lbl.setProperty("role", "muted")
        self.path_input = QLineEdit(str(self.backend.download_dir))
        self.path_input.setPlaceholderText("Selecione a pasta raiz, obra ou capítulo...")
        self.path_input.returnPressed.connect(self.scan_targets)
        btn_scan = QPushButton("Carregar Capítulos")
        btn_scan.setProperty("variant", "cyan")
        btn_scan.clicked.connect(self.scan_targets)
        btn_pick = QPushButton("Procurar...")
        btn_pick.clicked.connect(self._pick_target)
        tl.addWidget(lbl)
        tl.addWidget(self.path_input, 1)
        tl.addWidget(btn_scan)
        tl.addWidget(btn_pick)
        root.addWidget(tbar)

        # Two cards side by side
        mid = QHBoxLayout()
        mid.setSpacing(12)

        c_ai = QFrame()
        c_ai.setProperty("card", True)
        al = QVBoxLayout(c_ai)
        al.setContentsMargins(12, 10, 12, 10)
        al.setSpacing(8)
        at = QLabel("Motor de IA (Vulkan)")
        at.setProperty("role", "cyan")
        al.addWidget(at)

        form = QFormLayout()
        form.setSpacing(8)
        self.engine_combo = QComboBox()
        self.engine_combo.addItems([
            "Waifu2x CUNet (Traços Mangá)",
            "Real-CUGAN (Preserva Retículas / Traços)",
            "Real-ESRGAN Anime (Nítido / Webtoon)",
            "Waifu2x AnimeStyle",
        ])
        self.scale_combo = QComboBox()
        self.scale_combo.addItem("2x (Recomendado)", "2")
        self.scale_combo.addItem("4x (Ultra HD)", "4")
        self.scale_combo.addItem("1x (Apenas Limpeza/Denoise)", "1")

        self.denoise_combo = QComboBox()
        self.denoise_combo.addItem("1 (Suave - Preserva Retículas)", "1")
        self.denoise_combo.addItem("2 (Médio)", "2")
        self.denoise_combo.addItem("3 (Forte)", "3")
        self.denoise_combo.addItem("0 (Desativado)", "0")

        form.addRow("Modelo", self.engine_combo)
        form.addRow("Escala", self.scale_combo)
        form.addRow("Denoise", self.denoise_combo)
        al.addLayout(form)

        c_out = QFrame()
        c_out.setProperty("card", True)
        ol = QVBoxLayout(c_out)
        ol.setContentsMargins(12, 10, 12, 10)
        ol.setSpacing(8)
        ot = QLabel("Saída & Pré-processamento")
        ot.setStyleSheet("color:#F59E0B; font-size:13px; font-weight:700;")
        ol.addWidget(ot)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.chk_cbz = QCheckBox("CBZ Normal")
        self.chk_cbz2 = QCheckBox("CBZ 2 Páginas")
        self.chk_cbz2.setChecked(True)
        self.chk_pdf = QCheckBox("Gerar PDF")
        self.chk_slice = QCheckBox("Fatiar Webtoon")
        self.chk_slice.setChecked(True)
        self.chk_crop = QCheckBox("Auto-Crop Bordas")
        self.chk_split = QCheckBox("Dividir Páginas")
        self.chk_eink = QCheckBox("Otimizar E-Ink")
        self.chk_del_orig = QCheckBox("Apagar Original pós-HD")
        self.chk_del_orig.setStyleSheet("QCheckBox { color: #F87171; }")

        checks = [
            self.chk_cbz, self.chk_cbz2, self.chk_pdf, self.chk_slice,
            self.chk_crop, self.chk_split, self.chk_eink, self.chk_del_orig,
        ]
        for idx, chk in enumerate(checks):
            grid.addWidget(chk, idx // 2, idx % 2)
        ol.addLayout(grid)

        mid.addWidget(c_ai, 1)
        mid.addWidget(c_out, 1)
        root.addLayout(mid)

        # Batch selector + Render log splitter
        split = QSplitter(Qt.Orientation.Horizontal)

        queue_card = QFrame()
        queue_card.setProperty("card", True)
        ql = QVBoxLayout(queue_card)
        ql.setContentsMargins(12, 10, 12, 10)
        ql.setSpacing(8)

        qhdr = QHBoxLayout()
        qt = QLabel("Capítulos em Lote")
        qt.setProperty("role", "section")
        self.lbl_selected = QLabel("0 selecionado(s)")
        self.lbl_selected.setProperty("role", "cyan")
        qhdr.addWidget(qt, 1)
        qhdr.addWidget(self.lbl_selected)
        ql.addLayout(qhdr)

        qtools = QHBoxLayout()
        qtools.setSpacing(6)
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filtrar obra ou capítulo...")
        self.filter_input.textChanged.connect(self._render_target_list)
        btn_all = QPushButton("Visíveis")
        btn_all.setToolTip("Marcar todos os capítulos filtrados")
        btn_all.clicked.connect(lambda: self._mark_visible("all"))
        btn_pending = QPushButton("Sem HD")
        btn_pending.setToolTip("Marcar capítulos filtrados que ainda não têm versão HD")
        btn_pending.clicked.connect(lambda: self._mark_visible("pending"))
        btn_none = QPushButton("Limpar")
        btn_none.setToolTip("Desmarcar capítulos filtrados")
        btn_none.clicked.connect(lambda: self._mark_visible("none"))
        qtools.addWidget(self.filter_input, 1)
        qtools.addWidget(btn_all)
        qtools.addWidget(btn_pending)
        qtools.addWidget(btn_none)
        ql.addLayout(qtools)

        self.target_list = QListWidget()
        self.target_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.target_list.itemChanged.connect(self._on_target_item_changed)
        ql.addWidget(self.target_list, 1)

        log_card = QFrame()
        log_card.setProperty("card", True)
        ll = QVBoxLayout(log_card)
        ll.setContentsMargins(12, 10, 12, 10)
        lt = QLabel("Log de Renderização")
        lt.setProperty("role", "section")
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        ll.addWidget(lt)
        ll.addWidget(self.console, 1)

        split.addWidget(queue_card)
        split.addWidget(log_card)
        split.setSizes([520, 520])
        root.addWidget(split, 1)

        # Footer
        foot = QFrame()
        foot.setProperty("card", True)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(12, 8, 12, 8)
        self.lbl_status = QLabel("Aguardando comando.")
        self.lbl_status.setProperty("role", "muted")
        self.btn_conv = QPushButton("Apenas CBZ / PDF")
        self.btn_conv.setProperty("variant", "accent")
        self.btn_conv.clicked.connect(lambda: self._start_upscale(convert_only=True))
        self.btn_run = QPushButton("Remasterizar HD")
        self.btn_run.setProperty("variant", "success")
        self.btn_run.clicked.connect(lambda: self._start_upscale(convert_only=False))
        fl.addWidget(self.lbl_status, 1)
        fl.addWidget(self.btn_conv)
        fl.addWidget(self.btn_run)
        root.addWidget(foot)

    def set_target_path(self, path_str: str) -> None:
        self.path_input.setText(path_str)
        self._has_scanned = True
        self.scan_targets()

    def sync_download_dir(self, path_str: str) -> None:
        if not self.path_input.text().strip():
            self.path_input.setText(path_str)

    def set_status_text(self, text: str) -> None:
        self.lbl_status.setText(text)

    def sync_logs(self, logs: list[str]) -> None:
        if len(logs) != self._last_log_len:
            self._last_log_len = len(logs)
            self.console.setPlainText("\n".join(logs))
            sb = self.console.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _pick_target(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Selecionar Pasta Alvo", self.path_input.text())
        if chosen:
            self.set_target_path(chosen)

    def scan_targets(self) -> None:
        """Scan target directory asynchronously for selectable chapter folders."""
        root_str = self.path_input.text().strip()
        self._scan_seq += 1
        seq = self._scan_seq
        if not root_str or not Path(root_str).is_dir():
            self._targets = []
            self._render_target_list()
            return
        self.lbl_selected.setText("Escaneando...")
        worker = AsyncWorker(discover_upscale_targets, Path(root_str))
        worker.signals.finished.connect(lambda res, s=seq: self._on_targets_scanned(s, res))
        worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
        self.pool.start(worker)

    def _on_targets_scanned(self, seq: int, targets: list[dict[str, Any]]) -> None:
        if seq != self._scan_seq:
            return
        distinct_works = {t["work"] for t in targets}
        if len(distinct_works) <= 1 and targets:
            has_pending = any(not t["already_hd"] for t in targets)
            for t in targets:
                t["checked"] = (not t["already_hd"]) if has_pending else True
        self._targets = targets
        self._render_target_list()

    def _matches_filter(self, target: dict[str, Any], q: str) -> bool:
        if not q:
            return True
        return q in target["work"].lower() or q in target["name"].lower()

    def _render_target_list(self) -> None:
        q = self.filter_input.text().strip().lower()
        self.target_list.blockSignals(True)
        self.target_list.setUpdatesEnabled(False)
        try:
            self.target_list.clear()
            for idx, t in enumerate(self._targets):
                if not self._matches_filter(t, q):
                    continue
                hd_tag = " [HD]" if t["already_hd"] else ""
                label = f"{t['work']}  ›  {t['name']}  ({t['pages']} pág){hd_tag}"
                it = QListWidgetItem(label)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if t["checked"] else Qt.CheckState.Unchecked)
                it.setData(Qt.ItemDataRole.UserRole, idx)
                it.setToolTip(str(t["path"]))
                self.target_list.addItem(it)
        finally:
            self.target_list.setUpdatesEnabled(True)
            self.target_list.blockSignals(False)
        self._update_selected_counts()

    def _on_target_item_changed(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int) and 0 <= idx < len(self._targets):
            self._targets[idx]["checked"] = item.checkState() == Qt.CheckState.Checked
            self._update_selected_counts()

    def _mark_visible(self, mode: str) -> None:
        q = self.filter_input.text().strip().lower()
        for t in self._targets:
            if not self._matches_filter(t, q):
                continue
            if mode == "all":
                t["checked"] = True
            elif mode == "pending":
                t["checked"] = not t["already_hd"]
            else:
                t["checked"] = False
        self._render_target_list()

    def _update_selected_counts(self) -> None:
        total = len(self._targets)
        sel = sum(1 for t in self._targets if t["checked"])
        self.lbl_selected.setText(f"{sel} / {total} selecionado(s)")
        suffix = f" ({sel})" if sel > 0 else ""
        self.btn_run.setText(f"Remasterizar HD{suffix}")
        self.btn_conv.setText(f"Apenas CBZ / PDF{suffix}")

    def _resolve_target_folders(self) -> list[Path]:
        if self._targets:
            return [Path(t["path"]) for t in self._targets if t["checked"]]
        target = Path(self.path_input.text().strip())
        return [Path(t["path"]) for t in discover_upscale_targets(target)]

    def _start_upscale(self, convert_only: bool) -> None:
        if self.backend.task_state["running"]:
            self.toast_requested.emit("Já existe uma tarefa em andamento.", True)
            return
        folders = self._resolve_target_folders()
        if not folders:
            msg = (
                "Marque pelo menos um capítulo na lista ao lado."
                if self._targets
                else "Nenhuma imagem encontrada nesta pasta."
            )
            self.toast_requested.emit(msg, True)
            return

        cbz = self.chk_cbz.isChecked()
        cbz2 = self.chk_cbz2.isChecked()
        pdf = self.chk_pdf.isChecked()

        if convert_only:
            def _conv():
                for f in folders:
                    if cbz or cbz2:
                        p = export_to_cbz(f, two_pages=cbz2, stitch_pages=cbz2)
                        if p:
                            self.backend.append_log("upscale_logs", f" -> CBZ: {p.name}")
                    if pdf:
                        p = export_to_pdf(f)
                        if p:
                            self.backend.append_log("upscale_logs", f" -> PDF: {p.name}")
                return len(folders)

            worker = AsyncWorker(_conv)
            worker.signals.finished.connect(lambda n: self.toast_requested.emit(f"Conversão concluída ({n} pasta(s))!", False))
            worker.signals.error.connect(lambda err: self.toast_requested.emit(err, True))
            self.pool.start(worker)
            return

        threading.Thread(
            target=self.backend.run_upscale_batch,
            args=(
                folders,
                self.engine_combo.currentText(),
                self.scale_combo.currentData(),
                self.denoise_combo.currentData(),
                self.chk_crop.isChecked(),
                self.chk_split.isChecked(),
                self.chk_slice.isChecked(),
                self.chk_eink.isChecked(),
                (cbz or cbz2),
                pdf,
                cbz2,
                self.chk_del_orig.isChecked(),
            ),
            daemon=True,
        ).start()
        self.toast_requested.emit(f"Remasterização IA iniciada ({len(folders)} capítulo(s))!", False)
