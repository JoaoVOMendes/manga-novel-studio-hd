#!/usr/bin/env python3
"""
Manga Downloader & Upscaler Automator
- Busca mangás na API do MangaDex
- Baixa o capítulo desejado em qualidade máxima original
- Aplica super-resolução com IA (waifu2x-ncnn-vulkan) com aceleração por GPU (Vulkan)
"""

import os
import sys
import json
import time
import zipfile
import subprocess
import urllib.request
import urllib.parse
import concurrent.futures

TOOLS_DIR = os.path.expanduser(r"~/.manga_tools")
WAIFU2X_URL = "https://github.com/nihui/waifu2x-ncnn-vulkan/releases/download/20250915/waifu2x-ncnn-vulkan-20250915-windows.zip"
DOWNLOADS_DIR = os.path.join(os.path.expanduser("~"), "Downloads")

def ensure_upscaler():
    """Garante que o motor waifu2x esteja instalado na pasta ~/.manga_tools."""
    os.makedirs(TOOLS_DIR, exist_ok=True)
    exe_path = os.path.join(TOOLS_DIR, "waifu2x-ncnn-vulkan-20250915-windows", "waifu2x-ncnn-vulkan.exe")
    if os.path.exists(exe_path):
        return exe_path
    
    zip_path = os.path.join(TOOLS_DIR, "waifu2x.zip")
    print("Baixando motor de IA waifu2x-ncnn-vulkan...")
    req = urllib.request.Request(WAIFU2X_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req) as resp, open(zip_path, "wb") as out:
        out.write(resp.read())
    
    print("Extraindo arquivos...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(TOOLS_DIR)
    
    if os.path.exists(exe_path):
        return exe_path
    raise RuntimeError("Não foi possível inicializar o waifu2x executável.")

def search_manga(title):
    """Busca o mangá no MangaDex e retorna seu ID."""
    query = urllib.parse.quote(title)
    url = f"https://api.mangadex.org/manga?title={query}&limit=5"
    req = urllib.request.Request(url, headers={"User-Agent": "MangaFetcher/1.0"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode())
        if not data.get("data"):
            raise ValueError(f"Mangá '{title}' não foi encontrado.")
        manga = data["data"][0]
        titles = manga["attributes"]["title"]
        manga_title = next(iter(titles.values()))
        return manga["id"], manga_title

def get_chapter_pages(manga_id, chapter_num=1, lang="pt-br"):
    """Localiza o capítulo no idioma desejado e obtém a lista de páginas de alta resolução."""
    url = f"https://api.mangadex.org/chapter?manga={manga_id}&chapter={chapter_num}&translatedLanguage[]={lang}&limit=10"
    req = urllib.request.Request(url, headers={"User-Agent": "MangaFetcher/1.0"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read().decode())
        chapters = data.get("data", [])
        if not chapters:
            raise ValueError(f"Capítulo {chapter_num} em {lang} não foi encontrado.")
        chapter_id = chapters[0]["id"]
    
    server_url = f"https://api.mangadex.org/at-home/server/{chapter_id}"
    req_s = urllib.request.Request(server_url, headers={"User-Agent": "MangaFetcher/1.0"})
    with urllib.request.urlopen(req_s) as resp_s:
        data_s = json.loads(resp_s.read().decode())
        base_url = data_s["baseUrl"]
        chapter_hash = data_s["chapter"]["hash"]
        pages = data_s["chapter"]["data"]  # Resolução nativa máxima
        return base_url, chapter_hash, pages

def download_chapter(base_url, chapter_hash, pages, output_dir):
    """Baixa todas as páginas em paralelo na resolução nativa máxima."""
    os.makedirs(output_dir, exist_ok=True)
    print(f"\n[1/2] Baixando {len(pages)} páginas para: {output_dir}")

    def download_page(idx, filename):
        url = f"{base_url}/data/{chapter_hash}/{filename}"
        ext = os.path.splitext(filename)[1]
        out_path = os.path.join(output_dir, f"{(idx+1):02d}{ext}")
        for _ in range(3):
            try:
                r = urllib.request.Request(url, headers={"User-Agent": "MangaDownloader/1.0"})
                with urllib.request.urlopen(r, timeout=20) as resp:
                    data = resp.read()
                    with open(out_path, "wb") as f:
                        f.write(data)
                return True
            except Exception:
                time.sleep(1)
        return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(download_page, i, fn) for i, fn in enumerate(pages)]
        for f in concurrent.futures.as_completed(futures):
            f.result()
    print("Download concluído com sucesso!")

def upscale_folder(input_dir, output_dir, scale=2, denoise=1):
    """Renderiza novamente e aumenta a resolução de todas as páginas usando IA."""
    exe = ensure_upscaler()
    cwd = os.path.dirname(exe)
    os.makedirs(output_dir, exist_ok=True)
    
    print(f"\n[2/2] Renderizando e aumentando resolução com IA ({scale}x)...")
    print(f"Origem: {input_dir}")
    print(f"Destino: {output_dir}")

    cmd = [
        exe,
        "-i", input_dir,
        "-o", output_dir,
        "-s", str(scale),
        "-n", str(denoise),
        "-f", "png"
    ]
    
    start = time.time()
    subprocess.run(cmd, cwd=cwd, check=True)
    print(f"Processamento por IA concluído em {time.time() - start:.1f}s!")

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Baixar e remasterizar mangás com IA.")
    parser.add_argument("--manga", default="Mairimashita! Iruma-kun", help="Nome do mangá")
    parser.add_argument("--chapter", default="1", help="Número do capítulo")
    parser.add_argument("--lang", default="pt-br", help="Idioma (default: pt-br)")
    parser.add_argument("--scale", type=int, default=2, help="Fator de upscale (default: 2)")
    parser.add_argument("--denoise", type=int, default=1, help="Nível de remoção de ruído (0 a 3, default: 1)")
    args = parser.parse_args()

    manga_id, title = search_manga(args.manga)
    print(f"Obra encontrada: {title} (ID: {manga_id})")
    
    base_url, ch_hash, pages = get_chapter_pages(manga_id, args.chapter, args.lang)
    
    folder_name = f"{title} - Capitulo {int(args.chapter):02d} ({args.lang.upper()})"
    clean_folder_name = "".join(c for c in folder_name if c not in r'\/:*?"<>|')
    
    raw_dir = os.path.join(DOWNLOADS_DIR, clean_folder_name)
    hd_dir = os.path.join(DOWNLOADS_DIR, f"{clean_folder_name} [HD-Upscaled]")
    
    download_chapter(base_url, ch_hash, pages, raw_dir)
    upscale_folder(raw_dir, hd_dir, scale=args.scale, denoise=args.denoise)
    print(f"\nProcesso completo! Arquivos em alta definição prontos em:\n{hd_dir}")

if __name__ == "__main__":
    main()
