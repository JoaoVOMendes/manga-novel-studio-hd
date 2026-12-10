"""Main MangaStudioApp window with fixed sidebar rail and Studio Editorial dark UI."""

from pathlib import Path
import customtkinter as ctk

from manga_studio import __version__
from manga_studio.config import FONT_FAMILY, THEME, load_download_dir, save_download_dir
from manga_studio.core.download_queue import DownloadQueueManager
from manga_studio.core.history import ReadingHistoryManager
from manga_studio.ui.tab_download import DownloadTabMixin
from manga_studio.ui.tab_favorites import FavoritesTabMixin
from manga_studio.ui.tab_organizer import OrganizerTabMixin
from manga_studio.ui.tab_reader import ReaderTabMixin
from manga_studio.ui.tab_upscale import UpscaleTabMixin
from manga_studio.ui.tab_url import UrlTabMixin
from manga_studio.ui.theme import apply_dark_ttk_style


NAV_ITEMS = [
    ("download", "📥  Catálogo & Fila"),
    ("url", "🌐  Fontes & URL"),
    ("upscale", "✨  Remasterizador IA"),
    ("reader", "📖  Leitor HD"),
    ("organizer", "🗂️  Biblioteca & Pastas"),
    ("favorites", "⭐  Favoritos"),
]


class _TabViewShim:
    """Backwards-compatible navigation adapter for legacy callers using tabview.set(label)."""

    def __init__(self, app: "MangaStudioApp"):
        self._app = app
        self._label_to_key = {
            "📥  Catálogo e Download": "download",
            "🌐  Fontes & Link Direto (300+ Sites)": "url",
            "✨  Remasterizador IA & Conversor": "upscale",
            "📖  Leitor & Comparador HD": "reader",
            "🗂️  Biblioteca & Organizador": "organizer",
            "⭐  Favoritos & Monitoramento": "favorites",
        }

    def set(self, label_or_key: str) -> None:
        key = self._label_to_key.get(label_or_key, label_or_key)
        self._app.navigate_to(key)

    def get(self) -> str:
        return self._app.active_view_key


class MangaStudioApp(
    ctk.CTk,
    DownloadTabMixin,
    UrlTabMixin,
    UpscaleTabMixin,
    ReaderTabMixin,
    OrganizerTabMixin,
    FavoritesTabMixin,
):
    """Desktop workstation for downloading, upscaling, organizing, and reading manga."""

    def __init__(self):
        super().__init__()
        self.title("Manga Studio HD — Studio Workstation")
        self.geometry("1240x840")
        self.minsize(1060, 720)
        self.configure(fg_color=THEME["bg_root"])

        apply_dark_ttk_style(self)

        self.found_mangas = []
        self.current_manga = None
        self.current_chapters = []
        self.current_used_lang = "pt-br"
        self.current_is_fallback = False
        self.chapter_data_map = {}
        self.stop_current_task = False
        self.active_process = None
        self.is_fullscreen = False
        self.download_dir = load_download_dir()
        self.download_queue = DownloadQueueManager()
        self.reading_history = ReadingHistoryManager()
        self.active_view_key = "download"
        self._views: dict[str, ctk.CTkFrame] = {}
        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        self._nav_bars: dict[str, ctk.CTkFrame] = {}
        self.tabview = _TabViewShim(self)

        self.build_ui()
        self._bind_shortcuts()

    def build_ui(self):
        # Root horizontal layout: Fixed Sidebar (left) + Flat Workspace Stage (right)
        shell = ctk.CTkFrame(self, fg_color=THEME["bg_root"], corner_radius=0)
        shell.pack(fill="both", expand=True)

        self.sidebar = ctk.CTkFrame(shell, fg_color=THEME["sidebar_bg"], width=224, corner_radius=0)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        # Hairline vertical divider
        self.sidebar_divider = ctk.CTkFrame(shell, fg_color=THEME["border"], width=1, corner_radius=0)
        self.sidebar_divider.pack(side="left", fill="y")

        # Workspace stage
        self.stage = ctk.CTkFrame(shell, fg_color=THEME["bg_root"], corner_radius=0)
        self.stage.pack(side="right", fill="both", expand=True)
        self.stage.grid_rowconfigure(0, weight=1)
        self.stage.grid_columnconfigure(0, weight=1)

        # Brand Header inside Sidebar
        brand_box = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand_box.pack(fill="x", padx=16, pady=(20, 16))

        top_brand = ctk.CTkFrame(brand_box, fg_color="transparent")
        top_brand.pack(fill="x")
        ctk.CTkLabel(
            top_brand, text="MANGA STUDIO",
            font=(FONT_FAMILY, 15, "bold"), text_color=THEME["text_main"],
        ).pack(side="left")
        ctk.CTkLabel(
            top_brand, text="HD",
            font=(FONT_FAMILY, 10, "bold"),
            fg_color=THEME["primary"], text_color="#ffffff",
            corner_radius=4, width=28, height=18,
        ).pack(side="left", padx=(6, 0))

        ctk.CTkLabel(
            brand_box, text=f"Workstation v{__version__}",
            font=(FONT_FAMILY, 10), text_color=THEME["text_sub"],
        ).pack(anchor="w", pady=(2, 0))

        ctk.CTkFrame(self.sidebar, fg_color=THEME["border"], height=1).pack(fill="x", padx=16, pady=(0, 12))

        # Navigation items
        for key, label in NAV_ITEMS:
            row = ctk.CTkFrame(self.sidebar, fg_color="transparent", height=38)
            row.pack(fill="x", padx=10, pady=2)
            row.pack_propagate(False)

            indicator = ctk.CTkFrame(row, fg_color="transparent", width=3, corner_radius=2)
            indicator.pack(side="left", fill="y", pady=6)

            btn = ctk.CTkButton(
                row,
                text=label,
                anchor="w",
                height=36,
                corner_radius=6,
                fg_color="transparent",
                hover_color=THEME["surface_alt"],
                text_color=THEME["text_muted"],
                font=(FONT_FAMILY, 12, "bold"),
                command=lambda k=key: self.navigate_to(k),
            )
            btn.pack(side="left", fill="both", expand=True, padx=(4, 0))

            self._nav_bars[key] = indicator
            self._nav_buttons[key] = btn

            view = ctk.CTkFrame(self.stage, fg_color=THEME["bg_root"], corner_radius=0)
            view.grid(row=0, column=0, sticky="nsew")
            self._views[key] = view

        # Alias view containers to existing mixin attributes
        self.tab_download = self._views["download"]
        self.tab_url = self._views["url"]
        self.tab_upscale = self._views["upscale"]
        self.tab_reader = self._views["reader"]
        self.tab_organizer = self._views["organizer"]
        self.tab_favorites = self._views["favorites"]

        # Sidebar status footer
        status_footer = ctk.CTkFrame(self.sidebar, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        status_footer.pack(side="bottom", fill="x", padx=12, pady=14)

        ctk.CTkLabel(status_footer, text="STATUS ATUAL", font=(FONT_FAMILY, 9, "bold"), text_color=THEME["text_sub"]).pack(anchor="w", padx=10, pady=(8, 2))
        self.lbl_sidebar_status = ctk.CTkLabel(status_footer, text="Pronto", font=(FONT_FAMILY, 11, "bold"), text_color=THEME["primary_bright"], anchor="w", wraplength=176)
        self.lbl_sidebar_status.pack(fill="x", padx=10, pady=(0, 8))

        self.setup_tab_download()
        self.setup_tab_url()
        self.setup_tab_upscale()
        self.setup_tab_reader()
        self.setup_tab_organizer()
        self.setup_tab_favorites()

        self.navigate_to("download")

    def navigate_to(self, key: str) -> None:
        """Switch the active workspace view and update sidebar highlight."""
        if key not in self._views:
            return
        self.active_view_key = key
        self._views[key].tkraise()
        for k, btn in self._nav_buttons.items():
            if k == key:
                btn.configure(fg_color=THEME["surface_alt"], text_color=THEME["text_main"])
                self._nav_bars[k].configure(fg_color=THEME["primary_bright"])
            else:
                btn.configure(fg_color="transparent", text_color=THEME["text_muted"])
                self._nav_bars[k].configure(fg_color="transparent")
        if key == "organizer" and not getattr(self, "_org_initial_scanned", False):
            self._org_initial_scanned = True
            self.after(50, self.scan_library_action)

    def set_sidebar_status(self, text: str) -> None:
        """Update compact status indicator inside the sidebar footer."""
        if hasattr(self, "lbl_sidebar_status"):
            self.lbl_sidebar_status.configure(text=text)

    def get_download_dir(self) -> Path:
        """Return active root destination directory for downloads."""
        return Path(self.download_dir)

    def set_download_dir(self, new_path: Path) -> Path:
        """Update, persist, and sync the download destination folder across tabs."""
        target = save_download_dir(Path(new_path))
        self.download_dir = target
        for attr in ("entry_dl_dest", "entry_url_dest", "entry_org_root"):
            entry = getattr(self, attr, None)
            if entry is not None:
                entry.delete(0, "end")
                entry.insert(0, str(target))
        if getattr(self, "current_manga", None) and getattr(self, "current_chapters", None):
            self.display_chapters_fluid(
                self.current_chapters,
                self.current_used_lang,
                getattr(self, "current_is_fallback", False),
            )
        return target

    def _bind_shortcuts(self):
        self.bind("<Left>", lambda e: self.handle_reader_key("prev", e))
        self.bind("<Right>", lambda e: self.handle_reader_key("next", e))
        self.bind("<plus>", lambda e: self.handle_reader_key("zoom_in", e))
        self.bind("<equal>", lambda e: self.handle_reader_key("zoom_in", e))
        self.bind("<minus>", lambda e: self.handle_reader_key("zoom_out", e))
        self.bind("<Key-0>", lambda e: self.handle_reader_key("zoom_reset", e))
        self.bind("<F11>", lambda e: self.toggle_fullscreen())
        self.bind("<Escape>", lambda e: self.toggle_fullscreen(force=False) if self.is_fullscreen else None)

    def toggle_fullscreen(self, force: bool | None = None) -> None:
        """Toggle distraction-free fullscreen mode hiding the sidebar."""
        target = (not self.is_fullscreen) if force is None else bool(force)
        if target == self.is_fullscreen:
            return
        self.is_fullscreen = target
        try:
            self.attributes("-fullscreen", target)
        except Exception:
            pass
        if target:
            self.sidebar_divider.pack_forget()
            self.sidebar.pack_forget()
        else:
            self.stage.pack_forget()
            self.sidebar.pack(side="left", fill="y")
            self.sidebar_divider.pack(side="left", fill="y")
            self.stage.pack(side="right", fill="both", expand=True)
        if hasattr(self, "btn_fullscreen"):
            self.btn_fullscreen.configure(text="Sair Tela Cheia" if target else "Tela Cheia (F11)")

    def cancel_task(self):
        """Cancel active download, queue, gallery-dl, or AI upscaling task."""
        self.stop_current_task = True
        proc = self.active_process
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self.set_sidebar_status("Cancelando...")
        if hasattr(self, "txt_upscale_log"):
            self.log_upscale("[SISTEMA] Solicitando parada das tarefas...")

    def destroy(self):
        """Shut down background thumbnail/reader executors cleanly before window teardown."""
        if hasattr(self, "_grid_render_gen"):
            self._grid_render_gen += 1
        if hasattr(self, "_render_gen"):
            self._render_gen += 1
        for attr in ("_grid_executor", "_reader_executor"):
            ex = getattr(self, attr, None)
            if ex is not None:
                try:
                    ex.shutdown(wait=True, cancel_futures=True)
                except Exception:
                    pass
        super().destroy()


def main():
    app = MangaStudioApp()
    app.mainloop()
