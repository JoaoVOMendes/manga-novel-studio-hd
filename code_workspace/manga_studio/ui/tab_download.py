"""Catalog search (virtualized Treeview + async cover preview), chapter selection, and queue tab."""

import concurrent.futures
import io
import os
from pathlib import Path
import threading
from tkinter import filedialog, messagebox, ttk
import customtkinter as ctk
from PIL import Image

from manga_studio.config import (
    COVER_CACHE_DIR,
    DOWNLOADS_DIR,
    FONT_FAMILY,
    HTTP_SESSION,
    THEME,
    clean_filename,
    pad_chapter_label,
)
from manga_studio.core.exporter import export_to_cbz, export_to_pdf, iter_image_files
from manga_studio.core.organizer import save_work_cover
from manga_studio.providers.mangadex import MangaDexProvider
from manga_studio.providers.mangalivre import MANGALIVRE_HEADERS, MangaLivreProvider, is_mangalivre_url
from manga_studio.ui.theme import make_section_header


class DownloadTabMixin:
    """View 1: MangaDex catalog search, cover preview, chapter table, and download queue."""

    def setup_tab_download(self):
        tab = self.tab_download
        self._manga_data_map: dict[str, dict] = {}
        self._cover_cache: dict[str, ctk.CTkImage] = {}
        self._current_cover_id: str | None = None

        make_section_header(
            tab,
            "Catálogo & Fila de Downloads",
            "Busque obras no MangaDex, visualize capa e sinopse, selecione capítulos ou monte uma fila.",
        )

        # Flat search bar
        search_bar = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        search_bar.pack(fill="x", padx=16, pady=(0, 8))

        self.entry_manga_name = ctk.CTkEntry(
            search_bar,
            placeholder_text="Buscar título ou colar URL (MangaDex / MangaLivre)...",
            height=36,
            fg_color=THEME["input_bg"],
            border_color=THEME["border"],
            border_width=1,
            text_color=THEME["text_main"],
            font=(FONT_FAMILY, 12),
        )
        self.entry_manga_name.pack(side="left", fill="x", expand=True, padx=(12, 8), pady=10)
        self.entry_manga_name.bind("<Return>", lambda e: self.search_manga_action())

        self.combo_source = ctk.CTkComboBox(
            search_bar,
            values=["MangaDex", "MangaLivre (PT-BR)"],
            width=148,
            height=36,
            fg_color=THEME["input_bg"],
            border_color=THEME["border"],
            button_color=THEME["surface_alt"],
            button_hover_color=THEME["surface_hover"],
        )
        self.combo_source.set("MangaDex")
        self.combo_source.pack(side="left", padx=4)

        ctk.CTkLabel(search_bar, text="Idioma", font=(FONT_FAMILY, 11), text_color=THEME["text_muted"]).pack(side="left", padx=(4, 4))
        self.combo_lang = ctk.CTkComboBox(
            search_bar,
            values=["pt-br", "en", "es", "ja"],
            width=76,
            height=36,
            fg_color=THEME["input_bg"],
            border_color=THEME["border"],
            button_color=THEME["surface_alt"],
            button_hover_color=THEME["surface_hover"],
        )
        self.combo_lang.set("pt-br")
        self.combo_lang.pack(side="left", padx=4)

        self.combo_rating = ctk.CTkComboBox(
            search_bar,
            values=["Todas Faixas", "Safe", "Suggestive", "Erotica", "Pornographic"],
            width=118,
            height=36,
            fg_color=THEME["input_bg"],
            border_color=THEME["border"],
            button_color=THEME["surface_alt"],
            button_hover_color=THEME["surface_hover"],
        )
        self.combo_rating.set("Todas Faixas")
        self.combo_rating.pack(side="left", padx=4)

        self.btn_search = ctk.CTkButton(
            search_bar, text="Buscar", width=92, height=36,
            fg_color=THEME["primary"], hover_color=THEME["primary_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.search_manga_action,
        )
        self.btn_search.pack(side="left", padx=6)

        self.btn_fav_manga = ctk.CTkButton(
            search_bar, text="★ Favoritar", width=106, height=36,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            text_color=THEME["warning_bright"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.save_current_to_favorites,
        )
        self.btn_fav_manga.pack(side="left", padx=(0, 12))

        # Split workspace: Left Works List (fast Treeview) | Right Selected Work + Chapters
        main_split = ctk.CTkFrame(tab, fg_color="transparent")
        main_split.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        col_left = ctk.CTkFrame(main_split, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        col_left.pack(side="left", fill="both", expand=True, padx=(0, 6))

        hdr_left = ctk.CTkFrame(col_left, fg_color="transparent")
        hdr_left.pack(fill="x", padx=12, pady=(10, 6))
        self.lbl_results_count = ctk.CTkLabel(hdr_left, text="Resultados da Busca", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"])
        self.lbl_results_count.pack(side="left")

        self.chk_only_originals = ctk.CTkCheckBox(
            hdr_left, text="Apenas Originais", font=(FONT_FAMILY, 11, "bold"),
            text_color=THEME["primary_bright"], checkbox_width=18, checkbox_height=18,
            command=self._refresh_manga_tree_filter,
        )
        self.chk_only_originals.pack(side="right")

        works_wrap = ctk.CTkFrame(col_left, fg_color=THEME["input_bg"], corner_radius=6)
        works_wrap.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        self.tree_mangas = ttk.Treeview(
            works_wrap,
            columns=("title", "type", "year", "status"),
            show="headings",
            selectmode="browse",
            style="Studio.Treeview",
        )
        self.tree_mangas.heading("title", text="Título")
        self.tree_mangas.heading("type", text="Tipo")
        self.tree_mangas.heading("year", text="Ano")
        self.tree_mangas.heading("status", text="Status")

        self.tree_mangas.column("title", width=215, anchor="w")
        self.tree_mangas.column("type", width=80, anchor="center")
        self.tree_mangas.column("year", width=50, anchor="center")
        self.tree_mangas.column("status", width=85, anchor="center")

        self.tree_mangas.tag_configure("orig", foreground=THEME["text_main"])
        self.tree_mangas.tag_configure("deriv", foreground=THEME["text_sub"])

        works_scroll = ttk.Scrollbar(works_wrap, orient="vertical", command=self.tree_mangas.yview, style="Studio.Vertical.TScrollbar")
        self.tree_mangas.configure(yscrollcommand=works_scroll.set)
        self.tree_mangas.pack(side="left", fill="both", expand=True, padx=2, pady=2)
        works_scroll.pack(side="right", fill="y", pady=2)
        self.tree_mangas.bind("<<TreeviewSelect>>", self._on_manga_row_selected)

        # Right column: Selected work preview + chapters
        col_right = ctk.CTkFrame(main_split, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        col_right.pack(side="right", fill="both", expand=True, padx=(6, 0))

        # Work preview header (cover + title + description)
        preview_strip = ctk.CTkFrame(col_right, fg_color=THEME["surface_alt"], corner_radius=6)
        preview_strip.pack(fill="x", padx=10, pady=(10, 6))

        self.lbl_cover_thumb = ctk.CTkLabel(
            preview_strip, text="CAPA", width=58, height=82,
            fg_color=THEME["input_bg"], text_color=THEME["text_sub"],
            font=(FONT_FAMILY, 10, "bold"), corner_radius=4,
        )
        self.lbl_cover_thumb.pack(side="left", padx=10, pady=8)

        meta_box = ctk.CTkFrame(preview_strip, fg_color="transparent")
        meta_box.pack(side="left", fill="both", expand=True, padx=(0, 10), pady=8)

        top_meta = ctk.CTkFrame(meta_box, fg_color="transparent")
        top_meta.pack(fill="x")

        self.lbl_selected_manga = ctk.CTkLabel(
            top_meta,
            text="Selecione uma obra na lista à esquerda.",
            font=(FONT_FAMILY, 13, "bold"),
            text_color=THEME["primary_bright"],
            anchor="w",
        )
        self.lbl_selected_manga.pack(side="left", fill="x", expand=True)

        self.lbl_lang_badge = ctk.CTkLabel(top_meta, text="", font=(FONT_FAMILY, 10, "bold"), corner_radius=4, height=22)
        self.lbl_lang_badge.pack(side="right", padx=(6, 0))

        self.lbl_selected_desc = ctk.CTkLabel(
            meta_box,
            text="A sinopse, o ano e a capa aparecem aqui automaticamente.",
            font=(FONT_FAMILY, 11),
            text_color=THEME["text_muted"],
            anchor="w",
            justify="left",
            wraplength=410,
        )
        self.lbl_selected_desc.pack(fill="x", pady=(4, 0))

        self.lbl_lang_notice = ctk.CTkLabel(col_right, text="", font=(FONT_FAMILY, 11, "italic"), text_color=THEME["warning_bright"], anchor="w")
        self.lbl_lang_notice.pack(fill="x", padx=12)

        # Chapter filter toolbar
        filter_bar = ctk.CTkFrame(col_right, fg_color="transparent")
        filter_bar.pack(fill="x", padx=10, pady=(4, 4))

        self.btn_select_all = ctk.CTkButton(
            filter_bar, text="Todos", width=66, height=28,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self.select_all_chapters,
        )
        self.btn_select_all.pack(side="left", padx=(0, 4))

        self.btn_deselect_all = ctk.CTkButton(
            filter_bar, text="Limpar", width=66, height=28,
            fg_color=THEME["input_bg"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            font=(FONT_FAMILY, 11), corner_radius=6,
            command=self.deselect_all_chapters,
        )
        self.btn_deselect_all.pack(side="left", padx=4)

        self.entry_range = ctk.CTkEntry(
            filter_bar, placeholder_text="Ex: 1-20, 45", width=110, height=28,
            fg_color=THEME["input_bg"], border_color=THEME["border"], font=(FONT_FAMILY, 11),
        )
        self.entry_range.pack(side="left", padx=(8, 4))
        self.entry_range.bind("<Return>", lambda e: self.apply_range_filter())

        ctk.CTkButton(
            filter_bar, text="Filtrar", width=62, height=28,
            fg_color=THEME["primary"], hover_color=THEME["primary_hover"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self.apply_range_filter,
        ).pack(side="left", padx=4)

        self.lbl_selected_count = ctk.CTkLabel(filter_bar, text="0 selecionados", font=(FONT_FAMILY, 11, "bold"), text_color=THEME["primary_bright"])
        self.lbl_selected_count.pack(side="right", padx=4)

        # Chapters Treeview
        tree_frame = ctk.CTkFrame(col_right, fg_color=THEME["input_bg"], corner_radius=6)
        tree_frame.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.tree_chapters = ttk.Treeview(
            tree_frame,
            columns=("chapter", "volume", "lang", "local"),
            show="headings",
            selectmode="extended",
            style="Studio.Treeview",
        )
        self.tree_chapters.heading("chapter", text="Capítulo")
        self.tree_chapters.heading("volume", text="Volume")
        self.tree_chapters.heading("lang", text="Idioma")
        self.tree_chapters.heading("local", text="Local")

        self.tree_chapters.column("chapter", width=170, anchor="w")
        self.tree_chapters.column("volume", width=85, anchor="center")
        self.tree_chapters.column("lang", width=65, anchor="center")
        self.tree_chapters.column("local", width=90, anchor="center")

        tree_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree_chapters.yview, style="Studio.Vertical.TScrollbar")
        self.tree_chapters.configure(yscrollcommand=tree_scroll.set)
        self.tree_chapters.pack(side="left", fill="both", expand=True, padx=2, pady=2)
        tree_scroll.pack(side="right", fill="y", pady=2)
        self.tree_chapters.bind("<<TreeviewSelect>>", self.on_tree_selection_changed)

        # Compact export options strip
        dest_bar = ctk.CTkFrame(col_right, fg_color="transparent")
        dest_bar.pack(fill="x", padx=10, pady=(0, 4))

        self.chk_auto_upscale = ctk.CTkCheckBox(dest_bar, text="Upscale HD", font=(FONT_FAMILY, 11, "bold"), text_color=THEME["primary_bright"], checkbox_width=18, checkbox_height=18)
        self.chk_auto_upscale.pack(side="left", padx=(0, 10))
        self.chk_auto_cbz = ctk.CTkCheckBox(dest_bar, text="CBZ", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_auto_cbz.pack(side="left", padx=6)
        self.chk_auto_cbz_dupla = ctk.CTkCheckBox(dest_bar, text="CBZ 2 Pág", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_auto_cbz_dupla.pack(side="left", padx=6)
        self.chk_auto_pdf = ctk.CTkCheckBox(dest_bar, text="PDF", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_auto_pdf.pack(side="left", padx=6)

        clean_bar = ctk.CTkFrame(col_right, fg_color="transparent")
        clean_bar.pack(fill="x", padx=10, pady=(0, 6))
        self.chk_skip_existing = ctk.CTkCheckBox(clean_bar, text="Pular já baixados", font=(FONT_FAMILY, 11), text_color="#34d399", checkbox_width=18, checkbox_height=18)
        self.chk_skip_existing.select()
        self.chk_skip_existing.pack(side="left", padx=(0, 10))
        self.chk_delete_original = ctk.CTkCheckBox(clean_bar, text="Apagar originais pós-HD", font=(FONT_FAMILY, 11), text_color="#f87171", checkbox_width=18, checkbox_height=18)
        self.chk_delete_original.pack(side="left")

        dest_pick_bar = ctk.CTkFrame(col_right, fg_color="transparent")
        dest_pick_bar.pack(fill="x", padx=10, pady=(0, 10))
        ctk.CTkLabel(dest_pick_bar, text="Destino:", font=(FONT_FAMILY, 11, "bold"), text_color=THEME["text_muted"]).pack(side="left", padx=(0, 6))
        self.entry_dl_dest = ctk.CTkEntry(
            dest_pick_bar, height=28, fg_color=THEME["input_bg"],
            border_color=THEME["border"], text_color=THEME["text_main"], font=(FONT_FAMILY, 11),
        )
        self.entry_dl_dest.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.entry_dl_dest.insert(0, str(self.get_download_dir()))
        self.entry_dl_dest.bind("<FocusOut>", lambda e: self._sync_download_dest_from_entry(self.entry_dl_dest))
        ctk.CTkButton(
            dest_pick_bar, text="Pasta...", width=68, height=28,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self._browse_download_dest,
        ).pack(side="right")

        # Bottom action & progress bar
        action_bar = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        action_bar.pack(fill="x", padx=16, pady=(0, 16))

        self.progress_download = ctk.CTkProgressBar(action_bar, fg_color=THEME["input_bg"], progress_color=THEME["primary_bright"], height=6, corner_radius=3)
        self.progress_download.pack(fill="x", padx=12, pady=(10, 6))
        self.progress_download.set(0)

        self.lbl_status_download = ctk.CTkLabel(action_bar, text="Pronto para pesquisar.", anchor="w", font=(FONT_FAMILY, 11), text_color=THEME["text_muted"])
        self.lbl_status_download.pack(side="left", padx=12, pady=(0, 10))

        self.btn_download = ctk.CTkButton(
            action_bar, text="Baixar Agora", width=124, height=34,
            fg_color=THEME["success"], hover_color=THEME["success_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.start_download_action,
        )
        self.btn_download.pack(side="right", padx=(6, 12), pady=(0, 10))

        self.btn_enqueue = ctk.CTkButton(
            action_bar, text="+ Fila (0)", width=92, height=34,
            fg_color=THEME["primary"], hover_color=THEME["primary_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.enqueue_selected_chapters,
        )
        self.btn_enqueue.pack(side="right", padx=4, pady=(0, 10))

        self.btn_view_queue = ctk.CTkButton(
            action_bar, text="Ver Fila", width=78, height=34,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self._open_queue_manager_modal,
        )
        self.btn_view_queue.pack(side="right", padx=4, pady=(0, 10))

        self.btn_run_queue = ctk.CTkButton(
            action_bar, text="Processar Fila", width=116, height=34,
            fg_color=THEME["accent_ia"], hover_color=THEME["accent_ia_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.process_download_queue_action,
        )
        self.btn_run_queue.pack(side="right", padx=4, pady=(0, 10))

        self.btn_cancel_dl = ctk.CTkButton(
            action_bar, text="Parar", width=72, height=34,
            fg_color=THEME["danger"], hover_color=THEME["danger_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.cancel_task, state="disabled",
        )
        self.btn_cancel_dl.pack(side="right", padx=4, pady=(0, 10))
        self._refresh_queue_button()

    def _refresh_queue_button(self):
        pending = self.download_queue.pending_count()
        self.btn_enqueue.configure(text=f"+ Fila ({pending})")

    def search_manga_action(self):
        title = self.entry_manga_name.get().strip()
        if not title:
            messagebox.showwarning("Aviso", "Por favor, digite o nome de um mangá para pesquisar.")
            return

        self.btn_search.configure(state="disabled")
        self.lbl_status_download.configure(text=f"Pesquisando '{title}'...")
        self.set_sidebar_status(f"Buscando '{title}'...")

        def run():
            try:
                use_ml = is_mangalivre_url(title) or self.combo_source.get().startswith("MangaLivre")
                if use_ml:
                    mangas = MangaLivreProvider.search(title)
                else:
                    r_val = self.combo_rating.get()
                    ratings = None if r_val == "Todas Faixas" else [r_val.lower()]
                    mangas = MangaDexProvider.search(title, content_ratings=ratings)
                self.after(0, lambda: self.display_manga_results(mangas))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Erro de Busca", f"Falha ao pesquisar: {err}"))
                self.after(0, lambda: self.lbl_status_download.configure(text="Erro ao buscar mangá."))
            finally:
                self.after(0, lambda: (
                    self.btn_search.configure(state="normal"),
                    self.set_sidebar_status("Pronto"),
                ))

        threading.Thread(target=run, daemon=True).start()

    def display_manga_results(self, mangas):
        self.found_mangas = mangas
        self._refresh_manga_tree_filter()

    def _refresh_manga_tree_filter(self):
        self._manga_data_map.clear()
        self.tree_mangas.delete(*self.tree_mangas.get_children())

        if not self.found_mangas:
            self.lbl_results_count.configure(text="Resultados (0)")
            self.lbl_status_download.configure(text="Nenhum resultado encontrado.")
            return

        only_orig = bool(self.chk_only_originals.get()) if hasattr(self, "chk_only_originals") else False
        visible = [m for m in self.found_mangas if m.get("is_original", True)] if only_orig else self.found_mangas
        orig_count = sum(1 for m in self.found_mangas if m.get("is_original", True))

        self.lbl_results_count.configure(text=f"Resultados ({len(visible)} / {orig_count} originais)")
        self.lbl_status_download.configure(text=f"{len(visible)} obra(s) exibida(s). Selecione uma linha para carregar capítulos.")

        for idx, m in enumerate(visible):
            iid = f"m_{idx}"
            self._manga_data_map[iid] = m
            w_type = m.get("work_type", "Original")
            tag = "orig" if m.get("is_original", True) else "deriv"
            self.tree_mangas.insert(
                "", "end", iid=iid,
                values=(m["title"], w_type, m["year"], m["status"]),
                tags=(tag,),
            )

    def _on_manga_row_selected(self, event=None):
        sel = self.tree_mangas.selection()
        if not sel:
            return
        manga = self._manga_data_map.get(sel[0])
        if manga:
            self.load_chapters_action(manga)

    def _load_cover_async(self, manga: dict):
        m_id = manga["id"]
        self._current_cover_id = m_id
        cover_url = manga.get("cover_url", "")
        if not cover_url:
            self.lbl_cover_thumb.configure(image=None, text="SEM\nCAPA")
            return

        if m_id in self._cover_cache:
            self.lbl_cover_thumb.configure(image=self._cover_cache[m_id], text="")
            return

        self.lbl_cover_thumb.configure(image=None, text="...")
        cache_path = COVER_CACHE_DIR / f"{m_id}.jpg"

        def worker():
            try:
                if cache_path.exists():
                    raw = cache_path.read_bytes()
                else:
                    resp = HTTP_SESSION.get(cover_url, timeout=10)
                    if resp.status_code != 200:
                        return
                    raw = resp.content
                    cache_path.write_bytes(raw)
                with Image.open(io.BytesIO(raw)) as im:
                    thumb = im.convert("RGB")
                    ctk_img = ctk.CTkImage(light_image=thumb, dark_image=thumb, size=(58, 82))
                self._cover_cache[m_id] = ctk_img

                def apply_img():
                    if self._current_cover_id == m_id:
                        self.lbl_cover_thumb.configure(image=ctk_img, text="")

                self.after(0, apply_img)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def load_chapters_action(self, manga, on_loaded=None):
        self.current_manga = manga
        w_type = manga.get("work_type", "Original")
        rating = manga.get("rating", "SAFE")
        desc = manga.get("desc") or "Carregando capítulos..."
        self.lbl_selected_manga.configure(text=manga["title"])
        self.lbl_selected_desc.configure(text=f"[{w_type} · {rating}] {desc}")
        self.lbl_lang_badge.configure(text="")
        self.lbl_lang_notice.configure(text="")
        self._load_cover_async(manga)

        lang = self.combo_lang.get()
        self.tree_chapters.delete(*self.tree_chapters.get_children())
        self.lbl_selected_count.configure(text="Carregando...")

        def run():
            try:
                src = manga.get("source", "mangadex")
                if src == "mangalivre" or is_mangalivre_url(manga["id"]):
                    chaps, used_lang, is_fallback = MangaLivreProvider.get_chapters(manga["id"])
                else:
                    chaps, used_lang, is_fallback = MangaDexProvider.get_chapters_smart(manga["id"], primary_lang=lang)
                self.current_used_lang = used_lang
                self.current_is_fallback = is_fallback

                def finish():
                    self.display_chapters_fluid(chaps, used_lang, is_fallback)
                    if on_loaded:
                        on_loaded(chaps)

                self.after(0, finish)
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Erro", f"Falha ao carregar capítulos: {err}"))
                self.after(0, lambda: self.lbl_selected_manga.configure(text="Erro ao carregar capítulos."))

        threading.Thread(target=run, daemon=True).start()

    def on_tree_selection_changed(self, event=None):
        count = len(self.tree_chapters.selection())
        self.lbl_selected_count.configure(text=f"{count} selecionados")

    def select_all_chapters(self):
        self.tree_chapters.selection_set(self.tree_chapters.get_children())
        self.on_tree_selection_changed()

    def deselect_all_chapters(self):
        self.tree_chapters.selection_remove(self.tree_chapters.selection())
        self.on_tree_selection_changed()

    def apply_range_filter(self):
        rng_text = self.entry_range.get().strip()
        if not rng_text:
            return

        target_chaps = set()
        for part in rng_text.split(","):
            part = part.strip()
            if "-" in part:
                try:
                    start, end = part.split("-", 1)
                    for n in range(int(start), int(end) + 1):
                        target_chaps.add(str(n))
                except ValueError:
                    pass
            else:
                target_chaps.add(part)

        to_select = [iid for iid in self.tree_chapters.get_children() if iid in target_chaps]
        self.tree_chapters.selection_set(to_select)
        self.on_tree_selection_changed()

    def _browse_download_dest(self):
        current = self.get_download_dir()
        f = filedialog.askdirectory(initialdir=str(current if current.exists() else DOWNLOADS_DIR), title="Escolha a pasta destino dos downloads")
        if f:
            self.set_download_dir(Path(f))

    def _sync_download_dest_from_entry(self, entry_widget):
        raw = entry_widget.get().strip()
        if raw and Path(raw) != self.get_download_dir():
            self.set_download_dir(Path(raw))

    def _active_download_root(self) -> Path:
        if hasattr(self, "entry_dl_dest"):
            raw = self.entry_dl_dest.get().strip()
            if raw:
                return Path(raw)
        return self.get_download_dir()

    def _chapter_dir_for(self, manga_title: str, ch_num: str, lang_upper: str, dest_root: Path | None = None):
        clean_manga_name = clean_filename(manga_title)
        c_padded = pad_chapter_label(ch_num, width=3)
        base = Path(dest_root) if dest_root else self._active_download_root()
        return base / clean_manga_name / f"Capitulo {c_padded} ({lang_upper})"

    def _chapter_exists_locally(self, manga_title: str, ch_num: str, lang_upper: str, dest_root: Path | None = None) -> bool:
        base = Path(dest_root) if dest_root else self._active_download_root()
        manga_dir = base / clean_filename(manga_title)
        c_pad3 = pad_chapter_label(ch_num, width=3)
        c_pad2 = ch_num.zfill(2) if ch_num.isdigit() else ch_num
        candidates = [
            manga_dir / f"Capitulo {c_pad3} ({lang_upper})",
            manga_dir / f"Capitulo {c_pad2} ({lang_upper})",
            manga_dir / f"Capitulo {c_pad3} ({lang_upper}) [HD-Upscaled]",
            manga_dir / f"Capitulo {c_pad2} ({lang_upper}) [HD-Upscaled]",
        ]
        return any(
            c.is_dir() and (bool(iter_image_files(c)) or any(c.glob("*.cbz")))
            for c in candidates
        )

    def display_chapters_fluid(self, chapters, used_lang, is_fallback):
        self.current_chapters = chapters
        self.tree_chapters.delete(*self.tree_chapters.get_children())
        self.chapter_data_map = {}

        lang_upper = used_lang.upper()
        if is_fallback:
            self.lbl_lang_badge.configure(text=f" {lang_upper} (Fallback) ", fg_color=THEME["warning"], text_color="#0b0d10")
            self.lbl_lang_notice.configure(text=f"Sem capítulos em PT-BR. Exibindo [{lang_upper}].")
        else:
            self.lbl_lang_badge.configure(text=f" {lang_upper} ", fg_color=THEME["success"], text_color="#ffffff")
            self.lbl_lang_notice.configure(text="")

        self.lbl_selected_manga.configure(text=f"{self.current_manga['title']} ({len(chapters)} caps)")
        self.lbl_selected_count.configure(text="0 selecionados")

        if not chapters:
            self.tree_chapters.insert("", "end", iid="none", values=("Nenhum capítulo disponível", "-", "-", "-"))
            return

        m_title = self.current_manga["title"]
        for ch in chapters:
            c_num = ch["chapter"]
            vol_str = f"Vol. {ch['volume']}" if ch["volume"] != "none" else "Avulso"
            local_str = "Baixado" if self._chapter_exists_locally(m_title, c_num, lang_upper) else "—"
            self.chapter_data_map[c_num] = ch
            self.tree_chapters.insert(
                "", "end", iid=c_num,
                values=(f"Capítulo {c_num}", vol_str, lang_upper, local_str),
            )

    def _get_selected_chapters(self) -> list[dict]:
        selected_iids = self.tree_chapters.selection()
        return [self.chapter_data_map[iid] for iid in selected_iids if iid in self.chapter_data_map]

    def enqueue_selected_chapters(self):
        selected = self._get_selected_chapters()
        if not selected or not self.current_manga:
            messagebox.showwarning("Aviso", "Selecione capítulos na lista para adicionar à fila.")
            return
        src = self.current_manga.get("source", "mangadex")
        dest_root = str(self._active_download_root())
        self.set_download_dir(Path(dest_root))
        added = self.download_queue.enqueue_mangadex_chapters(
            manga_title=self.current_manga["title"],
            manga_id=self.current_manga["id"],
            chapters=selected,
            lang=self.current_used_lang.upper(),
            source=src,
            dest_dir=dest_root,
            auto_upscale=bool(self.chk_auto_upscale.get()),
            auto_cbz=bool(self.chk_auto_cbz.get()),
            auto_cbz_dupla=bool(self.chk_auto_cbz_dupla.get()),
            auto_pdf=bool(self.chk_auto_pdf.get()),
            delete_original=bool(self.chk_delete_original.get()),
            skip_existing=bool(self.chk_skip_existing.get()),
        )
        self._refresh_queue_button()
        self.lbl_status_download.configure(text=f"{added} capítulo(s) adicionados à fila de downloads.")

    def _download_single_chapter(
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
    ):
        if skip_existing and self._chapter_exists_locally(manga_title, ch_num, lang_upper, dest_root=dest_root):
            return None, True

        is_ml = source == "mangalivre" or is_mangalivre_url(ch_id)
        pages = MangaLivreProvider.get_pages(ch_id) if is_ml else MangaDexProvider.get_pages(ch_id)
        if not pages:
            raise RuntimeError(f"Nenhuma página encontrada para o capítulo {ch_num}.")

        ch_dir = self._chapter_dir_for(manga_title, ch_num, lang_upper, dest_root=dest_root)
        ch_dir.mkdir(parents=True, exist_ok=True)
        extra_headers = MANGALIVRE_HEADERS if is_ml else None

        def dl_page(page_idx, page_url):
            if self.stop_current_task:
                return
            ext = os.path.splitext(page_url.split("?")[0])[1] or ".jpg"
            out_path = ch_dir / f"{(page_idx + 1):03d}{ext}"
            for _ in range(3):
                try:
                    r = HTTP_SESSION.get(page_url, headers=extra_headers, timeout=20)
                    if r.status_code == 200 and len(r.content) > 500:
                        out_path.write_bytes(r.content)
                        return
                except Exception:
                    pass

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            futures = [ex.submit(dl_page, p_i, p_url) for p_i, p_url in enumerate(pages)]
            for f in concurrent.futures.as_completed(futures):
                f.result()

        if auto_cbz or auto_cbz_dupla:
            export_to_cbz(ch_dir, two_pages=bool(auto_cbz_dupla), stitch_pages=bool(auto_cbz_dupla))
        if auto_pdf:
            export_to_pdf(ch_dir)

        return ch_dir, False

    def start_download_action(self):
        selected = self._get_selected_chapters()
        if not selected:
            messagebox.showwarning("Aviso", "Selecione pelo menos um capítulo na lista para baixar.")
            return

        self.stop_current_task = False
        self.btn_download.configure(state="disabled")
        self.btn_cancel_dl.configure(state="normal")

        auto_upscale = bool(self.chk_auto_upscale.get())
        auto_cbz = bool(self.chk_auto_cbz.get())
        auto_cbz_dupla = bool(self.chk_auto_cbz_dupla.get())
        auto_pdf = bool(self.chk_auto_pdf.get())
        skip_existing = bool(self.chk_skip_existing.get())
        del_orig = bool(self.chk_delete_original.get())
        current_lang = self.current_used_lang.upper()
        m_title = self.current_manga["title"]
        m_source = self.current_manga.get("source", "mangadex")
        m_id = self.current_manga["id"]
        m_cover = self.current_manga.get("cover_url", "")
        dest_root = self._active_download_root()
        self.set_download_dir(dest_root)

        def run():
            total = len(selected)
            downloaded_folders = []
            skipped = 0

            work_dir = dest_root / clean_filename(m_title)
            save_work_cover(
                work_dir,
                cover_url=m_cover,
                manga_id=m_id if m_source == "mangadex" else "",
                extra_headers=MANGALIVRE_HEADERS if m_source == "mangalivre" else None,
            )

            for idx, ch in enumerate(selected):
                if self.stop_current_task:
                    self.after(0, lambda: self.lbl_status_download.configure(text="Download cancelado pelo usuário."))
                    break

                c_num = ch["chapter"]
                self.after(0, lambda i=idx, c=c_num: (
                    self.lbl_status_download.configure(text=f"[{i + 1}/{total}] Baixando Cap. {c}..."),
                    self.progress_download.set(i / total),
                    self.set_sidebar_status(f"Baixando Cap. {c} ({i + 1}/{total})"),
                ))

                try:
                    ch_dir, was_skipped = self._download_single_chapter(
                        m_title, c_num, ch["id"], current_lang,
                        auto_cbz, auto_cbz_dupla, auto_pdf, skip_existing,
                        source=m_source,
                        dest_root=dest_root,
                    )
                    if was_skipped:
                        skipped += 1
                    elif ch_dir:
                        downloaded_folders.append(ch_dir)
                        save_work_cover(work_dir, fallback_image_dir=ch_dir)
                except Exception as e:
                    print(f"Erro ao baixar capítulo {c_num}: {e}")

                self.after(0, lambda i=idx: self.progress_download.set((i + 1) / total))

            if not self.stop_current_task:
                self.after(0, lambda: (
                    self.lbl_status_download.configure(
                        text=f"Concluído: {len(downloaded_folders)} baixados, {skipped} pulados em '{clean_filename(m_title)}'."
                    ),
                    self.progress_download.set(1.0),
                ))
                if self.current_manga:
                    is_fb = getattr(self, "current_is_fallback", False)
                    self.after(0, lambda: self.display_chapters_fluid(self.current_chapters, self.current_used_lang, is_fb))
                if auto_upscale and downloaded_folders:
                    self.after(0, lambda: self.navigate_to("upscale"))
                    self.after(0, lambda: self.start_upscale_batch_folders(
                        downloaded_folders,
                        convert_cbz=(auto_cbz or auto_cbz_dupla),
                        convert_pdf=auto_pdf,
                        delete_original=del_orig,
                        two_pages_cbz=auto_cbz_dupla,
                    ))

            self.after(0, lambda: (
                self.btn_download.configure(state="normal"),
                self.btn_cancel_dl.configure(state="disabled"),
                self.set_sidebar_status("Pronto"),
            ))

        threading.Thread(target=run, daemon=True).start()

    def process_download_queue_action(self):
        total = self.download_queue.pending_count()
        if total == 0:
            messagebox.showinfo("Fila Vazia", "Nenhum item pendente na fila de downloads.")
            return

        self.stop_current_task = False
        self.btn_download.configure(state="disabled")
        self.btn_run_queue.configure(state="disabled")
        self.btn_cancel_dl.configure(state="normal")

        def run():
            processed = 0
            upscale_targets = []
            while not self.stop_current_task:
                item = self.download_queue.next_pending()
                if item is None:
                    break
                self.after(0, lambda it=item, p=processed: (
                    self.lbl_status_download.configure(text=f"[Fila {p + 1}/{total}] {it.title} Cap. {it.chapter}..."),
                    self.progress_download.set(p / max(1, total)),
                    self.set_sidebar_status(f"Fila {p + 1}/{total}: Cap. {it.chapter}"),
                    self._refresh_queue_button(),
                ))
                try:
                    if item.kind == "mangadex_chapter":
                        src = getattr(item, "source", "mangadex")
                        item_dest = Path(item.dest_dir) if getattr(item, "dest_dir", "") else self._active_download_root()
                        ch_dir, was_skipped = self._download_single_chapter(
                            item.title, item.chapter, item.chapter_id, item.lang,
                            item.auto_cbz, item.auto_cbz_dupla, item.auto_pdf, item.skip_existing,
                            source=src,
                            dest_root=item_dest,
                        )
                        self.download_queue.mark_status(item.id, "skipped" if was_skipped else "done")
                        if ch_dir:
                            save_work_cover(
                                item_dest / clean_filename(item.title),
                                manga_id=item.manga_id if src == "mangadex" else "",
                                fallback_image_dir=ch_dir,
                            )
                        if item.auto_upscale and ch_dir:
                            upscale_targets.append((ch_dir, item))
                    else:
                        self.download_queue.mark_status(item.id, "skipped")
                except Exception as exc:
                    self.download_queue.mark_status(item.id, "error", str(exc))
                processed += 1

            self.download_queue.clear_finished()
            self.after(0, lambda: (
                self._refresh_queue_button(),
                self.progress_download.set(1.0),
                self.lbl_status_download.configure(text=f"Fila finalizada ({processed} item(ns) processados)."),
                self.btn_download.configure(state="normal"),
                self.btn_run_queue.configure(state="normal"),
                self.btn_cancel_dl.configure(state="disabled"),
                self.set_sidebar_status("Pronto"),
            ))
            if upscale_targets and not self.stop_current_task:
                folders = [t[0] for t in upscale_targets]
                first = upscale_targets[0][1]
                self.after(0, lambda: self.navigate_to("upscale"))
                self.after(0, lambda: self.start_upscale_batch_folders(
                    folders,
                    convert_cbz=(first.auto_cbz or first.auto_cbz_dupla),
                    convert_pdf=first.auto_pdf,
                    delete_original=first.delete_original,
                    two_pages_cbz=first.auto_cbz_dupla,
                ))

        threading.Thread(target=run, daemon=True).start()

    def _open_queue_manager_modal(self):
        """Open a modal window to inspect, reorder, and remove items from the download queue."""
        modal = ctk.CTkToplevel(self)
        modal.title("Gerenciador da Fila de Downloads")
        modal.geometry("680x420")
        modal.configure(fg_color=THEME["surface"])
        modal.grab_set()

        ctk.CTkLabel(modal, text="Fila de Downloads", font=(FONT_FAMILY, 15, "bold"), text_color=THEME["text_main"]).pack(anchor="w", padx=16, pady=(14, 4))

        wrap = ctk.CTkFrame(modal, fg_color=THEME["input_bg"], corner_radius=6)
        wrap.pack(fill="both", expand=True, padx=16, pady=8)

        tree = ttk.Treeview(
            wrap,
            columns=("title", "chapter", "source", "status"),
            show="headings",
            selectmode="browse",
            style="Studio.Treeview",
        )
        tree.heading("title", text="Obra")
        tree.heading("chapter", text="Capítulo")
        tree.heading("source", text="Fonte")
        tree.heading("status", text="Status")

        tree.column("title", width=280, anchor="w")
        tree.column("chapter", width=90, anchor="center")
        tree.column("source", width=110, anchor="center")
        tree.column("status", width=100, anchor="center")

        scr = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview, style="Studio.Vertical.TScrollbar")
        tree.configure(yscrollcommand=scr.set)
        tree.pack(side="left", fill="both", expand=True, padx=2, pady=2)
        scr.pack(side="right", fill="y", pady=2)

        def reload_tree(select_id: str | None = None):
            tree.delete(*tree.get_children())
            for it in self.download_queue.snapshot():
                tree.insert(
                    "", "end", iid=it.id,
                    values=(it.title, f"Cap. {it.chapter}" if it.chapter else "-", getattr(it, "source", "mangadex"), it.status),
                )
            if select_id and tree.exists(select_id):
                tree.selection_set(select_id)
                tree.see(select_id)
            self._refresh_queue_button()

        def move_sel(direction: int):
            sel = tree.selection()
            if not sel:
                return
            iid = sel[0]
            if self.download_queue.move_item(iid, direction):
                reload_tree(iid)

        def remove_sel():
            sel = tree.selection()
            if not sel:
                return
            self.download_queue.remove_item(sel[0])
            reload_tree()

        def clear_all_items():
            self.download_queue.clear_all()
            reload_tree()

        bar = ctk.CTkFrame(modal, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkButton(bar, text="Subir ↑", width=80, height=30, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], command=lambda: move_sel(-1)).pack(side="left", padx=(0, 4))
        ctk.CTkButton(bar, text="Descer ↓", width=80, height=30, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], command=lambda: move_sel(1)).pack(side="left", padx=4)
        ctk.CTkButton(bar, text="Remover", width=88, height=30, fg_color=THEME["danger"], hover_color=THEME["danger_hover"], command=remove_sel).pack(side="left", padx=4)
        ctk.CTkButton(bar, text="Limpar Tudo", width=96, height=30, fg_color=THEME["surface_alt"], hover_color=THEME["danger_hover"], command=clear_all_items).pack(side="left", padx=4)
        ctk.CTkButton(bar, text="Fechar", width=82, height=30, fg_color=THEME["primary"], hover_color=THEME["primary_hover"], command=modal.destroy).pack(side="right")

        reload_tree()
