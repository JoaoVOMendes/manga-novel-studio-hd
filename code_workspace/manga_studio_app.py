"""Entrypoint for Manga Studio HD (launches native PySide6 Qt 6 UI by default; --web or --tk fallbacks)."""

import sys

from manga_studio.app import MangaStudioApp
from manga_studio.config import clean_filename
from manga_studio.core.exporter import export_to_cbz, export_to_pdf
from manga_studio.core.pipeline import (
    auto_crop_borders,
    ensure_realcugan,
    ensure_realesrgan,
    ensure_waifu2x,
    optimize_for_eink,
    slice_webtoon_strip,
    split_double_pages_if_needed,
)
from manga_studio.providers.mangadex import MangaDexProvider
from manga_studio.web_server import launch_web_app

__all__ = [
    "MangaStudioApp",
    "MangaDexProvider",
    "auto_crop_borders",
    "clean_filename",
    "ensure_realcugan",
    "ensure_realesrgan",
    "ensure_waifu2x",
    "export_to_cbz",
    "export_to_pdf",
    "launch_web_app",
    "main",
    "optimize_for_eink",
    "slice_webtoon_strip",
    "split_double_pages_if_needed",
]


def main():
    if "--tk" in sys.argv:
        app = MangaStudioApp()
        app.mainloop()
    elif "--web" in sys.argv:
        launch_web_app(allow_multiple="--new-instance" in sys.argv)
    else:
        from manga_studio.qt_ui import launch_qt_app

        raise SystemExit(launch_qt_app(allow_multiple="--new-instance" in sys.argv))


if __name__ == "__main__":
    main()
