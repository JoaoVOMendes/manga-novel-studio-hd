import os
import subprocess
from pathlib import Path

user_home = Path.home()
desktop = user_home / "Desktop"
tools_dir = user_home / ".manga_tools"
downloads = user_home / "Downloads"

manga_ico = tools_dir / "manga_icon.ico"
novel_ico = tools_dir / "novel_icon.ico"

manga_script = downloads / "manga_studio_app.py"
novel_script = downloads / "novel_studio_app.py"

vbs_content = f'''
Set WshShell = CreateObject("WScript.Shell")

' 1. Manga Studio Shortcut
Set scManga = WshShell.CreateShortcut("{desktop}\\Manga Studio HD.lnk")
scManga.TargetPath = "pythonw.exe"
scManga.Arguments = """{manga_script}"""
scManga.WorkingDirectory = """{downloads}"""
scManga.IconLocation = "{manga_ico}"
scManga.Description = "Manga Studio HD - Leitor e Remasterizador IA"
scManga.Save

' 2. Novel Studio Shortcut
Set scNovel = WshShell.CreateShortcut("{desktop}\\Novel Studio HD.lnk")
scNovel.TargetPath = "pythonw.exe"
scNovel.Arguments = """{novel_script}"""
scNovel.WorkingDirectory = """{downloads}"""
scNovel.IconLocation = "{novel_ico}"
scNovel.Description = "Novel Studio HD - Leitor e Compilador de Novels EPUB/PDF"
scNovel.Save
'''

vbs_path = tools_dir / "create_shortcuts.vbs"
vbs_path.write_text(vbs_content, encoding="utf-8")

subprocess.run(["cscript", "//nologo", str(vbs_path)], check=True)
print("Atalhos criados com sucesso na Área de Trabalho!")
