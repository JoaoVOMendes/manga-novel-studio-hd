@echo off
title Manga & Novel Studio HD - Launcher
echo ========================================================
echo      MANGA STUDIO HD ^& NOVEL STUDIO HD - LAUNCHER
echo ========================================================
echo.
echo [1] Iniciando Manga Studio HD (Rust/Tauri Nativo)...
start "" "%~dp0code_workspace\tauri_app\src-tauri\target\release\manga-studio-hd.exe"
echo [2] Para iniciar o Novel Studio HD, use o atalho na Area de Trabalho ou execute:
echo     pythonw "%~dp0code_workspace\novel_studio_app.py"
echo.
echo Aplicacao iniciada em segundo plano!
timeout /t 3 >nul
