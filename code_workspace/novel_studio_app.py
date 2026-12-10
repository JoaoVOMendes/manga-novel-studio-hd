import os
import sys
import re
import time
import zipfile
import threading
import subprocess
import webbrowser
import requests
import concurrent.futures
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import customtkinter as ctk
from bs4 import BeautifulSoup

# Ebooklib para compilação EPUB
import ebooklib
from ebooklib import epub

# ==================== CONFIGURAÇÃO DO TEMA ====================
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

USER_HOME = Path.home()
DOWNLOADS_DIR = USER_HOME / "Downloads"
TOOLS_DIR = USER_HOME / ".manga_tools"
NOVEL_ICO = TOOLS_DIR / "novel_icon.ico"

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

# Principais portais e repositórios de Web e Light Novels
NOVEL_SOURCES = [
    {"name": "Central Novel (PT-BR)", "url": "https://centralnovel.com", "search_tpl": "https://centralnovel.com/?s={q}"},
    {"name": "Mundo das Novels (PT-BR)", "url": "https://mundodasnovels.com.br", "search_tpl": "https://mundodasnovels.com.br/?s={q}"},
    {"name": "Ilha das Novels (PT-BR)", "url": "https://ilhadasnovels.com", "search_tpl": "https://ilhadasnovels.com/?s={q}"},
    {"name": "NovelUpdates (Índice Global)", "url": "https://www.novelupdates.com", "search_tpl": "https://www.novelupdates.com/?s={q}"},
    {"name": "NovelBin (EN)", "url": "https://novelbin.me", "search_tpl": "https://novelbin.me/search?keyword={q}"},
]

# ==================== SCRAPER E COMPILADOR ====================

def clean_filename(name):
    invalid = r'\/:*?"<>|'
    cleaned = "".join(c for c in name if c not in invalid).strip()
    return cleaned if cleaned else "Novel"

class NovelScraperProvider:
    @staticmethod
    def search(query):
        """
        Busca em tempo real na Central Novel utilizando o seletor exato de pesquisa do site (.postbody .listupd).
        """
        results = []
        q_encoded = requests.utils.quote(query.strip())
        url = f"https://centralnovel.com/?s={q_encoded}"
        
        try:
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=12)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                listupd = soup.select_one(".postbody .listupd, .listupd")
                if listupd:
                    for art in listupd.find_all("article"):
                        a = art.find("a")
                        if not a: continue
                        h = art.find(["h2", "h3", "h4"])
                        title = h.text.strip() if h else a.text.strip()
                        href = a.get("href", "")
                        img = art.find("img")
                        img_url = img.get("src") if img else ""
                        
                        results.append({
                            "title": title,
                            "url": href,
                            "img": img_url,
                            "source": "Central Novel (PT-BR)"
                        })
        except Exception as e:
            print("Erro ao buscar novel:", e)
            
        return results

    @staticmethod
    def get_chapters(novel_url):
        """Extrai a lista ordenada de todos os capítulos de uma obra."""
        r = requests.get(novel_url, headers=BROWSER_HEADERS, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"Erro ao acessar {novel_url} (HTTP {r.status_code})")
            
        soup = BeautifulSoup(r.text, "html.parser")
        
        # Pega a sinopse
        synopsis_tag = soup.select_one(".entry-content, .synopsis, .novel-info")
        synopsis = synopsis_tag.text.strip() if synopsis_tag else "Sem descrição."
        synopsis = re.sub(r'\s+', ' ', synopsis)[:300] + "..."
        
        # Pega a lista de capítulos
        chapter_links = soup.select(".eplister li a, .clx li a, ul.bxcl li a, .ch-list li a, .chapter-list a")
        chapters = []
        
        for idx, a in enumerate(chapter_links):
            href = a.get("href", "")
            title = a.text.strip()
            if not href or href.endswith("/pdf/") or not title:
                continue
            lines = [line.strip() for line in title.splitlines() if line.strip()]
            clean_title = lines[0] if lines else f"Capítulo {idx+1}"
            
            chapters.append({
                "title": clean_title,
                "url": href
            })
            
        # Inverte para ordem cronológica de leitura (Capítulo 1 primeiro)
        chapters.reverse()
        return chapters, synopsis

    @staticmethod
    def fetch_chapter_text(chapter_url):
        """Extrai o texto limpo do capítulo, removendo anúncios."""
        r = requests.get(chapter_url, headers=BROWSER_HEADERS, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"Falha ao ler capítulo {chapter_url}")
            
        soup = BeautifulSoup(r.text, "html.parser")
        content_div = soup.select_one(".epcontent, .entry-content, #readerarea, .chapter-content")
        if not content_div:
            raise RuntimeError("Corpo do capítulo não encontrado.")
            
        paragraphs = [p.text.strip() for p in content_div.find_all("p") if p.text.strip()]
        return paragraphs

# ==================== GERADOR DE LIVROS EPUB E PDF ====================

def create_epub_book(novel_title, chapters_data, output_file):
    """Compila uma lista de capítulos de texto em um arquivo .EPUB válido."""
    book = epub.EpubBook()
    book.set_identifier(f"novel_{int(time.time())}")
    book.set_title(novel_title)
    book.set_language("pt-br")
    book.add_author("Novel Studio HD")

    epub_chapters = []
    toc_links = []
    
    for i, ch in enumerate(chapters_data):
        ch_title = ch["title"]
        paragraphs = ch["paragraphs"]
        
        html_content = f"<h2>{ch_title}</h2>"
        for p in paragraphs:
            html_content += f"<p>{p}</p>"
            
        c = epub.EpubHtml(title=ch_title, file_name=f"chap_{i+1:04d}.xhtml", lang="pt-br")
        c.content = html_content
        book.add_item(c)
        epub_chapters.append(c)
        toc_links.append(epub.Link(f"chap_{i+1:04d}.xhtml", ch_title, f"c{i+1}"))
        
    book.toc = tuple(toc_links)
    book.spine = ["nav"] + epub_chapters
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    
    epub.write_epub(str(output_file), book)
    return output_file

def create_pdf_book(novel_title, chapters_data, output_file):
    """Compila os capítulos em PDF limpo."""
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    
    doc = SimpleDocTemplate(str(output_file), pagesize=letter, rightMargin=40, leftMargin=40, topMargin=40, bottomMargin=40)
    styles = getSampleStyleSheet()
    
    title_style = ParagraphStyle('TitleStyle', parent=styles['Heading1'], fontSize=16, spaceAfter=14, textColor="#1e3a8a")
    body_style = ParagraphStyle('BodyStyle', parent=styles['BodyText'], fontSize=10, leading=14, spaceAfter=8)
    
    story = []
    story.append(Paragraph(f"<b>{novel_title}</b>", styles['Title']))
    story.append(Spacer(1, 20))
    
    for ch in chapters_data:
        story.append(Paragraph(f"<b>{ch['title']}</b>", title_style))
        story.append(Spacer(1, 10))
        for p in ch["paragraphs"]:
            clean_p = p.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            story.append(Paragraph(clean_p, body_style))
        story.append(Spacer(1, 25))
        
    doc.build(story)
    return output_file

# ==================== INTERFACE GRÁFICA ====================

class NovelStudioApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        
        self.title("Novel Studio HD — Leitor & Compilador de Light Novels")
        self.geometry("1100x780")
        self.minsize(940, 640)
        
        self.found_novels = []
        self.current_novel = None
        self.current_chapters = []
        self.chapter_checkbox_vars = {}
        self.stop_current_task = False
        
        self.build_ui()
        
    def build_ui(self):
        header = ctk.CTkFrame(self, fg_color="#18181b", height=50, corner_radius=0)
        header.pack(fill="x", side="top")
        
        lbl_brand = ctk.CTkLabel(
            header,
            text="📖 NOVEL STUDIO HD",
            font=("Segoe UI", 16, "bold"),
            text_color="#c084fc"
        )
        lbl_brand.pack(side="left", padx=20, pady=10)
        
        lbl_subtitle = ctk.CTkLabel(
            header,
            text="|  Extração de Textos • Gerador de Livros Digitais (EPUB, PDF e TXT)",
            font=("Segoe UI", 11),
            text_color="#94a3b8"
        )
        lbl_subtitle.pack(side="left", pady=10)
        
        self.tabview = ctk.CTkTabview(self, anchor="nw")
        self.tabview.pack(fill="both", expand=True, padx=15, pady=(10, 15))
        
        self.tab_search = self.tabview.add("🔍  Catálogo & Download")
        self.tab_link = self.tabview.add("🌐  Baixar por Link de Novel")
        self.tab_sources = self.tabview.add("🔗  Fontes Online Recomendadas")
        
        self.setup_tab_search()
        self.setup_tab_link()
        self.setup_tab_sources()

    # ==================== ABA 1: CATÁLOGO ====================
    def setup_tab_search(self):
        tab = self.tab_search
        
        search_card = ctk.CTkFrame(tab, fg_color="#27272a", corner_radius=10)
        search_card.pack(fill="x", padx=10, pady=10)
        
        ctk.CTkLabel(search_card, text="Pesquisar Novel:", font=("Segoe UI", 13, "bold")).pack(side="left", padx=(15, 8), pady=12)
        
        self.entry_novel_name = ctk.CTkEntry(
            search_card,
            placeholder_text="Ex: Solo Leveling, Mushoku, Shadow Slave, Overgeared...",
            width=380,
            height=34
        )
        self.entry_novel_name.pack(side="left", padx=5, pady=12)
        self.entry_novel_name.bind("<Return>", lambda e: self.search_novel_action())
        
        self.btn_search = ctk.CTkButton(
            search_card,
            text="🔍 Buscar",
            width=100,
            height=34,
            fg_color="#7c3aed",
            hover_color="#6d28d9",
            font=("Segoe UI", 12, "bold"),
            command=self.search_novel_action
        )
        self.btn_search.pack(side="left", padx=10)
        
        main_split = ctk.CTkFrame(tab, fg_color="transparent")
        main_split.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        
        # Coluna Esquerda: Obras
        col_left = ctk.CTkFrame(main_split, fg_color="#1f1f23", corner_radius=8)
        col_left.pack(side="left", fill="both", expand=True, padx=(0, 6))
        
        ctk.CTkLabel(col_left, text="Novels Encontradas", font=("Segoe UI", 13, "bold"), text_color="#e2e8f0").pack(anchor="w", padx=14, pady=(10, 4))
        
        self.scroll_novels = ctk.CTkScrollableFrame(col_left, fg_color="transparent")
        self.scroll_novels.pack(fill="both", expand=True, padx=8, pady=8)
        
        # Coluna Direita: Capítulos
        col_right = ctk.CTkFrame(main_split, fg_color="#1f1f23", corner_radius=8)
        col_right.pack(side="right", fill="both", expand=True, padx=(6, 0))
        
        self.lbl_selected_novel = ctk.CTkLabel(
            col_right,
            text="Selecione uma novel à esquerda para listar seus capítulos.",
            font=("Segoe UI", 13, "bold"),
            text_color="#c084fc"
        )
        self.lbl_selected_novel.pack(anchor="w", padx=14, pady=(10, 4))
        
        filter_bar = ctk.CTkFrame(col_right, fg_color="#27272a", corner_radius=6)
        filter_bar.pack(fill="x", padx=10, pady=4)
        
        self.chk_all_chapters = ctk.CTkCheckBox(filter_bar, text="Marcar Todos", command=self.toggle_all_chapters)
        self.chk_all_chapters.pack(side="left", padx=10, pady=6)
        
        ctk.CTkLabel(filter_bar, text="Intervalo:").pack(side="left", padx=(12, 4))
        self.entry_range = ctk.CTkEntry(filter_bar, placeholder_text="Ex: 1-50, 100", width=110, height=28)
        self.entry_range.pack(side="left", padx=4)
        
        btn_apply_range = ctk.CTkButton(
            filter_bar,
            text="Filtrar",
            width=60,
            height=28,
            fg_color="#3f3f46",
            hover_color="#52525b",
            command=self.apply_range_filter
        )
        btn_apply_range.pack(side="left", padx=4)
        
        self.scroll_chapters = ctk.CTkScrollableFrame(col_right, fg_color="transparent")
        self.scroll_chapters.pack(fill="both", expand=True, padx=8, pady=6)
        
        # Formatos
        format_bar = ctk.CTkFrame(col_right, fg_color="transparent")
        format_bar.pack(fill="x", padx=10, pady=4)
        
        ctk.CTkLabel(format_bar, text="Formato de Saída:", font=("Segoe UI", 12, "bold")).pack(side="left", padx=(4, 10))
        self.chk_format_epub = ctk.CTkCheckBox(format_bar, text="📚 Livro EPUB (Recomendado)", font=("Segoe UI", 12), text_color="#c084fc")
        self.chk_format_epub.pack(side="left", padx=8)
        self.chk_format_epub.select()
        
        self.chk_format_pdf = ctk.CTkCheckBox(format_bar, text="📄 Livro PDF", font=("Segoe UI", 12), text_color="#f472b6")
        self.chk_format_pdf.pack(side="left", padx=8)
        
        self.chk_format_txt = ctk.CTkCheckBox(format_bar, text="📝 Texto TXT", font=("Segoe UI", 12), text_color="#38bdf8")
        self.chk_format_txt.pack(side="left", padx=8)
        
        # Barra Inferior
        action_bar = ctk.CTkFrame(tab, fg_color="#27272a", corner_radius=8)
        action_bar.pack(fill="x", padx=10, pady=(0, 10))
        
        self.progress_download = ctk.CTkProgressBar(action_bar)
        self.progress_download.pack(fill="x", padx=15, pady=(8, 4))
        self.progress_download.set(0)
        
        self.lbl_status_download = ctk.CTkLabel(action_bar, text="Pronto para pesquisar novels.", anchor="w", text_color="#cbd5e1")
        self.lbl_status_download.pack(side="left", padx=15, pady=6)
        
        self.btn_download = ctk.CTkButton(
            action_bar,
            text="⬇  Compilar e Baixar Selecionados",
            fg_color="#16a34a",
            hover_color="#15803d",
            font=("Segoe UI", 13, "bold"),
            command=self.start_download_action
        )
        self.btn_download.pack(side="right", padx=15, pady=6)
        
        self.btn_cancel = ctk.CTkButton(
            action_bar,
            text="Parar",
            fg_color="#dc2626",
            hover_color="#b91c1c",
            width=70,
            command=self.cancel_task,
            state="disabled"
        )
        self.btn_cancel.pack(side="right", padx=(0, 5), pady=6)

    # ==================== ABA 2: LINK DIRETO ====================
    def setup_tab_link(self):
        tab = self.tab_link
        
        card = ctk.CTkFrame(tab, fg_color="#27272a", corner_radius=10)
        card.pack(fill="x", padx=15, pady=15)
        
        ctk.CTkLabel(card, text="🌐  Carregar Obra por Link Direto", font=("Segoe UI", 14, "bold"), text_color="#c084fc").pack(anchor="w", padx=15, pady=(12, 4))
        
        info_txt = "Se você encontrou a página de uma novel na Central Novel ou em sites compatíveis,\ncole o link da página principal da obra abaixo para extrair a lista completa de capítulos."
        ctk.CTkLabel(card, text=info_txt, justify="left", font=("Segoe UI", 11), text_color="#94a3b8").pack(anchor="w", padx=15, pady=(0, 10))
        
        link_box = ctk.CTkFrame(card, fg_color="transparent")
        link_box.pack(fill="x", padx=15, pady=(0, 12))
        
        self.entry_direct_url = ctk.CTkEntry(
            link_box,
            placeholder_text="Ex: https://centralnovel.com/series/mushoku-tensei-jobless-reincarnation/",
            height=34
        )
        self.entry_direct_url.pack(side="left", fill="x", expand=True, padx=(0, 8))
        
        btn_load_url = ctk.CTkButton(
            link_box,
            text="📥  Carregar Capítulos",
            fg_color="#7c3aed",
            hover_color="#6d28d9",
            font=("Segoe UI", 12, "bold"),
            height=34,
            command=self.load_from_direct_url
        )
        btn_load_url.pack(side="right")

    # ==================== ABA 3: FONTES RECOMENDADAS ====================
    def setup_tab_sources(self):
        tab = self.tab_sources
        
        card = ctk.CTkFrame(tab, fg_color="#27272a", corner_radius=10)
        card.pack(fill="both", expand=True, padx=15, pady=15)
        
        ctk.CTkLabel(card, text="📚  Principais Fontes e Acervos de Light Novels (PT-BR e Global)", font=("Segoe UI", 14, "bold"), text_color="#c084fc").pack(anchor="w", padx=20, pady=(15, 6))
        
        desc = (
            "Como as light novels têm direitos autorais rígidos (especialmente obras como High School DxD),\n"
            "muitas scanlators hospedam seus próprios blogs e sites com PDFs já prontos.\n"
            "Clique nos botões abaixo para pesquisar e baixar diretamente em seus portais oficiais:"
        )
        ctk.CTkLabel(card, text=desc, justify="left", font=("Segoe UI", 11), text_color="#94a3b8").pack(anchor="w", padx=20, pady=(0, 15))
        
        for s in NOVEL_SOURCES:
            row = ctk.CTkFrame(card, fg_color="#1f1f23", corner_radius=6)
            row.pack(fill="x", padx=20, pady=6)
            
            ctk.CTkLabel(row, text=s["name"], font=("Segoe UI", 12, "bold")).pack(side="left", padx=15, pady=10)
            
            btn_open = ctk.CTkButton(
                row,
                text="🔗 Abrir Portal",
                fg_color="#3f3f46",
                hover_color="#52525b",
                font=("Segoe UI", 11),
                width=110,
                height=30,
                command=lambda url=s["url"]: webbrowser.open(url)
            )
            btn_open.pack(side="right", padx=15, pady=10)

    # ==================== EVENTOS E LÓGICA ====================
    
    def search_novel_action(self):
        query = self.entry_novel_name.get().strip()
        if not query:
            messagebox.showwarning("Aviso", "Digite o nome de uma novel para pesquisar.")
            return
            
        self.btn_search.configure(state="disabled")
        self.lbl_status_download.configure(text=f"Pesquisando '{query}'...")
        
        def run():
            try:
                novels = NovelScraperProvider.search(query)
                self.after(0, lambda: self.display_novels(novels))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Erro de Busca", f"Falha na busca: {err}"))
                self.after(0, lambda: self.lbl_status_download.configure(text="Erro ao buscar novel."))
            finally:
                self.after(0, lambda: self.btn_search.configure(state="normal"))
                
        threading.Thread(target=run, daemon=True).start()

    def display_novels(self, novels):
        self.found_novels = novels
        for widget in self.scroll_novels.winfo_children():
            widget.destroy()
            
        if not novels:
            msg = (
                "Nenhuma novel encontrada com esse nome no catálogo online.\n\n"
                "💡 Dica: Se a novel for protegida ou não estiver no catálogo,\n"
                "visite a aba 'Fontes Recomendadas' ou cole o link direto na aba 'Baixar por Link'!"
            )
            ctk.CTkLabel(self.scroll_novels, text=msg, justify="center", text_color="#94a3b8").pack(padx=10, pady=25)
            self.lbl_status_download.configure(text="Nenhum resultado.")
            return
            
        self.lbl_status_download.configure(text=f"{len(novels)} novels encontradas. Clique na obra para carregar os capítulos:")
        
        for n in novels:
            card = ctk.CTkFrame(self.scroll_novels, fg_color="#27272a", corner_radius=6)
            card.pack(fill="x", padx=4, pady=4)
            
            title_btn = ctk.CTkButton(
                card,
                text=n["title"],
                anchor="w",
                font=("Segoe UI", 12, "bold"),
                fg_color="transparent",
                hover_color="#3f3f46",
                command=lambda current_n=n: self.load_chapters_action(current_n)
            )
            title_btn.pack(fill="x", padx=6, pady=(6, 2))
            
            lbl_sub = ctk.CTkLabel(card, text=f"Fonte: {n['source']}", anchor="w", font=("Segoe UI", 10), text_color="#c084fc")
            lbl_sub.pack(fill="x", padx=10, pady=(0, 6))

    def load_from_direct_url(self):
        url = self.entry_direct_url.get().strip()
        if not url:
            messagebox.showwarning("Aviso", "Cole o link de uma página de novel.")
            return
        dummy_novel = {"title": "Novel Carregada por Link", "url": url, "source": "Link Direto"}
        self.load_chapters_action(dummy_novel)
        self.tabview.set("🔍  Catálogo & Download")

    def load_chapters_action(self, novel):
        self.current_novel = novel
        self.lbl_selected_novel.configure(text=f"Carregando: {novel['title']}...")
        
        for widget in self.scroll_chapters.winfo_children():
            widget.destroy()
        self.chapter_checkbox_vars.clear()
        self.chk_all_chapters.deselect()
        
        def run():
            try:
                chapters, synopsis = NovelScraperProvider.get_chapters(novel["url"])
                self.after(0, lambda: self.display_chapters(chapters, synopsis))
            except Exception as e:
                self.after(0, lambda err=e: messagebox.showerror("Erro", f"Falha ao carregar capítulos: {err}"))
                self.after(0, lambda: self.lbl_selected_novel.configure(text="Erro ao carregar capítulos."))
                
        threading.Thread(target=run, daemon=True).start()

    def display_chapters(self, chapters, synopsis):
        self.current_chapters = chapters
        self.lbl_selected_novel.configure(text=f"Obra: {self.current_novel['title']} ({len(chapters)} capítulos disponíveis)")
        
        for widget in self.scroll_chapters.winfo_children():
            widget.destroy()
        self.chapter_checkbox_vars.clear()
        
        if not chapters:
            ctk.CTkLabel(self.scroll_chapters, text="Nenhum capítulo legível encontrado nesta página.").pack(padx=10, pady=20)
            return
            
        def render_batch(start_idx=0, batch_size=35):
            end_idx = min(start_idx + batch_size, len(chapters))
            for i in range(start_idx, end_idx):
                ch = chapters[i]
                var = tk.BooleanVar(value=False)
                self.chapter_checkbox_vars[i] = (var, ch)
                
                chk = ctk.CTkCheckBox(self.scroll_chapters, text=f"[{i+1}] {ch['title']}", variable=var)
                chk.pack(anchor="w", padx=8, pady=3)
                
            if end_idx < len(chapters):
                self.after(15, lambda: render_batch(end_idx, batch_size))
                
        render_batch(0, 35)

    def toggle_all_chapters(self):
        val = self.chk_all_chapters.get()
        for var, _ in self.chapter_checkbox_vars.values():
            var.set(val)

    def apply_range_filter(self):
        rng_text = self.entry_range.get().strip()
        if not rng_text:
            return
            
        target_indices = set()
        parts = rng_text.split(",")
        for p in parts:
            p = p.strip()
            if "-" in p:
                try:
                    start, end = p.split("-")
                    for n in range(int(start), int(end) + 1):
                        target_indices.add(n - 1)
                except ValueError:
                    pass
            else:
                try:
                    target_indices.add(int(p) - 1)
                except ValueError:
                    pass
                    
        for idx, (var, _) in self.chapter_checkbox_vars.items():
            var.set(idx in target_indices)

    def start_download_action(self):
        selected = [ch for idx, (var, ch) in self.chapter_checkbox_vars.items() if var.get()]
        if not selected:
            messagebox.showwarning("Aviso", "Selecione pelo menos um capítulo para compilar.")
            return
            
        gen_epub = self.chk_format_epub.get()
        gen_pdf = self.chk_format_pdf.get()
        gen_txt = self.chk_format_txt.get()
        
        if not (gen_epub or gen_pdf or gen_txt):
            messagebox.showwarning("Aviso", "Selecione pelo menos um formato de saída (EPUB, PDF ou TXT).")
            return
            
        self.stop_current_task = False
        self.btn_download.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        
        def run():
            novel_name = clean_filename(self.current_novel["title"])
            novel_dir = DOWNLOADS_DIR / novel_name
            novel_dir.mkdir(parents=True, exist_ok=True)
            
            total = len(selected)
            downloaded_chapters = []
            
            for idx, ch in enumerate(selected):
                if self.stop_current_task:
                    self.after(0, lambda: self.lbl_status_download.configure(text="Compilação cancelada pelo usuário."))
                    break
                    
                self.after(0, lambda i=idx, t=ch["title"]: (
                    self.lbl_status_download.configure(text=f"[{i+1}/{total}] Extraindo: {t}..."),
                    self.progress_download.set((i) / total)
                ))
                
                try:
                    paragraphs = NovelScraperProvider.fetch_chapter_text(ch["url"])
                    downloaded_chapters.append({
                        "title": ch["title"],
                        "paragraphs": paragraphs
                    })
                except Exception as e:
                    print(f"Erro no capítulo {ch['title']}: {e}")
                    
                self.after(0, lambda i=idx: self.progress_download.set((i+1) / total))
                time.sleep(0.08)
                
            if not self.stop_current_task and downloaded_chapters:
                self.after(0, lambda: self.lbl_status_download.configure(text="Gerando arquivos de livro digital..."))
                
                ch_range = f"Capitulos_{selected[0]['title'][:15]}_ao_{selected[-1]['title'][:15]}"
                clean_range = clean_filename(ch_range)
                base_out = novel_dir / f"{novel_name} - {clean_range}"
                
                if gen_epub:
                    epub_file = base_out.with_suffix(".epub")
                    create_epub_book(novel_name, downloaded_chapters, epub_file)
                    
                if gen_pdf:
                    pdf_file = base_out.with_suffix(".pdf")
                    create_pdf_book(novel_name, downloaded_chapters, pdf_file)
                    
                if gen_txt:
                    txt_file = base_out.with_suffix(".txt")
                    with open(txt_file, "w", encoding="utf-8") as f:
                        f.write(f"=== {novel_name} ===\n\n")
                        for ch in downloaded_chapters:
                            f.write(f"\n--- {ch['title']} ---\n\n")
                            for p in ch["paragraphs"]:
                                f.write(p + "\n\n")
                                
                self.after(0, lambda: (
                    self.progress_download.set(1.0),
                    self.lbl_status_download.configure(text=f"Compilação concluída com sucesso em Downloads/{novel_name}!"),
                    messagebox.showinfo("Sucesso", f"Livro digital compilado com sucesso em:\n{novel_dir}")
                ))
                
            self.after(0, lambda: (
                self.btn_download.configure(state="normal"),
                self.btn_cancel.configure(state="disabled")
            ))
            
        threading.Thread(target=run, daemon=True).start()

    def cancel_task(self):
        self.stop_current_task = True
        self.lbl_status_download.configure(text="Cancelando processo...")

# ==================== PONTO DE ENTRADA ====================
if __name__ == "__main__":
    app = NovelStudioApp()
    app.mainloop()
