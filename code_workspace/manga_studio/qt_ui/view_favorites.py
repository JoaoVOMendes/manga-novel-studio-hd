"""Favorites & New Chapter Monitoring view with parallel check and one-click Download New."""

import concurrent.futures
from typing import Any

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from manga_studio.providers.mangadex import MangaDexProvider
from manga_studio.providers.mangalivre import MangaLivreProvider, is_mangalivre_url
from manga_studio.qt_ui.theme import AsyncWorker
from manga_studio.web_server import StudioBackend, _load_favorites, _parse_chap_num, _save_favorites


class FavoritesView(QWidget):
    open_in_catalog = Signal(dict, bool)  # (work_obj, select_latest)
    toast_requested = Signal(str, bool)

    def __init__(self, backend: StudioBackend, parent=None):
        super().__init__(parent)
        self.backend = backend
        self.pool = QThreadPool.globalInstance()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        tbox.setSpacing(2)
        h1 = QLabel("Favoritos & Monitoramento")
        h1.setProperty("role", "h1")
        sub = QLabel("Acompanhe obras do MangaDex e MangaLivre e baixe lançamentos com um clique.")
        sub.setProperty("role", "subtitle")
        tbox.addWidget(h1)
        tbox.addWidget(sub)
        hdr.addLayout(tbox, 1)

        self.btn_check = QPushButton("Verificar Novos Capítulos")
        self.btn_check.setProperty("variant", "success")
        self.btn_check.clicked.connect(self._check_updates)
        hdr.addWidget(self.btn_check)
        root.addLayout(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.list_widget = QWidget()
        self.list_layout = QVBoxLayout(self.list_widget)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(8)
        self.list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.list_widget)
        root.addWidget(scroll, 1)

    def reload(self) -> None:
        self._render_favorites(_load_favorites())

    def _render_favorites(self, favs: dict[str, dict[str, Any]]) -> None:
        while self.list_layout.count():
            child = self.list_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        if not favs:
            empty = QLabel("Nenhuma obra favoritada. Pesquise no Catálogo e clique em ★ Favoritar.")
            empty.setProperty("role", "muted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(120)
            self.list_layout.addWidget(empty)
            return

        for m_id, info in favs.items():
            src = info.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
            badge_txt = "ML" if src == "mangalivre" else "MD"

            card = QFrame()
            card.setProperty("card", True)
            hl = QHBoxLayout(card)
            hl.setContentsMargins(12, 10, 12, 10)
            hl.setSpacing(10)

            tag = QLabel(badge_txt)
            tag.setStyleSheet("background:#1E2533; color:#22D3EE; padding:2px 6px; border-radius:4px; font-size:10px; font-weight:700;")
            title = QLabel(info.get("title", "Obra"))
            title.setProperty("role", "section")
            cap = QLabel(f"Último Cap: {info.get('last_known_chapter', '?')}")
            cap.setProperty("role", "muted")

            hl.addWidget(tag)
            hl.addWidget(title)
            hl.addWidget(cap)
            if info.get("has_new"):
                nb = QLabel("NOVO")
                nb.setStyleSheet("background:#059669; color:#fff; padding:2px 7px; border-radius:4px; font-size:10px; font-weight:700;")
                hl.addWidget(nb)
            hl.addStretch(1)

            work_obj = {
                "id": m_id,
                "title": info.get("title", "Obra"),
                "source": src,
                "cover_url": info.get("cover_url", ""),
                "work_type": "Original",
                "rating": "MANGALIVRE" if src == "mangalivre" else "SAFE",
                "desc": "",
            }

            b_dl = QPushButton("Baixar Novos")
            if info.get("has_new"):
                b_dl.setProperty("variant", "success")
            b_open = QPushButton("Abrir Catálogo")
            b_open.setProperty("variant", "primary")
            b_lat = QPushButton("Último Cap")
            b_lat.setProperty("variant", "success")
            b_del = QPushButton("Remover")
            b_del.setProperty("variant", "danger")

            b_dl.clicked.connect(lambda _=False, mid=m_id, btn=b_dl: self._download_new(mid, btn))
            b_open.clicked.connect(lambda _=False, w=work_obj: self.open_in_catalog.emit(w, False))
            b_lat.clicked.connect(lambda _=False, w=work_obj: self.open_in_catalog.emit(w, True))
            b_del.clicked.connect(lambda _=False, mid=m_id: self._remove_fav(mid))

            for b in (b_dl, b_open, b_lat, b_del):
                hl.addWidget(b)
            self.list_layout.addWidget(card)

    def _remove_fav(self, m_id: str) -> None:
        favs = _load_favorites()
        favs.pop(m_id, None)
        _save_favorites(favs)
        self._render_favorites(favs)

    def _check_updates(self) -> None:
        self.btn_check.setEnabled(False)
        self.btn_check.setText("Verificando...")

        def _run():
            favs = _load_favorites()
            updates: list[str] = []

            def _one(item):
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
                for m_id, latest in ex.map(_one, list(favs.items())):
                    if not latest:
                        continue
                    info = favs[m_id]
                    prev = info.get("last_known_chapter")
                    if latest != prev:
                        if not info.get("has_new"):
                            info["prev_known_chapter"] = prev
                        updates.append(f"{info['title']}: Cap. {latest}")
                        info["last_known_chapter"] = latest
                        info["has_new"] = True
            _save_favorites(favs)
            return favs, updates

        worker = AsyncWorker(_run)
        worker.signals.finished.connect(self._on_check_done)
        worker.signals.error.connect(self._on_check_err)
        self.pool.start(worker)

    def _on_check_done(self, res: tuple[dict, list[str]]) -> None:
        favs, updates = res
        self.btn_check.setEnabled(True)
        self.btn_check.setText("Verificar Novos Capítulos")
        self._render_favorites(favs)
        if updates:
            self.toast_requested.emit(f"Novidades em {len(updates)} obra(s)!", False)
        else:
            self.toast_requested.emit("Todos os favoritos estão em dia.", False)

    def _on_check_err(self, err: str) -> None:
        self.btn_check.setEnabled(True)
        self.btn_check.setText("Verificar Novos Capítulos")
        self.toast_requested.emit(err, True)

    def _download_new(self, m_id: str, btn: QPushButton) -> None:
        if self.backend.task_state["running"]:
            self.toast_requested.emit("Já existe uma tarefa em andamento.", True)
            return
        btn.setEnabled(False)

        def _prepare():
            favs = _load_favorites()
            if m_id not in favs:
                raise RuntimeError("Favorito não encontrado.")
            info = favs[m_id]
            src = info.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
            chaps, used_lang, _ = (
                MangaLivreProvider.get_chapters(m_id)
                if src == "mangalivre"
                else MangaDexProvider.get_chapters_smart(m_id)
            )
            if not chaps:
                raise RuntimeError("Nenhum capítulo encontrado na fonte.")
            lang_upper = (used_lang or "pt-br").upper()
            baseline = info.get("prev_known_chapter") if info.get("has_new") else info.get("last_known_chapter")
            base_num = _parse_chap_num(str(baseline or ""))
            if base_num is not None:
                cands = [c for c in chaps if (_parse_chap_num(str(c.get("chapter", ""))) or -1.0) > base_num]
            else:
                cands = [chaps[-1]]
            if not cands:
                cands = [chaps[-1]]
            to_dl = [
                c for c in cands
                if not self.backend.chapter_exists_locally(info["title"], str(c["chapter"]), lang_upper, self.backend.download_dir)
            ]
            latest = chaps[-1]["chapter"]
            info["last_known_chapter"] = latest
            info["prev_known_chapter"] = latest
            info["has_new"] = False
            _save_favorites(favs)
            if to_dl:
                self.backend.start_chapters_download(
                    chapters=to_dl,
                    m_title=info["title"],
                    m_id=m_id,
                    m_cover=info.get("cover_url", ""),
                    source=src,
                    lang_upper=lang_upper,
                    dest_root=self.backend.download_dir,
                    skip_existing=True,
                )
            return favs, len(to_dl), info["title"]

        worker = AsyncWorker(_prepare)
        worker.signals.finished.connect(lambda r: self._on_dl_new_done(r, btn))
        worker.signals.error.connect(lambda e: self._on_dl_new_err(e, btn))
        self.pool.start(worker)

    def _on_dl_new_done(self, res: tuple[dict, int, str], btn: QPushButton) -> None:
        favs, count, title = res
        btn.setEnabled(True)
        self._render_favorites(favs)
        if count:
            self.toast_requested.emit(f"Baixando {count} novo(s) capítulo(s) de '{title}'!", False)
        else:
            self.toast_requested.emit("Capítulos já estão na biblioteca.", False)

    def _on_dl_new_err(self, err: str, btn: QPushButton) -> None:
        btn.setEnabled(True)
        self.toast_requested.emit(err, True)
