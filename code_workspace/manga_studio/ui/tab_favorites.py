"""Favorites and multi-source new chapter monitoring tab."""

import json
import threading
import time
from tkinter import messagebox
import customtkinter as ctk

from manga_studio.config import FAVORITES_FILE, FONT_FAMILY, THEME
from manga_studio.providers.mangadex import MangaDexProvider
from manga_studio.providers.mangalivre import MangaLivreProvider, is_mangalivre_url
from manga_studio.ui.theme import make_section_header


class FavoritesTabMixin:
    """View 6: Favorites persistence, multi-source update checker, and 1-click catalog/download actions."""

    def setup_tab_favorites(self):
        tab = self.tab_favorites
        self.favorites_data = self.load_favorites()

        make_section_header(
            tab,
            "Favoritos & Monitoramento",
            "Acompanhe obras do MangaDex e MangaLivre e verifique novos capítulos com um clique.",
        )

        top_f = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        top_f.pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkLabel(top_f, text="Obras Acompanhadas", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"]).pack(side="left", padx=12, pady=10)

        self.btn_check_favs = ctk.CTkButton(
            top_f, text="Verificar Novos Capítulos", width=180, height=32,
            fg_color=THEME["success"], hover_color=THEME["success_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.check_new_chapters,
        )
        self.btn_check_favs.pack(side="right", padx=12, pady=8)

        self.scroll_favs = ctk.CTkScrollableFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        self.scroll_favs.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.refresh_favorites_ui()

    def load_favorites(self) -> dict:
        if FAVORITES_FILE.exists():
            try:
                return json.loads(FAVORITES_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def save_favorites(self) -> None:
        try:
            FAVORITES_FILE.write_text(json.dumps(self.favorites_data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            print(f"Erro ao salvar favoritos: {e}")

    def save_current_to_favorites(self):
        if not self.current_manga:
            messagebox.showwarning("Aviso", "Selecione uma obra primeiro no catálogo para salvar.")
            return
        m_id = self.current_manga["id"]
        m_title = self.current_manga["title"]
        last_ch = self.current_chapters[-1]["chapter"] if self.current_chapters else "?"
        src = self.current_manga.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")

        self.favorites_data[m_id] = {
            "title": m_title,
            "last_known_chapter": last_ch,
            "source": src,
            "cover_url": self.current_manga.get("cover_url", ""),
            "has_new": False,
            "saved_at": time.strftime("%d/%m/%Y %H:%M"),
        }
        self.save_favorites()
        self.refresh_favorites_ui()
        messagebox.showinfo("Sucesso", f"'{m_title}' adicionado aos seus Favoritos!")

    def remove_favorite(self, m_id: str):
        if m_id in self.favorites_data:
            del self.favorites_data[m_id]
            self.save_favorites()
            self.refresh_favorites_ui()

    def open_favorite_in_catalog(self, m_id: str, info: dict, select_latest: bool = False):
        src = info.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
        manga_obj = {
            "id": m_id,
            "title": info.get("title", "Obra"),
            "desc": "",
            "status": "Favorito",
            "year": "-",
            "rating": "MANGALIVRE" if src == "mangalivre" else "SAFE",
            "source": src,
            "cover_url": info.get("cover_url", ""),
            "work_type": "Original",
        }
        self.navigate_to("download")

        def after_load(chaps):
            if select_latest and chaps:
                last_iid = chaps[-1]["chapter"]
                if last_iid in self.chapter_data_map:
                    self.tree_chapters.selection_set([last_iid])
                    self.tree_chapters.see(last_iid)
                    self.on_tree_selection_changed()

        self.load_chapters_action(manga_obj, on_loaded=after_load)

    def refresh_favorites_ui(self):
        for w in self.scroll_favs.winfo_children():
            w.destroy()
        if not self.favorites_data:
            ctk.CTkLabel(
                self.scroll_favs,
                text="Nenhuma obra favoritada. Pesquise no Catálogo e clique em '★ Favoritar'.",
                font=(FONT_FAMILY, 12),
                text_color=THEME["text_muted"],
            ).pack(pady=32)
            return

        for m_id, info in self.favorites_data.items():
            src = info.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
            src_badge = "ML" if src == "mangalivre" else "MD"

            card = ctk.CTkFrame(self.scroll_favs, fg_color=THEME["surface_alt"], corner_radius=6, border_width=1, border_color=THEME["border"])
            card.pack(fill="x", padx=8, pady=4)

            ctk.CTkLabel(
                card, text=src_badge, width=30, height=20, corner_radius=4,
                fg_color=THEME["surface_hover"], text_color=THEME["primary_bright"],
                font=(FONT_FAMILY, 10, "bold"),
            ).pack(side="left", padx=(10, 6), pady=10)

            ctk.CTkLabel(card, text=info["title"], font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"]).pack(side="left", padx=4, pady=10)
            ctk.CTkLabel(card, text=f"Último Cap: {info.get('last_known_chapter', '?')}", font=(FONT_FAMILY, 11), text_color=THEME["text_muted"]).pack(side="left", padx=8)

            if info.get("has_new"):
                ctk.CTkLabel(card, text="NOVO", font=(FONT_FAMILY, 10, "bold"), fg_color=THEME["success"], text_color="#ffffff", corner_radius=4, width=48, height=20).pack(side="left", padx=6)

            ctk.CTkButton(
                card, text="Remover", width=78, height=28,
                fg_color=THEME["danger"], hover_color=THEME["danger_hover"],
                font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
                command=lambda i=m_id: self.remove_favorite(i),
            ).pack(side="right", padx=(4, 10))

            ctk.CTkButton(
                card, text="Último Cap", width=94, height=28,
                fg_color=THEME["success"], hover_color=THEME["success_hover"],
                font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
                command=lambda i=m_id, inf=info: self.open_favorite_in_catalog(i, inf, select_latest=True),
            ).pack(side="right", padx=4)

            ctk.CTkButton(
                card, text="Abrir Catálogo", width=108, height=28,
                fg_color=THEME["primary"], hover_color=THEME["primary_hover"],
                font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
                command=lambda i=m_id, inf=info: self.open_favorite_in_catalog(i, inf, select_latest=False),
            ).pack(side="right", padx=4)

    def check_new_chapters(self):
        if not self.favorites_data:
            messagebox.showinfo("Info", "Nenhum favorito cadastrado.")
            return

        self.btn_check_favs.configure(state="disabled", text="Verificando...")
        self.set_sidebar_status("Checando favoritos...")

        def run():
            updates = []
            for m_id, info in list(self.favorites_data.items()):
                try:
                    src = info.get("source") or ("mangalivre" if is_mangalivre_url(m_id) else "mangadex")
                    if src == "mangalivre":
                        chaps, _, _ = MangaLivreProvider.get_chapters(m_id)
                    else:
                        chaps, _, _ = MangaDexProvider.get_chapters_smart(m_id)
                    if chaps:
                        latest = chaps[-1]["chapter"]
                        if latest != info.get("last_known_chapter"):
                            updates.append(f"• {info['title']}: Novo Cap {latest} (Anterior: {info.get('last_known_chapter')})")
                            self.favorites_data[m_id]["last_known_chapter"] = latest
                            self.favorites_data[m_id]["has_new"] = True
                        else:
                            self.favorites_data[m_id]["has_new"] = False
                except Exception:
                    pass

            self.save_favorites()
            self.after(0, self.refresh_favorites_ui)
            self.after(0, lambda: (
                self.btn_check_favs.configure(state="normal", text="Verificar Novos Capítulos"),
                self.set_sidebar_status("Pronto"),
            ))
            if updates:
                msg = "Novos capítulos encontrados!\n\n" + "\n".join(updates)
                self.after(0, lambda: messagebox.showinfo("Novidades!", msg))
            else:
                self.after(0, lambda: messagebox.showinfo("Atualizado", "Todas as obras favoritadas estão em dia!"))

        threading.Thread(target=run, daemon=True).start()
