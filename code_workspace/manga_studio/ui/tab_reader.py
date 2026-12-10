"""Async cached manga reader (folders, CBZ/ZIP, PDF, single/double RTL/webtoon, history, fullscreen)."""

from collections import OrderedDict
import concurrent.futures
from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from PIL import Image, ImageTk

from manga_studio.config import DOWNLOADS_DIR, FONT_FAMILY, THEME
from manga_studio.core.exporter import ReaderSource, find_sibling_chapters
from manga_studio.ui.theme import make_section_header

READER_MODES = ("single", "double_rtl", "webtoon")
READER_MODE_LABELS = {
    "single": "Modo: Página Única",
    "double_rtl": "Modo: Dupla (RTL)",
    "webtoon": "Modo: Scroll Contínuo",
}


class ReaderTabMixin:
    """View 4: Cached async manga reader with PDF, sibling chapters, reading history, and fullscreen."""

    def setup_tab_reader(self):
        tab = self.tab_reader
        self.reader_source: ReaderSource | None = None
        self.reader_index = 0
        self.reader_zoom = 1.0
        self.reader_fit_mode = True
        self.reader_mode = "single"
        self.reader_pan_x = 0
        self.reader_pan_y = 0
        self._pan_start = None
        self._webtoon_tk_refs: list[ImageTk.PhotoImage] = []
        self._page_cache: OrderedDict[int, Image.Image] = OrderedDict()
        self._page_cache_lock = threading.Lock()
        self._reader_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self._render_gen = 0
        self._resize_after_id = None
        self._sibling_chapters: list[Path] = []
        self._sibling_idx: int = -1
        self.compare_orig_image = None
        self.compare_hd_image = None

        make_section_header(
            tab,
            "Leitor & Comparador HD",
            "Leia pastas, .CBZ/.ZIP ou .PDF com histórico, páginas duplas (RTL), tela cheia (F11) e split HD.",
        )

        # Primary toolbar
        top_bar = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        top_bar.pack(fill="x", padx=16, pady=(0, 6))

        ctk.CTkButton(top_bar, text="Pasta", width=68, height=32, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], border_width=1, border_color=THEME["border"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self.load_chapter_for_reader).pack(side="left", padx=(10, 4), pady=8)
        ctk.CTkButton(top_bar, text="CBZ / PDF", width=86, height=32, fg_color=THEME["primary"], hover_color=THEME["primary_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self.load_cbz_for_reader).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(top_bar, text="Continuar Lendo", width=118, height=32, fg_color=THEME["success"], hover_color=THEME["success_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self.resume_last_reading).pack(side="left", padx=4, pady=8)

        self.lbl_reader_info = ctk.CTkLabel(top_bar, text="Nenhum capítulo aberto.", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"])
        self.lbl_reader_info.pack(side="left", padx=10)

        self.btn_next_chap = ctk.CTkButton(top_bar, text="Cap >>", width=68, height=32, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=lambda: self.step_chapter(1), state="disabled")
        self.btn_next_chap.pack(side="right", padx=(4, 10), pady=8)
        ctk.CTkButton(top_bar, text="Próxima", width=76, height=32, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self.reader_next_page).pack(side="right", padx=4, pady=8)
        self.lbl_page_counter = ctk.CTkLabel(top_bar, text="0 / 0", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["primary_bright"])
        self.lbl_page_counter.pack(side="right", padx=6)
        ctk.CTkButton(top_bar, text="Anterior", width=76, height=32, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self.reader_prev_page).pack(side="right", padx=4, pady=8)
        self.btn_prev_chap = ctk.CTkButton(top_bar, text="<< Cap", width=68, height=32, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=lambda: self.step_chapter(-1), state="disabled")
        self.btn_prev_chap.pack(side="right", padx=4, pady=8)

        # Secondary strip: Zoom, Mode, Fullscreen, and Split Comparator
        ctrl_bar = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        ctrl_bar.pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkButton(ctrl_bar, text="-", width=30, height=28, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], font=(FONT_FAMILY, 12, "bold"), corner_radius=6, command=lambda: self.reader_adjust_zoom(-0.15)).pack(side="left", padx=(10, 4), pady=6)
        self.lbl_zoom = ctk.CTkLabel(ctrl_bar, text="Ajustar", width=52, font=(FONT_FAMILY, 11, "bold"), text_color=THEME["text_main"])
        self.lbl_zoom.pack(side="left", padx=2)
        ctk.CTkButton(ctrl_bar, text="+", width=30, height=28, fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"], font=(FONT_FAMILY, 12, "bold"), corner_radius=6, command=lambda: self.reader_adjust_zoom(0.15)).pack(side="left", padx=4, pady=6)
        ctk.CTkButton(ctrl_bar, text="Ajustar", width=66, height=28, fg_color=THEME["input_bg"], hover_color=THEME["surface_hover"], border_width=1, border_color=THEME["border"], font=(FONT_FAMILY, 11), corner_radius=6, command=self.reader_reset_zoom).pack(side="left", padx=4, pady=6)

        self.btn_reader_mode = ctk.CTkButton(
            ctrl_bar, text=READER_MODE_LABELS["single"], width=152, height=28,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self.cycle_reader_mode,
        )
        self.btn_reader_mode.pack(side="left", padx=6, pady=6)

        self.btn_fullscreen = ctk.CTkButton(
            ctrl_bar, text="Tela Cheia (F11)", width=116, height=28,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self.toggle_fullscreen,
        )
        self.btn_fullscreen.pack(side="left", padx=4, pady=6)

        ctk.CTkButton(ctrl_bar, text="Comparar Orig vs HD", width=142, height=28, fg_color=THEME["accent_ia"], hover_color=THEME["accent_ia_hover"], font=(FONT_FAMILY, 11, "bold"), corner_radius=6, command=self.pick_compare_pair).pack(side="right", padx=(6, 10), pady=6)

        self.slider_split = ctk.CTkSlider(ctrl_bar, from_=0, to=100, number_of_steps=100, width=130, progress_color=THEME["primary_bright"], button_color=THEME["primary_bright"], command=self.update_split_comparison)
        self.slider_split.set(50)
        self.slider_split.pack(side="right", padx=6, pady=6)
        ctk.CTkLabel(ctrl_bar, text="Split:", font=(FONT_FAMILY, 11), text_color=THEME["text_muted"]).pack(side="right", padx=(6, 0))

        # Canvas viewport
        canvas_wrap = ctk.CTkFrame(tab, fg_color=THEME["input_bg"], corner_radius=8, border_width=1, border_color=THEME["border"])
        canvas_wrap.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        self.reader_canvas = tk.Canvas(canvas_wrap, bg=THEME["input_bg"], highlightthickness=0)
        self.reader_vscroll = tk.Scrollbar(canvas_wrap, orient="vertical", command=self.reader_canvas.yview)
        self.reader_canvas.configure(yscrollcommand=self.reader_vscroll.set)

        self.reader_canvas.pack(side="left", fill="both", expand=True, padx=2, pady=2)
        self.reader_vscroll.pack(side="right", fill="y", pady=2)

        self.reader_canvas.bind("<Configure>", self._on_reader_resize)
        self.reader_canvas.bind("<MouseWheel>", self._on_reader_wheel)
        self.reader_canvas.bind("<ButtonPress-1>", self._on_reader_pan_start)
        self.reader_canvas.bind("<B1-Motion>", self._on_reader_pan_move)

    def _on_reader_resize(self, event=None):
        if self._resize_after_id is not None:
            try:
                self.after_cancel(self._resize_after_id)
            except Exception:
                pass
        self._resize_after_id = self.after(60, self.render_current_page)

    def _is_reader_shortcut_active(self, event) -> bool:
        if getattr(self, "active_view_key", None) != "reader":
            return False
        widget = self.focus_get()
        return not isinstance(widget, (tk.Entry, tk.Text, ctk.CTkEntry, ctk.CTkTextbox))

    def handle_reader_key(self, action: str, event=None):
        if not self._is_reader_shortcut_active(event):
            return
        if action == "prev":
            self.reader_prev_page()
        elif action == "next":
            self.reader_next_page()
        elif action == "zoom_in":
            self.reader_adjust_zoom(0.15)
        elif action == "zoom_out":
            self.reader_adjust_zoom(-0.15)
        elif action == "zoom_reset":
            self.reader_reset_zoom()

    def _get_cached_page(self, index: int) -> Image.Image:
        with self._page_cache_lock:
            if index in self._page_cache:
                self._page_cache.move_to_end(index)
                return self._page_cache[index]

        im = self.reader_source.open_page(index)
        with self._page_cache_lock:
            self._page_cache[index] = im
            self._page_cache.move_to_end(index)
            while len(self._page_cache) > 30:
                self._page_cache.popitem(last=False)
        return im

    def _prefetch_nearby_pages(self, current_idx: int) -> None:
        if not self.reader_source:
            return
        total = len(self.reader_source)
        for nxt in (current_idx + 1, current_idx + 2, current_idx + 3):
            if 0 <= nxt < total:
                self._reader_executor.submit(self._safe_prefetch, nxt)

    def _safe_prefetch(self, idx: int) -> None:
        try:
            if self.reader_source and idx < len(self.reader_source):
                self._get_cached_page(idx)
        except Exception:
            pass

    def _update_sibling_chapters(self, opened_path: Path):
        siblings = find_sibling_chapters(opened_path)
        self._sibling_chapters = siblings
        try:
            self._sibling_idx = [p.resolve() for p in siblings].index(opened_path.resolve())
        except ValueError:
            self._sibling_idx = -1
        self.btn_prev_chap.configure(state="normal" if self._sibling_idx > 0 else "disabled")
        self.btn_next_chap.configure(state="normal" if 0 <= self._sibling_idx < len(siblings) - 1 else "disabled")

    def step_chapter(self, delta: int):
        new_idx = self._sibling_idx + delta
        if 0 <= new_idx < len(self._sibling_chapters):
            self.open_in_reader(self._sibling_chapters[new_idx])

    def _record_reader_progress(self):
        if self.reader_source and len(self.reader_source) > 0 and hasattr(self, "reading_history"):
            self.reading_history.record_progress(
                self.reader_source.source_path,
                self.reader_source.title,
                self.reader_index,
                len(self.reader_source),
            )

    def open_in_reader(self, target_path: Path, page_index: int = 0):
        """Open a folder, .cbz/.zip archive, or .pdf file directly in the reader view."""
        try:
            src = ReaderSource(Path(target_path))
        except Exception as exc:
            messagebox.showerror("Erro", f"Falha ao abrir arquivo: {exc}")
            return

        if len(src) == 0:
            messagebox.showwarning("Aviso", "Nenhuma imagem encontrada neste capítulo/arquivo.")
            return

        with self._page_cache_lock:
            self._page_cache.clear()
        if self.reader_source is not None:
            self.reader_source.close()
        self.reader_source = src
        self.reader_index = max(0, min(page_index, len(src) - 1))
        self.compare_orig_image = None
        self.compare_hd_image = None
        self.reader_reset_zoom(render=False)
        self._update_sibling_chapters(src.source_path)
        self.lbl_reader_info.configure(text=src.title)
        self.lbl_page_counter.configure(text=f"{self.reader_index + 1} / {len(src)}")
        self._record_reader_progress()
        self.navigate_to("reader")
        self.render_current_page()

    def resume_last_reading(self):
        """Resume the most recently read chapter at its saved page."""
        entry = self.reading_history.get_latest() if hasattr(self, "reading_history") else None
        if not entry:
            messagebox.showinfo("Histórico", "Nenhuma leitura recente registrada ainda.")
            return
        self.open_in_reader(Path(entry.source_path), page_index=entry.page_index)

    def load_chapter_for_reader(self):
        f = filedialog.askdirectory(initialdir=str(DOWNLOADS_DIR), title="Selecione a pasta de um capítulo ou obra")
        if f:
            self.open_in_reader(Path(f))

    def load_cbz_for_reader(self):
        f = filedialog.askopenfilename(
            initialdir=str(DOWNLOADS_DIR),
            title="Selecione um arquivo CBZ, ZIP ou PDF",
            filetypes=[("Quadrinhos (CBZ/ZIP/PDF)", "*.cbz *.zip *.pdf"), ("Todos os arquivos", "*.*")],
        )
        if f:
            self.open_in_reader(Path(f))

    def cycle_reader_mode(self):
        idx = (READER_MODES.index(self.reader_mode) + 1) % len(READER_MODES)
        self.reader_mode = READER_MODES[idx]
        self.btn_reader_mode.configure(text=READER_MODE_LABELS[self.reader_mode])
        self.reader_pan_x = 0
        self.reader_pan_y = 0
        self.render_current_page()

    def toggle_reader_scroll_mode(self):
        self.cycle_reader_mode()

    def reader_adjust_zoom(self, delta: float):
        if self.reader_fit_mode:
            self.reader_fit_mode = False
            self.reader_zoom = 1.0
        self.reader_zoom = max(0.3, min(3.5, round(self.reader_zoom + delta, 2)))
        self.lbl_zoom.configure(text=f"{int(self.reader_zoom * 100)}%")
        self.render_current_page()

    def reader_reset_zoom(self, render: bool = True):
        self.reader_fit_mode = True
        self.reader_zoom = 1.0
        self.reader_pan_x = 0
        self.reader_pan_y = 0
        self.lbl_zoom.configure(text="Ajustar")
        if render:
            self.render_current_page()

    def _on_reader_wheel(self, event):
        if event.state & 0x0004:
            self.reader_adjust_zoom(0.15 if event.delta > 0 else -0.15)
            return
        if self.reader_mode == "webtoon":
            self.reader_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        elif event.delta < 0:
            self.reader_next_page()
        else:
            self.reader_prev_page()

    def _on_reader_pan_start(self, event):
        self._pan_start = (event.x, event.y)

    def _on_reader_pan_move(self, event):
        if self.reader_mode == "webtoon" or self.reader_fit_mode or not self._pan_start:
            return
        dx = event.x - self._pan_start[0]
        dy = event.y - self._pan_start[1]
        self._pan_start = (event.x, event.y)
        self.reader_pan_x += dx
        self.reader_pan_y += dy
        self.render_current_page()

    def reader_next_page(self):
        if not self.reader_source or len(self.reader_source) == 0:
            return
        step = 2 if self.reader_mode == "double_rtl" else 1
        if self.reader_index < len(self.reader_source) - 1:
            self.reader_index = min(len(self.reader_source) - 1, self.reader_index + step)
            self.reader_pan_x = 0
            self.reader_pan_y = 0
            self.lbl_page_counter.configure(text=f"{self.reader_index + 1} / {len(self.reader_source)}")
            self._record_reader_progress()
            self.render_current_page()

    def reader_prev_page(self):
        if not self.reader_source or len(self.reader_source) == 0:
            return
        step = 2 if self.reader_mode == "double_rtl" else 1
        if self.reader_index > 0:
            self.reader_index = max(0, self.reader_index - step)
            self.reader_pan_x = 0
            self.reader_pan_y = 0
            self.lbl_page_counter.configure(text=f"{self.reader_index + 1} / {len(self.reader_source)}")
            self._record_reader_progress()
            self.render_current_page()

    def _compose_double_rtl_page(self, idx: int) -> Image.Image:
        im1 = self._get_cached_page(idx).convert("RGB")
        if idx + 1 >= len(self.reader_source):
            return im1
        w1, h1 = im1.size
        if w1 > h1:
            return im1
        im2 = self._get_cached_page(idx + 1).convert("RGB")
        w2, h2 = im2.size
        if w2 > h2:
            return im1
        target_h = max(h1, h2)
        nw1 = max(1, int(w1 * (target_h / h1)))
        nw2 = max(1, int(w2 * (target_h / h2)))
        im1_r = im1.resize((nw1, target_h), Image.Resampling.LANCZOS)
        im2_r = im2.resize((nw2, target_h), Image.Resampling.LANCZOS)
        gap = 8
        combined = Image.new("RGB", (nw2 + gap + nw1, target_h), (11, 13, 16))
        combined.paste(im2_r, (0, 0))
        combined.paste(im1_r, (nw2 + gap, 0))
        return combined

    def render_current_page(self):
        if self.compare_orig_image and self.compare_hd_image:
            self.update_split_comparison()
            return
        if not self.reader_source or self.reader_index >= len(self.reader_source):
            return

        canv_w = self.reader_canvas.winfo_width()
        canv_h = self.reader_canvas.winfo_height()
        if canv_w < 50 or canv_h < 50:
            return

        self._render_gen += 1
        gen = self._render_gen

        if self.reader_mode == "webtoon":
            self._render_webtoon_strip_async(canv_w, gen)
            return

        idx = self.reader_index
        mode = self.reader_mode
        fit = self.reader_fit_mode
        zoom = self.reader_zoom
        pan_x = self.reader_pan_x
        pan_y = self.reader_pan_y

        def resize_worker():
            try:
                im = self._compose_double_rtl_page(idx) if mode == "double_rtl" else self._get_cached_page(idx)
                w, h = im.size
                scale = min(canv_w / w, canv_h / h) if fit else min(canv_w / w, canv_h / h) * zoom
                nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
                im_resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
            except Exception as exc:
                print(f"Erro ao renderizar imagem no leitor: {exc}")
                return

            def commit():
                if gen != self._render_gen:
                    return
                self._current_tk_img = ImageTk.PhotoImage(im_resized)
                self.reader_canvas.delete("all")
                self.reader_canvas.configure(scrollregion=(0, 0, canv_w, canv_h))
                self.reader_canvas.create_image((canv_w // 2) + pan_x, (canv_h // 2) + pan_y, image=self._current_tk_img, anchor="center")
                self._prefetch_nearby_pages(idx)

            self.after(0, commit)

        self._reader_executor.submit(resize_worker)

    def _render_webtoon_strip_async(self, canv_w: int, gen: int):
        """Decode and resize webtoon strip pages off the main thread in batches."""
        self.reader_canvas.delete("all")
        self._webtoon_tk_refs.clear()
        self.reader_canvas.yview_moveto(0)

        target_w = max(200, int((canv_w - 28) * (1.0 if self.reader_fit_mode else self.reader_zoom)))
        start_idx = self.reader_index
        end_idx = min(len(self.reader_source), start_idx + 20)

        def worker():
            y_cursor = 10
            for idx in range(start_idx, end_idx):
                if gen != self._render_gen:
                    return
                try:
                    im = self._get_cached_page(idx)
                    w, h = im.size
                    scale = target_w / w
                    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
                    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
                except Exception:
                    continue

                y_pos = y_cursor
                y_cursor += nh + 8
                total_h = y_cursor

                def append_page(img_pil=resized, y=y_pos, scroll_h=total_h):
                    if gen != self._render_gen:
                        return
                    tk_img = ImageTk.PhotoImage(img_pil)
                    self._webtoon_tk_refs.append(tk_img)
                    self.reader_canvas.create_image(canv_w // 2, y, image=tk_img, anchor="n")
                    self.reader_canvas.configure(scrollregion=(0, 0, canv_w, scroll_h))

                self.after(0, append_page)

        self._reader_executor.submit(worker)

    def pick_compare_pair(self):
        f_orig = filedialog.askopenfilename(initialdir=str(DOWNLOADS_DIR), title="Selecione a página ORIGINAL (Antes)")
        if not f_orig:
            return
        f_hd = filedialog.askopenfilename(initialdir=str(DOWNLOADS_DIR), title="Selecione a página REMASTERIZADA EM HD (Depois)")
        if not f_hd:
            return
        try:
            self.compare_orig_image = Image.open(f_orig).convert("RGB")
            self.compare_hd_image = Image.open(f_hd).convert("RGB")
            self.lbl_reader_info.configure(text="Comparador Antes / Depois Ativo")
            self.update_split_comparison()
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao carregar imagens para comparação: {e}")

    def update_split_comparison(self, val=None):
        if not self.compare_orig_image or not self.compare_hd_image:
            return
        canv_w = self.reader_canvas.winfo_width()
        canv_h = self.reader_canvas.winfo_height()
        if canv_w < 50 or canv_h < 50:
            return

        pct = self.slider_split.get() / 100.0
        target_h = canv_h - 20
        scale = target_h / self.compare_hd_image.height
        target_w = int(self.compare_hd_image.width * scale)
        if target_w > canv_w - 20:
            scale = (canv_w - 20) / self.compare_hd_image.width
            target_w = int(self.compare_hd_image.width * scale)
            target_h = int(self.compare_hd_image.height * scale)

        im_hd_res = self.compare_hd_image.resize((target_w, target_h), Image.Resampling.LANCZOS)
        im_orig_res = self.compare_orig_image.resize((target_w, target_h), Image.Resampling.LANCZOS)

        split_x = int(target_w * pct)
        merged = Image.new("RGB", (target_w, target_h))

        if split_x > 0:
            merged.paste(im_orig_res.crop((0, 0, split_x, target_h)), (0, 0))
        if split_x < target_w:
            merged.paste(im_hd_res.crop((split_x, 0, target_w, target_h)), (split_x, 0))

        self._current_tk_img = ImageTk.PhotoImage(merged)
        self.reader_canvas.delete("all")
        self.reader_canvas.configure(scrollregion=(0, 0, canv_w, canv_h))
        self.reader_canvas.create_image(canv_w // 2, canv_h // 2, image=self._current_tk_img, anchor="center")
