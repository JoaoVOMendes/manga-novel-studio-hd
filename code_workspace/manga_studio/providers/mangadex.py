"""MangaDex API provider using the shared resilient HTTP session."""

import time
from manga_studio.config import HTTP_SESSION


def classify_work_origin(manga_obj: dict, title_text: str = "") -> tuple[str, bool]:
    """Classify a MangaDex work into Original vs Spin-off/Colorida/Doujinshi/Oneshot."""
    attrs = manga_obj.get("attributes", {})
    format_tags = {
        t.get("attributes", {}).get("name", {}).get("en", "")
        for t in attrs.get("tags", [])
        if isinstance(t, dict) and t.get("attributes", {}).get("group") == "format"
    }
    manga_rels = {
        rel.get("related", "")
        for rel in manga_obj.get("relationships", [])
        if isinstance(rel, dict) and rel.get("type") == "manga"
    }

    if "Doujinshi" in format_tags or "based_on" in manga_rels or "(doujinshi)" in title_text.lower():
        return "Doujinshi", False
    if "Official Colored" in format_tags:
        return "Colorida", False
    if "Fan Colored" in format_tags or "monochrome" in manga_rels:
        return "Colorida", False
    if "main_story" in manga_rels or "Anthology" in format_tags:
        return "Spin-off", False
    if "Oneshot" in format_tags and not ({"colored", "spin_off", "side_story", "doujinshi"} & manga_rels):
        return "Oneshot", False
    return "Original", True


class MangaDexProvider:
    """Client for MangaDex catalog search, cover art resolution, chapters, and page URLs."""

    @staticmethod
    def _parse_manga_list(data: dict) -> list[dict]:
        results = []
        for m in data.get("data", []):
            m_id = m["id"]
            attrs = m.get("attributes", {})
            title_dict = attrs.get("title", {})
            m_title = (
                title_dict.get("pt-br")
                or title_dict.get("en")
                or title_dict.get("ja-ro")
                or next(iter(title_dict.values()), "Sem Título")
            )

            desc_dict = attrs.get("description", {})
            desc = desc_dict.get("pt-br") or desc_dict.get("en") or ""
            desc = desc.replace("\r", " ").replace("\n", " ").strip()
            short_desc = (desc[:160] + "...") if len(desc) > 160 else (desc or "Sem sinopse.")

            cover_url = ""
            for rel in m.get("relationships", []):
                if rel.get("type") == "cover_art":
                    fname = rel.get("attributes", {}).get("fileName")
                    if fname:
                        cover_url = f"https://uploads.mangadex.org/covers/{m_id}/{fname}.256.jpg"
                        break

            work_type, is_original = classify_work_origin(m, m_title)
            results.append(
                {
                    "id": m_id,
                    "title": m_title,
                    "desc": short_desc,
                    "status": attrs.get("status", "N/A").capitalize(),
                    "year": attrs.get("year", "N/A"),
                    "rating": attrs.get("contentRating", "geral").upper(),
                    "cover_url": cover_url,
                    "work_type": work_type,
                    "is_original": is_original,
                }
            )
        return results

    @staticmethod
    def search(title: str, session=None, content_ratings: list[str] | None = None) -> list[dict]:
        """Search MangaDex works by title across selected content ratings with cover_art included."""
        sess = session or HTTP_SESSION
        url = "https://api.mangadex.org/manga"
        ratings = content_ratings or ["safe", "suggestive", "erotica", "pornographic"]
        params = {
            "title": title.strip(),
            "limit": 25,
            "order[relevance]": "desc",
            "contentRating[]": ratings,
            "includes[]": ["cover_art"],
        }
        r = sess.get(url, params=params, timeout=(10, 20))
        if r.status_code != 200:
            raise RuntimeError(f"A API do MangaDex retornou erro {r.status_code}.")

        results = MangaDexProvider._parse_manga_list(r.json())
        results.sort(key=lambda item: 0 if item["is_original"] else 1)
        return results

    @staticmethod
    def get_popular(
        session=None,
        content_ratings: list[str] | None = None,
        limit: int = 20,
        mode: str = "popular",
    ) -> list[dict]:
        """Fetch currently most-followed (or recently updated) works from MangaDex."""
        sess = session or HTTP_SESSION
        url = "https://api.mangadex.org/manga"
        ratings = content_ratings or ["safe", "suggestive"]
        order_key = "order[latestUploadedChapter]" if mode == "recent" else "order[followedCount]"
        params = {
            "limit": max(1, min(30, int(limit))),
            order_key: "desc",
            "hasAvailableChapters": "true",
            "contentRating[]": ratings,
            "includes[]": ["cover_art"],
        }
        r = sess.get(url, params=params, timeout=(10, 20))
        if r.status_code != 200:
            raise RuntimeError(f"A API do MangaDex retornou erro {r.status_code}.")
        return MangaDexProvider._parse_manga_list(r.json())

    @staticmethod
    def get_chapters_smart(manga_id: str, primary_lang: str = "pt-br", session=None) -> tuple[list[dict], str, bool]:
        """Fetch chapter list with automatic fallback (primary_lang -> en -> any)."""
        sess = session or HTTP_SESSION
        url = f"https://api.mangadex.org/manga/{manga_id}/aggregate"

        def safe_request(params=None):
            for attempt in range(3):
                try:
                    r = sess.get(url, params=params, timeout=12)
                    if r.status_code == 200:
                        return r.json().get("volumes", {})
                    time.sleep(0.4)
                except Exception:
                    if attempt == 2:
                        raise
                    time.sleep(0.6)
            return {}

        v_data = safe_request({"translatedLanguage[]": [primary_lang]})
        used_lang = primary_lang
        is_fallback = False

        if not (isinstance(v_data, dict) and v_data):
            v_en = safe_request({"translatedLanguage[]": ["en"]})
            if isinstance(v_en, dict) and v_en:
                v_data = v_en
                used_lang = "en"
                is_fallback = True
            else:
                v_all = safe_request(None)
                if isinstance(v_all, dict) and v_all:
                    v_data = v_all
                    used_lang = "outro"
                    is_fallback = True

        chapters_list = []
        if isinstance(v_data, dict):
            for vol_num, vol_data in v_data.items():
                if not isinstance(vol_data, dict):
                    continue
                chapters_obj = vol_data.get("chapters", {})
                if not isinstance(chapters_obj, dict):
                    continue
                for ch_num, ch_data in chapters_obj.items():
                    if isinstance(ch_data, dict):
                        chapters_list.append(
                            {
                                "chapter": ch_num,
                                "id": ch_data.get("id"),
                                "volume": vol_num,
                                "lang": used_lang,
                            }
                        )

        def sort_key(item):
            c = item["chapter"]
            try:
                return (0, float(c))
            except ValueError:
                return (1, c)

        chapters_list.sort(key=sort_key)
        return chapters_list, used_lang, is_fallback

    @staticmethod
    def get_pages(chapter_id: str, session=None) -> list[str]:
        """Resolve page image URLs for a MangaDex chapter ID with retry and backoff."""
        sess = session or HTTP_SESSION
        url = f"https://api.mangadex.org/at-home/server/{chapter_id}"
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                r = sess.get(url, timeout=(10, 25))
                if r.status_code == 200:
                    data = r.json()
                    base_url = data["baseUrl"]
                    chapter_hash = data["chapter"]["hash"]
                    pages = data["chapter"]["data"]
                    return [f"{base_url}/data/{chapter_hash}/{p}" for p in pages]
                if r.status_code == 429:
                    wait_s = min(15.0, float(r.headers.get("Retry-After", 2.0) or 2.0))
                    time.sleep(wait_s)
                    continue
                if r.status_code >= 500 and attempt < 2:
                    time.sleep(1.2 * (attempt + 1))
                    continue
                raise RuntimeError(f"Erro HTTP {r.status_code} ao obter páginas no MangaDex.")
            except RuntimeError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(1.2 * (attempt + 1))
                    continue
        msg = str(last_exc or "")
        if "timed out" in msg.lower() or "timeout" in msg.lower():
            raise RuntimeError("Tempo esgotado no servidor MangaDex (@Home). Tente novamente.")
        raise RuntimeError(f"Falha ao obter páginas no MangaDex: {msg[:120]}")
