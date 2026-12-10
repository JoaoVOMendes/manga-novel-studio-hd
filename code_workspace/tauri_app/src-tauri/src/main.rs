#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    manga_studio_hd_lib::run()
}

#[cfg(test)]
mod tests {
    use image::{ImageFormat, RgbImage};
    use manga_studio_hd_lib::{config, library, pipeline, providers, reader};
    use serde_json::Value;
    use std::fs;
    use std::path::{Path, PathBuf};
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(tag: &str) -> PathBuf {
        let ns = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(format!("mshd_test_{tag}_{ns}"));
        let _ = fs::create_dir_all(&dir);
        dir
    }

    fn write_dummy_img(path: &Path, w: u32, h: u32) {
        if let Some(p) = path.parent() {
            let _ = fs::create_dir_all(p);
        }
        let img = RgbImage::from_fn(w, h, |x, y| image::Rgb([(x % 255) as u8, (y % 255) as u8, 120]));
        let _ = img.save_with_format(path, ImageFormat::Jpeg);
    }

    #[test]
    fn test_config_helpers_and_natural_sort() {
        assert_eq!(config::clean_filename("Test: Obra / \"HD\"*?"), "Test Obra HD");
        assert_eq!(config::clean_filename("///"), "Manga");
        assert_eq!(config::pad_chapter_label("5", 3), "005");
        assert_eq!(config::pad_chapter_label("12.5", 3), "012.5");
        let mut names = vec!["10.jpg", "2.jpg", "1.jpg", "100.jpg"];
        names.sort_by(|a, b| config::natural_cmp(a, b));
        assert_eq!(names, vec!["1.jpg", "2.jpg", "10.jpg", "100.jpg"]);
    }

    #[test]
    fn test_library_discover_upscale_targets_and_organizer() {
        let root = make_temp_dir("upscale");
        let w1 = root.join("Obra Alfa");
        write_dummy_img(&w1.join("cover.jpg"), 40, 60);
        write_dummy_img(&w1.join("Capitulo 001 (PT-BR)").join("001.jpg"), 80, 120);
        write_dummy_img(&w1.join("Capitulo 001 (PT-BR) [HD-Upscaled]").join("001.png"), 160, 240);
        write_dummy_img(&w1.join("Capitulo 2 (PT-BR)").join("001.jpg"), 80, 120);

        let targets = library::discover_upscale_targets(&root);
        assert_eq!(targets.len(), 2);
        assert_eq!(targets[0].name, "Capitulo 001 (PT-BR)");
        assert!(targets[0].already_hd);
        assert_eq!(targets[1].name, "Capitulo 2 (PT-BR)");
        assert!(!targets[1].already_hd);

        let works = library::scan_library(&root);
        assert_eq!(works.len(), 1);
        assert_eq!(works[0].chapters_count, 3);

        let actions = library::plan_organization(&root, true, false, false, false, false);
        assert!(actions.iter().any(|a| a.kind == "rename" && a.target.ends_with("Capitulo 002 (PT-BR)")));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_cbz_pdf_export_and_reader_compare() {
        let root = make_temp_dir("reader");
        let chap = root.join("Obra Beta").join("Capitulo 001 (PT-BR)");
        let hd = root.join("Obra Beta").join("Capitulo 001 (PT-BR) [HD-Upscaled]");
        write_dummy_img(&chap.join("001.jpg"), 60, 90);
        write_dummy_img(&chap.join("002.jpg"), 60, 90);
        write_dummy_img(&hd.join("001.png"), 120, 180);

        let (_, title, total) = reader::count_source_pages(&chap).unwrap();
        assert_eq!(title, "Capitulo 001 (PT-BR)");
        assert_eq!(total, 2);

        let (bytes, mime) = reader::read_page_bytes(&chap, 0).unwrap();
        assert!(!bytes.is_empty());
        assert_eq!(mime, "image/jpeg");

        let pair = reader::resolve_compare_pair(&chap, 1);
        assert!(pair.found);
        assert_eq!(pair.orig_index, 0);
        assert_eq!(pair.hd_index, 0);

        let cbz = pipeline::export_to_cbz(&chap, false).unwrap();
        assert!(cbz.is_file());
        let (_, _, cbz_pages) = reader::count_source_pages(&cbz).unwrap();
        assert_eq!(cbz_pages, 2);

        let pdf = pipeline::export_to_pdf(&chap).unwrap();
        assert!(pdf.is_file());
        assert!(fs::read(&pdf).unwrap().starts_with(b"%PDF-1.4"));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn test_detect_source_from_url() {
        assert_eq!(providers::detect_source_from_url("https://mangalivre.blog/manga/x/"), Some("mangalivre"));
        assert_eq!(providers::detect_source_from_url("https://mangalivre.to/manga/x/"), Some("mangalivre_to"));
        assert_eq!(providers::detect_source_from_url("https://arthurscan.xyz/manga/x/"), Some("arthurscan"));
        assert_eq!(providers::detect_source_from_url("https://manhastro.net/manga/123"), Some("manhastro"));
        assert_eq!(providers::detect_source_from_url("https://weebcentral.com/series/01ABC/Berserk"), Some("weebcentral"));
        assert_eq!(providers::detect_source_from_url("https://mangapill.com/manga/1/berserk"), Some("mangapill"));
        assert_eq!(providers::detect_source_from_url("https://mangakatana.com/manga/berserk.1087"), Some("mangakatana"));
        assert_eq!(providers::detect_source_from_url("https://example.com/manga/1"), None);
    }

    #[test]
    fn test_clean_json_and_parse_manhastro() {
        let raw = "\u{feff})]}',_{\"success\":true,\"data\":[{\"manga_id\":10684,\"titulo\":\"Damn Reincarnation\",\"titulo_brasil\":\"Reencarnacao\",\"descricao\":\"Desc\",\"imagem\":\"capa.manhastro.net/a.png\",\"status\":\"on-going\"}]}";
        let cleaned = providers::clean_json_response(raw);
        let val: Value = serde_json::from_str(cleaned).expect("valid json");
        let list = providers::parse_manhastro_list(&val, 10);
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].id, "10684");
        assert_eq!(list[0].title, "Reencarnacao");
        assert_eq!(list[0].cover_url, "https://capa.manhastro.net/a.png");
        assert_eq!(list[0].status, "Em andamento");
        assert_eq!(list[0].source, "manhastro");
    }

    #[test]
    fn test_parse_madara_cards_ignores_feed_and_handles_both_layouts() {
        let html = r#"
        <a href="https://mangalivre.to/manga/feed/">RSS</a>
        <div class="row c-tabs-item__content">
          <div class="tab-thumb"><a href="https://mangalivre.to/manga/solo-leveling-ragnarok/" title="Solo Leveling: Ragnarok"><img data-src="https://mangalivre.to/cover.webp"/></a></div>
        </div>
        <div class="search-lists">
          <div class="manga__item">
            <div class="post-title"><h2><a href="https://mangalivre.to/manga/legend-of-immortals/">Legend of Immortals</a></h2></div>
            <div class="manga-excerpt"><p>Sinopse de teste.</p></div>
          </div>
        </div>
        <div class="page-item-detail manga">
          <div class="item-thumb"><a href="https://mangalivre.to/manga/greatest-estate/" title="Greatest Estate"><img src="https://mangalivre.to/ge.webp"/></a></div>
        </div>"#;
        let search_list = providers::parse_madara_cards(html, providers::MADARA_MANGALIVRE_TO, 10, true);
        assert_eq!(search_list.len(), 2);
        assert_eq!(search_list[0].title, "Solo Leveling: Ragnarok");
        assert_eq!(search_list[0].cover_url, "https://mangalivre.to/cover.webp");
        assert_eq!(search_list[1].title, "Legend of Immortals");
        assert_eq!(search_list[1].desc, "Sinopse de teste.");

        let pop_list = providers::parse_madara_cards(html, providers::MADARA_MANGALIVRE_TO, 10, false);
        assert_eq!(pop_list.len(), 3);
        assert_eq!(pop_list[2].id, "https://mangalivre.to/manga/greatest-estate/");
    }

    #[test]
    fn test_parse_weebcentral_articles() {
        let html = r#"
        <article class="bg-base-300 flex gap-4 p-4">
          <a href="https://weebcentral.com/series/01J76XY7EF75DJNQCV04HTPDZK/Berserk">
            <img src="https://temp.compsci88.com/cover/fallback/01J76XY7EF75DJNQCV04HTPDZK.jpg" alt="Berserk cover"/>
            <div class="text-ellipsis truncate">Berserk</div>
          </a>
        </article>"#;
        let list = providers::parse_weebcentral_articles(html, 10);
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].title, "Berserk");
        assert_eq!(list[0].source, "weebcentral");
        assert!(list[0].cover_url.contains("compsci88"));
    }

    #[test]
    fn test_parse_mangapill_cards() {
        let html = r#"
        <div class="grid">
          <div>
            <a href="/manga/1/berserk"><img data-src="https://cdn.readdetectiveconan.com/file/mangapill/i/1.jpeg" alt="Berserk"/></a>
            <a href="/manga/1/berserk"><div class="font-black">Berserk</div></a>
          </div>
        </div>"#;
        let list = providers::parse_mangapill_cards(html, 10);
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].id, "https://mangapill.com/manga/1/berserk");
        assert_eq!(list[0].title, "Berserk");
        assert_eq!(list[0].source, "mangapill");
    }

    #[test]
    fn test_parse_mangakatana_list_and_pages() {
        let html = r#"
        <div class="item"><label>Genre filter</label></div>
        <div id="book_list">
          <div class="item">
            <div class="wrap_img"><img src="https://mangakatana.com/cover/1.jpg"/></div>
            <div class="title"><a href="https://mangakatana.com/manga/berserk.1087">Berserk</a></div>
            <div class="status">Ongoing</div>
          </div>
        </div>"#;
        let list = providers::parse_mangakatana_list(html, 10);
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].title, "Berserk");
        assert_eq!(list[0].status, "Ongoing");

        let ch_html = r#"<script>var thzq=['https://i1.mangakatana.com/token/a/0.jpg','https://i1.mangakatana.com/token/a/1.jpg'];</script>"#;
        let pages = providers::extract_mangakatana_pages(ch_html);
        assert_eq!(pages.len(), 2);
        assert_eq!(pages[0], "https://i1.mangakatana.com/token/a/0.jpg");
    }

    #[test]
    fn test_interleave_work_lists() {
        let mk = |src: &str, id: &str| providers::CatalogWorkDto {
            id: id.into(),
            title: format!("{src}-{id}"),
            desc: String::new(),
            status: "Online".into(),
            year: "-".into(),
            rating: src.to_uppercase(),
            cover_url: String::new(),
            work_type: "Original".into(),
            is_original: true,
            source: src.into(),
        };
        let lists = vec![
            vec![mk("ml", "1"), mk("ml", "2"), mk("ml", "3")],
            vec![mk("mh", "a"), mk("mh", "a"), mk("mh", "b")],
        ];
        let merged = providers::interleave_work_lists(lists, 2, 10);
        let ids: Vec<String> = merged.into_iter().map(|w| format!("{}:{}", w.source, w.id)).collect();
        assert_eq!(ids, vec!["ml:1", "mh:a", "ml:2"]);
    }

    #[tokio::test]
    #[ignore]
    async fn live_multi_ptbr_smoke() {
        let client = providers::http_client();
        let ratings = providers::map_content_ratings("Todas Faixas");
        let (works, failed) = providers::provider_search_multi(&client, "all_ptbr", "solo", &ratings)
            .await
            .expect("multi pt-br search should succeed");
        let sources: std::collections::HashSet<&str> = works.iter().map(|w| w.source.as_str()).collect();
        println!("[MULTI PT-BR] total={} | sources={:?} | failed={:?}", works.len(), sources, failed);
        assert!(works.len() >= 10, "expected >= 10 merged works, got {}", works.len());
        assert!(sources.len() >= 3, "expected >= 3 PT-BR sources, got {:?}", sources);
    }

    #[tokio::test]
    #[ignore]
    async fn live_all_providers_smoke() {
        let client = providers::http_client();
        let ratings = providers::map_content_ratings("Todas Faixas");
        let cases = [
            ("mangadex", "the forbidden lust of a frigid girl", "pt-br"),
            ("mangalivre", "solo", "pt-br"),
            ("manhastro", "solo", "pt-br"),
            ("mangalivre_to", "solo", "pt-br"),
            ("arthurscan", "immortals", "pt-br"),
            ("weebcentral", "berserk", "en"),
            ("mangapill", "berserk", "en"),
            ("mangakatana", "berserk", "en"),
        ];
        for (src, q, lang) in cases {
            let works = providers::provider_search(&client, src, q, &ratings)
                .await
                .unwrap_or_else(|e| panic!("{src} search failed: {e}"));
            assert!(!works.is_empty(), "{src} returned 0 works for '{q}'");
            let pop = providers::provider_popular(&client, src, &ratings, "popular")
                .await
                .unwrap_or_else(|e| panic!("{src} popular failed: {e}"));
            assert!(!pop.is_empty(), "{src} returned 0 popular works");
            let mut pages = Vec::new();
            let mut used_lang = String::new();
            let mut chaps_count = 0usize;
            for w in works.iter().take(3) {
                let (chaps, ul, _) = providers::provider_chapters(&client, src, &w.id, lang)
                    .await
                    .unwrap_or_else(|e| panic!("{src} chapters failed for {}: {e}", w.id));
                if chaps.is_empty() {
                    continue;
                }
                used_lang = ul;
                chaps_count = chaps.len();
                for ch in chaps.iter().filter(|c| c.external_url.is_empty()).take(3) {
                    pages = providers::provider_pages(&client, src, &ch.id)
                        .await
                        .unwrap_or_else(|e| panic!("{src} pages failed for {}: {e}", ch.id));
                    if !pages.is_empty() {
                        break;
                    }
                }
                if !pages.is_empty() {
                    break;
                }
            }
            assert!(chaps_count > 0, "{src} returned 0 chapters for '{q}'");
            assert!(!pages.is_empty(), "{src} returned 0 hosted pages for '{q}'");
            println!(
                "[OK] {src:14} | works={:2} | pop={:2} | chaps={chaps_count:3} ({used_lang}) | pages={:2} | sample={}",
                works.len(),
                pop.len(),
                pages.len(),
                pages[0]
            );
        }

        // Verify ArthurScan returns 0 results on non-matching query (no sidebar leakage)
        let empty_as = providers::provider_search(&client, "arthurscan", "forbiden lust", &ratings)
            .await
            .expect("arthurscan zero-match search should succeed");
        assert!(empty_as.is_empty(), "arthurscan leaked sidebar items on zero-match");

        // Verify MangaDex distinguishes hosted vs external chapters on Forbidden Lust
        let (md_chaps, _, _) = providers::provider_chapters(
            &client,
            "mangadex",
            "8a9d2ae3-e896-4308-8c65-21e5e037cbef",
            "en",
        )
        .await
        .expect("mangadex external check failed");
        let hosted_n = md_chaps.iter().filter(|c| c.external_url.is_empty()).count();
        let ext_n = md_chaps.iter().filter(|c| !c.external_url.is_empty()).count();
        println!("[MD EXTERNAL CHECK] total={} | hosted={hosted_n} | external={ext_n}", md_chaps.len());
        assert!(hosted_n >= 3, "expected >= 3 hosted chapters, got {hosted_n}");
        assert!(ext_n >= 30, "expected >= 30 external chapters, got {ext_n}");
    }
}
