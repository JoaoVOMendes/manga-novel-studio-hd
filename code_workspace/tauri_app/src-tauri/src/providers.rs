use regex::Regex;
use reqwest::header::{HeaderMap, HeaderValue, ACCEPT, REFERER, USER_AGENT};
use reqwest::Client;
use scraper::{Html, Selector};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::config::{clean_filename, cover_cache_dir, pad_chapter_label};
use crate::library::{find_work_cover, iter_image_files};

pub const BROWSER_UA: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CatalogWorkDto {
    pub id: String,
    pub title: String,
    pub desc: String,
    pub status: String,
    pub year: String,
    pub rating: String,
    pub cover_url: String,
    pub work_type: String,
    pub is_original: bool,
    pub source: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CatalogChapterDto {
    pub chapter: String,
    pub id: String,
    pub volume: String,
    pub lang: String,
    #[serde(default)]
    pub local: bool,
    #[serde(default)]
    pub external_url: String,
}

pub fn http_client() -> Client {
    Client::builder()
        .user_agent("MangaStudioApp/3.2")
        .connect_timeout(Duration::from_secs(10))
        .timeout(Duration::from_secs(25))
        .build()
        .unwrap_or_else(|_| Client::new())
}

pub fn browser_headers(referer: &str) -> HeaderMap {
    let mut h = HeaderMap::new();
    h.insert(USER_AGENT, HeaderValue::from_static(BROWSER_UA));
    h.insert(
        ACCEPT,
        HeaderValue::from_static("text/html,application/xhtml+xml,application/json,*/*"),
    );
    if let Ok(v) = HeaderValue::from_str(referer) {
        h.insert(REFERER, v);
    }
    h
}

pub fn sanitize_url(raw: &str) -> String {
    let trimmed = raw.trim();
    let http_count = trimmed.matches("http://").count() + trimmed.matches("https://").count();
    if http_count > 1 {
        if let Some(pos) = trimmed[1..].find("http") {
            let candidate = &trimmed[..pos + 1];
            if candidate.starts_with("http://") || candidate.starts_with("https://") {
                return candidate.trim().to_string();
            }
        }
    }
    trimmed.to_string()
}

pub fn is_mangalivre_url(url: &str) -> bool {
    sanitize_url(url).to_lowercase().contains("mangalivre.blog")
}

pub fn detect_source_from_url(url: &str) -> Option<&'static str> {
    let lower = sanitize_url(url).to_lowercase();
    if lower.contains("mangalivre.blog") {
        Some("mangalivre")
    } else if lower.contains("mangalivre.to") {
        Some("mangalivre_to")
    } else if lower.contains("arthurscan.xyz") {
        Some("arthurscan")
    } else if lower.contains("manhastro.net") || lower.contains("manhastro.com") {
        Some("manhastro")
    } else if lower.contains("weebcentral.com") {
        Some("weebcentral")
    } else if lower.contains("mangapill.com") {
        Some("mangapill")
    } else if lower.contains("mangakatana.com") {
        Some("mangakatana")
    } else {
        None
    }
}

pub fn provider_referer(source: &str, url: &str) -> Option<&'static str> {
    let lower = url.to_lowercase();
    match source {
        "mangalivre" => Some("https://mangalivre.blog/"),
        "mangalivre_to" => Some("https://mangalivre.to/"),
        "arthurscan" => Some("https://arthurscan.xyz/"),
        "manhastro" => Some("https://manhastro.net/"),
        "weebcentral" => Some("https://weebcentral.com/"),
        "mangapill" => Some("https://mangapill.com/"),
        "mangakatana" => Some("https://mangakatana.com/"),
        _ => {
            if lower.contains("mangalivre.blog")
                || lower.contains("slimeread")
                || lower.contains("c5wx58dnej")
            {
                Some("https://mangalivre.blog/")
            } else if lower.contains("mangalivre.to") {
                Some("https://mangalivre.to/")
            } else if lower.contains("arthurscan.xyz") {
                Some("https://arthurscan.xyz/")
            } else if lower.contains("manhastro.net") || lower.contains("manhastro.com") {
                Some("https://manhastro.net/")
            } else if lower.contains("weebcentral.com")
                || lower.contains("compsci88.com")
                || lower.contains("planeptune.us")
            {
                Some("https://weebcentral.com/")
            } else if lower.contains("mangapill.com") || lower.contains("readdetectiveconan.com") {
                Some("https://mangapill.com/")
            } else if lower.contains("mangakatana.com") {
                Some("https://mangakatana.com/")
            } else {
                None
            }
        }
    }
}

fn sort_chapters_asc(chaps: &mut Vec<CatalogChapterDto>) {
    chaps.sort_by(|a, b| {
        let fa = a.chapter.parse::<f64>();
        let fb = b.chapter.parse::<f64>();
        match (fa, fb) {
            (Ok(x), Ok(y)) => x.total_cmp(&y),
            _ => a.chapter.cmp(&b.chapter),
        }
    });
}

fn extract_first_number(text: &str) -> String {
    let re = Regex::new(r"(\d+(?:[._-]\d+)?)").unwrap();
    if let Some(c) = re.captures(text) {
        return c[1].replace('_', ".").replace('-', ".");
    }
    "1".into()
}

fn truncate_desc(raw: &str) -> String {
    let cleaned = raw.replace(['\r', '\n'], " ");
    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        return "Sem sinopse.".to_string();
    }
    if trimmed.chars().count() > 160 {
        let short: String = trimmed.chars().take(160).collect();
        format!("{short}...")
    } else {
        trimmed.to_string()
    }
}

fn slug_to_title(url: &str) -> String {
    let slug = url
        .trim_end_matches('/')
        .split('/')
        .last()
        .unwrap_or("Manga");
    let clean = slug.split('?').next().unwrap_or(slug).replace(['-', '_'], " ");
    if clean.trim().is_empty() {
        "Manga".to_string()
    } else {
        clean.trim().to_string()
    }
}

fn detect_image_mime(url: &str, bytes: &[u8]) -> &'static str {
    let lower = url.split('?').next().unwrap_or(url).to_lowercase();
    if lower.ends_with(".webp") {
        return "image/webp";
    }
    if lower.ends_with(".png") {
        return "image/png";
    }
    if lower.ends_with(".avif") {
        return "image/avif";
    }
    if lower.ends_with(".gif") {
        return "image/gif";
    }
    if bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
        "image/png"
    } else if bytes.len() >= 12 && &bytes[0..4] == b"RIFF" && &bytes[8..12] == b"WEBP" {
        "image/webp"
    } else if bytes.starts_with(b"GIF8") {
        "image/gif"
    } else if bytes.len() >= 12 && &bytes[4..12] == b"ftypavif" {
        "image/avif"
    } else {
        "image/jpeg"
    }
}

fn resolve_url(base: &str, href: &str) -> String {
    let h = href.trim();
    if h.starts_with("http://") || h.starts_with("https://") {
        h.to_string()
    } else if h.starts_with("//") {
        format!("https:{h}")
    } else if h.starts_with('/') {
        format!("{}{}", base.trim_end_matches('/'), h)
    } else {
        format!("{}/{}", base.trim_end_matches('/'), h)
    }
}

// ==================== MANGADEX ====================

fn classify_work_origin(m: &Value, title: &str) -> (String, bool) {
    let attrs = &m["attributes"];
    let mut format_tags = HashSet::new();
    if let Some(tags) = attrs["tags"].as_array() {
        for t in tags {
            if t["attributes"]["group"].as_str() == Some("format") {
                if let Some(name) = t["attributes"]["name"]["en"].as_str() {
                    format_tags.insert(name);
                }
            }
        }
    }
    let mut manga_rels = HashSet::new();
    if let Some(rels) = m["relationships"].as_array() {
        for r in rels {
            if r["type"].as_str() == Some("manga") {
                if let Some(rel) = r["related"].as_str() {
                    manga_rels.insert(rel);
                }
            }
        }
    }
    if format_tags.contains("Doujinshi")
        || manga_rels.contains("based_on")
        || title.to_lowercase().contains("(doujinshi)")
    {
        return ("Doujinshi".into(), false);
    }
    if format_tags.contains("Official Colored")
        || format_tags.contains("Fan Colored")
        || manga_rels.contains("monochrome")
    {
        return ("Colorida".into(), false);
    }
    if manga_rels.contains("main_story") || format_tags.contains("Anthology") {
        return ("Spin-off".into(), false);
    }
    if format_tags.contains("Oneshot")
        && !["colored", "spin_off", "side_story", "doujinshi"]
            .iter()
            .any(|k| manga_rels.contains(k))
    {
        return ("Oneshot".into(), false);
    }
    ("Original".into(), true)
}

fn pick_lang_value(obj: &Value) -> String {
    for k in ["pt-br", "en", "ja-ro"] {
        if let Some(s) = obj[k].as_str() {
            if !s.trim().is_empty() {
                return s.to_string();
            }
        }
    }
    if let Some(map) = obj.as_object() {
        if let Some((_, v)) = map.iter().next() {
            if let Some(s) = v.as_str() {
                return s.to_string();
            }
        }
    }
    String::new()
}

fn parse_mangadex_list(data: &Value) -> Vec<CatalogWorkDto> {
    let mut out = Vec::new();
    let Some(arr) = data["data"].as_array() else {
        return out;
    };
    for m in arr {
        let Some(id) = m["id"].as_str() else { continue };
        let attrs = &m["attributes"];
        let title = {
            let t = pick_lang_value(&attrs["title"]);
            if t.is_empty() { "Sem Título".to_string() } else { t }
        };
        let desc = truncate_desc(&pick_lang_value(&attrs["description"]));

        let mut cover_url = String::new();
        if let Some(rels) = m["relationships"].as_array() {
            for r in rels {
                if r["type"].as_str() == Some("cover_art") {
                    if let Some(fname) = r["attributes"]["fileName"].as_str() {
                        cover_url = format!("https://uploads.mangadex.org/covers/{id}/{fname}.256.jpg");
                        break;
                    }
                }
            }
        }
        let year = attrs["year"]
            .as_i64()
            .map(|y| y.to_string())
            .unwrap_or_else(|| "N/A".to_string());
        let status = attrs["status"].as_str().unwrap_or("N/A");
        let rating = attrs["contentRating"].as_str().unwrap_or("geral").to_uppercase();
        let (work_type, is_original) = classify_work_origin(m, &title);
        out.push(CatalogWorkDto {
            id: id.to_string(),
            title,
            desc,
            status: status.to_string(),
            year,
            rating,
            cover_url,
            work_type,
            is_original,
            source: "mangadex".into(),
        });
    }
    out
}

pub fn map_content_ratings(rating_filter: &str) -> Vec<&'static str> {
    match rating_filter {
        "Safe" => vec!["safe"],
        "Suggestive" => vec!["safe", "suggestive"],
        "Erotica" => vec!["safe", "suggestive", "erotica"],
        _ => vec!["safe", "suggestive", "erotica", "pornographic"],
    }
}

pub async fn mangadex_search(client: &Client, query: &str, ratings: &[&str]) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let mut params: Vec<(&str, String)> = vec![
        ("title", query.trim().to_string()),
        ("limit", "25".to_string()),
        ("order[relevance]", "desc".to_string()),
        ("includes[]", "cover_art".to_string()),
    ];
    for r in ratings {
        params.push(("contentRating[]", (*r).to_string()));
    }
    let resp = client.get("https://api.mangadex.org/manga").query(&params).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("A API do MangaDex retornou erro {}.", resp.status());
    }
    let json: Value = resp.json().await?;
    let mut results = parse_mangadex_list(&json);
    results.sort_by_key(|w| if w.is_original { 0 } else { 1 });
    Ok(results)
}

pub async fn mangadex_popular(client: &Client, ratings: &[&str], mode: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let order_key = if mode == "recent" {
        "order[latestUploadedChapter]"
    } else {
        "order[followedCount]"
    };
    let mut params: Vec<(&str, String)> = vec![
        ("limit", "20".to_string()),
        (order_key, "desc".to_string()),
        ("hasAvailableChapters", "true".to_string()),
        ("includes[]", "cover_art".to_string()),
    ];
    for r in ratings {
        params.push(("contentRating[]", (*r).to_string()));
    }
    let resp = client.get("https://api.mangadex.org/manga").query(&params).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("A API do MangaDex retornou erro {}.", resp.status());
    }
    let json: Value = resp.json().await?;
    Ok(parse_mangadex_list(&json))
}

async fn fetch_md_feed(
    client: &Client,
    manga_id: &str,
    lang: Option<&str>,
) -> Option<Vec<CatalogChapterDto>> {
    let url = format!("https://api.mangadex.org/manga/{manga_id}/feed");
    let mut by_num: std::collections::HashMap<String, (bool, CatalogChapterDto)> =
        std::collections::HashMap::new();
    let mut offset: usize = 0;

    loop {
        let mut params: Vec<(&str, String)> = vec![
            ("limit", "500".into()),
            ("offset", offset.to_string()),
            ("order[chapter]", "asc".into()),
            ("contentRating[]", "safe".into()),
            ("contentRating[]", "suggestive".into()),
            ("contentRating[]", "erotica".into()),
            ("contentRating[]", "pornographic".into()),
        ];
        if let Some(l) = lang {
            params.push(("translatedLanguage[]", l.to_string()));
        }

        let mut page_json: Option<Value> = None;
        for attempt in 0..3 {
            if let Ok(resp) = client.get(&url).query(&params).send().await {
                if resp.status().is_success() {
                    if let Ok(j) = resp.json::<Value>().await {
                        page_json = Some(j);
                        break;
                    }
                }
            }
            if attempt < 2 {
                tokio::time::sleep(Duration::from_millis(450)).await;
            }
        }

        let j = page_json?;
        let Some(arr) = j["data"].as_array() else {
            break;
        };
        if arr.is_empty() {
            break;
        }
        for ch in arr {
            let id = ch["id"].as_str().unwrap_or("").trim().to_string();
            if id.is_empty() {
                continue;
            }
            let attrs = &ch["attributes"];
            let ch_num = attrs["chapter"]
                .as_str()
                .map(|s| s.trim())
                .filter(|s| !s.is_empty())
                .unwrap_or("0")
                .to_string();
            let vol = attrs["volume"]
                .as_str()
                .map(|s| s.trim())
                .filter(|s| !s.is_empty())
                .unwrap_or("none")
                .to_string();
            let ch_lang = attrs["translatedLanguage"]
                .as_str()
                .unwrap_or(lang.unwrap_or("outro"))
                .to_string();
            let pages = attrs["pages"].as_u64().unwrap_or(0);
            let ext_raw = attrs["externalUrl"]
                .as_str()
                .map(|s| s.trim().to_string())
                .unwrap_or_default();
            let is_hosted = pages > 0 && ext_raw.is_empty();
            let external_url = if is_hosted {
                String::new()
            } else if !ext_raw.is_empty() {
                ext_raw
            } else {
                "external".to_string()
            };

            let dto = CatalogChapterDto {
                chapter: ch_num.clone(),
                id,
                volume: vol,
                lang: ch_lang,
                local: false,
                external_url,
            };
            match by_num.get(&ch_num) {
                Some((already_hosted, _)) if *already_hosted || !is_hosted => {}
                _ => {
                    by_num.insert(ch_num, (is_hosted, dto));
                }
            }
        }

        let total = j["total"].as_u64().unwrap_or(0) as usize;
        offset += 500;
        if offset >= total || offset >= 2000 {
            break;
        }
    }

    if by_num.is_empty() {
        return None;
    }
    let mut list: Vec<CatalogChapterDto> = by_num.into_values().map(|(_, d)| d).collect();
    sort_chapters_asc(&mut list);
    Some(list)
}

pub async fn mangadex_chapters(
    client: &Client,
    manga_id: &str,
    primary_lang: &str,
) -> anyhow::Result<(Vec<CatalogChapterDto>, String, bool)> {
    let mut used_lang = primary_lang.to_string();
    let mut is_fallback = false;
    let list = if let Some(v) = fetch_md_feed(client, manga_id, Some(primary_lang)).await {
        v
    } else if primary_lang != "en" {
        if let Some(v) = fetch_md_feed(client, manga_id, Some("en")).await {
            used_lang = "en".into();
            is_fallback = true;
            v
        } else if let Some(v) = fetch_md_feed(client, manga_id, None).await {
            used_lang = "outro".into();
            is_fallback = true;
            v
        } else {
            return Ok((Vec::new(), used_lang, false));
        }
    } else if let Some(v) = fetch_md_feed(client, manga_id, None).await {
        used_lang = "outro".into();
        is_fallback = true;
        v
    } else {
        return Ok((Vec::new(), used_lang, false));
    };

    Ok((list, used_lang, is_fallback))
}

pub async fn mangadex_pages(client: &Client, chapter_id: &str) -> anyhow::Result<Vec<String>> {
    let url = format!("https://api.mangadex.org/at-home/server/{chapter_id}");
    for attempt in 0..3 {
        let resp = client.get(&url).send().await;
        match resp {
            Ok(r) if r.status().is_success() => {
                let data: Value = r.json().await?;
                let base = data["baseUrl"].as_str().unwrap_or("");
                let hash = data["chapter"]["hash"].as_str().unwrap_or("");
                let mut urls = Vec::new();
                if let Some(pages) = data["chapter"]["data"].as_array() {
                    for p in pages {
                        if let Some(name) = p.as_str() {
                            urls.push(format!("{base}/data/{hash}/{name}"));
                        }
                    }
                }
                return Ok(urls);
            }
            Ok(r) if r.status().as_u16() == 429 => {
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
            Ok(r) => {
                if attempt == 2 {
                    anyhow::bail!("Erro HTTP {} ao obter páginas no MangaDex.", r.status());
                }
                tokio::time::sleep(Duration::from_millis(1200)).await;
            }
            Err(e) => {
                if attempt == 2 {
                    anyhow::bail!("Falha ao obter páginas no MangaDex: {e}");
                }
                tokio::time::sleep(Duration::from_millis(1200)).await;
            }
        }
    }
    anyhow::bail!("Tempo esgotado no MangaDex.")
}

// ==================== MANGALIVRE.BLOG ====================

fn ml_headers() -> HeaderMap {
    let mut h = HeaderMap::new();
    h.insert(REFERER, HeaderValue::from_static("https://mangalivre.blog/"));
    h
}

fn extract_ml_chap_num(url: &str) -> String {
    let clean = sanitize_url(url).trim_end_matches('/').to_string();
    let re = Regex::new(r"(?i)-capitulo-(\d+(?:-\d+)?)$").unwrap();
    if let Some(c) = re.captures(&clean) {
        return c[1].replace('-', ".");
    }
    let re2 = Regex::new(r"(\d+(?:[.-]\d+)?)$").unwrap();
    if let Some(c) = re2.captures(&clean) {
        return c[1].replace('-', ".");
    }
    "1".into()
}

fn parse_ml_cards(html_text: &str, limit: usize) -> Vec<CatalogWorkDto> {
    let doc = Html::parse_document(html_text);
    let a_sel = Selector::parse("a[href]").unwrap();
    let title_sel = Selector::parse("h2, h3, h4").unwrap();
    let img_sel = Selector::parse("img").unwrap();
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for a in doc.select(&a_sel) {
        let Some(href) = a.value().attr("href") else { continue };
        let href = href.trim();
        if !href.contains("/manga/") || href.trim_end_matches('/') == "https://mangalivre.blog/manga" {
            continue;
        }
        if !seen.insert(href.to_string()) {
            continue;
        }
        let m_title = a
            .select(&title_sel)
            .filter_map(|t| {
                let txt = t.text().collect::<Vec<_>>().join(" ").trim().to_string();
                if txt.is_empty() { None } else { Some(txt) }
            })
            .next()
            .unwrap_or_else(|| slug_to_title(href));
        let cover_url = a
            .select(&img_sel)
            .next()
            .and_then(|im| im.value().attr("data-src").or_else(|| im.value().attr("src")))
            .unwrap_or("")
            .to_string();
        out.push(CatalogWorkDto {
            id: href.to_string(),
            title: m_title,
            desc: "Obra disponível em PT-BR no MangaLivre.".into(),
            status: "Online".into(),
            year: "-".into(),
            rating: "MANGALIVRE".into(),
            cover_url,
            work_type: "Original".into(),
            is_original: true,
            source: "mangalivre".into(),
        });
        if out.len() >= limit {
            break;
        }
    }
    out
}

pub async fn mangalivre_search(client: &Client, query: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let cleaned = sanitize_url(query);
    if is_mangalivre_url(&cleaned) && cleaned.contains("/manga/") {
        let (title, chaps, cov) = mangalivre_parse_page(client, &cleaned).await?;
        return Ok(vec![CatalogWorkDto {
            id: cleaned,
            title,
            desc: format!("{} capítulos disponíveis em PT-BR no MangaLivre.", chaps.len()),
            status: "Online".into(),
            year: "-".into(),
            rating: "MANGALIVRE".into(),
            cover_url: cov,
            work_type: "Original".into(),
            is_original: true,
            source: "mangalivre".into(),
        }]);
    }
    let url = format!("https://mangalivre.blog/?s={}", urlencoding::encode(&cleaned));
    let resp = client.get(&url).headers(ml_headers()).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaLivre retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_ml_cards(&body, 30))
}

pub async fn mangalivre_popular(client: &Client) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let resp = client.get("https://mangalivre.blog/").headers(ml_headers()).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaLivre retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_ml_cards(&body, 20))
}

pub async fn mangalivre_parse_page(
    client: &Client,
    manga_url: &str,
) -> anyhow::Result<(String, Vec<CatalogChapterDto>, String)> {
    let clean_url = sanitize_url(manga_url);
    let resp = client.get(&clean_url).headers(ml_headers()).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaLivre retornou HTTP {} ao abrir obra.", resp.status());
    }
    let body = resp.text().await?;
    let doc = Html::parse_document(&body);
    let t_sel = Selector::parse("title").unwrap();
    let raw_title = doc
        .select(&t_sel)
        .next()
        .map(|t| t.text().collect::<Vec<_>>().join(" "))
        .unwrap_or_default();
    let re_strip = Regex::new(r"(?i)\s*[-|]\s*MangaLivre.*$").unwrap();
    let mut m_title = re_strip.replace(&raw_title, "").trim().to_string();
    if m_title.is_empty() || m_title.eq_ignore_ascii_case("mangalivre") {
        m_title = slug_to_title(&clean_url);
    }

    let img_sel = Selector::parse("img").unwrap();
    let mut cover_url = String::new();
    for im in doc.select(&img_sel) {
        let src = im.value().attr("data-src").or_else(|| im.value().attr("src")).unwrap_or("");
        if src.to_lowercase().contains("cover") {
            cover_url = src.to_string();
            break;
        }
    }

    let a_sel = Selector::parse("a[href]").unwrap();
    let mut seen = HashSet::new();
    let mut chaps = Vec::new();
    for a in doc.select(&a_sel) {
        let Some(href) = a.value().attr("href") else { continue };
        let href = href.trim();
        if !href.contains("/capitulo/") {
            continue;
        }
        let norm = format!("{}/", href.trim_end_matches('/'));
        if !seen.insert(norm.clone()) {
            continue;
        }
        chaps.push(CatalogChapterDto {
            chapter: extract_ml_chap_num(&norm),
            id: norm,
            volume: "none".into(),
            lang: "pt-br".into(),
            local: false,
            external_url: String::new(),
        });
    }
    sort_chapters_asc(&mut chaps);
    Ok((m_title, chaps, cover_url))
}

pub async fn mangalivre_pages(client: &Client, chap_url: &str) -> anyhow::Result<Vec<String>> {
    let clean_url = sanitize_url(chap_url);
    let resp = client.get(&clean_url).headers(ml_headers()).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaLivre retornou HTTP {} ao obter páginas.", resp.status());
    }
    let body = resp.text().await?;
    let doc = Html::parse_document(&body);
    let sel = Selector::parse("img.chapter-image").unwrap();
    let mut out = Vec::new();
    for im in doc.select(&sel) {
        if let Some(src) = im.value().attr("data-src").or_else(|| im.value().attr("src")) {
            let s = src.trim().to_string();
            if !s.is_empty() && !out.contains(&s) {
                out.push(s);
            }
        }
    }
    Ok(out)
}

// ==================== MANHASTRO (API JSON PT-BR) ====================

pub fn clean_json_response(raw: &str) -> &str {
    let mut s = raw.trim_start_matches('\u{feff}').trim();
    if let Some(rest) = s.strip_prefix(")]}'") {
        s = rest.trim_start();
    }
    s = s.trim_start_matches(|c| c == ',' || c == '_');
    s.trim()
}

fn extract_manhastro_id(raw: &str) -> String {
    let cleaned = sanitize_url(raw);
    let trimmed = cleaned.trim_end_matches('/');
    if trimmed.chars().all(|c| c.is_ascii_digit()) && !trimmed.is_empty() {
        return trimmed.to_string();
    }
    let re = Regex::new(r"(\d+)$").unwrap();
    if let Some(c) = re.captures(trimmed) {
        return c[1].to_string();
    }
    trimmed.to_string()
}

pub fn parse_manhastro_list(val: &Value, limit: usize) -> Vec<CatalogWorkDto> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let Some(arr) = val["data"].as_array() else {
        return out;
    };
    for m in arr {
        let mid = match m["manga_id"].as_i64() {
            Some(n) => n.to_string(),
            None => match m["manga_id"].as_str() {
                Some(s) if !s.trim().is_empty() => s.trim().to_string(),
                _ => continue,
            },
        };
        if !seen.insert(mid.clone()) {
            continue;
        }
        let title_br = m["titulo_brasil"].as_str().unwrap_or("").trim();
        let title_orig = m["titulo"].as_str().unwrap_or("").trim();
        let title = if !title_br.is_empty() {
            title_br.to_string()
        } else if !title_orig.is_empty() {
            title_orig.to_string()
        } else {
            format!("Manhastro #{mid}")
        };

        let desc_br = m["descricao_brasil"].as_str().unwrap_or("").trim();
        let desc_orig = m["descricao"].as_str().unwrap_or("").trim();
        let desc = truncate_desc(if !desc_br.is_empty() { desc_br } else { desc_orig });

        let raw_img = m["imagem"].as_str().unwrap_or("").trim();
        let cover_url = if raw_img.is_empty() {
            String::new()
        } else if raw_img.starts_with("http://") || raw_img.starts_with("https://") {
            raw_img.to_string()
        } else {
            format!("https://{}", raw_img.trim_start_matches('/'))
        };

        let status = match m["status"].as_str().unwrap_or("") {
            "on-going" => "Em andamento",
            "end" => "Completo",
            _ => "Online",
        };

        out.push(CatalogWorkDto {
            id: mid,
            title,
            desc,
            status: status.to_string(),
            year: "-".into(),
            rating: "MANHASTRO".into(),
            cover_url,
            work_type: "Original".into(),
            is_original: true,
            source: "manhastro".into(),
        });
        if out.len() >= limit {
            break;
        }
    }
    out
}

pub async fn manhastro_search(client: &Client, query: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let cleaned = sanitize_url(query);
    let url = if detect_source_from_url(&cleaned) == Some("manhastro") && cleaned.contains("/manga/") {
        let mid = extract_manhastro_id(&cleaned);
        format!("https://api2.manhastro.net/dados?manga_id={mid}")
    } else {
        format!(
            "https://api2.manhastro.net/dados?page=1&nome={}&sort=views&order=desc",
            urlencoding::encode(&cleaned)
        )
    };
    let resp = client.get(&url).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("Manhastro retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    let val: Value = serde_json::from_str(clean_json_response(&body))?;
    Ok(parse_manhastro_list(&val, 30))
}

pub async fn manhastro_popular(client: &Client, mode: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let url = if mode == "recent" {
        "https://api2.manhastro.net/lancamentos"
    } else {
        "https://api2.manhastro.net/rank/diario"
    };
    let resp = client.get(url).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("Manhastro retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    let val: Value = serde_json::from_str(clean_json_response(&body))?;
    Ok(parse_manhastro_list(&val, 30))
}

pub async fn manhastro_chapters(client: &Client, manga_id: &str) -> anyhow::Result<Vec<CatalogChapterDto>> {
    let mid = extract_manhastro_id(manga_id);
    let url = format!("https://api2.manhastro.net/dados/{mid}");
    let resp = client.get(&url).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("Manhastro retornou HTTP {} ao listar capítulos.", resp.status());
    }
    let body = resp.text().await?;
    let val: Value = serde_json::from_str(clean_json_response(&body))?;
    let mut chaps = Vec::new();
    let mut seen = HashSet::new();
    if let Some(arr) = val["data"].as_array() {
        for c in arr {
            let cid = match c["capitulo_id"].as_i64() {
                Some(n) => n.to_string(),
                None => c["capitulo_id"].as_str().unwrap_or("").trim().to_string(),
            };
            if cid.is_empty() || !seen.insert(cid.clone()) {
                continue;
            }
            let cname = c["capitulo_nome"].as_str().unwrap_or("");
            chaps.push(CatalogChapterDto {
                chapter: extract_first_number(cname),
                id: cid,
                volume: "none".into(),
                lang: "pt-br".into(),
                local: false,
                external_url: String::new(),
            });
        }
    }
    sort_chapters_asc(&mut chaps);
    Ok(chaps)
}

pub async fn manhastro_pages(client: &Client, chapter_id: &str) -> anyhow::Result<Vec<String>> {
    let cid = extract_manhastro_id(chapter_id);
    let url = format!("https://api2.manhastro.net/paginas/{cid}");
    let resp = client.get(&url).send().await?;
    if !resp.status().is_success() {
        anyhow::bail!("Manhastro retornou HTTP {} ao obter páginas.", resp.status());
    }
    let body = resp.text().await?;
    let val: Value = serde_json::from_str(clean_json_response(&body))?;
    let ch = &val["data"]["chapter"];
    let base = ch["baseUrl"].as_str().unwrap_or("").trim_end_matches('/');
    let hash = ch["hash"].as_str().unwrap_or("").trim_matches('/');
    let mut out = Vec::new();
    if !base.is_empty() {
        if let Some(pages) = ch["data"].as_array() {
            for p in pages {
                if let Some(fname) = p.as_str() {
                    let f = fname.trim_start_matches('/');
                    let u = if hash.is_empty() {
                        format!("{base}/{f}")
                    } else {
                        format!("{base}/{hash}/{f}")
                    };
                    if !out.contains(&u) {
                        out.push(u);
                    }
                }
            }
        }
    }
    Ok(out)
}

async fn manhastro_work_meta(client: &Client, manga_id: &str) -> Option<CatalogWorkDto> {
    let mid = extract_manhastro_id(manga_id);
    let url = format!("https://api2.manhastro.net/dados?manga_id={mid}");
    let resp = client.get(&url).send().await.ok()?;
    if !resp.status().is_success() {
        return None;
    }
    let body = resp.text().await.ok()?;
    let val: Value = serde_json::from_str(clean_json_response(&body)).ok()?;
    parse_manhastro_list(&val, 1).into_iter().next()
}

// ==================== GENERIC WORDPRESS MADARA CONNECTOR ====================

#[derive(Clone, Copy)]
pub struct MadaraSite {
    id: &'static str,
    label: &'static str,
    base_url: &'static str,
    lang: &'static str,
}

pub const MADARA_MANGALIVRE_TO: MadaraSite = MadaraSite {
    id: "mangalivre_to",
    label: "MANGALIVRE.TO",
    base_url: "https://mangalivre.to",
    lang: "pt-br",
};

const MADARA_ARTHURSCAN: MadaraSite = MadaraSite {
    id: "arthurscan",
    label: "ARTHURSCAN",
    base_url: "https://arthurscan.xyz",
    lang: "pt-br",
};

fn madara_site_by_id(id: &str) -> Option<MadaraSite> {
    match id {
        "mangalivre_to" => Some(MADARA_MANGALIVRE_TO),
        "arthurscan" => Some(MADARA_ARTHURSCAN),
        _ => None,
    }
}

fn is_valid_madara_manga_href(href: &str, base_url: &str) -> bool {
    let lower = href.trim().to_lowercase();
    if !lower.contains("/manga/") {
        return false;
    }
    if lower.contains("/manga/feed")
        || lower.contains("/manga/?")
        || lower.contains("/manga/page/")
        || lower.contains("wp-json")
    {
        return false;
    }
    let base_manga = format!("{}/manga", base_url.trim_end_matches('/'));
    if lower.trim_end_matches('/') == base_manga {
        return false;
    }
    // Exclude direct chapter links when scanning work cards
    if let Some(idx) = lower.find("/manga/") {
        let rest = lower[idx + 7..].trim_end_matches('/');
        if rest.is_empty() || rest.contains('/') {
            return false;
        }
    }
    true
}

fn extract_img_src(el: scraper::ElementRef<'_>) -> String {
    for attr in ["data-src", "data-lazy-src", "data-lzl-src", "data-cfsrc", "src"] {
        if let Some(v) = el.value().attr(attr) {
            let trimmed = v.trim();
            if !trimmed.is_empty() && !trimmed.starts_with("data:") {
                return trimmed.to_string();
            }
        }
    }
    if let Some(srcset) = el.value().attr("srcset") {
        if let Some(first) = srcset.split(',').next() {
            if let Some(u) = first.split_whitespace().next() {
                if !u.is_empty() && !u.starts_with("data:") {
                    return u.to_string();
                }
            }
        }
    }
    String::new()
}

pub fn parse_madara_cards(
    html_text: &str,
    site: MadaraSite,
    limit: usize,
    is_search: bool,
) -> Vec<CatalogWorkDto> {
    let doc = Html::parse_document(html_text);
    let card_sel = if is_search {
        Selector::parse(".c-tabs-item__content, .search-lists .manga__item").unwrap()
    } else {
        Selector::parse(".page-item-detail, .c-tabs-item__content, .manga__item").unwrap()
    };
    let a_sel = Selector::parse("a[href]").unwrap();
    let title_sel = Selector::parse(
        ".post-title h2 a, .post-title h3 a, .post-title h4 a, h2 a, h3 a, h4 a, .post-title a",
    )
    .unwrap();
    let excerpt_sel = Selector::parse(".manga-excerpt p, .summary__content p").unwrap();
    let img_sel = Selector::parse("img").unwrap();

    let mut seen = HashSet::new();
    let mut out = Vec::new();

    for card in doc.select(&card_sel) {
        let Some(link_el) = card
            .select(&a_sel)
            .find(|a| a.value().attr("href").map(|h| is_valid_madara_manga_href(h, site.base_url)).unwrap_or(false))
        else {
            continue;
        };
        let href = resolve_url(site.base_url, link_el.value().attr("href").unwrap_or(""));
        let norm = format!("{}/", href.trim_end_matches('/'));
        if !seen.insert(norm.clone()) {
            continue;
        }

        let title = card
            .select(&title_sel)
            .filter_map(|t| {
                let txt = t.text().collect::<Vec<_>>().join(" ").trim().to_string();
                if txt.is_empty() { None } else { Some(txt) }
            })
            .next()
            .or_else(|| {
                link_el
                    .value()
                    .attr("title")
                    .map(|s| s.trim().to_string())
                    .filter(|s| !s.is_empty())
            })
            .unwrap_or_else(|| slug_to_title(&norm));

        let desc = card
            .select(&excerpt_sel)
            .filter_map(|p| {
                let txt = p.text().collect::<Vec<_>>().join(" ").trim().to_string();
                if txt.is_empty() { None } else { Some(truncate_desc(&txt)) }
            })
            .next()
            .unwrap_or_else(|| format!("Obra disponível em PT-BR em {}.", site.label));

        let cover_url = card
            .select(&img_sel)
            .next()
            .map(extract_img_src)
            .unwrap_or_default();

        out.push(CatalogWorkDto {
            id: norm,
            title,
            desc,
            status: "Online".into(),
            year: "-".into(),
            rating: site.label.into(),
            cover_url,
            work_type: "Original".into(),
            is_original: true,
            source: site.id.into(),
        });
        if out.len() >= limit {
            break;
        }
    }

    if out.is_empty() && !is_search {
        for a in doc.select(&a_sel) {
            let Some(raw_href) = a.value().attr("href") else { continue };
            if !is_valid_madara_manga_href(raw_href, site.base_url) {
                continue;
            }
            let norm = format!("{}/", resolve_url(site.base_url, raw_href).trim_end_matches('/'));
            if !seen.insert(norm.clone()) {
                continue;
            }
            let title = a
                .value()
                .attr("title")
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| {
                    let txt = a.text().collect::<Vec<_>>().join(" ").trim().to_string();
                    if txt.is_empty() { slug_to_title(&norm) } else { txt }
                });
            let cover_url = a.select(&img_sel).next().map(extract_img_src).unwrap_or_default();
            out.push(CatalogWorkDto {
                id: norm,
                title,
                desc: format!("Obra disponível em PT-BR em {}.", site.label),
                status: "Online".into(),
                year: "-".into(),
                rating: site.label.into(),
                cover_url,
                work_type: "Original".into(),
                is_original: true,
                source: site.id.into(),
            });
            if out.len() >= limit {
                break;
            }
        }
    }
    out
}

async fn madara_search(client: &Client, site: MadaraSite, query: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let cleaned = sanitize_url(query);
    if detect_source_from_url(&cleaned) == Some(site.id) && cleaned.contains("/manga/") {
        let (title, chaps, cov) = madara_parse_page(client, site, &cleaned).await?;
        return Ok(vec![CatalogWorkDto {
            id: cleaned,
            title,
            desc: format!("{} capítulos disponíveis em PT-BR ({}).", chaps.len(), site.label),
            status: "Online".into(),
            year: "-".into(),
            rating: site.label.into(),
            cover_url: cov,
            work_type: "Original".into(),
            is_original: true,
            source: site.id.into(),
        }]);
    }
    let url = format!("{}/?s={}&post_type=wp-manga", site.base_url, urlencoding::encode(&cleaned));
    let resp = client
        .get(&url)
        .headers(browser_headers(site.base_url))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("{} retornou HTTP {}.", site.label, resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_madara_cards(&body, site, 30, true))
}

async fn madara_popular(client: &Client, site: MadaraSite, mode: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let order = if mode == "recent" { "latest" } else { "views" };
    let url = format!("{}/manga/?m_orderby={order}", site.base_url);
    let resp = client
        .get(&url)
        .headers(browser_headers(site.base_url))
        .send()
        .await?;
    if resp.status().is_success() {
        let body = resp.text().await?;
        let cards = parse_madara_cards(&body, site, 20, false);
        if !cards.is_empty() {
            return Ok(cards);
        }
    }
    let fallback = client
        .get(format!("{}/", site.base_url))
        .headers(browser_headers(site.base_url))
        .send()
        .await?;
    if !fallback.status().is_success() {
        anyhow::bail!("{} retornou HTTP {}.", site.label, fallback.status());
    }
    let body = fallback.text().await?;
    Ok(parse_madara_cards(&body, site, 20, false))
}

fn parse_madara_chapters_html(html_text: &str, site: MadaraSite) -> Vec<CatalogChapterDto> {
    let doc = Html::parse_document(html_text);
    let sel = Selector::parse("li.wp-manga-chapter a[href]").unwrap();
    let mut seen = HashSet::new();
    let mut chaps = Vec::new();
    for a in doc.select(&sel) {
        let Some(raw_href) = a.value().attr("href") else { continue };
        let href = resolve_url(site.base_url, raw_href);
        if href.trim().is_empty() || href == "#" {
            continue;
        }
        let norm = format!("{}/", href.trim_end_matches('/'));
        if !seen.insert(norm.clone()) {
            continue;
        }
        let txt = a.text().collect::<Vec<_>>().join(" ").trim().to_string();
        let ch_num = if !txt.is_empty() {
            extract_first_number(&txt)
        } else {
            extract_ml_chap_num(&norm)
        };
        chaps.push(CatalogChapterDto {
            chapter: ch_num,
            id: norm,
            volume: "none".into(),
            lang: site.lang.into(),
            local: false,
            external_url: String::new(),
        });
    }
    sort_chapters_asc(&mut chaps);
    chaps
}

async fn madara_parse_page(
    client: &Client,
    site: MadaraSite,
    manga_url: &str,
) -> anyhow::Result<(String, Vec<CatalogChapterDto>, String)> {
    let clean_url = format!("{}/", sanitize_url(manga_url).trim_end_matches('/'));
    let resp = client
        .get(&clean_url)
        .headers(browser_headers(site.base_url))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("{} retornou HTTP {} ao abrir obra.", site.label, resp.status());
    }
    let body = resp.text().await?;
    let (title, cover_url, mut chaps) = {
        let doc = Html::parse_document(&body);
        let h1_sel = Selector::parse(".post-title h1, h1").unwrap();
        let t_sel = Selector::parse("title").unwrap();
        let title = doc
            .select(&h1_sel)
            .filter_map(|e| {
                let s = e.text().collect::<Vec<_>>().join(" ").trim().to_string();
                if s.is_empty() { None } else { Some(s) }
            })
            .next()
            .or_else(|| {
                doc.select(&t_sel).next().map(|t| {
                    let raw = t.text().collect::<Vec<_>>().join(" ");
                    raw.split(" - ").next().unwrap_or(&raw).trim().to_string()
                })
            })
            .unwrap_or_else(|| slug_to_title(&clean_url));

        let cov_sel = Selector::parse(".summary_image img").unwrap();
        let cover_url = doc
            .select(&cov_sel)
            .next()
            .map(extract_img_src)
            .unwrap_or_default();

        let chaps = parse_madara_chapters_html(&body, site);
        (title, cover_url, chaps)
    };

    if chaps.is_empty() {
        let ajax_url = format!("{clean_url}ajax/chapters/");
        let mut hdrs = browser_headers(&clean_url);
        hdrs.insert("X-Requested-With", HeaderValue::from_static("XMLHttpRequest"));
        if let Ok(aj_resp) = client.post(&ajax_url).headers(hdrs).send().await {
            if aj_resp.status().is_success() {
                if let Ok(aj_body) = aj_resp.text().await {
                    chaps = parse_madara_chapters_html(&aj_body, site);
                }
            }
        }
    }

    Ok((title, chaps, cover_url))
}

fn collect_unique_img_urls(doc: &Html, primary: &str, fallback: &str) -> Vec<String> {
    let mut out = Vec::new();
    for sel_str in [primary, fallback] {
        let sel = Selector::parse(sel_str).unwrap();
        for im in doc.select(&sel) {
            let s = extract_img_src(im);
            if (s.starts_with("http://") || s.starts_with("https://")) && !out.contains(&s) {
                out.push(s);
            }
        }
        if !out.is_empty() {
            break;
        }
    }
    out
}

async fn madara_pages(client: &Client, site: MadaraSite, chap_url: &str) -> anyhow::Result<Vec<String>> {
    let clean_url = sanitize_url(chap_url);
    let resp = client
        .get(&clean_url)
        .headers(browser_headers(site.base_url))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("{} retornou HTTP {} ao obter páginas.", site.label, resp.status());
    }
    let body = resp.text().await?;
    let doc = Html::parse_document(&body);
    Ok(collect_unique_img_urls(&doc, "img.wp-manga-chapter-img", ".reading-content img"))
}

// ==================== WEEBCENTRAL (EN HD) ====================

fn extract_weebcentral_series_id(url: &str) -> Option<String> {
    let re = Regex::new(r"/series/([A-Za-z0-9]+)").unwrap();
    re.captures(url).map(|c| c[1].to_string())
}

pub fn parse_weebcentral_articles(html_text: &str, limit: usize) -> Vec<CatalogWorkDto> {
    let doc = Html::parse_document(html_text);
    let art_sel = Selector::parse("article.bg-base-300").unwrap();
    let a_sel = Selector::parse("a[href*=\"/series/\"]").unwrap();
    let title_sel = Selector::parse(".text-ellipsis.truncate").unwrap();
    let img_sel = Selector::parse("img").unwrap();
    let mut seen = HashSet::new();
    let mut out = Vec::new();

    for art in doc.select(&art_sel) {
        let Some(link) = art.select(&a_sel).next() else { continue };
        let Some(raw_href) = link.value().attr("href") else { continue };
        let href = resolve_url("https://weebcentral.com", raw_href);
        let dedup_key = extract_weebcentral_series_id(&href).unwrap_or_else(|| href.clone());
        if !seen.insert(dedup_key) {
            continue;
        }
        let img = art.select(&img_sel).next();
        let cover_url = img.map(extract_img_src).unwrap_or_default();
        let title = art
            .select(&title_sel)
            .filter_map(|t| {
                let txt = t.text().collect::<Vec<_>>().join(" ").trim().to_string();
                if txt.is_empty() { None } else { Some(txt) }
            })
            .next()
            .or_else(|| {
                img.and_then(|im| im.value().attr("alt"))
                    .map(|s| s.trim_end_matches(" cover").trim().to_string())
                    .filter(|s| !s.is_empty())
            })
            .unwrap_or_else(|| slug_to_title(&href));

        out.push(CatalogWorkDto {
            id: href,
            title,
            desc: "Scans HD em inglês no WeebCentral.".into(),
            status: "Online".into(),
            year: "-".into(),
            rating: "WEEBCENTRAL".into(),
            cover_url,
            work_type: "Original".into(),
            is_original: true,
            source: "weebcentral".into(),
        });
        if out.len() >= limit {
            break;
        }
    }
    out
}

pub async fn weebcentral_search(client: &Client, query: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let cleaned = sanitize_url(query);
    if detect_source_from_url(&cleaned) == Some("weebcentral") && cleaned.contains("/series/") {
        let (title, chaps, cov) = weebcentral_parse_page(client, &cleaned).await?;
        return Ok(vec![CatalogWorkDto {
            id: cleaned,
            title,
            desc: format!("{} capítulos em alta qualidade no WeebCentral.", chaps.len()),
            status: "Online".into(),
            year: "-".into(),
            rating: "WEEBCENTRAL".into(),
            cover_url: cov,
            work_type: "Original".into(),
            is_original: true,
            source: "weebcentral".into(),
        }]);
    }
    let url = format!(
        "https://weebcentral.com/search/data?text={}&display_mode=Full%20Display&limit=25",
        urlencoding::encode(&cleaned)
    );
    let resp = client
        .get(&url)
        .headers(browser_headers("https://weebcentral.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("WeebCentral retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_weebcentral_articles(&body, 25))
}

pub async fn weebcentral_popular(client: &Client, mode: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let sort = if mode == "recent" {
        "Latest%20Updates"
    } else {
        "Popularity"
    };
    let url = format!(
        "https://weebcentral.com/search/data?sort={sort}&order=Descending&display_mode=Full%20Display&limit=20"
    );
    let resp = client
        .get(&url)
        .headers(browser_headers("https://weebcentral.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("WeebCentral retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_weebcentral_articles(&body, 20))
}

pub async fn weebcentral_chapters(client: &Client, series_url: &str) -> anyhow::Result<Vec<CatalogChapterDto>> {
    let clean = sanitize_url(series_url);
    let sid = extract_weebcentral_series_id(&clean)
        .ok_or_else(|| anyhow::anyhow!("ID de série inválido para WeebCentral."))?;
    let url = format!("https://weebcentral.com/series/{sid}/full-chapter-list");
    let resp = client
        .get(&url)
        .headers(browser_headers("https://weebcentral.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("WeebCentral retornou HTTP {} ao listar capítulos.", resp.status());
    }
    let body = resp.text().await?;
    let doc = Html::parse_document(&body);
    let a_sel = Selector::parse("a[href*=\"/chapters/\"]").unwrap();
    let label_sel = Selector::parse("span.grow > span").unwrap();
    let mut seen = HashSet::new();
    let mut chaps = Vec::new();
    for a in doc.select(&a_sel) {
        let Some(raw_href) = a.value().attr("href") else { continue };
        let href = resolve_url("https://weebcentral.com", raw_href);
        if !seen.insert(href.clone()) {
            continue;
        }
        let label = a
            .select(&label_sel)
            .next()
            .map(|s| s.text().collect::<Vec<_>>().join(" "))
            .unwrap_or_else(|| a.text().collect::<Vec<_>>().join(" "));
        chaps.push(CatalogChapterDto {
            chapter: extract_first_number(&label),
            id: href,
            volume: "none".into(),
            lang: "en".into(),
            local: false,
            external_url: String::new(),
        });
    }
    sort_chapters_asc(&mut chaps);
    Ok(chaps)
}

pub async fn weebcentral_parse_page(
    client: &Client,
    series_url: &str,
) -> anyhow::Result<(String, Vec<CatalogChapterDto>, String)> {
    let clean = sanitize_url(series_url);
    let resp = client
        .get(&clean)
        .headers(browser_headers("https://weebcentral.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("WeebCentral retornou HTTP {} ao abrir obra.", resp.status());
    }
    let body = resp.text().await?;
    let (title, cover_url) = {
        let doc = Html::parse_document(&body);
        let h1_sel = Selector::parse("h1").unwrap();
        let title = doc
            .select(&h1_sel)
            .next()
            .map(|h| h.text().collect::<Vec<_>>().join(" ").trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| slug_to_title(&clean));
        let cov_sel = Selector::parse("img[alt*=\"cover\"], section img").unwrap();
        let cover_url = doc
            .select(&cov_sel)
            .next()
            .map(extract_img_src)
            .unwrap_or_default();
        (title, cover_url)
    };
    let chaps = weebcentral_chapters(client, &clean).await?;
    Ok((title, chaps, cover_url))
}

pub async fn weebcentral_pages(client: &Client, chap_url: &str) -> anyhow::Result<Vec<String>> {
    let clean = sanitize_url(chap_url).trim_end_matches('/').to_string();
    let url = format!("{clean}/images?is_prev=False&current_page=1&reading_style=long_strip");
    let resp = client
        .get(&url)
        .headers(browser_headers("https://weebcentral.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("WeebCentral retornou HTTP {} ao obter páginas.", resp.status());
    }
    let body = resp.text().await?;
    let doc = Html::parse_document(&body);
    let sel = Selector::parse("img[src]").unwrap();
    let mut out = Vec::new();
    for im in doc.select(&sel) {
        if let Some(src) = im.value().attr("src") {
            let s = src.trim().to_string();
            if (s.starts_with("http://") || s.starts_with("https://"))
                && !s.contains("/static/")
                && !out.contains(&s)
            {
                out.push(s);
            }
        }
    }
    Ok(out)
}

// ==================== MANGAPILL (EN) ====================

pub fn parse_mangapill_cards(html_text: &str, limit: usize) -> Vec<CatalogWorkDto> {
    let doc = Html::parse_document(html_text);
    let card_sel = Selector::parse("div.grid > div").unwrap();
    let a_manga_sel = Selector::parse("a[href^=\"/manga/\"]").unwrap();
    let title_sel = Selector::parse(".font-black, .font-bold").unwrap();
    let img_sel = Selector::parse("img").unwrap();
    let mut seen = HashSet::new();
    let mut out = Vec::new();

    for card in doc.select(&card_sel) {
        let Some(link) = card.select(&a_manga_sel).next() else { continue };
        let Some(raw_href) = link.value().attr("href") else { continue };
        let href = resolve_url("https://mangapill.com", raw_href);
        if !seen.insert(href.clone()) {
            continue;
        }
        let img = card.select(&img_sel).next();
        let cover_url = img.map(extract_img_src).unwrap_or_default();
        let title = card
            .select(&title_sel)
            .filter_map(|t| {
                let txt = t.text().collect::<Vec<_>>().join(" ").trim().to_string();
                if txt.is_empty() { None } else { Some(txt) }
            })
            .next()
            .or_else(|| {
                img.and_then(|im| im.value().attr("alt"))
                    .map(|s| s.trim().to_string())
                    .filter(|s| !s.is_empty())
            })
            .unwrap_or_else(|| slug_to_title(&href));

        out.push(CatalogWorkDto {
            id: href,
            title,
            desc: "Acervo rápido em inglês no MangaPill.".into(),
            status: "Online".into(),
            year: "-".into(),
            rating: "MANGAPILL".into(),
            cover_url,
            work_type: "Original".into(),
            is_original: true,
            source: "mangapill".into(),
        });
        if out.len() >= limit {
            break;
        }
    }

    if out.is_empty() {
        for a in doc.select(&a_manga_sel) {
            let Some(raw_href) = a.value().attr("href") else { continue };
            let href = resolve_url("https://mangapill.com", raw_href);
            if !seen.insert(href.clone()) {
                continue;
            }
            let title = a
                .select(&title_sel)
                .next()
                .map(|t| t.text().collect::<Vec<_>>().join(" ").trim().to_string())
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| {
                    let t = a.text().collect::<Vec<_>>().join(" ").trim().to_string();
                    if t.is_empty() { slug_to_title(&href) } else { t }
                });
            let cover_url = a.select(&img_sel).next().map(extract_img_src).unwrap_or_default();
            out.push(CatalogWorkDto {
                id: href,
                title,
                desc: "Acervo rápido em inglês no MangaPill.".into(),
                status: "Online".into(),
                year: "-".into(),
                rating: "MANGAPILL".into(),
                cover_url,
                work_type: "Original".into(),
                is_original: true,
                source: "mangapill".into(),
            });
            if out.len() >= limit {
                break;
            }
        }
    }
    out
}

pub async fn mangapill_search(client: &Client, query: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let cleaned = sanitize_url(query);
    if detect_source_from_url(&cleaned) == Some("mangapill") && cleaned.contains("/manga/") {
        let (title, chaps, cov) = mangapill_parse_page(client, &cleaned).await?;
        return Ok(vec![CatalogWorkDto {
            id: cleaned,
            title,
            desc: format!("{} capítulos disponíveis no MangaPill.", chaps.len()),
            status: "Online".into(),
            year: "-".into(),
            rating: "MANGAPILL".into(),
            cover_url: cov,
            work_type: "Original".into(),
            is_original: true,
            source: "mangapill".into(),
        }]);
    }
    let url = format!("https://mangapill.com/search?q={}", urlencoding::encode(&cleaned));
    let resp = client
        .get(&url)
        .headers(browser_headers("https://mangapill.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaPill retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_mangapill_cards(&body, 30))
}

pub async fn mangapill_popular(client: &Client, mode: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let url = if mode == "recent" {
        "https://mangapill.com/chapters"
    } else {
        "https://mangapill.com/"
    };
    let resp = client
        .get(url)
        .headers(browser_headers("https://mangapill.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaPill retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_mangapill_cards(&body, 20))
}

pub async fn mangapill_parse_page(
    client: &Client,
    manga_url: &str,
) -> anyhow::Result<(String, Vec<CatalogChapterDto>, String)> {
    let clean = sanitize_url(manga_url);
    let resp = client
        .get(&clean)
        .headers(browser_headers("https://mangapill.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaPill retornou HTTP {} ao abrir obra.", resp.status());
    }
    let body = resp.text().await?;
    let doc = Html::parse_document(&body);
    let h1_sel = Selector::parse("h1").unwrap();
    let title = doc
        .select(&h1_sel)
        .next()
        .map(|h| h.text().collect::<Vec<_>>().join(" ").trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| slug_to_title(&clean));

    let img_sel = Selector::parse("img").unwrap();
    let cover_url = doc
        .select(&img_sel)
        .map(extract_img_src)
        .find(|s| s.contains("mangapill"))
        .unwrap_or_default();

    let a_sel = Selector::parse("a[href^=\"/chapters/\"]").unwrap();
    let re_ch = Regex::new(r"(?i)chapter\s+(\d+(?:\.\d+)?)").unwrap();
    let mut seen = HashSet::new();
    let mut chaps = Vec::new();
    for a in doc.select(&a_sel) {
        let Some(raw_href) = a.value().attr("href") else { continue };
        let href = resolve_url("https://mangapill.com", raw_href);
        if !seen.insert(href.clone()) {
            continue;
        }
        let txt = a.text().collect::<Vec<_>>().join(" ");
        let ch_num = re_ch
            .captures(&txt)
            .map(|c| c[1].to_string())
            .unwrap_or_else(|| extract_first_number(&href));
        chaps.push(CatalogChapterDto {
            chapter: ch_num,
            id: href,
            volume: "none".into(),
            lang: "en".into(),
            local: false,
            external_url: String::new(),
        });
    }
    sort_chapters_asc(&mut chaps);
    Ok((title, chaps, cover_url))
}

pub async fn mangapill_pages(client: &Client, chap_url: &str) -> anyhow::Result<Vec<String>> {
    let clean = sanitize_url(chap_url);
    let resp = client
        .get(&clean)
        .headers(browser_headers("https://mangapill.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaPill retornou HTTP {} ao obter páginas.", resp.status());
    }
    let body = resp.text().await?;
    let doc = Html::parse_document(&body);
    Ok(collect_unique_img_urls(&doc, "img.js-page", "picture img"))
}

// ==================== MANGAKATANA (EN) ====================

pub fn parse_mangakatana_list(html_text: &str, limit: usize) -> Vec<CatalogWorkDto> {
    let doc = Html::parse_document(html_text);
    let item_sel = Selector::parse("#book_list .item").unwrap();
    let title_sel = Selector::parse(".title a[href*=\"/manga/\"]").unwrap();
    let img_sel = Selector::parse(".wrap_img img").unwrap();
    let status_sel = Selector::parse(".status").unwrap();
    let mut seen = HashSet::new();
    let mut out = Vec::new();

    for item in doc.select(&item_sel) {
        let Some(link) = item.select(&title_sel).next() else { continue };
        let Some(raw_href) = link.value().attr("href") else { continue };
        let href = resolve_url("https://mangakatana.com", raw_href);
        if !seen.insert(href.clone()) {
            continue;
        }
        let title = {
            let t = link.text().collect::<Vec<_>>().join(" ").trim().to_string();
            if t.is_empty() { slug_to_title(&href) } else { t }
        };
        let cover_url = item.select(&img_sel).next().map(extract_img_src).unwrap_or_default();
        let status = item
            .select(&status_sel)
            .next()
            .map(|s| s.text().collect::<Vec<_>>().join(" ").trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "Online".into());

        out.push(CatalogWorkDto {
            id: href,
            title,
            desc: "Catálogo completo em inglês no MangaKatana.".into(),
            status,
            year: "-".into(),
            rating: "MANGAKATANA".into(),
            cover_url,
            work_type: "Original".into(),
            is_original: true,
            source: "mangakatana".into(),
        });
        if out.len() >= limit {
            break;
        }
    }
    out
}

fn parse_mangakatana_doc(html_text: &str, url: &str) -> (String, Vec<CatalogChapterDto>, String) {
    let doc = Html::parse_document(html_text);
    let h1_sel = Selector::parse("h1.heading, h1").unwrap();
    let title = doc
        .select(&h1_sel)
        .next()
        .map(|h| h.text().collect::<Vec<_>>().join(" ").trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| slug_to_title(url));

    let cov_sel = Selector::parse(".cover img").unwrap();
    let cover_url = doc.select(&cov_sel).next().map(extract_img_src).unwrap_or_default();

    let a_sel = Selector::parse(".chapters a[href*=\"/manga/\"]").unwrap();
    let re_ch = Regex::new(r"/c(\d+(?:\.\d+)?)").unwrap();
    let mut seen = HashSet::new();
    let mut chaps = Vec::new();
    for a in doc.select(&a_sel) {
        let Some(raw_href) = a.value().attr("href") else { continue };
        let href = resolve_url("https://mangakatana.com", raw_href);
        if !re_ch.is_match(&href) {
            continue;
        }
        if !seen.insert(href.clone()) {
            continue;
        }
        let ch_num = re_ch
            .captures(&href)
            .map(|c| c[1].to_string())
            .unwrap_or_else(|| extract_first_number(&a.text().collect::<Vec<_>>().join(" ")));
        chaps.push(CatalogChapterDto {
            chapter: ch_num,
            id: href,
            volume: "none".into(),
            lang: "en".into(),
            local: false,
            external_url: String::new(),
        });
    }
    sort_chapters_asc(&mut chaps);
    (title, chaps, cover_url)
}

pub async fn mangakatana_search(client: &Client, query: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let cleaned = sanitize_url(query);
    if detect_source_from_url(&cleaned) == Some("mangakatana") && cleaned.contains("/manga/") {
        let (title, chaps, cov) = mangakatana_parse_page(client, &cleaned).await?;
        return Ok(vec![CatalogWorkDto {
            id: cleaned,
            title,
            desc: format!("{} capítulos disponíveis no MangaKatana.", chaps.len()),
            status: "Online".into(),
            year: "-".into(),
            rating: "MANGAKATANA".into(),
            cover_url: cov,
            work_type: "Original".into(),
            is_original: true,
            source: "mangakatana".into(),
        }]);
    }
    let url = format!(
        "https://mangakatana.com/?search={}&search_by=book_name",
        urlencoding::encode(&cleaned)
    );
    let resp = client
        .get(&url)
        .headers(browser_headers("https://mangakatana.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaKatana retornou HTTP {}.", resp.status());
    }
    let final_url = resp.url().to_string();
    let body = resp.text().await?;
    if final_url.contains("/manga/") && !final_url.contains("?search=") {
        let (title, chaps, cov) = parse_mangakatana_doc(&body, &final_url);
        return Ok(vec![CatalogWorkDto {
            id: final_url,
            title,
            desc: format!("{} capítulos disponíveis no MangaKatana.", chaps.len()),
            status: "Online".into(),
            year: "-".into(),
            rating: "MANGAKATANA".into(),
            cover_url: cov,
            work_type: "Original".into(),
            is_original: true,
            source: "mangakatana".into(),
        }]);
    }
    Ok(parse_mangakatana_list(&body, 30))
}

pub async fn mangakatana_popular(client: &Client, mode: &str) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let order = if mode == "recent" { "latest" } else { "numc" };
    let url = format!("https://mangakatana.com/manga?page=1&order={order}");
    let resp = client
        .get(&url)
        .headers(browser_headers("https://mangakatana.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaKatana retornou HTTP {}.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_mangakatana_list(&body, 20))
}

pub async fn mangakatana_parse_page(
    client: &Client,
    manga_url: &str,
) -> anyhow::Result<(String, Vec<CatalogChapterDto>, String)> {
    let clean = sanitize_url(manga_url);
    let resp = client
        .get(&clean)
        .headers(browser_headers("https://mangakatana.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaKatana retornou HTTP {} ao abrir obra.", resp.status());
    }
    let body = resp.text().await?;
    Ok(parse_mangakatana_doc(&body, &clean))
}

pub fn extract_mangakatana_pages(html_text: &str) -> Vec<String> {
    let re_arr = Regex::new(r"var\s+(?:thzq|ytaw)\s*=\s*\[([^\]]+)\]").unwrap();
    let re_url = Regex::new(r#"['"](https?://[^'"]+)['"]"#).unwrap();
    let mut out = Vec::new();
    for cap in re_arr.captures_iter(html_text) {
        let inner = &cap[1];
        for ucap in re_url.captures_iter(inner) {
            let u = ucap[1].trim().to_string();
            if !out.contains(&u) {
                out.push(u);
            }
        }
        if !out.is_empty() {
            break;
        }
    }
    out
}

pub async fn mangakatana_pages(client: &Client, chap_url: &str) -> anyhow::Result<Vec<String>> {
    let clean = sanitize_url(chap_url);
    let resp = client
        .get(&clean)
        .headers(browser_headers("https://mangakatana.com/"))
        .send()
        .await?;
    if !resp.status().is_success() {
        anyhow::bail!("MangaKatana retornou HTTP {} ao obter páginas.", resp.status());
    }
    let body = resp.text().await?;
    Ok(extract_mangakatana_pages(&body))
}

// ==================== UNIFIED PROVIDER DISPATCHERS ====================

pub fn interleave_work_lists(
    lists: Vec<Vec<CatalogWorkDto>>,
    per_source_cap: usize,
    total_cap: usize,
) -> Vec<CatalogWorkDto> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let capped: Vec<Vec<CatalogWorkDto>> = lists
        .into_iter()
        .map(|l| l.into_iter().take(per_source_cap).collect())
        .collect();
    let max_len = capped.iter().map(|l| l.len()).max().unwrap_or(0);
    for idx in 0..max_len {
        for list in &capped {
            if let Some(w) = list.get(idx) {
                if seen.insert((w.source.clone(), w.id.clone())) {
                    out.push(w.clone());
                    if out.len() >= total_cap {
                        return out;
                    }
                }
            }
        }
    }
    out
}

fn multi_source_targets(source: &str, popular: bool) -> Option<&'static [&'static str]> {
    match (source, popular) {
        ("all_ptbr", false) => Some(&["mangalivre", "manhastro", "mangalivre_to", "arthurscan", "mangadex"]),
        ("all_sources", false) => Some(&[
            "mangalivre",
            "manhastro",
            "mangalivre_to",
            "arthurscan",
            "mangadex",
            "weebcentral",
            "mangapill",
            "mangakatana",
        ]),
        ("all_ptbr", true) => Some(&["manhastro", "mangalivre", "mangalivre_to", "mangadex"]),
        ("all_sources", true) => Some(&["manhastro", "mangalivre", "mangadex", "weebcentral", "mangapill"]),
        _ => None,
    }
}

pub async fn provider_search_multi(
    client: &Client,
    source: &str,
    query: &str,
    ratings: &[&str],
) -> anyhow::Result<(Vec<CatalogWorkDto>, Vec<String>)> {
    if detect_source_from_url(query).is_some() {
        let res = provider_search(client, source, query, ratings).await?;
        return Ok((res, Vec::new()));
    }
    let Some(targets) = multi_source_targets(source, false) else {
        let res = provider_search(client, source, query, ratings).await?;
        return Ok((res, Vec::new()));
    };

    let ratings_owned: Vec<String> = ratings.iter().map(|s| s.to_string()).collect();
    let mut set = tokio::task::JoinSet::new();
    for (idx, &src) in targets.iter().enumerate() {
        let cl = client.clone();
        let q = query.to_string();
        let r_owned = ratings_owned.clone();
        set.spawn(async move {
            let r_refs: Vec<&str> = r_owned.iter().map(|s| s.as_str()).collect();
            let res = tokio::time::timeout(
                Duration::from_secs(12),
                provider_search(&cl, src, &q, &r_refs),
            )
            .await;
            (idx, src, res)
        });
    }

    let mut buckets: Vec<Option<Vec<CatalogWorkDto>>> = vec![None; targets.len()];
    let mut failed = Vec::new();
    while let Some(joined) = set.join_next().await {
        if let Ok((idx, src, res)) = joined {
            match res {
                Ok(Ok(items)) => buckets[idx] = Some(items),
                Ok(Err(_)) | Err(_) => failed.push(src.to_string()),
            }
        }
    }

    let lists: Vec<Vec<CatalogWorkDto>> = buckets.into_iter().flatten().collect();
    let merged = interleave_work_lists(lists, 15, 90);
    if merged.is_empty() && failed.len() == targets.len() {
        anyhow::bail!("Nenhuma fonte respondeu à busca.");
    }
    Ok((merged, failed))
}

pub async fn provider_search(
    client: &Client,
    source: &str,
    query: &str,
    ratings: &[&str],
) -> anyhow::Result<Vec<CatalogWorkDto>> {
    let effective = detect_source_from_url(query).unwrap_or(source);
    if let Some(site) = madara_site_by_id(effective) {
        return madara_search(client, site, query).await;
    }
    match effective {
        "mangalivre" => mangalivre_search(client, query).await,
        "manhastro" => manhastro_search(client, query).await,
        "weebcentral" => weebcentral_search(client, query).await,
        "mangapill" => mangapill_search(client, query).await,
        "mangakatana" => mangakatana_search(client, query).await,
        _ => mangadex_search(client, query, ratings).await,
    }
}

pub async fn provider_popular(
    client: &Client,
    source: &str,
    ratings: &[&str],
    mode: &str,
) -> anyhow::Result<Vec<CatalogWorkDto>> {
    if let Some(targets) = multi_source_targets(source, true) {
        let ratings_owned: Vec<String> = ratings.iter().map(|s| s.to_string()).collect();
        let mut set = tokio::task::JoinSet::new();
        for (idx, &src) in targets.iter().enumerate() {
            let cl = client.clone();
            let m = mode.to_string();
            let r_owned = ratings_owned.clone();
            set.spawn(async move {
                let r_refs: Vec<&str> = r_owned.iter().map(|s| s.as_str()).collect();
                let res = tokio::time::timeout(
                    Duration::from_secs(10),
                    provider_popular_single(&cl, src, &r_refs, &m),
                )
                .await;
                (idx, res)
            });
        }
        let mut buckets: Vec<Option<Vec<CatalogWorkDto>>> = vec![None; targets.len()];
        while let Some(joined) = set.join_next().await {
            if let Ok((idx, Ok(Ok(items)))) = joined {
                buckets[idx] = Some(items);
            }
        }
        let lists: Vec<Vec<CatalogWorkDto>> = buckets.into_iter().flatten().collect();
        let merged = interleave_work_lists(lists, 8, 24);
        if merged.is_empty() {
            anyhow::bail!("Não foi possível carregar os mais lidos.");
        }
        return Ok(merged);
    }
    provider_popular_single(client, source, ratings, mode).await
}

async fn provider_popular_single(
    client: &Client,
    source: &str,
    ratings: &[&str],
    mode: &str,
) -> anyhow::Result<Vec<CatalogWorkDto>> {
    if let Some(site) = madara_site_by_id(source) {
        return madara_popular(client, site, mode).await;
    }
    match source {
        "mangalivre" => mangalivre_popular(client).await,
        "manhastro" => manhastro_popular(client, mode).await,
        "weebcentral" => weebcentral_popular(client, mode).await,
        "mangapill" => mangapill_popular(client, mode).await,
        "mangakatana" => mangakatana_popular(client, mode).await,
        _ => mangadex_popular(client, ratings, mode).await,
    }
}

pub async fn provider_chapters(
    client: &Client,
    source: &str,
    id: &str,
    primary_lang: &str,
) -> anyhow::Result<(Vec<CatalogChapterDto>, String, bool)> {
    let effective = detect_source_from_url(id).unwrap_or(source);
    if let Some(site) = madara_site_by_id(effective) {
        let (_, chaps, _) = madara_parse_page(client, site, id).await?;
        return Ok((chaps, site.lang.to_string(), false));
    }
    match effective {
        "mangalivre" => {
            let (_, chaps, _) = mangalivre_parse_page(client, id).await?;
            Ok((chaps, "pt-br".to_string(), false))
        }
        "manhastro" => {
            let chaps = manhastro_chapters(client, id).await?;
            Ok((chaps, "pt-br".to_string(), false))
        }
        "weebcentral" => {
            let chaps = weebcentral_chapters(client, id).await?;
            Ok((chaps, "en".to_string(), false))
        }
        "mangapill" => {
            let (_, chaps, _) = mangapill_parse_page(client, id).await?;
            Ok((chaps, "en".to_string(), false))
        }
        "mangakatana" => {
            let (_, chaps, _) = mangakatana_parse_page(client, id).await?;
            Ok((chaps, "en".to_string(), false))
        }
        _ => mangadex_chapters(client, id, primary_lang).await,
    }
}

pub async fn provider_pages(client: &Client, source: &str, chapter_id: &str) -> anyhow::Result<Vec<String>> {
    let effective = detect_source_from_url(chapter_id).unwrap_or(source);
    if let Some(site) = madara_site_by_id(effective) {
        return madara_pages(client, site, chapter_id).await;
    }
    match effective {
        "mangalivre" => mangalivre_pages(client, chapter_id).await,
        "manhastro" => manhastro_pages(client, chapter_id).await,
        "weebcentral" => weebcentral_pages(client, chapter_id).await,
        "mangapill" => mangapill_pages(client, chapter_id).await,
        "mangakatana" => mangakatana_pages(client, chapter_id).await,
        _ => mangadex_pages(client, chapter_id).await,
    }
}

pub async fn provider_parse_direct_url(
    client: &Client,
    url: &str,
) -> anyhow::Result<Option<(String, String, Vec<CatalogChapterDto>, String, String)>> {
    let clean = sanitize_url(url);
    let Some(source) = detect_source_from_url(&clean) else {
        return Ok(None);
    };
    let lower = clean.to_lowercase();

    if let Some(site) = madara_site_by_id(source) {
        let is_work = is_valid_madara_manga_href(&clean, site.base_url);
        if is_work {
            let (title, chaps, cov) = madara_parse_page(client, site, &clean).await?;
            return Ok(Some((source.into(), title, chaps, cov, site.lang.into())));
        }
        let ch_num = extract_ml_chap_num(&clean);
        return Ok(Some((
            source.into(),
            site.label.into(),
            vec![CatalogChapterDto {
                chapter: ch_num,
                id: clean,
                volume: "none".into(),
                lang: site.lang.into(),
                local: false,
                external_url: String::new(),
            }],
            String::new(),
            site.lang.into(),
        )));
    }

    match source {
        "mangalivre" => {
            if lower.contains("/manga/") && !lower.contains("/capitulo/") {
                let (title, chaps, cov) = mangalivre_parse_page(client, &clean).await?;
                Ok(Some(("mangalivre".into(), title, chaps, cov, "pt-br".into())))
            } else {
                Ok(Some((
                    "mangalivre".into(),
                    "MangaLivre".into(),
                    vec![CatalogChapterDto {
                        chapter: extract_ml_chap_num(&clean),
                        id: clean,
                        volume: "none".into(),
                        lang: "pt-br".into(),
                        local: false,
                    external_url: String::new(),
                    }],
                    String::new(),
                    "pt-br".into(),
                )))
            }
        }
        "manhastro" => {
            if lower.contains("/capitulo/") {
                Ok(Some((
                    "manhastro".into(),
                    "Manhastro".into(),
                    vec![CatalogChapterDto {
                        chapter: extract_first_number(&clean),
                        id: clean,
                        volume: "none".into(),
                        lang: "pt-br".into(),
                        local: false,
                    external_url: String::new(),
                    }],
                    String::new(),
                    "pt-br".into(),
                )))
            } else {
                let chaps = manhastro_chapters(client, &clean).await?;
                let meta = manhastro_work_meta(client, &clean).await;
                let title = meta
                    .as_ref()
                    .map(|m| m.title.clone())
                    .unwrap_or_else(|| format!("Manhastro #{}", extract_manhastro_id(&clean)));
                let cov = meta.map(|m| m.cover_url).unwrap_or_default();
                Ok(Some(("manhastro".into(), title, chaps, cov, "pt-br".into())))
            }
        }
        "weebcentral" => {
            if lower.contains("/chapters/") {
                Ok(Some((
                    "weebcentral".into(),
                    "WeebCentral".into(),
                    vec![CatalogChapterDto {
                        chapter: "001".into(),
                        id: clean,
                        volume: "none".into(),
                        lang: "en".into(),
                        local: false,
                    external_url: String::new(),
                    }],
                    String::new(),
                    "en".into(),
                )))
            } else {
                let (title, chaps, cov) = weebcentral_parse_page(client, &clean).await?;
                Ok(Some(("weebcentral".into(), title, chaps, cov, "en".into())))
            }
        }
        "mangapill" => {
            if lower.contains("/chapters/") {
                Ok(Some((
                    "mangapill".into(),
                    "MangaPill".into(),
                    vec![CatalogChapterDto {
                        chapter: extract_first_number(&clean),
                        id: clean,
                        volume: "none".into(),
                        lang: "en".into(),
                        local: false,
                    external_url: String::new(),
                    }],
                    String::new(),
                    "en".into(),
                )))
            } else {
                let (title, chaps, cov) = mangapill_parse_page(client, &clean).await?;
                Ok(Some(("mangapill".into(), title, chaps, cov, "en".into())))
            }
        }
        "mangakatana" => {
            let re_ch = Regex::new(r"/c(\d+(?:\.\d+)?)").unwrap();
            if let Some(c) = re_ch.captures(&clean) {
                Ok(Some((
                    "mangakatana".into(),
                    "MangaKatana".into(),
                    vec![CatalogChapterDto {
                        chapter: c[1].to_string(),
                        id: clean,
                        volume: "none".into(),
                        lang: "en".into(),
                        local: false,
                    external_url: String::new(),
                    }],
                    String::new(),
                    "en".into(),
                )))
            } else {
                let (title, chaps, cov) = mangakatana_parse_page(client, &clean).await?;
                Ok(Some(("mangakatana".into(), title, chaps, cov, "en".into())))
            }
        }
        _ => Ok(None),
    }
}

// ==================== COVERS & LOCAL CHECKS ====================

pub async fn fetch_cached_cover(client: &Client, url: &str, id: &str) -> Option<(Vec<u8>, &'static str)> {
    let cache_name = format!("{}.jpg", clean_filename(if id.is_empty() { url } else { id }));
    let cache_path = cover_cache_dir().join(cache_name);
    if let Ok(bytes) = fs::read(&cache_path) {
        let mime = detect_image_mime(url, &bytes);
        return Some((bytes, mime));
    }
    if url.is_empty() {
        return None;
    }
    let mut req = client.get(url);
    if let Some(ref_url) = provider_referer("", url) {
        req = req.headers(browser_headers(ref_url));
    }
    let resp = req.send().await.ok()?;
    if !resp.status().is_success() {
        return None;
    }
    let bytes = resp.bytes().await.ok()?.to_vec();
    if bytes.len() < 200 {
        return None;
    }
    let _ = fs::write(&cache_path, &bytes);
    let mime = detect_image_mime(url, &bytes);
    Some((bytes, mime))
}

pub async fn save_work_cover(
    client: &Client,
    work_dir: &Path,
    cover_url: &str,
    manga_id: &str,
    fallback_dir: Option<&Path>,
    overwrite_from_search: bool,
) -> Option<PathBuf> {
    let _ = fs::create_dir_all(work_dir);
    let existing = find_work_cover(work_dir);
    let target = work_dir.join("cover.jpg");
    if !(overwrite_from_search && (!manga_id.is_empty() || !cover_url.is_empty())) {
        if let Some(ex) = existing {
            return Some(ex);
        }
    }
    if !manga_id.is_empty() {
        let cached = cover_cache_dir().join(format!("{}.jpg", clean_filename(manga_id)));
        if cached.is_file() {
            if fs::copy(&cached, &target).is_ok() {
                return Some(target);
            }
        }
    }
    if !cover_url.is_empty() {
        if let Some((bytes, _)) = fetch_cached_cover(client, cover_url, manga_id).await {
            if let Ok(im) = image::load_from_memory(&bytes) {
                let rgb = im.to_rgb8();
                if rgb.save_with_format(&target, image::ImageFormat::Jpeg).is_ok() {
                    return Some(target);
                }
            }
        }
    }
    if let Some(fb) = fallback_dir {
        if let Some(first) = iter_image_files(fb).into_iter().next() {
            if let Ok(im) = image::open(first) {
                let rgb = im.to_rgb8();
                if rgb.save_with_format(&target, image::ImageFormat::Jpeg).is_ok() {
                    return Some(target);
                }
            }
        }
    }
    None
}

pub fn chapter_exists_locally(root: &Path, title: &str, ch_num: &str, lang_upper: &str) -> bool {
    let manga_dir = root.join(clean_filename(title));
    let c3 = pad_chapter_label(ch_num, 3);
    let c2 = if ch_num.chars().all(|c| c.is_ascii_digit()) && ch_num.len() < 2 {
        format!("0{ch_num}")
    } else {
        ch_num.to_string()
    };
    let candidates = [
        manga_dir.join(format!("Capitulo {c3} ({lang_upper})")),
        manga_dir.join(format!("Capitulo {c2} ({lang_upper})")),
        manga_dir.join(format!("Capitulo {c3} ({lang_upper}) [HD-Upscaled]")),
        manga_dir.join(format!("Capitulo {c2} ({lang_upper}) [HD-Upscaled]")),
    ];
    candidates.iter().any(|c| {
        c.is_dir()
            && (!iter_image_files(c).is_empty()
                || fs::read_dir(c)
                    .ok()
                    .map(|rd| {
                        rd.flatten().any(|e| {
                            e.path()
                                .extension()
                                .and_then(|s| s.to_str())
                                .map(|x| x.eq_ignore_ascii_case("cbz"))
                                .unwrap_or(false)
                        })
                    })
                    .unwrap_or(false))
    })
}
