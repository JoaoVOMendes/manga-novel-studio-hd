"""AI upscaler and CBZ/PDF converter tab."""

import os
from pathlib import Path
import threading
from tkinter import filedialog, messagebox
import customtkinter as ctk

from manga_studio.config import DOWNLOADS_DIR, FONT_FAMILY, IMAGE_EXTS, MONO_FONT, THEME
from manga_studio.core.exporter import export_to_cbz, export_to_pdf
from manga_studio.core.pipeline import (
    ensure_realcugan,
    ensure_realesrgan,
    ensure_waifu2x,
    upscale_single_folder,
)
from manga_studio.ui.theme import append_bounded_log, make_section_header


class UpscaleTabMixin:
    """View 3: AI upscaling (Waifu2x / Real-ESRGAN) and batch CBZ/PDF conversion."""

    def setup_tab_upscale(self):
        tab = self.tab_upscale

        make_section_header(
            tab,
            "Remasterizador IA & Conversor",
            "Aplique super-resolução na GPU via Vulkan, trate páginas e empacote em CBZ/PDF.",
        )

        folder_card = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        folder_card.pack(fill="x", padx=16, pady=(0, 8))

        path_box = ctk.CTkFrame(folder_card, fg_color="transparent")
        path_box.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(path_box, text="Pasta Alvo:", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_main"]).pack(side="left", padx=(0, 8))
        self.entry_upscale_path = ctk.CTkEntry(
            path_box, placeholder_text="Selecione a pasta da obra ou capítulo...",
            height=36, fg_color=THEME["input_bg"], border_color=THEME["border"],
            border_width=1, text_color=THEME["text_main"], font=(FONT_FAMILY, 12),
        )
        self.entry_upscale_path.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry_upscale_path.insert(0, str(DOWNLOADS_DIR))

        ctk.CTkButton(
            path_box, text="Procurar...", width=108, height=36,
            fg_color=THEME["surface_alt"], hover_color=THEME["surface_hover"],
            border_width=1, border_color=THEME["border"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.browse_upscale_folder,
        ).pack(side="right")

        grid_cards = ctk.CTkFrame(tab, fg_color="transparent")
        grid_cards.pack(fill="x", padx=16, pady=(0, 8))

        # AI Settings
        ai_card = ctk.CTkFrame(grid_cards, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        ai_card.pack(side="left", fill="both", expand=True, padx=(0, 6))

        ctk.CTkLabel(ai_card, text="Motor de IA (Vulkan)", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["primary_bright"]).pack(anchor="w", padx=12, pady=(10, 6))

        ai_grid = ctk.CTkFrame(ai_card, fg_color="transparent")
        ai_grid.pack(fill="x", padx=12, pady=(0, 10))

        for label_text, attr_name, values, default_val in [
            (
                "Modelo:",
                "combo_engine",
                [
                    "Waifu2x CUNet (Traços Mangá)",
                    "Real-CUGAN (Preserva Retículas / Traços)",
                    "Real-ESRGAN Anime (Nítido / Webtoon)",
                    "Waifu2x AnimeStyle",
                ],
                "Waifu2x CUNet (Traços Mangá)",
            ),
            ("Escala:", "combo_scale", ["2x (Recomendado)", "4x (Ultra HD)", "1x (Apenas Limpeza/Denoise)"], "2x (Recomendado)"),
            ("Denoise:", "combo_denoise", ["1 (Suave - Preserva Retículas)", "2 (Médio)", "3 (Forte)", "0 (Desativado)"], "1 (Suave - Preserva Retículas)"),
        ]:
            row = ctk.CTkFrame(ai_grid, fg_color="transparent")
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(row, text=label_text, width=68, anchor="w", font=(FONT_FAMILY, 11), text_color=THEME["text_muted"]).pack(side="left")
            combo = ctk.CTkComboBox(
                row, values=values, height=30,
                fg_color=THEME["input_bg"], border_color=THEME["border"],
                button_color=THEME["surface_alt"], button_hover_color=THEME["surface_hover"],
            )
            combo.set(default_val)
            combo.pack(side="left", fill="x", expand=True)
            setattr(self, attr_name, combo)

        # Output & Preprocessing Settings
        out_card = ctk.CTkFrame(grid_cards, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        out_card.pack(side="right", fill="both", expand=True, padx=(6, 0))

        ctk.CTkLabel(out_card, text="Saída & Pré-processamento", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["warning_bright"]).pack(anchor="w", padx=12, pady=(10, 6))

        out_content = ctk.CTkFrame(out_card, fg_color="transparent")
        out_content.pack(fill="x", padx=12, pady=(0, 10))

        r_opts1 = ctk.CTkFrame(out_content, fg_color="transparent")
        r_opts1.pack(fill="x", pady=3)
        self.chk_post_cbz = ctk.CTkCheckBox(r_opts1, text="CBZ Normal", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_post_cbz.pack(side="left", padx=(0, 10))
        self.chk_post_cbz_dupla = ctk.CTkCheckBox(r_opts1, text="CBZ 2 Páginas (Mangá)", font=(FONT_FAMILY, 11, "bold"), text_color=THEME["primary_bright"], checkbox_width=18, checkbox_height=18)
        self.chk_post_cbz_dupla.pack(side="left", padx=6)
        self.chk_post_cbz_dupla.select()
        self.chk_post_pdf = ctk.CTkCheckBox(r_opts1, text="Gerar PDF", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_post_pdf.pack(side="left", padx=6)

        r_opts2 = ctk.CTkFrame(out_content, fg_color="transparent")
        r_opts2.pack(fill="x", pady=3)
        self.chk_webtoon_slice = ctk.CTkCheckBox(r_opts2, text="Fatiar Webtoon", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_webtoon_slice.pack(side="left", padx=(0, 10))
        self.chk_webtoon_slice.select()
        self.chk_auto_crop = ctk.CTkCheckBox(r_opts2, text="Auto-Crop Bordas", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_auto_crop.pack(side="left", padx=6)
        self.chk_split_double = ctk.CTkCheckBox(r_opts2, text="Dividir Páginas", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_split_double.pack(side="left", padx=6)

        r_opts3 = ctk.CTkFrame(out_content, fg_color="transparent")
        r_opts3.pack(fill="x", pady=3)
        self.chk_eink_opt = ctk.CTkCheckBox(r_opts3, text="Otimizar Kindle/Kobo (E-ink)", font=(FONT_FAMILY, 11), checkbox_width=18, checkbox_height=18)
        self.chk_eink_opt.pack(side="left", padx=(0, 10))
        self.chk_post_delete_original = ctk.CTkCheckBox(r_opts3, text="Apagar Original pós-HD", font=(FONT_FAMILY, 11), text_color="#f87171", checkbox_width=18, checkbox_height=18)
        self.chk_post_delete_original.pack(side="left", padx=6)

        # Log panel
        log_card = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        log_card.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        ctk.CTkLabel(log_card, text="Log de Renderização", font=(FONT_FAMILY, 12, "bold"), text_color=THEME["text_muted"]).pack(anchor="w", padx=12, pady=(10, 4))
        self.txt_upscale_log = ctk.CTkTextbox(log_card, font=MONO_FONT, fg_color=THEME["input_bg"], border_width=0, text_color=THEME["text_main"])
        self.txt_upscale_log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        append_bounded_log(self.txt_upscale_log, "[INFO] Waifu2x Vulkan e Real-ESRGAN prontos.\n")

        action_bar_up = ctk.CTkFrame(tab, fg_color=THEME["surface"], corner_radius=8, border_width=1, border_color=THEME["border"])
        action_bar_up.pack(fill="x", padx=16, pady=(0, 16))

        self.progress_upscale = ctk.CTkProgressBar(action_bar_up, fg_color=THEME["input_bg"], progress_color=THEME["primary_bright"], height=6, corner_radius=3)
        self.progress_upscale.pack(fill="x", padx=12, pady=(10, 6))
        self.progress_upscale.set(0)

        self.lbl_status_upscale = ctk.CTkLabel(action_bar_up, text="Aguardando comando.", anchor="w", font=(FONT_FAMILY, 11), text_color=THEME["text_muted"])
        self.lbl_status_upscale.pack(side="left", padx=12, pady=(0, 10))

        self.btn_convert_only = ctk.CTkButton(
            action_bar_up, text="Apenas CBZ / PDF", width=130, height=34,
            fg_color=THEME["accent_ia"], hover_color=THEME["accent_ia_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.start_convert_only_action,
        )
        self.btn_convert_only.pack(side="right", padx=(6, 12), pady=(0, 10))

        self.btn_start_upscale = ctk.CTkButton(
            action_bar_up, text="Remasterizar HD", width=136, height=34,
            fg_color=THEME["success"], hover_color=THEME["success_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.start_upscale_action,
        )
        self.btn_start_upscale.pack(side="right", padx=4, pady=(0, 10))

        self.btn_cancel_up = ctk.CTkButton(
            action_bar_up, text="Parar", width=72, height=34,
            fg_color=THEME["danger"], hover_color=THEME["danger_hover"],
            font=(FONT_FAMILY, 12, "bold"), corner_radius=6,
            command=self.cancel_task, state="disabled",
        )
        self.btn_cancel_up.pack(side="right", padx=4, pady=(0, 10))

    def browse_upscale_folder(self):
        f = filedialog.askdirectory(initialdir=str(DOWNLOADS_DIR), title="Selecione a pasta de capítulos ou da obra")
        if f:
            self.entry_upscale_path.delete(0, "end")
            self.entry_upscale_path.insert(0, f)

    def log_upscale(self, msg: str):
        append_bounded_log(self.txt_upscale_log, msg + "\n")

    def _collect_image_folders(self, target: Path) -> list[Path]:
        direct = [p for p in target.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
        if direct:
            return [target]
        folders = []
        for sub in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if sub.is_dir() and not sub.name.endswith("[HD-Upscaled]") and not sub.name.endswith("[Preprocessed]"):
                if any(p.suffix.lower() in IMAGE_EXTS for p in sub.iterdir() if p.is_file()):
                    folders.append(sub)
        return folders

    def start_upscale_action(self):
        path_str = self.entry_upscale_path.get().strip()
        if not path_str or not os.path.exists(path_str):
            messagebox.showwarning("Aviso", "Selecione uma pasta válida para remasterizar.")
            return

        folders_to_process = self._collect_image_folders(Path(path_str))
        if not folders_to_process:
            messagebox.showwarning("Aviso", "Nenhuma imagem ou subpasta de capítulo encontrada no caminho.")
            return

        cbz = bool(self.chk_post_cbz.get())
        cbz_dupla = bool(self.chk_post_cbz_dupla.get())
        pdf = bool(self.chk_post_pdf.get())
        del_orig = bool(self.chk_post_delete_original.get())
        self.start_upscale_batch_folders(
            folders_to_process,
            convert_cbz=(cbz or cbz_dupla),
            convert_pdf=pdf,
            delete_original=del_orig,
            two_pages_cbz=cbz_dupla,
        )

    def start_upscale_batch_folders(self, folders, convert_cbz=False, convert_pdf=False, delete_original=False, two_pages_cbz=False):
        self.stop_current_task = False
        self.btn_start_upscale.configure(state="disabled")
        self.btn_cancel_up.configure(state="normal")
        self.progress_upscale.set(0)

        scale_map = {"2x (Recomendado)": "2", "4x (Ultra HD)": "4", "1x (Apenas Limpeza/Denoise)": "1"}
        denoise_map = {"1 (Suave - Preserva Retículas)": "1", "2 (Médio)": "2", "3 (Forte)": "3", "0 (Desativado)": "0"}

        scale = scale_map.get(self.combo_scale.get(), "2")
        denoise = denoise_map.get(self.combo_denoise.get(), "1")
        engine_choice = self.combo_engine.get()
        use_crop = bool(self.chk_auto_crop.get())
        use_split = bool(self.chk_split_double.get())
        use_slice = bool(self.chk_webtoon_slice.get())
        use_eink = bool(self.chk_eink_opt.get())

        def run():
            try:
                setup_cb = lambda m: self.after(0, lambda msg=m: self.log_upscale(f"[SETUP] {msg}"))
                if "Real-ESRGAN" in engine_choice:
                    exe = ensure_realesrgan(setup_cb)
                elif "Real-CUGAN" in engine_choice:
                    exe = ensure_realcugan(setup_cb)
                else:
                    exe = ensure_waifu2x(setup_cb)
                total = len(folders)

                for idx, folder in enumerate(folders):
                    if self.stop_current_task:
                        self.after(0, lambda: self.log_upscale("[AVISO] Operação cancelada pelo usuário."))
                        break

                    self.after(0, lambda f=folder.name, i=idx: (
                        self.lbl_status_upscale.configure(text=f"Processando [{i + 1}/{total}]: {f}..."),
                        self.set_sidebar_status(f"Upscale {i + 1}/{total}: {f}"),
                        self.log_upscale(f"\n[INICIANDO] {folder.name} ({engine_choice})"),
                    ))

                    def on_page(done_p: int, total_p: int, i=idx, fname=folder.name):
                        frac = (i + (done_p / max(1, total_p))) / max(1, total)
                        self.after(0, lambda: (
                            self.progress_upscale.set(frac),
                            self.lbl_status_upscale.configure(text=f"[{i + 1}/{total}] {fname} — Pág {done_p}/{total_p}"),
                            self.set_sidebar_status(f"Upscale {i + 1}/{total} ({done_p}/{total_p})"),
                        ))

                    upscale_single_folder(
                        folder=folder,
                        exe=exe,
                        engine_choice=engine_choice,
                        scale=scale,
                        denoise=denoise,
                        use_crop=use_crop,
                        use_split=use_split,
                        use_slice=use_slice,
                        use_eink=use_eink,
                        convert_cbz=convert_cbz,
                        convert_pdf=convert_pdf,
                        two_pages_cbz=two_pages_cbz,
                        delete_original=delete_original,
                        on_log=lambda m: self.after(0, lambda msg=m: self.log_upscale(msg)),
                        on_process_start=lambda p: setattr(self, "active_process", p),
                        on_page_progress=on_page,
                    )
                    self.active_process = None
                    self.after(0, lambda i=idx: self.progress_upscale.set((i + 1) / total))

                if not self.stop_current_task:
                    self.after(0, lambda: (
                        self.lbl_status_upscale.configure(text="Remasterização e conversões concluídas!"),
                        self.log_upscale("\n[FINALIZADO] Todas as tarefas concluídas!"),
                        messagebox.showinfo("Sucesso", "Remasterização e conversões concluídas com sucesso!"),
                    ))
            except Exception as e:
                self.after(0, lambda err=e: self.log_upscale(f"[FALHA CRÍTICA] {err}"))
            finally:
                self.active_process = None
                self.after(0, lambda: (
                    self.btn_start_upscale.configure(state="normal"),
                    self.btn_cancel_up.configure(state="disabled"),
                    self.set_sidebar_status("Pronto"),
                ))

        threading.Thread(target=run, daemon=True).start()

    def start_convert_only_action(self):
        path_str = self.entry_upscale_path.get().strip()
        if not path_str or not os.path.exists(path_str):
            messagebox.showwarning("Aviso", "Selecione uma pasta válida.")
            return

        folders_to_convert = self._collect_image_folders(Path(path_str))
        if not folders_to_convert:
            messagebox.showwarning("Aviso", "Nenhuma imagem encontrada na pasta para conversão.")
            return

        cbz = bool(self.chk_post_cbz.get())
        cbz_dupla = bool(self.chk_post_cbz_dupla.get())
        pdf = bool(self.chk_post_pdf.get())
        generate_any_cbz = cbz or cbz_dupla
        if not generate_any_cbz and not pdf:
            messagebox.showwarning("Aviso", "Marque pelo menos uma opção: CBZ ou PDF.")
            return

        def run():
            self.after(0, lambda: self.log_upscale(f"\n[CONVERTENDO] Gerando arquivos para {len(folders_to_convert)} pastas..."))
            for f in folders_to_convert:
                if generate_any_cbz:
                    p = export_to_cbz(f, two_pages=cbz_dupla, stitch_pages=cbz_dupla)
                    if p:
                        self.after(0, lambda name=p.name: self.log_upscale(f" -> CBZ criado: {name}"))
                if pdf:
                    p = export_to_pdf(f)
                    if p:
                        self.after(0, lambda name=p.name: self.log_upscale(f" -> PDF criado: {name}"))
            self.after(0, lambda: (
                self.log_upscale("[FINALIZADO] Conversão direta concluída!"),
                messagebox.showinfo("Sucesso", "Arquivos CBZ/PDF criados com sucesso!"),
            ))

        threading.Thread(target=run, daemon=True).start()
