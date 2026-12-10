"""MangaLivre (mangalivre.blog) provider for search, chapter listing, and page extraction."""

import re
import urllib.parse
from bs4 import BeautifulSoup

from manga_studio.config import HTTP_SESSION

MANGALIVRE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://mangalivre.blog/",
}


def sanitize_url(url: str) -> str:
    """Fix accidentally duplicated pasted URLs (e.g. 'https://a/https://a/') and strip whitespace."""
    raw = str(url).strip()
    if raw.count("http://") + raw.count("https://") > 1:
        parts = re.split(r"(?=https?://)", raw)
        parts = [p for p in parts if p]
        if parts:
            return parts[0].strip()
    return raw


def is_mangalivre_url(url: str) -> bool:
    """Return True if URL belongs to mangalivre.blog."""
    return "mangalivre.blog" in sanitize_url(url).lower()


def extract_chapter_num_from_url(url: str) -> str:
    """Extract normalized chapter number from a mangalivre.blog chapter URL."""
    clean = sanitize_url(url).rstrip("/")
    match = re.search(r"-capitulo-(\d+(?:-\d+)?)$", clean, flags=re.IGNORECASE)
    if match:
        return match.group(1).replace("-", ".")
    fallback = re.search(r"(\d+(?:[.-]\d+)?)$", clean)
    return fallback.group(1).replace("-", ".") if fallback else "1"


def _chapter_sort_key(ch: dict):
    c = ch["chapter"]
    try:
        return (0, float(c))
    except ValueError:
        return (1, c)


class MangaLivreProvider:
    """Client for searching, listing chapters, and fetching page images from mangalivre.blog."""

    BASE_URL = "https://mangalivre.blog"

    @staticmethod
    def _parse_manga_cards(soup: BeautifulSoup, limit: int = 30) -> list[dict]:
        seen_urls: set[str] = set()
        results: list[dict] = []

        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/manga/" not in href or href.rstrip("/") == f"{MangaLivreProvider.BASE_URL}/manga":
                continue
            if href in seen_urls:
                continue
            seen_urls.add(href)

            # Prefer specific inner title tag over combined anchor text (which may include 'Cap. XX' and rating)
            inner_candidates = [
                tag.get_text(" ", strip=True)
                for tag in a.find_all(["h2", "h3", "h4"])
                if tag.get_text(strip=True)
            ]
            if inner_candidates:
                m_title = inner_candidates[0]
            else:
                slug = href.rstrip("/").split("/")[-1]
                m_title = slug.replace("-", " ").title()

            cover_url = ""
            img = a.find("img")
            if img:
                cover_url = img.get("data-src") or img.get("src") or ""

            results.append(
                {
                    "id": href,
                    "title": m_title,
                    "desc": "Obra disponível em PT-BR no MangaLivre.",
                    "status": "Online",
                    "year": "-",
                    "rating": "MANGALIVRE",
                    "cover_url": cover_url,
                    "work_type": "Original",
                    "is_original": True,
                    "source": "mangalivre",
                }
            )
            if len(results) >= limit:
                break
        return results

    @staticmethod
    def search(title: str, session=None) -> list[dict]:
        """Search mangalivre.blog by title, or load directly if a mangalivre.blog/manga/ URL is passed."""
        sess = session or HTTP_SESSION
        cleaned = sanitize_url(title)
        if is_mangalivre_url(cleaned) and "/manga/" in cleaned:
            manga_title, chapters, cover_url = MangaLivreProvider.parse_manga_page(cleaned, session=sess)
            return [
                {
                    "id": cleaned,
                    "title": manga_title,
                    "desc": f"{len(chapters)} capítulos disponíveis em PT-BR no MangaLivre.",
                    "status": "Online",
                    "year": "-",
                    "rating": "MANGALIVRE",
                    "cover_url": cover_url,
                    "work_type": "Original",
                    "is_original": True,
                    "source": "mangalivre",
                }
            ]

        q = urllib.parse.quote_plus(cleaned)
        url = f"{MangaLivreProvider.BASE_URL}/?s={q}"
        r = sess.get(url, headers=MANGALIVRE_HEADERS, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"MangaLivre retornou HTTP {r.status_code}.")

        soup = BeautifulSoup(r.text, "html.parser")
        return MangaLivreProvider._parse_manga_cards(soup)

    @staticmethod
    def get_popular(session=None, limit: int = 20) -> list[dict]:
        """Fetch popular / currently featured works from mangalivre.blog homepage."""
        sess = session or HTTP_SESSION
        r = sess.get(f"{MangaLivreProvider.BASE_URL}/", headers=MANGALIVRE_HEADERS, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"MangaLivre retornou HTTP {r.status_code}.")
        soup = BeautifulSoup(r.text, "html.parser")
        return MangaLivreProvider._parse_manga_cards(soup, limit=limit)

    @staticmethod
    def parse_manga_page(manga_url: str, session=None) -> tuple[str, list[dict], str]:
        """Parse a mangalivre.blog/manga/<slug>/ page and return (title, chapters, cover_url)."""
        sess = session or HTTP_SESSION
        clean_url = sanitize_url(manga_url)
        r = sess.get(clean_url, headers=MANGALIVRE_HEADERS, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"MangaLivre retornou HTTP {r.status_code} ao abrir obra.")

        soup = BeautifulSoup(r.text, "html.parser")
        title_tag = soup.find("title")
        raw_title = title_tag.get_text(" ", strip=True) if title_tag else ""
        m_title = re.sub(r"\s*[-|]\s*MangaLivre.*$", "", raw_title, flags=re.IGNORECASE).strip()
        if not m_title or m_title.lower() == "mangalivre":
            slug = clean_url.rstrip("/").split("/")[-1]
            m_title = slug.replace("-", " ").title()

        cover_url = ""
        for img in soup.find_all("img"):
            src = img.get("data-src") or img.get("src") or ""
            if "cover" in src.lower():
                cover_url = src
                break

        seen: set[str] = set()
        chapters: list[dict] = []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/capitulo/" not in href:
                continue
            norm_href = href.rstrip("/") + "/"
            if norm_href in seen:
                continue
            seen.add(norm_href)
            ch_num = extract_chapter_num_from_url(norm_href)
            chapters.append(
                {
                    "chapter": ch_num,
                    "id": norm_href,
                    "volume": "none",
                    "lang": "pt-br",
                }
            )

        chapters.sort(key=_chapter_sort_key)
        return m_title, chapters, cover_url

    @staticmethod
    def get_chapters(manga_url: str, session=None) -> tuple[list[dict], str, bool]:
        """Return (chapters, 'pt-br', False) matching MangaDexProvider.get_chapters_smart signature."""
        _, chapters, _ = MangaLivreProvider.parse_manga_page(manga_url, session=session)
        return chapters, "pt-br", False

    @staticmethod
    def get_pages(chapter_url: str, session=None) -> list[str]:
        """Extract ordered page image URLs from a mangalivre.blog/capitulo/... page."""
        sess = session or HTTP_SESSION
        clean_url = sanitize_url(chapter_url)
        r = sess.get(clean_url, headers=MANGALIVRE_HEADERS, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"MangaLivre retornou HTTP {r.status_code} ao obter páginas.")

        soup = BeautifulSoup(r.text, "html.parser")
        pages: list[str] = []
        for img in soup.find_all("img", class_=lambda c: c and "chapter-image" in c):
            src = (img.get("data-src") or img.get("src") or "").strip()
            if src and src not in pages:
                pages.append(src)
        return pages
