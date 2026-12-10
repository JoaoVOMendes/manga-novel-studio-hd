# BRIEFING DE PROJETO: MANGA STUDIO HD & NOVEL STUDIO HD
*Gerado automaticamente pelo IdeaForge para desenvolvimento no Antigravity*

---

## 🎯 1. Visão Geral
Suíte de aplicativos Desktop em Python (CustomTkinter) para busca, download multilingue, remasterização em Alta Definição com IA via GPU Vulkan (Waifu2x) e conversão automática de Mangás/Manhuas (CBZ/PDF) e Light/Web Novels (EPUB/PDF/TXT).

- **Estágio:** Estável / Em Produção (95%)
- **Viabilidade Calculada:** 9.6/10
- **Diretório de Trabalho no disco E:** `E:\IdeaForge\projects\manga-novel-studio-hd`
- **Arquivos Ativos dos Atalhos Desktop:** `C:\Users\musk\Downloads\manga_studio_app.py` e `C:\Users\musk\Downloads\novel_studio_app.py`

---

## 📋 2. Progresso Atual
### O que já foi feito:
- [X] Criação do **Manga Studio HD** (`manga_studio_app.py`) com interface moderna em CustomTkinter e suporte a temas escuros.
- [X] Integração com API do MangaDex (`requests.Session` + `MangaStudioApp/2.0` headers) buscando obras de todas as faixas etárias (`safe`, `suggestive`, `erotica`, `pornographic`) e fallback de idiomas (`PT-BR` prioritário + `EN`/`ES` com tags).
- [X] Substituição de lista de widgets pesados por `ttk.Treeview` virtualizada, carregando obras gigantes (+3.800 capítulos como *Martial Peak*) instantaneamente sem travar a UI.
- [X] Pipeline de Upscaling com IA local (`waifu2x-ncnn-vulkan`) usando GPU via Vulkan, rodando 100% em segundo plano (`CREATE_NO_WINDOW` sem janelas de terminal pop-up).
- [X] Exportação automática para `.CBZ` e `.PDF` salva diretamente dentro da pasta de cada capítulo, com opção de apagar os arquivos originais após o upscale em HD.
- [X] Criação do **Novel Studio HD** (`novel_studio_app.py`) dedicado para Light Novels e Web Novels com compilação para `.EPUB`, `.PDF` e `.TXT`.
- [X] Criação de ícones dedicados (`.ico`) e atalhos na Área de Trabalho do Windows.

### O que está funcionando:
- ⚡ Busca instantânea e listagem de milhares de capítulos sem congelamento no Manga Studio HD.
- ⚡ Download multilingue via MangaDex e extração de +300 sites via `gallery-dl` em segundo plano.
- ⚡ Remasterização 2x com redução de ruído via `waifu2x-ncnn-vulkan` silenciosa na GPU.
- ⚡ Empacotamento `.CBZ` e `.PDF` dentro da pasta de cada capítulo.
- ⚡ Busca e geração de `.EPUB`/`.PDF`/`.TXT` no Novel Studio HD.

---

## 🛠️ 3. Tecnologias Selecionadas
- **CustomTkinter + ttk.Treeview** [🟢 ESTÁVEL]: Interface gráfica desktop moderna com listagem virtualizada de alta performance.
- **Waifu2x-ncnn-vulkan** [🟢 ESTÁVEL]: Motor de super-resolução e limpeza de artefatos de mangá acelerado por GPU Vulkan em background.
- **gallery-dl & MangaDex API** [🟢 ESTÁVEL]: Extração de capítulos em alta resolução e suporte a mais de 300 fontes de mangás e manhuas.
- **img2pdf + pikepdf + EbookLib** [🟢 ESTÁVEL]: Geração lossless de PDFs, arquivos de quadrinhos CBZ e e-books EPUB para leitores digitais.

---

## ⚡ 4. Requisitos e Pontos Definidos
- Manter execução 100% silenciosa em background (`subprocess.CREATE_NO_WINDOW`) para todos os motores externos.
- Salvar arquivos `.cbz` e `.pdf` sempre dentro da pasta de cada capítulo transformado.
- Sincronizar alterações entre `E:\IdeaForge\projects\manga-novel-studio-hd\code_workspace` e `C:\Users\musk\Downloads` (onde apontam os atalhos da Área de Trabalho).

---
> **Instrução para o Agente Antigravity:** Abra o projeto em `E:\IdeaForge\projects\manga-novel-studio-hd`.
