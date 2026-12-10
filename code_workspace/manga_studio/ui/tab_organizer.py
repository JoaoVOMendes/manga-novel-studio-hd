"""Library cover grid (works -> chapters with original covers) and safe folder organizer tab."""

import concurrent.futures
import os
from pathlib import Path
import threading
from tkinter import filedialog, messagebox
import customtkinter as ctk
from PIL import Image, ImageOps

from manga_studio.config import DOWNLOADS_DIR, FONT_FAMILY, MONO_FONT, THEME
from manga_studio.core.exporter import ReaderSource
from manga_studio.core.organizer import (
    ChapterEntry,
    LibraryEntry,
    OrganizationAction,
    apply_organization_plan,
    plan_organization,
    save_work_cover,
    scan_library,
    scan_work_chapters,
)
from manga_studio.ui.theme import make_section_header


class OrganizerTabMixin:
    """View 5: Visual cover grid (works -> chapters with original covers) + folder organizer."""

    def setup_tab_organizer(self):
        tab = self.tab_organizer
        self._org_entries_list: list[LibraryEntry] = []
        self._org_entries: dict[str, LibraryEntry] = {}
        self._org_chapters_list: list[ChapterEntry] = []
        self._org_active_work: LibraryEntry | None = None
        self._org_mode = "grid"  # "grid" | "organizer"
        self._org_planned_actions: list[OrganizationAction] = []
        self._grid_thumb_cache: dict[str, ctk.CTkImage] = {}
        self._grid_executor = concurrent.futures.ThreadPoolExecutor(max_workers=4)
        self._grid_render_gen = 0
        self._grid_cols = 5
        self._grid_resize_after_id = None

        make_section_header(
            tab,
            "Biblioteca & Organizador",
            "Navegue pelas capas das obras e capítulos baixados ou organize pastas em lote.",
        )

        # Top root bar + mode switch
        top_card = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        top_card.pack(fill="x", padx=16, pady=(0, 8))

        row_root = ctk.CTkFrame(top_card, fg_color="transparent")
        row_root.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(row_root, text="Biblioteca:", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"]).pack(side="left", padx=(0, 8))
        self.entry_org_root = ctk.CTkEntry(
            row_root, height=34, fg_color=THEME["input_bg"],
            border_color=THEME["border"], text_color=THEME["text_main"], font=(FONT_FAMILY, 12),
        )
        self.entry_org_root.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry_org_root.insert(0, str(self.get_download_dir()))

        ctk.CTkButton(row_root, text="Pasta...", width=76, height=34, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], border_width=1, border_color=THEME["border"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self._browse_org_root).pack(side="left", padx=3)
        ctk.CTkButton(row_root, text="Escanear", width=88, height=34, fg_color=THEME["primary"], hover_color=THEME["primary_hover"], font=(FONT_FAMILY, 12, "bold"), corner_radius=6, command=self.scan_library_action).pack(side="left", padx=3)
        ctk.CTkButton(row_root, text="Gerar Capas", width=98, height=34, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], border_width=1, border_color=THEME["border"], text_color=THEME["primary_bright"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self.generate_missing_covers_action).pack(side="left", padx=3)

        self.btn_mode_grid = ctk.CTkButton(row_root, text="Grade de Capas", width=114, height=34, fg_color=THEME["primary"], hover_color=THEME["primary_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=lambda: self._set_library_mode("grid"))
        self.btn_mode_grid.pack(side="left", padx=(10, 3))
        self.btn_mode_org = ctk.CTkButton(row_root, text="Organizador", width=98, height=34, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], border_width=1, border_color=THEME["border"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=lambda: self._set_library_mode("organizer"))
        self.btn_mode_org.pack(side="left", padx=3)

        # Stage container holding Grid View vs Organizer View
        self.lib_stage = ctk.CTkFrame(tab, fg_color="transparent")
        self.lib_stage.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.lib_stage.grid_rowconfigure(0, weight=1)
        self.lib_stage.grid_columnconfigure(0, weight=1)

        # === VIEW A: Visual Cover Grid ===
        self.lib_grid_view = ctk.CTkFrame(self.lib_stage, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        self.lib_grid_view.grid(row=0, column=0, sticky="nsew")

        # Grid sub-header (changes between Library summary & Work detail)
        self.grid_header = ctk.CTkFrame(self.lib_grid_view, fg_color=THEME["surface_alt"], corner_radius=6)
        self.grid_header.pack(fill="x", padx=10, pady=(10, 6))

        self.btn_grid_back = ctk.CTkButton(
            self.grid_header, text="← Voltar", width=82, height=30,
            fg_color=THEME["surface_hover"], hover_color=THEME["primary"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self._show_works_grid,
        )
        self.lbl_grid_header_cover = ctk.CTkLabel(
            self.grid_header, text="", width=40, height=56,
            fg_color=THEME["input_bg"], corner_radius=4,
        )
        self.lbl_org_summary = ctk.CTkLabel(
            self.grid_header, text="Clique em 'Escanear' para carregar suas obras.",
            font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"], anchor="w",
        )
        self.lbl_org_summary.pack(side="left", padx=12, pady=10, fill="x", expand=True)

        self.work_actions_bar = ctk.CTkFrame(self.grid_header, fg_color="transparent")
        ctk.CTkButton(self.work_actions_bar, text="Continuar", width=86, height=30, fg_color=THEME["success"], hover_color=THEME["success_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self._active_work_continue).pack(side="left", padx=3)
        ctk.CTkButton(self.work_actions_bar, text="Remasterizar IA", width=116, height=30, fg_color=THEME["accent_ia"], hover_color=THEME["accent_ia_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self._active_work_upscale).pack(side="left", padx=3)
        ctk.CTkButton(self.work_actions_bar, text="Abrir Pasta", width=88, height=30, fg_color=THEME["input_bg"], hover_color=THEME["surface_hover"], border_width=1, border_color=THEME["border"], font=(FONT_FAMILY, 11), corner_radius=6, command=self._active_work_explorer).pack(side="left", padx=(3, 8))

        self.scroll_cover_grid = ctk.CTkScrollableFrame(self.lib_grid_view, fg_color=THEME["input_bg"], corner_radius=6)
        self.scroll_cover_grid.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.scroll_cover_grid.bind("<Configure>", self._on_grid_container_resize)

        # === VIEW B: Folder Organizer Panel ===
        self.lib_org_view = ctk.CTkFrame(self.lib_stage, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        self.lib_org_view.grid(row=0, column=0, sticky="nsew")

        org_split = ctk.CTkFrame(self.lib_org_view, fg_color="transparent")
        org_split.pack(fill="both", expand=True, padx=12, pady=12)

        org_left = ctk.CTkFrame(org_split, fg_color=THEME["surface_alt"], corner_radius=8)
        org_left.pack(side="left", fill="y", padx=(0, 8))
        org_left.pack_propagate(False)
        org_left.configure(width=360)

        ctk.CTkLabel(org_left, text="Regras de Organização", font=(FONT_FAMILY, 13, "bold"), text_color=THEME["warning_bright"]).pack(anchor="w", padx=14, pady=(12, 8))

        self.chk_org_normalize = ctk.CTkCheckBox(org_left, text="Padronizar capítulos (Capitulo 001 (PT-BR))", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_org_normalize.select()
        self.chk_org_normalize.pack(anchor="w", padx=14, pady=5)

        self.chk_org_universal = ctk.CTkCheckBox(org_left, text="Consolidar Manga_Downloads_Universal -> Obra/Cap", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_org_universal.select()
        self.chk_org_universal.pack(anchor="w", padx=14, pady=5)

        self.chk_org_collect_exports = ctk.CTkCheckBox(org_left, text="Agrupar .CBZ e .PDF em _Leitura (CBZ-PDF)", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_org_collect_exports.pack(anchor="w", padx=14, pady=5)

        self.chk_org_cleanup_temp = ctk.CTkCheckBox(org_left, text="Limpar temporárias ([Preprocessed], _temp_stitched)", font=(FONT_FAMILY, 11), text_color=THEME["warning_bright"], checkbox_width=18, checkbox_height=18)
        self.chk_org_cleanup_temp.select()
        self.chk_org_cleanup_temp.pack(anchor="w", padx=14, pady=5)

        self.chk_org_cleanup_orig = ctk.CTkCheckBox(org_left, text="Remover originais que já possuem [HD-Upscaled]", font=(FONT_FAMILY, 11), text_color="#f87171", checkbox_width=18, checkbox_height=18)
        self.chk_org_cleanup_orig.pack(anchor="w", padx=14, pady=(5, 14))

        ctk.CTkButton(org_left, text="Simular (Preview)", height=34, fg_color=THEME["primary"], hover_color=THEME["primary_hover"], font=(FONT_FAMILY, 12, "bold"), corner_radius=6, command=self.preview_organization_action).pack(fill="x", padx=14, pady=(4, 6))
        self.btn_apply_org = ctk.CTkButton(org_left, text="Aplicar Organização", height=34, fg_color=THEME["success"], hover_color=THEME["success_hover"], font=(FONT_FAMILY, 12, "bold"), corner_radius=6, command=self.apply_organization_action, state="disabled")
        self.btn_apply_org.pack(fill="x", padx=14, pady=4)

        org_right = ctk.CTkFrame(org_split, fg_color="transparent")
        org_right.pack(side="right", fill="both", expand=True)
        ctk.CTkLabel(org_right, text="Prévia das Ações (Dry-Run)", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_muted"]).pack(anchor="w", padx=4, pady=(0, 6))
        self.txt_org_preview = ctk.CTkTextbox(org_right, font=MONO_FONT, fg_color=THEME["input_bg"], border_width=1, border_color=THEME["border"], text_color=THEME["text_main"])
        self.txt_org_preview.pack(fill="both", expand=True)
        self.txt_org_preview.insert("end", "Clique em 'Simular (Preview)' para visualizar as ações antes de aplicá-las.\n")

        self._set_library_mode("grid")

    def _set_library_mode(self, mode: str):
        self._org_mode = mode
        if mode == "grid":
            self.lib_grid_view.tkraise()
            self.btn_mode_grid.configure(fg_color=THEME["primary"])
            self.btn_mode_org.configure(fg_color=THEME["surface_alt"])
        else:
            self.lib_org_view.tkraise()
            self.btn_mode_org.configure(fg_color=THEME["primary"])
            self.btn_mode_grid.configure(fg_color=THEME["surface_alt"])

    def _browse_org_root(self):
        current = Path(self.entry_org_root.get().strip())
        init_dir = current if current.is_dir() else DOWNLOADS_DIR
        f = filedialog.askdirectory(initialdir=str(init_dir), title="Selecione a pasta raiz de mangás")
        if f:
            self.set_download_dir(Path(f))
            self.scan_library_action()

    def _on_grid_container_resize(self, event=None):
        width = event.width if event else self.scroll_cover_grid.winfo_width()
        new_cols = max(2, min(7, max(1, (width - 24) // 172)))
        if new_cols == self._grid_cols:
            return
        self._grid_cols = new_cols
        if self._grid_resize_after_id is not None:
            try:
                self.after_cancel(self._grid_resize_after_id)
            except Exception:
                pass
        self._grid_resize_after_id = self.after(80, self._rerender_current_grid)

    def _rerender_current_grid(self):
        if self._org_active_work is not None:
            self._render_chapters_grid(self._org_active_work, self._org_chapters_list)
        elif self._org_entries_list:
            self._render_works_grid(self._org_entries_list)

    def scan_library_action(self):
        root_path = Path(self.entry_org_root.get().strip())
        if not root_path.is_dir():
            messagebox.showwarning("Aviso", "Informe uma pasta raiz válida.")
            return

        self.lbl_org_summary.configure(text="Escaneando biblioteca...")

        def run():
            entries = scan_library(root_path)

            def apply():
                self._org_entries_list = entries
                self._org_entries = {str(e.path): e for e in entries}
                self._show_works_grid()

            self.after(0, apply)

        threading.Thread(target=run, daemon=True).start()

    def _clear_grid_cards(self):
        self._grid_render_gen += 1
        for w in self.scroll_cover_grid.winfo_children():
            w.destroy()

    def _show_works_grid(self):
        self._org_active_work = None
        self._org_chapters_list = []
        self.btn_grid_back.pack_forget()
        self.lbl_grid_header_cover.pack_forget()
        self.work_actions_bar.pack_forget()

        total_mb = sum(e.size_mb for e in self._org_entries_list)
        self.lbl_org_summary.configure(text=f"Biblioteca: {len(self._org_entries_list)} obra(s) ({total_mb:.1f} MB)")
        self._render_works_grid(self._org_entries_list)

    def _render_works_grid(self, entries: list[LibraryEntry]):
        self._clear_grid_cards()
        gen = self._grid_render_gen
        cols = self._grid_cols
        for c in range(cols):
            self.scroll_cover_grid.grid_columnconfigure(c, weight=1)

        if not entries:
            ctk.CTkLabel(
                self.scroll_cover_grid,
                text="Nenhuma obra encontrada nesta pasta. Baixe um mangá ou selecione outra pasta raiz.",
                font=(FONT_FAMILY, 12), text_color=THEME["text_muted"],
            ).grid(row=0, column=0, columnspan=cols, pady=48)
            return

        for idx, ent in enumerate(entries):
            r, c = divmod(idx, cols)
            card = ctk.CTkFrame(
                self.scroll_cover_grid, width=158, height=256,
                fg_color=THEME["surface"], corner_radius=8,
                border_width=1, border_color=THEME["border"],
            )
            card.grid(row=r, column=c, padx=8, pady=8, sticky="n")
            card.pack_propagate(False)

            cov_lbl = ctk.CTkLabel(
                card, text="...", width=140, height=192,
                fg_color=THEME["surface_alt"], text_color=THEME["text_sub"],
                font=(FONT_FAMILY, 10, "bold"), corner_radius=6,
            )
            cov_lbl.pack(padx=8, pady=(8, 4))

            title_txt = ent.name if len(ent.name) <= 21 else ent.name[:19] + "…"
            title_lbl = ctk.CTkLabel(
                card, text=title_txt, font=(FONT_FAMILY, 11, "bold"),
                text_color=THEME["text_main"], anchor="w",
            )
            title_lbl.pack(fill="x", padx=8)

            sub_lbl = ctk.CTkLabel(
                card, text=f"{ent.chapters_count} caps · {ent.size_mb:.0f} MB",
                font=(FONT_FAMILY, 10), text_color=THEME["text_muted"], anchor="w",
            )
            sub_lbl.pack(fill="x", padx=8, pady=(0, 6))

            for widget in (card, cov_lbl, title_lbl, sub_lbl):
                widget.bind("<Button-1>", lambda e, entry=ent: self.open_work_chapters_view(entry))
                widget.configure(cursor="hand2")

            self._load_grid_thumb_async(
                cache_key=f"work::{ent.path}",
                label_widget=cov_lbl,
                image_path=ent.cover_path,
                fallback_source=ent.sample_reader_path,
                size=(140, 192),
                gen=gen,
            )

    def open_work_chapters_view(self, entry: LibraryEntry):
        """Open Level-2 grid displaying every chapter of the selected work with its original cover."""
        self._org_active_work = entry
        self.lbl_org_summary.configure(text=f"Carregando capítulos de {entry.name}...")

        def run():
            chapters = scan_work_chapters(entry.path)
            self.after(0, lambda: self._render_chapters_grid(entry, chapters))

        threading.Thread(target=run, daemon=True).start()

    def _render_chapters_grid(self, entry: LibraryEntry, chapters: list[ChapterEntry]):
        self._org_active_work = entry
        self._org_chapters_list = chapters
        self._clear_grid_cards()
        gen = self._grid_render_gen

        self.btn_grid_back.pack(side="left", padx=(10, 6), pady=10)
        self.lbl_grid_header_cover.pack(side="left", padx=(0, 8), pady=6)
        self.lbl_org_summary.configure(text=f"{entry.name}  —  {len(chapters)} capítulo(s) ({entry.size_mb:.1f} MB)")
        self.work_actions_bar.pack(side="right", padx=4, pady=8)

        self._load_grid_thumb_async(
            cache_key=f"hdr::{entry.path}",
            label_widget=self.lbl_grid_header_cover,
            image_path=entry.cover_path,
            fallback_source=entry.sample_reader_path,
            size=(40, 56),
            gen=gen,
        )

        cols = self._grid_cols
        for c in range(cols):
            self.scroll_cover_grid.grid_columnconfigure(c, weight=1)

        if not chapters:
            ctk.CTkLabel(
                self.scroll_cover_grid,
                text="Nenhum capítulo com imagens, CBZ ou PDF encontrado nesta obra.",
                font=(FONT_FAMILY, 12), text_color=THEME["text_muted"],
            ).grid(row=0, column=0, columnspan=cols, pady=48)
            return

        def append_batch(start_idx: int):
            if gen != self._grid_render_gen:
                return
            end_idx = min(len(chapters), start_idx + 18)
            for idx in range(start_idx, end_idx):
                ch = chapters[idx]
                r, c = divmod(idx, cols)
                card = ctk.CTkFrame(
                    self.scroll_cover_grid, width=158, height=252,
                    fg_color=THEME["surface"], corner_radius=8,
                    border_width=1, border_color=THEME["border"],
                )
                card.grid(row=r, column=c, padx=8, pady=8, sticky="n")
                card.pack_propagate(False)

                cov_lbl = ctk.CTkLabel(
                    card, text="...", width=140, height=188,
                    fg_color=THEME["surface_alt"], text_color=THEME["text_sub"],
                    font=(FONT_FAMILY, 10, "bold"), corner_radius=6,
                )
                cov_lbl.pack(padx=8, pady=(8, 4))

                ch_title = ch.name if len(ch.name) <= 21 else ch.name[:19] + "…"
                title_lbl = ctk.CTkLabel(
                    card, text=ch_title, font=(FONT_FAMILY, 11, "bold"),
                    text_color=THEME["text_main"], anchor="w",
                )
                title_lbl.pack(fill="x", padx=8)

                sub_lbl = ctk.CTkLabel(
                    card, text=ch.badge_label,
                    font=(FONT_FAMILY, 10), text_color=THEME["primary_bright"] if ch.is_hd else THEME["text_muted"],
                    anchor="w",
                )
                sub_lbl.pack(fill="x", padx=8, pady=(0, 6))

                for widget in (card, cov_lbl, title_lbl, sub_lbl):
                    widget.bind("<Button-1>", lambda e, chap=ch: self.open_in_reader(chap.path))
                    widget.configure(cursor="hand2")

                self._load_grid_thumb_async(
                    cache_key=f"chap::{ch.path}",
                    label_widget=cov_lbl,
                    image_path=ch.cover_image_path,
                    fallback_source=ch.path,
                    size=(140, 188),
                    gen=gen,
                )

            if end_idx < len(chapters):
                self.after(5, lambda: append_batch(end_idx))

        append_batch(0)

    def _load_grid_thumb_async(
        self,
        cache_key: str,
        label_widget: ctk.CTkLabel,
        image_path: Path | None,
        fallback_source: Path | None,
        size: tuple[int, int],
        gen: int,
    ):
        if cache_key in self._grid_thumb_cache:
            label_widget.configure(image=self._grid_thumb_cache[cache_key], text="")
            return

        def worker():
            if gen != self._grid_render_gen:
                return
            pil_img = None
            try:
                if image_path and image_path.is_file():
                    with Image.open(image_path) as im:
                        pil_img = ImageOps.fit(im.convert("RGB"), size, method=Image.Resampling.LANCZOS)
                elif fallback_source and fallback_source.exists():
                    src = ReaderSource(fallback_source)
                    try:
                        if len(src) > 0:
                            raw = src.open_page(0).convert("RGB")
                            pil_img = ImageOps.fit(raw, size, method=Image.Resampling.LANCZOS)
                    finally:
                        src.close()
            except Exception:
                pil_img = None

            if gen != self._grid_render_gen:
                return

            def commit():
                if gen != self._grid_render_gen or not label_widget.winfo_exists():
                    return
                if pil_img is None:
                    label_widget.configure(image=None, text="SEM\nCAPA")
                    return
                ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=size)
                self._grid_thumb_cache[cache_key] = ctk_img
                label_widget.configure(image=ctk_img, text="")

            self.after(0, commit)

        self._grid_executor.submit(worker)

    def generate_missing_covers_action(self):
        """Extract cover.jpg from the first page/CBZ for works missing cover.jpg."""
        if not self._org_entries_list:
            self.scan_library_action()
            return

        def worker():
            created = 0
            for ent in list(self._org_entries_list):
                if ent.cover_path and ent.cover_path.is_file():
                    continue
                if ent.chapter_dirs:
                    cov = save_work_cover(ent.path, fallback_image_dir=ent.chapter_dirs[0])
                    if cov:
                        created += 1
                        continue
                if ent.sample_reader_path and ent.sample_reader_path.exists():
                    try:
                        src = ReaderSource(ent.sample_reader_path)
                        try:
                            if len(src) > 0:
                                src.open_page(0).convert("RGB").save(ent.path / "cover.jpg", format="JPEG", quality=90)
                                created += 1
                        finally:
                            src.close()
                    except Exception:
                        pass

            self._grid_thumb_cache.clear()
            self.after(0, lambda: (
                self.scan_library_action(),
                messagebox.showinfo("Capas Geradas", f"{created} capa(s) gerada(s) nas pastas baixadas!"),
            ))

        threading.Thread(target=worker, daemon=True).start()

    def _active_work_continue(self):
        ent = self._org_active_work
        if not ent:
            return
        hist = self.reading_history.get_for_work(ent.path) if hasattr(self, "reading_history") else None
        if hist:
            self.open_in_reader(Path(hist.source_path), page_index=hist.page_index)
        elif self._org_chapters_list:
            self.open_in_reader(self._org_chapters_list[0].path)
        else:
            self.open_in_reader(ent.sample_reader_path or ent.path)

    def _active_work_upscale(self):
        ent = self._org_active_work
        if not ent:
            return
        self.entry_upscale_path.delete(0, "end")
        self.entry_upscale_path.insert(0, str(ent.path))
        self.navigate_to("upscale")

    def _active_work_explorer(self):
        ent = self._org_active_work
        if ent and os.name == "nt":
            os.startfile(str(ent.path))

    def preview_organization_action(self):
        root_path = Path(self.entry_org_root.get().strip())
        if not root_path.is_dir():
            messagebox.showwarning("Aviso", "Informe uma pasta raiz válida.")
            return

        actions = plan_organization(
            root_dir=root_path,
            normalize_names=bool(self.chk_org_normalize.get()),
            consolidate_universal=bool(self.chk_org_universal.get()),
            collect_exports=bool(self.chk_org_collect_exports.get()),
            cleanup_temp=bool(self.chk_org_cleanup_temp.get()),
            cleanup_originals_with_hd=bool(self.chk_org_cleanup_orig.get()),
        )
        self._org_planned_actions = actions
        self.txt_org_preview.delete("1.0", "end")

        if not actions:
            self.txt_org_preview.insert("end", "Tudo organizado! Nenhuma alteração necessária.\n")
            self.btn_apply_org.configure(state="disabled")
            return

        reclaim_mb = sum(a.reclaim_bytes for a in actions) / (1024 * 1024)
        self.txt_org_preview.insert("end", f"[PREVIEW] {len(actions)} ação(ões) | Espaço a liberar: {reclaim_mb:.1f} MB\n\n")
        for idx, act in enumerate(actions, 1):
            self.txt_org_preview.insert("end", f"{idx:02d}. {act.description}\n")
        self.btn_apply_org.configure(state="normal")

    def apply_organization_action(self):
        if not self._org_planned_actions:
            return
        count = len(self._org_planned_actions)
        if not messagebox.askyesno("Confirmar Organização", f"Aplicar {count} alteração(ões) nas pastas selecionadas?"):
            return

        applied, errors = apply_organization_plan(self._org_planned_actions)
        self._org_planned_actions = []
        self.btn_apply_org.configure(state="disabled")

        self.txt_org_preview.insert("end", f"\n[CONCLUÍDO] {applied} alteração(ões) aplicada(s).\n")
        if errors:
            self.txt_org_preview.insert("end", "[ERROS]\n" + "\n".join(errors) + "\n")
        self._grid_thumb_cache.clear()
        self.scan_library_action()
