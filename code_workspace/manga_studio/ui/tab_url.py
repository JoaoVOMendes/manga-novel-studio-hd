"""Universal URL downloader (gallery-dl) and editable online sources tab."""

import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
import customtkinter as ctk

from manga_studio.config import (
    DOWNLOADS_DIR,
    FONT_FAMILY,
    IMAGE_EXTS,
    MONO_FONT,
    THEME,
    clean_filename,
    load_online_sources,
    save_online_sources,
)
from manga_studio.core.exporter import export_to_cbz, export_to_pdf
from manga_studio.core.organizer import save_work_cover
from manga_studio.providers.mangalivre import (
    MANGALIVRE_HEADERS,
    MangaLivreProvider,
    extract_chapter_num_from_url,
    is_mangalivre_url,
    sanitize_url,
)
from manga_studio.ui.theme import append_bounded_log, make_section_header


class UrlTabMixin:
    """View 2: Editable online sources and universal gallery-dl downloader."""

    def setup_tab_url(self):
        tab = self.tab_url
        self.online_sources = load_online_sources()

        make_section_header(
            tab,
            "Fontes Online & Link Direto",
            "Acesse fontes externas rapidamente ou cole a URL de qualquer capítulo (+300 sites via gallery-dl).",
        )

        sources_card = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        sources_card.pack(fill="x", padx=16, pady=(0, 8))

        top_src = ctk.CTkFrame(sources_card, fg_color="transparent")
        top_src.pack(fill="x", padx=12, pady=(10, 6))

        ctk.CTkLabel(
            top_src,
            text="Fontes Configuradas",
            font=(FONT_FAMILY, 12, "bold"),
            text_color=THEME["text_main"],
        ).pack(side="left")

        ctk.CTkButton(
            top_src, text="+ Adicionar Fonte", width=124, height=28,
            fg_color=THEME["primary"], hover_color=THEME["primary_hover"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self._prompt_add_source,
        ).pack(side="right")

        self.btn_sources_frame = ctk.CTkFrame(sources_card, fg_color="transparent")
        self.btn_sources_frame.pack(fill="x", padx=10, pady=(0, 10))
        self._render_source_buttons()

        box_link = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        box_link.pack(fill="x", padx=16, pady=(0, 8))

        ctk.CTkLabel(box_link, text="Download por URL Direta", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"]).pack(anchor="w", padx=12, pady=(10, 6))

        url_input_frame = ctk.CTkFrame(box_link, fg_color="transparent")
        url_input_frame.pack(fill="x", padx=12, pady=(0, 8))

        self.entry_universal_url = ctk.CTkEntry(
            url_input_frame,
            placeholder_text="Cole a URL do mangá ou capítulo (Ex: https://mangadex.org/chapter/...)",
            height=36,
            fg_color=THEME["input_bg"],
            border_color=THEME["border"],
            text_color=THEME["text_main"],
            font=(FONT_FAMILY, 12),
        )
        self.entry_universal_url.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.btn_cancel_url = ctk.CTkButton(
            url_input_frame, text="Parar", width=72, height=36,
            fg_color=THEME["danger"], hover_color=THEME["danger_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.cancel_task, state="disabled",
        )
        self.btn_cancel_url.pack(side="right", padx=(6, 0))

        self.btn_download_url = ctk.CTkButton(
            url_input_frame, text="Baixar Link", width=116, height=36,
            fg_color=THEME["success"], hover_color=THEME["success_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.start_universal_download_action,
        )
        self.btn_download_url.pack(side="right")

        link_opts = ctk.CTkFrame(box_link, fg_color="transparent")
        link_opts.pack(fill="x", padx=12, pady=(0, 10))

        self.chk_url_auto_upscale = ctk.CTkCheckBox(link_opts, text="Upscale HD (IA)", font=(FONT_FAMILY, 11, "bold"), text_color=THEME["primary_bright"], checkbox_width=18, checkbox_height=18)
        self.chk_url_auto_upscale.pack(side="left", padx=(0, 12))
        self.chk_url_auto_cbz = ctk.CTkCheckBox(link_opts, text="Gerar CBZ", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_url_auto_cbz.pack(side="left", padx=8)
        self.chk_url_auto_cbz_dupla = ctk.CTkCheckBox(link_opts, text="CBZ Duas Páginas", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_url_auto_cbz_dupla.pack(side="left", padx=8)
        self.chk_url_auto_pdf = ctk.CTkCheckBox(link_opts, text="Gerar PDF", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_url_auto_pdf.pack(side="left", padx=8)

        url_dest_bar = ctk.CTkFrame(box_link, fg_color="transparent")
        url_dest_bar.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(url_dest_bar, text="Destino:", font=(FONT_FAMILY, 11, "bold"), text_color=THEME["text_muted"]).pack(side="left", padx=(0, 6))
        self.entry_url_dest = ctk.CTkEntry(
            url_dest_bar, height=30, fg_color=THEME["input_bg"],
            border_color=THEME["border"], text_color=THEME["text_main"], font=(FONT_FAMILY, 11),
        )
        self.entry_url_dest.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.entry_url_dest.insert(0, str(self.get_download_dir()))
        self.entry_url_dest.bind("<FocusOut>", lambda e: self._sync_download_dest_from_entry(self.entry_url_dest))
        ctk.CTkButton(
            url_dest_bar, text="Pasta...", width=72, height=30,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            font=(FONT_FAMILY, 11, "bold"), corner_radius=6,
            command=self._browse_download_dest,
        ).pack(side="right")

        log_card = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        log_card.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        ctk.CTkLabel(log_card, text="Console Gallery-DL", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_muted"]).pack(anchor="w", padx=12, pady=(10, 4))
        self.txt_url_log = ctk.CTkTextbox(log_card, font=MONO_FONT, fg_color=THEME["input_bg"], border_width=0, text_color=THEME["text_main"])
        self.txt_url_log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        append_bounded_log(self.txt_url_log, "[INFO] Motor Gallery-DL pronto para +300 sites de mangá.\n")

    def _render_source_buttons(self):
        for w in self.btn_sources_frame.winfo_children():
            w.destroy()
        for idx, s in enumerate(self.online_sources):
            pill = ctk.CTkFrame(self.btn_sources_frame, fg_color=THEME["surface_alt"], corner_radius=6, border_width=1, border_color=THEME["border"])
            pill.pack(side="left", padx=4, pady=4)
            ctk.CTkButton(
                pill, text=s["name"], fg_color="transparent", hover_color=THEME["surface_hover"],
                font=(FONT_FAMILY, 11), height=26, width=116, text_color=THEME["text_main"],
                command=lambda src=s: self.open_source_site(src),
            ).pack(side="left", padx=(4, 0))
            ctk.CTkButton(
                pill, text="✕", width=22, height=26, fg_color="transparent",
                hover_color=THEME["danger"], font=(FONT_FAMILY, 10, "bold"),
                text_color=THEME["text_muted"],
                command=lambda i=idx: self._remove_source(i),
            ).pack(side="left", padx=(0, 2))

    def _prompt_add_source(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("Adicionar Fonte Online")
        dialog.geometry("430x240")
        dialog.configure(fg_color=THEME["surface"])
        dialog.grab_set()

        ctk.CTkLabel(dialog, text="Nome da Fonte:", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"]).pack(anchor="w", padx=16, pady=(14, 2))
        e_name = ctk.CTkEntry(dialog, placeholder_text="Ex: Meu Site PT-BR", fg_color=THEME["input_bg"], border_color=THEME["border"])
        e_name.pack(fill="x", padx=16)

        ctk.CTkLabel(dialog, text="URL Principal:", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"]).pack(anchor="w", padx=16, pady=(10, 2))
        e_url = ctk.CTkEntry(dialog, placeholder_text="https://exemplo.com", fg_color=THEME["input_bg"], border_color=THEME["border"])
        e_url.pack(fill="x", padx=16)

        ctk.CTkLabel(dialog, text="Template de Busca (opcional, use {q}):", font=(FONT_FAMILY, 11), text_color=THEME["text_muted"]).pack(anchor="w", padx=16, pady=(10, 2))
        e_tpl = ctk.CTkEntry(dialog, placeholder_text="https://exemplo.com/search?q={q}", fg_color=THEME["input_bg"], border_color=THEME["border"])
        e_tpl.pack(fill="x", padx=16)

        def save_new():
            name = e_name.get().strip()
            url = e_url.get().strip()
            tpl = e_tpl.get().strip() or url
            if not name or not url:
                messagebox.showwarning("Aviso", "Informe nome e URL.", parent=dialog)
                return
            self.online_sources.append({"name": name, "url": url, "search_tpl": tpl})
            save_online_sources(self.online_sources)
            self._render_source_buttons()
            dialog.destroy()

        ctk.CTkButton(dialog, text="Salvar Fonte", command=save_new, fg_color=THEME["success"], hover_color=THEME["success_hover"]).pack(pady=14)

    def _remove_source(self, index: int):
        if 0 <= index < len(self.online_sources):
            self.online_sources.pop(index)
            save_online_sources(self.online_sources)
            self._render_source_buttons()

    def open_source_site(self, src):
        term = self.entry_manga_name.get().strip() if hasattr(self, "entry_manga_name") else ""
        if term and "{q}" in src.get("search_tpl", ""):
            url = src["search_tpl"].format(q=urllib.parse.quote(term))
        else:
            url = src["url"]
        webbrowser.open(url)

    def _find_recent_image_folders(self, root: Path, since_ts: float) -> list[Path]:
        folders = []
        for p in root.rglob("*"):
            if p.is_dir():
                imgs = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS and f.stat().st_mtime >= since_ts]
                if imgs:
                    folders.append(p)
        return sorted(folders)

    def start_universal_download_action(self):
        url = self.entry_universal_url.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Cole o link de uma obra ou capítulo.")
            return

        self.stop_current_task = False
        self.btn_download_url.configure(state="disabled")
        self.btn_cancel_url.configure(state="normal")
        self.set_sidebar_status("Baixando via Gallery-DL...")

        auto_upscale = bool(self.chk_url_auto_upscale.get())
        auto_cbz = bool(self.chk_url_auto_cbz.get())
        auto_cbz_dupla = bool(self.chk_url_auto_cbz_dupla.get())
        auto_pdf = bool(self.chk_url_auto_pdf.get())
        generate_any_cbz = auto_cbz or auto_cbz_dupla
        two_pages_cbz = auto_cbz_dupla
        raw_dest = self.entry_url_dest.get().strip() if hasattr(self, "entry_url_dest") else ""
        dest_root = Path(raw_dest) if raw_dest else self.get_download_dir()
        self.set_download_dir(dest_root)

        def run():
            started_at = time.time() - 1.0
            clean_url = sanitize_url(url)
            try:
                if is_mangalivre_url(clean_url):
                    self._run_mangalivre_url_download(
                        clean_url, auto_upscale, auto_cbz, auto_cbz_dupla, auto_pdf, dest_root=dest_root
                    )
                    return

                self.after(0, lambda: append_bounded_log(self.txt_url_log, f"\n[INICIANDO] Conectando ao link: {clean_url}\n"))
                dest_dir = dest_root / "Manga_Downloads_Universal"
                dest_dir.mkdir(parents=True, exist_ok=True)

                cmd = [sys.executable, "-m", "gallery_dl", "--directory", str(dest_dir), clean_url]
                creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    universal_newlines=True,
                    creationflags=creationflags,
                )
                self.active_process = proc

                if proc.stdout:
                    for line in proc.stdout:
                        if self.stop_current_task:
                            break
                        self.after(0, lambda l=line: append_bounded_log(self.txt_url_log, l))

                proc.wait()
                self.active_process = None

                if self.stop_current_task:
                    self.after(0, lambda: append_bounded_log(self.txt_url_log, "\n[CANCELADO] Download universal interrompido.\n"))
                elif proc.returncode == 0:
                    self.after(0, lambda: append_bounded_log(self.txt_url_log, "\n[SUCESSO] Download finalizado pelo Gallery-DL!\n"))
                    new_folders = self._find_recent_image_folders(dest_dir, started_at)
                    if auto_upscale and new_folders:
                        self.after(0, lambda: self.navigate_to("upscale"))
                        self.after(0, lambda: self.start_upscale_batch_folders(
                            new_folders,
                            convert_cbz=generate_any_cbz,
                            convert_pdf=auto_pdf,
                            delete_original=False,
                            two_pages_cbz=two_pages_cbz,
                        ))
                    elif (generate_any_cbz or auto_pdf) and new_folders:
                        for f in new_folders:
                            if generate_any_cbz:
                                cbz_p = export_to_cbz(f, two_pages=two_pages_cbz, stitch_pages=two_pages_cbz)
                                if cbz_p:
                                    self.after(0, lambda n=cbz_p.name: append_bounded_log(self.txt_url_log, f" -> CBZ criado: {n}\n"))
                            if auto_pdf:
                                pdf_p = export_to_pdf(f)
                                if pdf_p:
                                    self.after(0, lambda n=pdf_p.name: append_bounded_log(self.txt_url_log, f" -> PDF criado: {n}\n"))
                else:
                    self.after(0, lambda rc=proc.returncode: append_bounded_log(self.txt_url_log, f"\n[ERRO] Código de saída: {rc}\n"))
            except Exception as e:
                self.after(0, lambda err=e: append_bounded_log(self.txt_url_log, f"\n[FALHA] {err}\n"))
            finally:
                self.active_process = None
                self.after(0, lambda: (
                    self.btn_download_url.configure(state="normal"),
                    self.btn_cancel_url.configure(state="disabled"),
                    self.set_sidebar_status("Pronto"),
                ))

        threading.Thread(target=run, daemon=True).start()

    def _run_mangalivre_url_download(
        self,
        url: str,
        auto_upscale: bool,
        auto_cbz: bool,
        auto_cbz_dupla: bool,
        auto_pdf: bool,
        dest_root: Path | None = None,
    ):
        """Handle mangalivre.blog manga or chapter URLs natively."""
        base_root = Path(dest_root) if dest_root else self.get_download_dir()
        self.after(0, lambda: append_bounded_log(self.txt_url_log, f"\n[MANGALIVRE] Analisando: {url}\n"))
        cover_url = ""
        if "/capitulo/" in url:
            ch_num = extract_chapter_num_from_url(url)
            slug_part = url.rstrip("/").split("/")[-1].split("-capitulo-")[0]
            manga_title = slug_part.replace("-", " ").title() or "MangaLivre"
            chapters = [{"chapter": ch_num, "id": url}]
        else:
            manga_title, chapters, cover_url = MangaLivreProvider.parse_manga_page(url)

        if not chapters:
            self.after(0, lambda: append_bounded_log(self.txt_url_log, "[AVISO] Nenhum capítulo encontrado na URL.\n"))
            return

        work_dir = base_root / clean_filename(manga_title)
        save_work_cover(work_dir, cover_url=cover_url, extra_headers=MANGALIVRE_HEADERS)

        total = len(chapters)
        self.after(0, lambda: append_bounded_log(self.txt_url_log, f"[MANGALIVRE] Obra: {manga_title} ({total} capítulo(s))\n"))
        downloaded_folders: list[Path] = []
        generate_any_cbz = auto_cbz or auto_cbz_dupla

        for idx, ch in enumerate(chapters, 1):
            if self.stop_current_task:
                self.after(0, lambda: append_bounded_log(self.txt_url_log, "\n[CANCELADO] Download interrompido pelo usuário.\n"))
                break
            c_num = ch["chapter"]
            self.after(0, lambda i=idx, c=c_num: (
                append_bounded_log(self.txt_url_log, f" -> [{i}/{total}] Baixando Cap. {c}...\n"),
                self.set_sidebar_status(f"MangaLivre {i}/{total}: Cap. {c}"),
            ))
            ch_dir, was_skipped = self._download_single_chapter(
                manga_title=manga_title,
                ch_num=c_num,
                ch_id=ch["id"],
                lang_upper="PT-BR",
                auto_cbz=(generate_any_cbz and not auto_upscale),
                auto_cbz_dupla=(auto_cbz_dupla and not auto_upscale),
                auto_pdf=(auto_pdf and not auto_upscale),
                skip_existing=True,
                source="mangalivre",
                dest_root=base_root,
            )
            if was_skipped:
                self.after(0, lambda c=c_num: append_bounded_log(self.txt_url_log, f"    (Cap. {c} já existe localmente, pulado)\n"))
            elif ch_dir:
                downloaded_folders.append(ch_dir)
                save_work_cover(work_dir, fallback_image_dir=ch_dir)

        if not self.stop_current_task:
            self.after(0, lambda: append_bounded_log(self.txt_url_log, f"\n[SUCESSO] {len(downloaded_folders)} capítulo(s) baixados de '{manga_title}'!\n"))
            if auto_upscale and downloaded_folders:
                self.after(0, lambda: self.navigate_to("upscale"))
                self.after(0, lambda: self.start_upscale_batch_folders(
                    downloaded_folders,
                    convert_cbz=generate_any_cbz,
                    convert_pdf=auto_pdf,
                    delete_original=False,
                    two_pages_cbz=auto_cbz_dupla,
                ))
