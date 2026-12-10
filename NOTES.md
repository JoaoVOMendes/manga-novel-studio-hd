# Projeto: Manga Studio HD & Novel Studio HD

Suíte Desktop nativa em Python (`CustomTkinter` + `ttk.Treeview`) para busca, download multilingue, remasterização em Alta Definição via IA na GPU (`waifu2x-ncnn-vulkan`) e empacotamento automático de Mangás, Manhuas, Manhwas (`.CBZ` / `.PDF`) e Light/Web Novels (`.EPUB` / `.PDF` / `.TXT`).

---

## 1. Visão Geral da Arquitetura

O ecossistema é dividido em dois aplicativos dedicados com atalhos diretos na Área de Trabalho:

1. **Manga Studio HD (`manga_studio_app.py`)**:
   - Busca integrada via API oficial do **MangaDex** (com suporte a todos os *Content Ratings*: `safe`, `suggestive`, `erotica`, `pornographic`) + extrator universal **gallery-dl** (suporte a +300 sites de mangás/manhuas).
   - Detecção inteligente de idiomas com *fallback* automático (prioriza `PT-BR` e exibe capítulos em `EN`/`ES` com tags visuais caso não haja tradução em português).
   - Tabela virtualizada de alta performance (`ttk.Treeview`) capaz de carregar obras com mais de 4.000 capítulos (ex: *Martial Peak*) em menos de `0.05s` sem congelar a interface.
   - Pipeline de Upscaling e Desblocagem via IA (`waifu2x-ncnn-vulkan`) rodando `100%` silencioso em segundo plano (`CREATE_NO_WINDOW`) na GPU AMD Radeon via Vulkan.
   - Conversão automática pós-download/upscale para `.CBZ` e `.PDF` salvos diretamente dentro da pasta de cada capítulo, com opção de exclusão segura das imagens originais para economizar espaço.

2. **Novel Studio HD (`novel_studio_app.py`)**:
   - Busca e extração de Light Novels e Web Novels em português (integração com *Central Novel* e leitor universal de URLs/blogs via `BeautifulSoup4`).
   - Compilador nativo de livros digitais gerando arquivos `.EPUB` (com capítulos navegáveis e folha de estilo limpa), `.PDF` e `.TXT`.

---

## 2. Principais Capacidades Implementadas

- **Conexão Persistente Ultra-Rápida:** Uso de `requests.Session()` com cabeçalhos dedicados (`MangaStudioApp/2.0`) evitando bloqueios do Cloudflare e reduzindo o tempo de resposta da API em `85%`.
- **Execução Silenciosa em Background:** Todos os subprocessos (`waifu2x-ncnn-vulkan` e `gallery-dl`) rodam com `creationflags=subprocess.CREATE_NO_WINDOW`, sem abrir janelas pretas do CMD durante a renderização.
- **Organização por Capítulo:** Estrutura padronizada em `Downloads/[Nome da Obra]/Capitulo XX (IDIOMA)/`, mantendo os arquivos `.CBZ` e `.PDF` dentro da respectiva pasta do capítulo.
- **Gerenciamento de Espaço:** Opção *"Apagar pasta original após renderizar em HD"* que remove os arquivos brutos somente após confirmar que os arquivos HD foram gerados com sucesso.
- **Suporte Nativo a CBZ em Duas Páginas:** Opção *"📖 2 Páginas (Mangá RTL)"* com metadados `ComicInfo.xml` e costura física lado a lado de alta definição.
- **Motores IA Multimodelo:** Suporte a Waifu2x CUNet, Waifu2x AnimeStyle e Real-ESRGAN Vulkan Anime (`realesrgan-x4plus-anime` e `realesr-animevideov3-x2`).
- **Pré-processamento Avançado:** Auto-Crop de bordas pretas, Divisão de páginas duplas escaneadas e fatiamento automático de Webtoon Long-Strip (proteção de VRAM).
- **Otimização E-Ink:** Pré-conversão com escala de cinza e contraste para e-readers (Kindle / Kobo).
- **Mini-Leitor Embutido & Comparador:** Visualizador nativo no app com setas de navegação do teclado e slider interativo Antes/Depois (Split View) para avaliar o ganho de qualidade da IA.
- **Sistema de Favoritos & Monitoramento:** Salva obras acompanhadas e verifica lançamentos de novos capítulos automaticamente.

---

## 3. Estrutura de Arquivos

- **Workspace IdeaForge:** `E:\IdeaForge\projects\manga-novel-studio-hd\code_workspace\`
  - `manga_studio_app.py` — Interface principal do Manga Studio HD
  - `novel_studio_app.py` — Interface principal do Novel Studio HD
  - `manga_hd_upscaler.py` — CLI standalone de download e upscale
- **Cópias em Produção (Atalhos do Desktop):**
  - `C:\Users\musk\Downloads\manga_studio_app.py`
  - `C:\Users\musk\Downloads\novel_studio_app.py`
  - `C:\Users\musk\.manga_tools\waifu2x-ncnn-vulkan-20250915-windows\waifu2x-ncnn-vulkan.exe`
