"""Unit tests for Manga Studio HD modular core, providers, queue, reader source, and organizer."""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image

CODE_ROOT = Path(__file__).resolve().parents[1]
if str(CODE_ROOT) not in sys.path:
    sys.path.insert(0, str(CODE_ROOT))

from manga_studio.config import clean_filename, load_download_dir, pad_chapter_label, save_download_dir
from manga_studio.core.download_queue import DownloadQueueManager
from manga_studio.core.exporter import ReaderSource, export_to_cbz, export_to_pdf, find_sibling_chapters, natural_sort_key
from manga_studio.core.history import ReadingHistoryManager
from manga_studio.core.organizer import (
    apply_organization_plan,
    normalize_chapter_dirname,
    plan_organization,
    save_work_cover,
    scan_library,
    scan_work_chapters,
)
from manga_studio.providers.mangadex import MangaDexProvider, classify_work_origin
from manga_studio.providers.mangalivre import (
    MangaLivreProvider,
    extract_chapter_num_from_url,
    is_mangalivre_url,
    sanitize_url,
)


def _make_dummy_image(path: Path, size=(120, 180), color=(240, 240, 240)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)


class TestConfigHelpers(unittest.TestCase):
    def test_clean_filename_and_padding(self):
        self.assertEqual(clean_filename('Test: Manga / "HD"*?'), "Test Manga HD")
        self.assertEqual(clean_filename("///"), "Manga")
        self.assertEqual(pad_chapter_label("5"), "005")
        self.assertEqual(pad_chapter_label("12.5"), "012.5")
        self.assertEqual(pad_chapter_label("extra"), "extra")

    def test_download_dir_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            custom = Path(tmp) / "MeusMangas"
            save_download_dir(custom, settings_file=settings_file)
            self.assertEqual(load_download_dir(settings_file=settings_file), custom)


class TestExporterAndReaderSource(unittest.TestCase):
    def test_natural_sort_key(self):
        items = ["10.jpg", "2.jpg", "1.jpg"]
        self.assertEqual(sorted(items, key=natural_sort_key), ["1.jpg", "2.jpg", "10.jpg"])

    def test_export_cbz_pdf_and_reader_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            chap = Path(tmp) / "Capitulo 001 (PT-BR)"
            _make_dummy_image(chap / "1.jpg")
            _make_dummy_image(chap / "2.jpg")
            _make_dummy_image(chap / "10.jpg")

            cbz_path = export_to_cbz(chap, two_pages=True, stitch_pages=True, rtl=True)
            self.assertIsNotNone(cbz_path)
            self.assertTrue(cbz_path.exists())

            with zipfile.ZipFile(cbz_path, "r") as zf:
                names = zf.namelist()
                self.assertIn("ComicInfo.xml", names)

            pdf_path = export_to_pdf(chap)
            self.assertIsNotNone(pdf_path)
            self.assertTrue(pdf_path.exists())
            self.assertGreater(pdf_path.stat().st_size, 0)

            src_dir = ReaderSource(chap)
            self.assertEqual(len(src_dir), 3)
            self.assertEqual(src_dir.open_page(0).size, (120, 180))

            src_cbz = ReaderSource(cbz_path)
            self.assertEqual(len(src_cbz), 2)  # cover + 1 stitched pair
            self.assertEqual(src_cbz.title, chap.name)

            src_pdf = ReaderSource(pdf_path)
            try:
                self.assertEqual(len(src_pdf), 3)
                self.assertGreater(src_pdf.open_page(0).width, 0)
            finally:
                src_pdf.close()

            chap2 = Path(tmp) / "Capitulo 002 (PT-BR)"
            _make_dummy_image(chap2 / "1.jpg")
            siblings = find_sibling_chapters(chap)
            self.assertEqual([s.name for s in siblings], ["Capitulo 001 (PT-BR)", "Capitulo 002 (PT-BR)"])


class TestOrganizer(unittest.TestCase):
    def test_normalize_chapter_dirname(self):
        self.assertEqual(normalize_chapter_dirname("Cap 1 (pt-br)"), "Capitulo 001 (PT-BR)")
        self.assertEqual(normalize_chapter_dirname("Chapter 12.5"), "Capitulo 012.5")
        self.assertEqual(normalize_chapter_dirname("ch_7 [HD-Upscaled]"), "Capitulo 007 [HD-Upscaled]")

    def test_scan_plan_and_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # Standard work with unpadded chapter + HD sibling + temp folder
            obra = root / "Solo Leveling"
            _make_dummy_image(obra / "Cap 1 (pt-br)" / "01.jpg")
            _make_dummy_image(obra / "Cap 1 (pt-br) [HD-Upscaled]" / "01.png")
            _make_dummy_image(obra / "Cap 2 (pt-br)" / "01.jpg")
            _make_dummy_image(obra / "Cap 2 (pt-br) [Preprocessed]" / "p0001.jpg")

            # Universal download nested structure
            univ_chap = root / "Manga_Downloads_Universal" / "mangaschan" / "Kagurabachi" / "Chapter 4"
            _make_dummy_image(univ_chap / "01.jpg")

            entries = scan_library(root)
            names = {e.name for e in entries}
            self.assertIn("Solo Leveling", names)
            self.assertIn("Manga_Downloads_Universal", names)

            actions = plan_organization(
                root,
                normalize_names=True,
                consolidate_universal=True,
                collect_exports=False,
                cleanup_temp=True,
                cleanup_originals_with_hd=True,
            )
            kinds = [a.kind for a in actions]
            self.assertIn("cleanup_temp", kinds)
            self.assertIn("move_universal", kinds)
            self.assertIn("cleanup_original", kinds)
            self.assertIn("rename", kinds)

            applied, errors = apply_organization_plan(actions)
            self.assertEqual(errors, [])
            self.assertGreaterEqual(applied, 4)

            self.assertFalse((obra / "Cap 2 (pt-br) [Preprocessed]").exists())
            self.assertFalse((obra / "Cap 1 (pt-br)").exists())
            self.assertTrue((obra / "Capitulo 001 (PT-BR) [HD-Upscaled]").exists())
            self.assertTrue((obra / "Capitulo 002 (PT-BR)").exists())
            self.assertTrue((root / "Kagurabachi" / "Capitulo 004" / "01.jpg").exists())

            cov = save_work_cover(obra, fallback_image_dir=obra / "Capitulo 002 (PT-BR)")
            self.assertIsNotNone(cov)
            self.assertTrue(cov.exists())
            entries_after = {e.name: e for e in scan_library(root)}
            self.assertEqual(entries_after["Solo Leveling"].cover_path, cov)

            ch_entries = scan_work_chapters(obra)
            self.assertEqual(len(ch_entries), 2)
            self.assertEqual(ch_entries[0].cover_image_path, cov)
            self.assertEqual(ch_entries[1].cover_image_path, cov)
            self.assertTrue(ch_entries[0].is_hd)


class TestDownloadQueue(unittest.TestCase):
    def test_queue_lifecycle_and_deduplication(self):
        with tempfile.TemporaryDirectory() as tmp:
            q_file = Path(tmp) / "queue.json"
            mgr = DownloadQueueManager(queue_file=q_file)

            added = mgr.enqueue_mangadex_chapters(
                manga_title="Test Manga",
                manga_id="m1",
                chapters=[{"id": "c1", "chapter": "1"}, {"id": "c2", "chapter": "2"}],
                lang="PT-BR",
            )
            self.assertEqual(added, 2)
            # Duplicate chapter ID while pending should not be re-added
            self.assertEqual(
                mgr.enqueue_mangadex_chapters("Test Manga", "m1", [{"id": "c1", "chapter": "1"}], "PT-BR"),
                0,
            )
            self.assertEqual(mgr.pending_count(), 2)

            nxt = mgr.next_pending()
            self.assertIsNotNone(nxt)
            self.assertEqual(nxt.chapter_id, "c1")
            mgr.mark_status(nxt.id, "done")

            # Reloading from disk keeps remaining pending item
            mgr2 = DownloadQueueManager(queue_file=q_file)
            self.assertEqual(mgr2.pending_count(), 1)
            removed = mgr2.clear_finished()
            self.assertEqual(removed, 1)

            # Enqueue second item, test reorder & remove
            mgr2.enqueue_mangadex_chapters("Test Manga", "m1", [{"id": "c3", "chapter": "3"}], "PT-BR")
            snap = mgr2.snapshot()
            self.assertEqual(len(snap), 2)
            self.assertTrue(mgr2.move_item(snap[1].id, -1))
            self.assertEqual(mgr2.snapshot()[0].chapter_id, "c3")
            self.assertTrue(mgr2.remove_item(snap[1].id))
            self.assertEqual(mgr2.pending_count(), 1)

    def test_reading_history_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            h_file = Path(tmp) / "history.json"
            root_dir = Path(tmp)
            chap_dir = root_dir / "Obra X" / "Capitulo 001"
            chap2_dir = root_dir / "Obra X" / "Capitulo 002"
            obra_y_chap = root_dir / "Obra Y" / "Capitulo 005"
            chap_dir.mkdir(parents=True)
            chap2_dir.mkdir(parents=True)
            obra_y_chap.mkdir(parents=True)

            hist = ReadingHistoryManager(history_file=h_file)
            hist.record_progress(chap_dir, "Capitulo 001", 7, 20, root_dir=root_dir)
            hist.record_progress(chap2_dir, "Capitulo 002", 3, 18, root_dir=root_dir)
            hist.record_progress(obra_y_chap, "Capitulo 005", 11, 25, root_dir=root_dir)

            hist2 = ReadingHistoryManager(history_file=h_file)
            # Each manga retains its own latest chapter & page
            for_x = hist2.get_for_work(root_dir / "Obra X")
            for_y = hist2.get_for_work(root_dir / "Obra Y")
            self.assertIsNotNone(for_x)
            self.assertIsNotNone(for_y)
            self.assertEqual(for_x.title, "Capitulo 002")
            self.assertEqual(for_x.page_index, 3)
            self.assertEqual(for_y.title, "Capitulo 005")
            self.assertEqual(for_y.page_index, 11)

            # Each individual chapter also retains its own saved page
            self.assertEqual(hist2.get_for_chapter(chap_dir).page_index, 7)
            self.assertEqual(hist2.get_for_chapter(chap2_dir).page_index, 3)


class TestMangaDexProviderMocked(unittest.TestCase):
    def test_search_and_fallback_chapters(self):
        mock_sess = MagicMock()

        resp_search = MagicMock()
        resp_search.status_code = 200
        resp_search.json.return_value = {
            "data": [
                {
                    "id": "manga-1",
                    "attributes": {
                        "title": {"pt-br": "Obra Teste"},
                        "description": {"pt-br": "Sinopse teste"},
                        "status": "ongoing",
                        "year": 2024,
                        "contentRating": "safe",
                    },
                    "relationships": [
                        {"type": "cover_art", "attributes": {"fileName": "cover.jpg"}},
                    ],
                }
            ]
        }
        mock_sess.get.return_value = resp_search
        works = MangaDexProvider.search("Obra", session=mock_sess)
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0]["title"], "Obra Teste")
        self.assertEqual(works[0]["cover_url"], "https://uploads.mangadex.org/covers/manga-1/cover.jpg.256.jpg")

        # Fallback: pt-br empty -> en returns chapter 10 and 2
        resp_empty = MagicMock(status_code=200)
        resp_empty.json.return_value = {"volumes": {}}
        resp_en = MagicMock(status_code=200)
        resp_en.json.return_value = {
            "volumes": {
                "1": {
                    "chapters": {
                        "10": {"id": "id10"},
                        "2": {"id": "id2"},
                    }
                }
            }
        }
        mock_sess.get.side_effect = [resp_empty, resp_en]
        chaps, used_lang, is_fb = MangaDexProvider.get_chapters_smart("manga-1", "pt-br", session=mock_sess)
        self.assertTrue(is_fb)
        self.assertEqual(used_lang, "en")
        self.assertEqual([c["chapter"] for c in chaps], ["2", "10"])

    def test_get_pages_retries_and_clean_timeout_error(self):
        import requests
        from unittest.mock import patch

        mock_sess = MagicMock()
        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = {"baseUrl": "https://cdn.ex", "chapter": {"hash": "abc", "data": ["1.jpg"]}}
        mock_sess.get.side_effect = [requests.ReadTimeout("timed out"), ok_resp]
        with patch("manga_studio.providers.mangadex.time.sleep"):
            pages = MangaDexProvider.get_pages("ch-1", session=mock_sess)
        self.assertEqual(pages, ["https://cdn.ex/data/abc/1.jpg"])

        mock_sess.get.side_effect = requests.ReadTimeout("Read timed out. (read timeout=25)")
        with patch("manga_studio.providers.mangadex.time.sleep"):
            with self.assertRaises(RuntimeError) as ctx:
                MangaDexProvider.get_pages("ch-2", session=mock_sess)
        self.assertIn("Tempo esgotado no servidor MangaDex", str(ctx.exception))

    def test_popular_catalog_providers_and_endpoint_cache(self):
        import requests
        from unittest.mock import patch
        from manga_studio.web_server import start_server

        mock_sess = MagicMock()
        md_resp = MagicMock(status_code=200)
        md_resp.json.return_value = {
            "data": [
                {
                    "id": "pop-1",
                    "attributes": {
                        "title": {"en": "Popular Hit"},
                        "description": {"en": "Top followed"},
                        "status": "ongoing",
                        "year": 2025,
                        "contentRating": "safe",
                        "tags": [],
                    },
                    "relationships": [{"type": "cover_art", "attributes": {"fileName": "p1.jpg"}}],
                }
            ]
        }
        mock_sess.get.return_value = md_resp
        pop_works = MangaDexProvider.get_popular(session=mock_sess, limit=10)
        self.assertEqual(len(pop_works), 1)
        self.assertEqual(pop_works[0]["title"], "Popular Hit")
        self.assertIn("order[followedCount]", mock_sess.get.call_args.kwargs["params"])

        server, _, port = start_server(port=0)
        base = f"http://127.0.0.1:{port}"
        try:
            with patch("manga_studio.providers.mangadex.MangaDexProvider.get_popular", return_value=pop_works) as mock_pop:
                r1 = requests.get(f"{base}/api/catalog/popular", params={"source": "mangadex"}, timeout=5)
                r2 = requests.get(f"{base}/api/catalog/popular", params={"source": "mangadex"}, timeout=5)
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.json()["results"][0]["id"], "pop-1")
                self.assertEqual(r2.json()["results"][0]["id"], "pop-1")
                # Second call served from 5-minute TTL cache
                self.assertEqual(mock_pop.call_count, 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_classify_work_origin_and_sorting(self):
        orig_obj = {
            "attributes": {"tags": [{"attributes": {"group": "format", "name": {"en": "Adaptation"}}}]},
            "relationships": [{"type": "manga", "related": "side_story"}],
        }
        spinoff_obj = {
            "attributes": {"tags": []},
            "relationships": [{"type": "manga", "related": "main_story"}],
        }
        colored_obj = {
            "attributes": {"tags": [{"attributes": {"group": "format", "name": {"en": "Official Colored"}}}]},
            "relationships": [{"type": "manga", "related": "monochrome"}],
        }
        doujin_obj = {
            "attributes": {"tags": [{"attributes": {"group": "format", "name": {"en": "Doujinshi"}}}]},
            "relationships": [],
        }

        self.assertEqual(classify_work_origin(orig_obj, "High School DxD"), ("Original", True))
        self.assertEqual(classify_work_origin(spinoff_obj, "Spin-off"), ("Spin-off", False))
        self.assertEqual(classify_work_origin(colored_obj, "Colored"), ("Colorida", False))
        self.assertEqual(classify_work_origin(doujin_obj, "Fan Work"), ("Doujinshi", False))

        mock_sess = MagicMock()
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "data": [
                {
                    "id": "d1",
                    "attributes": {"title": {"en": "Spin"}, "description": {}, **spinoff_obj["attributes"]},
                    "relationships": spinoff_obj["relationships"],
                },
                {
                    "id": "o1",
                    "attributes": {"title": {"en": "Main"}, "description": {}, **orig_obj["attributes"]},
                    "relationships": orig_obj["relationships"],
                },
            ]
        }
        mock_sess.get.return_value = resp
        res = MangaDexProvider.search("Test", session=mock_sess)
        self.assertEqual([r["id"] for r in res], ["o1", "d1"])
        self.assertTrue(res[0]["is_original"])
        self.assertFalse(res[1]["is_original"])


class TestMangaLivreProviderMocked(unittest.TestCase):
    def test_url_helpers_and_parsing(self):
        dup = "https://mangalivre.blog/manga/sono-bisque-doll-wa-koi-wo-suru/https://mangalivre.blog/manga/sono-bisque-doll-wa-koi-wo-suru/"
        clean = "https://mangalivre.blog/manga/sono-bisque-doll-wa-koi-wo-suru/"
        self.assertEqual(sanitize_url(dup), clean)
        self.assertTrue(is_mangalivre_url(dup))
        self.assertEqual(
            extract_chapter_num_from_url("https://mangalivre.blog/capitulo/sono-bisque-doll-wa-koi-wo-suru-capitulo-115-5/"),
            "115.5",
        )

        mock_sess = MagicMock()
        manga_html = """
        <html><head><title>Sono Bisque Doll wa Koi wo Suru</title></head><body>
          <img src="https://cdn.example/cover-001.jpg"/>
          <a href="https://mangalivre.blog/capitulo/sono-bisque-doll-wa-koi-wo-suru-capitulo-115-5/">Iniciar Leitura</a>
          <a href="https://mangalivre.blog/capitulo/sono-bisque-doll-wa-koi-wo-suru-capitulo-2/">Cap 2</a>
          <a href="https://mangalivre.blog/capitulo/sono-bisque-doll-wa-koi-wo-suru-capitulo-1/">Cap 1</a>
        </body></html>
        """
        chap_html = """
        <html><body>
          <img class="chapter-image" src="https://cdn.example/page-001.webp"/>
          <img class="chapter-image" src="https://cdn.example/page-002.webp"/>
        </body></html>
        """
        mock_sess.get.side_effect = [
            MagicMock(status_code=200, text=manga_html),
            MagicMock(status_code=200, text=chap_html),
        ]

        title, chaps, cover = MangaLivreProvider.parse_manga_page(dup, session=mock_sess)
        self.assertEqual(title, "Sono Bisque Doll wa Koi wo Suru")
        self.assertEqual(cover, "https://cdn.example/cover-001.jpg")
        self.assertEqual([c["chapter"] for c in chaps], ["1", "2", "115.5"])

        pages = MangaLivreProvider.get_pages(chaps[0]["id"], session=mock_sess)
        self.assertEqual(pages, ["https://cdn.example/page-001.webp", "https://cdn.example/page-002.webp"])


class TestUISmokeAndNavigation(unittest.TestCase):
    def test_app_sidebar_views_and_navigation(self):
        from manga_studio_app import MangaStudioApp

        app = MangaStudioApp()
        try:
            app.update_idletasks()
            expected_views = ["download", "url", "upscale", "reader", "organizer", "favorites"]
            self.assertEqual(list(app._views.keys()), expected_views)
            for key in expected_views:
                app.navigate_to(key)
                self.assertEqual(app.active_view_key, key)
            app.tabview.set("✨  Remasterizador IA & Conversor")
            self.assertEqual(app.active_view_key, "upscale")

            # Verify "Apenas Originais" filter on catalog Treeview
            app.display_manga_results([
                {"id": "1", "title": "Main", "year": 2020, "status": "Ongoing", "rating": "SAFE", "work_type": "Original", "is_original": True},
                {"id": "2", "title": "Side", "year": 2021, "status": "Ongoing", "rating": "SAFE", "work_type": "Spin-off", "is_original": False},
            ])
            self.assertEqual(len(app.tree_mangas.get_children()), 2)
            app.chk_only_originals.select()
            app._refresh_manga_tree_filter()
            self.assertEqual(len(app.tree_mangas.get_children()), 1)

            # Verify new controls: rating filter, Real-CUGAN engine, reader mode cycle, fullscreen toggle
            self.assertIn("Safe", app.combo_rating.cget("values"))
            self.assertIn("Real-CUGAN (Preserva Retículas / Traços)", app.combo_engine.cget("values"))
            app.cycle_reader_mode()
            self.assertEqual(app.reader_mode, "double_rtl")
            app.cycle_reader_mode()
            self.assertEqual(app.reader_mode, "webtoon")
            app.toggle_fullscreen(force=True)
            self.assertTrue(app.is_fullscreen)
            app.toggle_fullscreen(force=False)
            self.assertFalse(app.is_fullscreen)

            # Verify destination folder widgets are synced with get_download_dir
            self.assertEqual(app.entry_dl_dest.get(), str(app.get_download_dir()))
            self.assertEqual(app.entry_url_dest.get(), str(app.get_download_dir()))

            # Verify library cover grid mode & work -> chapter drill-down rendering
            with tempfile.TemporaryDirectory() as tmp:
                w = Path(tmp) / "Obra Grid"
                _make_dummy_image(w / "cover.jpg")
                _make_dummy_image(w / "Capitulo 001 (PT-BR)" / "001.jpg")
                entries = scan_library(Path(tmp))
                app._org_entries_list = entries
                app._render_works_grid(entries)
                self.assertGreaterEqual(len(app.scroll_cover_grid.winfo_children()), 1)
                chaps = scan_work_chapters(w)
                app._render_chapters_grid(entries[0], chaps)
                self.assertEqual(app._org_active_work.name, "Obra Grid")
                self.assertEqual(len(app._org_chapters_list), 1)
                app._grid_render_gen += 1
                app._grid_executor.shutdown(wait=True)
        finally:
            app.destroy()


class TestWebServerAPI(unittest.TestCase):
    def test_web_ui_assets_and_api_endpoints(self):
        import urllib.parse
        import requests
        from manga_studio.web_server import start_server

        server, backend, port = start_server(port=0)
        base = f"http://127.0.0.1:{port}"
        try:
            for asset in ("/", "/styles.css", "/app.js"):
                r = requests.get(f"{base}{asset}", timeout=5)
                self.assertEqual(r.status_code, 200)
                self.assertGreater(len(r.content), 100)
                if asset == "/":
                    for marker in ("readerChapterSelect", "readerPageScrubber", "readerThumbsDrawer", "readerFitSelect", "zoneNextPage", 'value="65"'):
                        self.assertIn(marker, r.text)

            st = requests.get(f"{base}/api/state", timeout=5)
            self.assertEqual(st.status_code, 200)
            self.assertIn("download_dir", st.json())

            with tempfile.TemporaryDirectory() as tmp:
                backend.reading_history = ReadingHistoryManager(history_file=Path(tmp) / "hist.json")
                w = Path(tmp) / "Obra Web"
                _make_dummy_image(w / "cover.jpg")
                chap = w / "Cap 1 (pt-br)"
                _make_dummy_image(chap / "001.jpg")

                scan_res = requests.get(f"{base}/api/library/scan", params={"root": tmp}, timeout=5).json()
                self.assertEqual(len(scan_res["entries"]), 1)
                self.assertEqual(scan_res["entries"][0]["name"], "Obra Web")

                ch_res = requests.get(f"{base}/api/library/chapters", params={"work_path": str(w)}, timeout=5).json()
                self.assertEqual(len(ch_res["chapters"]), 1)
                thumb_url = ch_res["chapters"][0]["thumb_url"]
                qs_thumb = urllib.parse.parse_qs(urllib.parse.urlparse(thumb_url).query)
                self.assertEqual(qs_thumb["path"][0], str(w / "cover.jpg"))
                t_resp = requests.get(f"{base}{thumb_url}", timeout=5)
                self.assertEqual(t_resp.status_code, 200)
                self.assertEqual(t_resp.headers["Content-Type"], "image/jpeg")

                open_res = requests.post(f"{base}/api/reader/open", json={"path": str(chap)}, timeout=5).json()
                self.assertEqual(open_res["total_pages"], 1)
                # Verify per-chapter/work progress saves & resumes without resetting to 0
                _make_dummy_image(chap / "002.jpg")
                _make_dummy_image(chap / "003.jpg")
                if backend._cached_reader is not None:
                    backend._cached_reader.close()
                    backend._cached_reader = None
                requests.post(
                    f"{base}/api/reader/progress",
                    json={"path": str(chap), "title": chap.name, "page_index": 2, "total_pages": 3},
                    timeout=5,
                )
                reopen_res = requests.post(
                    f"{base}/api/reader/open",
                    json={"path": str(chap), "resume": True},
                    timeout=5,
                ).json()
                self.assertEqual(reopen_res["page_index"], 2)
                page_resp = requests.get(
                    f"{base}/api/reader/page",
                    params={"path": open_res["path"], "index": 0},
                    timeout=5,
                )
                self.assertEqual(page_resp.status_code, 200)

                prev_res = requests.post(
                    f"{base}/api/organizer/preview",
                    json={"root": tmp, "normalize": True},
                    timeout=5,
                ).json()
                self.assertGreaterEqual(prev_res["count"], 1)
        finally:
            if backend._cached_reader is not None:
                backend._cached_reader.close()
            server.shutdown()
            server.server_close()

    def test_download_dir_endpoint_updates_state(self):
        import requests
        from unittest.mock import patch
        from manga_studio.web_server import start_server

        with tempfile.TemporaryDirectory() as tmp:
            fake_settings = Path(tmp) / "settings.json"
            chosen = Path(tmp) / "MinhaBiblioteca"
            chosen.mkdir()
            with patch("manga_studio.config.SETTINGS_FILE", fake_settings), patch(
                "manga_studio.web_server.save_download_dir",
                side_effect=lambda p: save_download_dir(p, settings_file=fake_settings),
            ):
                server, _, port = start_server(port=0)
                base = f"http://127.0.0.1:{port}"
                try:
                    r = requests.post(f"{base}/api/settings/download-dir", json={"path": str(chosen)}, timeout=5)
                    self.assertEqual(r.status_code, 200)
                    st = requests.get(f"{base}/api/state", timeout=5).json()
                    self.assertEqual(st["download_dir"], str(chosen))
                    self.assertEqual(load_download_dir(settings_file=fake_settings), chosen)
                finally:
                    server.shutdown()
                    server.server_close()

    def test_pick_best_cover_hit_prefers_original_title(self):
        from manga_studio.web_server import _pick_best_cover_hit

        hits = [
            {"id": "parody-1", "title": "Sono Bisque Doll wa Koi wo Suru - H o Suru", "is_original": False, "cover_url": "https://ex/p.jpg"},
            {"id": "orig-1", "title": "Sono Bisque Doll wa Koi o Suru", "is_original": True, "cover_url": "https://ex/o.jpg"},
        ]
        best = _pick_best_cover_hit("Sono Bisque Doll wa Koi wo Suru", hits)
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "orig-1")

    def test_reader_prefs_endpoint_and_validation(self):
        import requests
        from unittest.mock import patch
        from manga_studio.config import load_reader_prefs, save_reader_prefs
        from manga_studio.web_server import start_server

        with tempfile.TemporaryDirectory() as tmp:
            fake_settings = Path(tmp) / "settings.json"
            with patch("manga_studio.web_server.load_reader_prefs", side_effect=lambda: load_reader_prefs(fake_settings)), patch(
                "manga_studio.web_server.save_reader_prefs",
                side_effect=lambda u: save_reader_prefs(u, settings_file=fake_settings),
            ):
                server, _, port = start_server(port=0)
                base = f"http://127.0.0.1:{port}"
                try:
                    resp = requests.post(
                        f"{base}/api/settings/reader",
                        json={"mode": "webtoon", "fit_mode": "65", "zoom": 1.3},
                        timeout=5,
                    )
                    self.assertEqual(resp.status_code, 200)
                    st = requests.get(f"{base}/api/state", timeout=5).json()
                    self.assertEqual(st["reader_prefs"], {"mode": "webtoon", "fit_mode": "65", "zoom": 1.3})

                    # Invalid values should be clamped or ignored safely
                    bad = requests.post(
                        f"{base}/api/settings/reader",
                        json={"mode": "invalid", "fit_mode": "nope", "zoom": 99},
                        timeout=5,
                    ).json()
                    self.assertEqual(bad["reader_prefs"]["mode"], "webtoon")
                    self.assertEqual(bad["reader_prefs"]["fit_mode"], "65")
                    self.assertEqual(bad["reader_prefs"]["zoom"], 3.5)
                finally:
                    server.shutdown()
                    server.server_close()

    def test_compare_pair_and_custom_cover_endpoints(self):
        import requests
        from manga_studio.web_server import start_server

        server, _, port = start_server(port=0)
        base = f"http://127.0.0.1:{port}"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp) / "Obra Teste"
                orig = work / "Capitulo 001 (PT-BR)"
                hd = work / "Capitulo 001 (PT-BR) [HD-Upscaled]"
                solo = work / "Capitulo 002 (PT-BR)"
                _make_dummy_image(orig / "001.jpg")
                _make_dummy_image(orig / "002.jpg")
                _make_dummy_image(hd / "001.jpg")
                _make_dummy_image(solo / "001.jpg")
                _make_dummy_image(work / "cover.png", color=(10, 20, 30))
                custom_img = Path(tmp) / "custom.png"
                _make_dummy_image(custom_img, color=(200, 50, 50))

                p1 = requests.get(f"{base}/api/reader/compare-pair", params={"path": str(orig), "index": 1}, timeout=5).json()
                self.assertTrue(p1["found"])
                self.assertEqual(Path(p1["hd_path"]), hd)
                self.assertEqual(p1["orig_index"], 1)
                self.assertEqual(p1["hd_index"], 0)

                p2 = requests.get(f"{base}/api/reader/compare-pair", params={"path": str(hd), "index": 0}, timeout=5).json()
                self.assertTrue(p2["found"])
                self.assertEqual(Path(p2["orig_path"]), orig)

                p3 = requests.get(f"{base}/api/reader/compare-pair", params={"path": str(solo), "index": 0}, timeout=5).json()
                self.assertFalse(p3["found"])

                cov_res = requests.post(
                    f"{base}/api/library/set-cover",
                    json={"work_path": str(work), "image_path": str(custom_img)},
                    timeout=5,
                )
                self.assertEqual(cov_res.status_code, 200)
                self.assertFalse((work / "cover.png").exists())
                self.assertTrue((work / "cover.jpg").is_file())
        finally:
            server.shutdown()
            server.server_close()

    def test_favorites_download_new_and_single_instance_lock(self):
        import json
        import requests
        from unittest.mock import patch
        from manga_studio.web_server import _probe_active_instance, launch_web_app, start_server

        with tempfile.TemporaryDirectory() as tmp:
            fav_file = Path(tmp) / "favorites.json"
            fav_file.write_text(
                json.dumps({
                    "id-1": {
                        "title": "Obra Fav",
                        "last_known_chapter": "10",
                        "prev_known_chapter": "10",
                        "source": "mangadex",
                        "cover_url": "",
                        "has_new": False,
                    }
                }),
                encoding="utf-8",
            )
            fake_chaps = [
                {"id": "c10", "chapter": "10"},
                {"id": "c11", "chapter": "11"},
                {"id": "c12", "chapter": "12"},
            ]
            lock_file = Path(tmp) / "web_server.lock.json"

            def _load_f():
                return json.loads(fav_file.read_text(encoding="utf-8"))

            def _save_f(d):
                fav_file.write_text(json.dumps(d), encoding="utf-8")

            with patch("manga_studio.web_server._load_favorites", side_effect=_load_f), patch(
                "manga_studio.web_server._save_favorites", side_effect=_save_f
            ), patch(
                "manga_studio.providers.mangadex.MangaDexProvider.get_chapters_smart",
                return_value=(fake_chaps, "pt-br", False),
            ), patch("manga_studio.web_server.StudioBackend.start_chapters_download") as mock_dl:
                server, _, port = start_server(port=0)
                base = f"http://127.0.0.1:{port}"
                try:
                    chk = requests.post(f"{base}/api/favorites/check", json={}, timeout=5).json()
                    self.assertEqual(len(chk["updates"]), 1)
                    self.assertTrue(chk["favorites"]["id-1"]["has_new"])
                    self.assertEqual(chk["favorites"]["id-1"]["prev_known_chapter"], "10")

                    dl = requests.post(f"{base}/api/favorites/download-new", json={"id": "id-1"}, timeout=5).json()
                    self.assertEqual(dl["count"], 2)
                    self.assertFalse(dl["favorites"]["id-1"]["has_new"])
                    self.assertEqual([c["chapter"] for c in mock_dl.call_args.kwargs["chapters"]], ["11", "12"])

                    # Verify single-instance lock reuses running server
                    lock_file.write_text(json.dumps({"pid": 99999, "port": port}), encoding="utf-8")
                    self.assertEqual(_probe_active_instance(lock_file), f"{base}/")
                    with patch("manga_studio.web_server.start_server") as mock_start, patch(
                        "manga_studio.web_server._open_app_browser_window"
                    ) as mock_open:
                        launch_web_app(lock_file=lock_file)
                        mock_start.assert_not_called()
                        mock_open.assert_called_once_with(f"{base}/")
                finally:
                    server.shutdown()
                    server.server_close()


class TestQtNativeUI(unittest.TestCase):
    def test_qt_main_window_navigation_and_reader(self):
        import os
        from unittest.mock import patch
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from manga_studio.config import load_reader_prefs, save_reader_prefs
        from manga_studio.qt_ui.main_window import MangaStudioQtWindow
        from manga_studio.qt_ui.theme import STUDIO_QSS
        from manga_studio.web_server import StudioBackend

        app = QApplication.instance() or QApplication([])
        app.setStyleSheet(STUDIO_QSS)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_settings = root / "settings.json"
            work = root / "Obra Qt"
            chap = work / "Capitulo 001 (PT-BR)"
            _make_dummy_image(work / "cover.jpg", color=(40, 120, 200))
            _make_dummy_image(chap / "001.jpg", color=(20, 30, 40))
            _make_dummy_image(chap / "002.jpg", color=(60, 70, 80))

            with patch(
                "manga_studio.qt_ui.view_reader.load_reader_prefs",
                side_effect=lambda: load_reader_prefs(fake_settings),
            ), patch(
                "manga_studio.qt_ui.view_reader.save_reader_prefs",
                side_effect=lambda u: save_reader_prefs(u, settings_file=fake_settings),
            ):
                backend = StudioBackend()
                backend.download_dir = root
                backend.reading_history = ReadingHistoryManager(history_file=root / "hist.json")
                win = MangaStudioQtWindow(backend=backend)
                try:
                    self.assertEqual(set(win._views.keys()), {"library", "catalog", "url", "upscale", "reader", "favorites"})
                    for k in ("catalog", "url", "upscale", "reader", "favorites", "library"):
                        win.navigate_to(k)
                        self.assertEqual(win.active_view_key, k)

                    # Open chapter in native Qt reader, step page, verify progress persisted & resumed
                    win.navigate_to("reader")
                    win.view_reader.open_source(str(chap), 0, resume=False)
                    self.assertEqual(win.view_reader.total_pages, 2)
                    win.view_reader.step_page(1)
                    self.assertEqual(win.view_reader.page_index, 1)

                    win.view_reader.open_source(str(chap), None, resume=True)
                    self.assertEqual(win.view_reader.page_index, 1)

                    # Verify tall pages reset vertical scrollbar to 0 when turning pages in width mode
                    from PIL import Image as _PILImage
                    import time as _t
                    for fname, sz in (("001.jpg", (800, 2400)), ("002.jpg", (800, 2600))):
                        _PILImage.new("RGB", sz, (50, 50, 50)).save(chap / fname)
                    src_obj = ReaderSource(chap)
                    self.assertEqual(src_obj.probe_page_sizes(), [(800, 2400), (800, 2600)])

                    win.resize(1000, 700)
                    win.show()
                    app.processEvents()
                    win.view_reader.fit_mode = "width"
                    win.view_reader.open_source(str(chap), 0, resume=False)
                    sb = win.view_reader.single_scroll.verticalScrollBar()
                    for _ in range(60):
                        app.processEvents()
                        if sb.maximum() > 0:
                            break
                        _t.sleep(0.02)
                    self.assertGreater(sb.maximum(), 0)
                    sb.setValue(sb.maximum())
                    self.assertGreater(sb.value(), 0)
                    win.view_reader.step_page(1)
                    for _ in range(25):
                        app.processEvents()
                        _t.sleep(0.02)
                    self.assertEqual(win.view_reader.page_index, 1)
                    self.assertEqual(sb.value(), 0)

                    # Switch modes without crashing (single -> double_rtl -> webtoon)
                    win.view_reader._cycle_mode()
                    win.view_reader._cycle_mode()
                    self.assertEqual(win.view_reader.mode, "webtoon")
                    for _ in range(25):
                        app.processEvents()
                        _t.sleep(0.02)
                    self.assertEqual(win.view_reader.webtoon_model.rowCount(), 2)
                    # Async open should populate sizes & switch chapter cleanly without blocking
                    chap2 = work / "Capitulo 002 (PT-BR)"
                    _make_dummy_image(chap2 / "001.jpg", color=(90, 90, 90))
                    chap3 = work / "Capitulo 003 (PT-BR)"
                    _make_dummy_image(chap3 / "001.jpg", color=(120, 120, 120))
                    win.view_reader.open_source_async(str(chap2), 0, resume=False)
                    for _ in range(40):
                        app.processEvents()
                        if win.view_reader.current_title == "Capitulo 002 (PT-BR)":
                            break
                        _t.sleep(0.02)
                    self.assertEqual(win.view_reader.current_title, "Capitulo 002 (PT-BR)")
                    self.assertEqual(win.view_reader.total_pages, 1)
                    self.assertEqual(win.view_reader.page_index, 0)

                    # Stepping sibling chapters in Webtoon mode reuses cached siblings & lands at page 0
                    win.view_reader._step_chapter(1)
                    for _ in range(40):
                        app.processEvents()
                        if win.view_reader.current_title == "Capitulo 003 (PT-BR)":
                            break
                        _t.sleep(0.02)
                    self.assertEqual(win.view_reader.current_title, "Capitulo 003 (PT-BR)")
                    self.assertEqual(win.view_reader.page_index, 0)
                    app.processEvents()

                    # UpscaleView recursive multi-selection discovery ignores cover.jpg & HD/temp folders
                    from manga_studio.qt_ui.view_upscale import discover_upscale_targets
                    work2 = root / "Segunda Obra"
                    _make_dummy_image(work2 / "cover.png")
                    _make_dummy_image(work2 / "Capitulo 001 (PT-BR)" / "001.jpg")
                    _make_dummy_image(work2 / "Capitulo 001 (PT-BR) [HD-Upscaled]" / "001.png")
                    _make_dummy_image(work2 / "Capitulo 002 (PT-BR)" / "001.jpg")

                    targets = discover_upscale_targets(root)
                    target_names = [(t["work"], t["name"], t["already_hd"]) for t in targets]
                    self.assertEqual(len(targets), 5)
                    self.assertNotIn("cover.jpg", str(target_names))
                    self.assertIn(("Segunda Obra", "Capitulo 001 (PT-BR)", True), target_names)
                    self.assertIn(("Segunda Obra", "Capitulo 002 (PT-BR)", False), target_names)

                    win.navigate_to("upscale")
                    win.view_upscale.set_target_path(str(root))
                    for _ in range(40):
                        app.processEvents()
                        if len(win.view_upscale._targets) == 5:
                            break
                        _t.sleep(0.02)
                    self.assertEqual(len(win.view_upscale._targets), 5)
                    win.view_upscale.filter_input.setText("Segunda Obra")
                    win.view_upscale._mark_visible("pending")
                    self.assertEqual([p.name for p in win.view_upscale._resolve_target_folders()], ["Capitulo 002 (PT-BR)"])
                    win.view_upscale._mark_visible("all")
                    self.assertEqual(len(win.view_upscale._resolve_target_folders()), 2)
                finally:
                    win.close()
                    app.processEvents()


if __name__ == "__main__":
    unittest.main()
