"""Shared configuration, Studio Editorial theme tokens, HTTP session, and filename utilities."""

import json
import re
from pathlib import Path
import customtkinter as ctk
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

# Studio Editorial Escuro — Flat high-contrast tokens (4px/8px rhythm, WCAG AA)
THEME = {
    "bg_root": "#0b0d10",
    "sidebar_bg": "#0f1217",
    "surface": "#141820",
    "surface_alt": "#1a202b",
    "surface_hover": "#222938",
    "input_bg": "#0d1015",
    "border": "#242b38",
    "border_focus": "#0e7490",
    "primary": "#0e7490",
    "primary_hover": "#0891b2",
    "primary_bright": "#22d3ee",
    "accent_ia": "#0284c7",
    "accent_ia_hover": "#0369a1",
    "success": "#047857",
    "success_hover": "#059669",
    "warning": "#d97706",
    "warning_hover": "#b45309",
    "warning_bright": "#fbbf24",
    "danger": "#dc2626",
    "danger_hover": "#b91c1c",
    "text_main": "#f4f4f5",
    "text_muted": "#a1a1aa",
    "text_sub": "#71717a",
    # Backwards-compatible aliases
    "header_bg": "#0f1217",
    "panel_bg": "#141820",
    "card_bg": "#1a202b",
    "card_hover": "#222938",
}

SPACING = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
    "xl": 24,
}

FONT_FAMILY = "Segoe UI"
MONO_FONT = ("Consolas", 11)

USER_HOME = Path.home()
DOWNLOADS_DIR = USER_HOME / "Downloads"
TOOLS_DIR = USER_HOME / ".manga_tools"
TOOLS_DIR.mkdir(parents=True, exist_ok=True)
COVER_CACHE_DIR = TOOLS_DIR / "cover_cache"
COVER_CACHE_DIR.mkdir(parents=True, exist_ok=True)

WAIFU2X_URL = (
    "https://github.com/nihui/waifu2x-ncnn-vulkan/releases/download/20250915/"
    "waifu2x-ncnn-vulkan-20250915-windows.zip"
)
WAIFU2X_EXE = TOOLS_DIR / "waifu2x-ncnn-vulkan-20250915-windows" / "waifu2x-ncnn-vulkan.exe"

REALESRGAN_URL = (
    "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
    "realesrgan-ncnn-vulkan-20220424-windows.zip"
)
REALESRGAN_EXE = TOOLS_DIR / "realesrgan-ncnn-vulkan-20220424-windows" / "realesrgan-ncnn-vulkan.exe"

REALCUGAN_URL = (
    "https://github.com/nihui/realcugan-ncnn-vulkan/releases/download/20220728/"
    "realcugan-ncnn-vulkan-20220728-windows.zip"
)
REALCUGAN_EXE = TOOLS_DIR / "realcugan-ncnn-vulkan-20220728-windows" / "realcugan-ncnn-vulkan.exe"

FAVORITES_FILE = TOOLS_DIR / "manga_favorites.json"
SOURCES_FILE = TOOLS_DIR / "manga_sources.json"
QUEUE_FILE = TOOLS_DIR / "manga_download_queue.json"
HISTORY_FILE = TOOLS_DIR / "manga_reading_history.json"
SETTINGS_FILE = TOOLS_DIR / "manga_settings.json"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

API_HEADERS = {
    "User-Agent": "MangaStudioApp/3.1",
    "Accept": "application/json",
}

DEFAULT_ONLINE_SOURCES = [
    {"name": "Manga Livre (PT-BR)", "url": "https://mangalivre.blog", "search_tpl": "https://mangalivre.blog/?s={q}"},
    {"name": "Tsuki Mangás (PT-BR)", "url": "https://tsukimangas.com", "search_tpl": "https://tsukimangas.com/mangas?search={q}"},
    {"name": "Mangás Chan (PT-BR)", "url": "https://mangaschan.net", "search_tpl": "https://mangaschan.net/?s={q}"},
    {"name": "Slime Read (PT-BR)", "url": "https://slimeread.com", "search_tpl": "https://slimeread.com/buscar?q={q}"},
    {"name": "MangaDex (Oficial)", "url": "https://mangadex.org", "search_tpl": "https://mangadex.org/search?q={q}"},
    {"name": "Bato.to (Global)", "url": "https://bato.to", "search_tpl": "https://bato.to/search?word={q}"},
    {"name": "WeebCentral (EN)", "url": "https://weebcentral.com", "search_tpl": "https://weebcentral.com/search?text={q}"},
]


def create_resilient_session() -> requests.Session:
    """Create a persistent requests session with automatic retry and pooling."""
    session = requests.Session()
    session.headers.update(API_HEADERS)
    retries = Retry(
        total=4,
        backoff_factor=0.6,
        status_forcelist=[429, 500, 502, 503, 504],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retries, pool_connections=10, pool_maxsize=20)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


HTTP_SESSION = create_resilient_session()


def clean_filename(name: str) -> str:
    """Sanitize a string into a valid Windows directory or file name."""
    invalid = r'\/:*?"<>|'
    cleaned = "".join(c for c in str(name) if c not in invalid).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return cleaned if cleaned else "Manga"


def pad_chapter_label(ch_num: str, width: int = 3) -> str:
    """Pad numeric and decimal chapter numbers (e.g., '5' -> '005', '12.5' -> '012.5') for proper sorting."""
    raw = str(ch_num).strip()
    match = re.fullmatch(r"(\d+)([._-]\d+)?", raw)
    if not match:
        return clean_filename(raw)
    main_part = match.group(1).zfill(width)
    decimal_part = match.group(2) or ""
    return f"{main_part}{decimal_part}"


def load_online_sources() -> list[dict]:
    """Load custom and default online manga sources from disk."""
    if SOURCES_FILE.exists():
        try:
            data = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
    return [dict(s) for s in DEFAULT_ONLINE_SOURCES]


def save_online_sources(sources: list[dict]) -> None:
    """Persist online manga sources to disk."""
    SOURCES_FILE.write_text(
        json.dumps(sources, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


DEFAULT_READER_PREFS: dict = {
    "mode": "single",
    "fit_mode": "contain",
    "zoom": 1.0,
}


def _read_settings_dict(settings_file: Path = SETTINGS_FILE) -> dict:
    if settings_file.exists():
        try:
            loaded = json.loads(settings_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _write_settings_dict(data: dict, settings_file: Path = SETTINGS_FILE) -> None:
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_download_dir(settings_file: Path = SETTINGS_FILE) -> Path:
    """Load persisted destination folder for downloads, falling back to DOWNLOADS_DIR."""
    raw = _read_settings_dict(settings_file).get("download_dir", "")
    return Path(raw) if raw else DOWNLOADS_DIR


def save_download_dir(path: Path, settings_file: Path = SETTINGS_FILE) -> Path:
    """Persist chosen destination folder for downloads."""
    target = Path(path)
    data = _read_settings_dict(settings_file)
    data["download_dir"] = str(target)
    _write_settings_dict(data, settings_file)
    return target


def load_reader_prefs(settings_file: Path = SETTINGS_FILE) -> dict:
    """Load persisted reader preferences (mode, fit_mode, zoom) with safe defaults."""
    raw = _read_settings_dict(settings_file).get("reader_prefs", {})
    prefs = dict(DEFAULT_READER_PREFS)
    if isinstance(raw, dict):
        if raw.get("mode") in ("single", "double_rtl", "webtoon"):
            prefs["mode"] = raw["mode"]
        if raw.get("fit_mode") in ("contain", "width", "65", "original"):
            prefs["fit_mode"] = raw["fit_mode"]
        try:
            z = float(raw.get("zoom", 1.0))
            prefs["zoom"] = round(max(0.4, min(3.5, z)), 2)
        except (TypeError, ValueError):
            pass
    return prefs


def save_reader_prefs(updates: dict, settings_file: Path = SETTINGS_FILE) -> dict:
    """Persist validated reader preferences into manga_settings.json."""
    current = load_reader_prefs(settings_file)
    if isinstance(updates, dict):
        if updates.get("mode") in ("single", "double_rtl", "webtoon"):
            current["mode"] = updates["mode"]
        if updates.get("fit_mode") in ("contain", "width", "65", "original"):
            current["fit_mode"] = updates["fit_mode"]
        if "zoom" in updates:
            try:
                z = float(updates["zoom"])
                current["zoom"] = round(max(0.4, min(3.5, z)), 2)
            except (TypeError, ValueError):
                pass
    data = _read_settings_dict(settings_file)
    data["reader_prefs"] = current
    _write_settings_dict(data, settings_file)
    return current
