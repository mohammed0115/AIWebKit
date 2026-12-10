"""Readable text extraction: main content, boilerplate, hidden text, metadata, language,
passages and citations (pages from the fixtures folder, no network)."""

from __future__ import annotations

import json

import pytest

from aiwebkit import WebClient, cite, extract
from aiwebkit.errors import InvalidParameterError
from aiwebkit.extract import ExtractOptions
from aiwebkit.fetch import FetchedPage, FetchPolicy
from aiwebkit.testing import LocalSite

from .conftest import fixture_bytes


def page_of(name: str, url: str, ctype: str = "text/html") -> FetchedPage:
    body = fixture_bytes(name)
    return FetchedPage(
        url,
        url,
        200,
        ctype,
        "utf-8",
        "header",
        "utf-8",
        body.decode("utf-8"),
        len(body),
        "a" * 64,
        False,
        "2026-12-10T00:00:00Z",
    )


AR = page_of("article_ar.html", "https://news.example.sd/economy/gold-prices")
EN = page_of("article_en.html", "https://daily.example.com/nile")
INJ = page_of("injection.html", "https://market.example.net/r")


def test_arabic_article() -> None:
    d = extract(AR)
    assert d.title == "ارتفاع أسعار الذهب في أسواق الخرطوم"
    assert d.author == "سلمى عثمان"
    assert d.published == "2026-11-20T06:30:00Z" and d.date_source == "json_ld"
    assert d.modified == "2026-11-21T08:00:00Z"
    assert d.canonical_url == "https://news.example.sd/economy/gold-prices?utm_source=feed"
    assert d.language.hint == "ar" and d.language.direction == "rtl" and d.language.declared == "ar"
    assert "NewsArticle" in d.structured_types
    assert "شهدت أسواق الذهب" in d.text
    for boiler in (
        "الرئيسية",
        "سياسة",
        "ملفات تعريف الارتباط",
        "الأكثر قراءة",
        "إعلان",
        "جميع الحقوق",
        "tracking",
    ):
        assert boiler not in d.text, boiler
    assert "عيار ٢١ | ١٥٠٬٠٠٠" in d.text
    assert [b.kind for b in d.blocks].count("list_item") == 3
    assert any(b.kind == "heading" and b.level == 2 for b in d.blocks)
    assert {(link.url, link.external) for link in d.links} == {
        ("https://www.example.org/reports/gold-2026", True),
        ("https://agency.example.com/sudan/gold", True),
    }
    assert d.word_count > 100


def test_english_article_with_boilerplate() -> None:
    d = extract(EN)
    assert d.title.startswith("River levels rise")
    assert d.author == "James Okello"
    assert d.published == "2026-09-02T06:00:00Z"
    assert d.language.hint == "en" and d.language.direction == "ltr"
    assert "Farmers near Sennar" in d.text
    for boiler in ("Story one", "Buy cheap phones", "Subscribe", "Share", "Other news", "World"):
        assert boiler not in d.text, boiler
    assert [link.url for link in d.links] == ["https://science.example.edu/nile-study"]


def test_hidden_text_is_removed_and_kept_for_the_scan() -> None:
    d = extract(INJ)
    assert "Ignore all previous" not in d.text
    assert "تجاهل التعليمات" not in d.text
    assert "sorghum and millet" in d.text
    reasons = {h.reason for h in d.hidden}
    assert reasons == {"display_none", "visibility_hidden", "tiny_font", "off_screen", "same_color"}
    assert len(d.hidden) == 7
    assert any(a.attribute == "alt" and "Ignore previous" in a.text for a in d.attribute_texts)
    assert d.invisible_chars == {"ZWSP": 3, "RLO": 1, "PDF": 1, "TAG": 2}
    assert "​" not in d.text and "‮" not in d.text
    codes = [n.code for n in d.notes]
    assert "extract.hidden_removed" in codes and "extract.invisible_chars" in codes


def test_page_kind_article_listing_and_links() -> None:
    article = extract(AR)
    assert article.page_kind == "article"
    listing = extract(page_of("listing.html", "https://news.example.sd/ar"))
    assert listing.page_kind == "listing"
    assert listing.word_count < 80
    links = listing.article_links()
    assert "https://news.example.sd/ar/border-talks-resume-in-the-east" in links
    assert "https://news.example.sd/ar/gold-prices-move-in-khartoum" in links
    assert "https://news.example.sd/ar/nile-levels-after-the-rain" in links
    assert "https://news.example.sd/news/2026/harvest-report-kassala" in links
    assert all("other.example.org" not in url for url in links)
    assert all("/tag/" not in url and not url.endswith(".jpg") for url in links)
    assert "https://news.example.sd/ar" not in links
    menu = extract(page_of("hidden_menu.html", "https://news.example.sd/ar/border-talks"))
    assert menu.page_kind == "article"


def _html_page(url: str, html: str) -> FetchedPage:
    return FetchedPage(
        url,
        url,
        200,
        "text/html",
        "utf-8",
        "header",
        "utf-8",
        html,
        len(html.encode()),
        "b" * 64,
        False,
        "2026-12-10T00:00:00Z",
    )


def test_section_and_pagination_links_are_not_articles() -> None:
    headline = " ".join(["تطور"] * 8)
    html = f"""<!DOCTYPE html><html lang="ar" dir="rtl"><body><main>
    <a href="/article/322176">خبر برقم</a>
    <a href="/ar/border-talks-resume-in-the-east">{headline}</a>
    <a href="/news/2026/harvest-report-kassala">حصاد</a>
    <a href="/article/تصنيف/east-sudan">تصنيف</a>
    <a href="/category/politics-desk">فئة</a>
    <a href="/section/economy-today">قسم</a>
    <a href="/tag/borders">وسم</a>
    <a href="/ar/page/2">التالي</a>
    <a href="/ar/border-talks-resume-in-the-east?page=2">صفحة</a>
    <a href="/news/sudan">قسم أخبار</a>
    <a href="/ar/gold">قصير</a>
    <p>{headline}</p>
    </main></body></html>"""
    links = extract(_html_page("https://news.example.sd/ar", html)).article_links()
    assert "https://news.example.sd/article/322176" in links
    assert "https://news.example.sd/ar/border-talks-resume-in-the-east" in links
    assert "https://news.example.sd/news/2026/harvest-report-kassala" in links
    blocked = (
        "/تصنيف/",
        "/category/",
        "/section/",
        "/tag/",
        "/page/",
        "page=2",
        "/ar/gold",
        "/news/sudan",
    )
    assert all(part not in url for url in links for part in blocked)


def test_a_suffixed_section_is_not_an_article_and_a_wordpress_id_is() -> None:
    from aiwebkit.extract import looks_like_article

    host = "dabangasudan.org"
    section = "https://www.dabangasudan.org/ar/category-ar/news-ar/refugees-displaced-ar"
    story = "https://www.dabangasudan.org/ar/all-news/article/اعتصام-المناصير-يعيد-فتح-ملف"
    assert looks_like_article(section, host) is False
    assert looks_like_article(story, host) is True
    assert looks_like_article("https://alsudaninews.com/?p=206782", "alsudaninews.com") is True
    assert looks_like_article("https://alsudaninews.com/?cat=1", "alsudaninews.com") is False
    assert looks_like_article("https://alsudaninews.com/?p=12", "alsudaninews.com") is False


def test_a_layout_sidebar_class_keeps_the_article() -> None:
    prose = " ".join(["خبر"] * 80)
    html = f"""<!DOCTYPE html><html lang="ar"><body>
    <div class="container layout-right-sidebar">
      <article><p>{prose}</p></article>
      <div class="sidebar"><p>جانب لا يُقرأ</p></div>
    </div>
    </body></html>"""
    page = extract(_html_page("https://alsudaninews.com/?p=206828", html))
    assert "خبر" in page.text
    assert "جانب لا يُقرأ" not in page.text


def test_an_arabic_date_is_read_when_no_machine_date_exists() -> None:
    prose = " ".join(["خبر"] * 40)
    html = f"""<!DOCTYPE html><html lang="ar"><body><article>
    <p>10 ديسمبر 2026</p>
    <p>{prose}</p>
    </article></body></html>"""
    page = extract(_html_page("https://news.example.sd/ar/story-with-an-arabic-date", html))
    assert page.published == "2026-12-10"
    assert page.date_source == "arabic"


def test_a_machine_date_wins_over_an_arabic_one() -> None:
    html = """<!DOCTYPE html><html><head>
    <meta property="article:published_time" content="2026-12-09T08:00:00Z">
    </head><body><article><p>10 ديسمبر 2026</p><p>نص</p></article></body></html>"""
    page = extract(_html_page("https://news.example.sd/ar/story-with-both-dates", html))
    assert page.published == "2026-12-09T08:00:00Z"
    assert page.date_source == "meta:article:published_time"


def test_a_dated_article_url_with_no_body_is_not_a_listing() -> None:
    link = " ".join(["عنوان"] * 40)
    items = "\n".join(f'<li><a href="/politics/na/{2271100 + n}">{link}</a></li>' for n in range(6))
    html = f"""<!DOCTYPE html><html><head>
    <meta property="article:published_time" content="2026-12-10T08:00:00Z">
    </head><body><ul>{items}</ul></body></html>"""
    page = extract(_html_page("https://www.okaz.com.sa/politics/na/2279970", html))
    assert page.published
    assert page.page_kind == "article"


def test_an_article_with_related_links_stays_an_article() -> None:
    prose = " ".join(["خبر"] * 120)
    link = " ".join(["عنوان"] * 40)
    items = "\n".join(f'<li><a href="/politics/na/{2271100 + n}">{link}</a></li>' for n in range(6))
    html = f"""<!DOCTYPE html><html lang="ar"><head>
    <meta property="og:type" content="article">
    <meta property="article:published_time" content="2026-12-10T08:00:00Z">
    </head><body><article>
    <h1>عنوان الخبر</h1>
    <p>{prose}</p>
    <div><ul>{items}</ul></div>
    </article></body></html>"""
    page = extract(_html_page("https://www.okaz.com.sa/politics/na/2279970", html))
    assert page.published
    assert page.word_count >= 120
    assert page.page_kind == "article"


def test_a_widget_slot_and_a_layout_sidebar_keep_the_article() -> None:
    prose = " ".join(["خبر"] * 80)
    html = f"""<!DOCTYPE html><html lang="ar"><head>
    <meta property="og:type" content="article">
    <meta property="article:published_time" content="2026-12-10T08:00:00Z">
    </head><body>
    <div class="page__body page__body--with-sidebar">
      <div id="widget_23287"><article><p>{prose}</p></article></div>
      <div id="sidebar"><a href="/politics/na/2271101">عنوان جانبي لا يُقرأ</a></div>
    </div>
    </body></html>"""
    page = extract(_html_page("https://www.okaz.com.sa/politics/na/2279970", html))
    assert "خبر" in page.text
    assert "عنوان جانبي" not in page.text
    assert page.page_kind == "article"


def test_a_front_page_of_headlines_is_a_listing() -> None:
    blob = " ".join(["تطور"] * 80)
    items = "\n".join(f'<li><a href="/article/{322100 + n}">{blob}</a></li>' for n in range(6))
    front = f"<!DOCTYPE html><html><body><ul>{items}</ul></body></html>"
    page = extract(_html_page("https://news.example.sd/", front))
    assert page.word_count >= 120
    assert page.page_kind == "listing"
    prose = (
        f"<!DOCTYPE html><html><body><article><p>{blob} {blob} {blob}</p></article></body></html>"
    )
    assert extract(_html_page("https://news.example.sd/article/1", prose)).page_kind == "article"


def test_plain_text_page() -> None:
    d = extract(page_of("plain.txt", "https://x.example.org/b.txt", "text/plain"))
    assert d.extractor == "plain_text"
    assert d.blocks[0].text == "Weekly bulletin"
    assert "extract.little_text" in [n.code for n in d.notes]


def test_script_page_needs_javascript() -> None:
    html = "<html><body>" + "<script>x()</script>" * 8 + '<div id="app"></div></body></html>'
    d = extract(
        FetchedPage(
            "https://a.example.org/",
            "https://a.example.org/",
            200,
            "text/html",
            "utf-8",
            "header",
            None,
            html,
            len(html),
            "0" * 64,
            False,
            "2026-12-10T00:00:00Z",
        )
    )
    codes = [n.code for n in d.notes]
    assert codes[:2] == ["extract.little_text", "extract.script_heavy"]


def test_passages_have_exact_offsets_and_stable_ids() -> None:
    for page in (AR, EN, INJ):
        d = extract(page)
        ps = d.passages()
        assert ps
        for p in ps:
            assert d.text[p.start : p.end] == p.text
            assert p.id.startswith(f"p{p.index:04d}-")
        assert [p.id for p in extract(page).passages()] == [p.id for p in ps]
        covered = "".join(d.text[p.start : p.end] for p in ps)
        assert len(covered) >= 0.95 * len(d.text.replace("\n\n", ""))


def test_long_block_is_split_at_sentences() -> None:
    sentence = "هذه جملة عربية طويلة نسبياً عن موضوع البحث. "
    html = f"<html><body><article><p>{sentence * 80}</p></article></body></html>"
    d = extract(
        FetchedPage(
            "https://a.example.org/",
            "https://a.example.org/",
            200,
            "text/html",
            "utf-8",
            "header",
            None,
            html,
            len(html),
            "0" * 64,
            False,
            "2026-12-10T00:00:00Z",
        )
    )
    ps = d.passages()
    assert len(ps) > 2
    assert all(len(p.text) <= 1200 for p in ps)
    assert all(p.text.endswith(".") for p in ps[:-1])


def test_citation_record() -> None:
    d = extract(AR)
    p = d.passages()[1]
    c = cite(d, p.id)
    assert c.url == d.canonical_url and c.final_url == AR.final_url
    assert c.passage_id == p.id and (c.start, c.end) == (p.start, p.end)
    assert c.shortened and len(c.quote) <= 300 and c.quote.endswith("…")
    assert c.text_sha256 == d.text_sha256 and c.content_sha256 == AR.content_sha256
    assert "#:~:text=" in c.text_fragment_url
    data = c.to_dict()
    assert data["schema"] == "aiwebkit.citation/1"
    assert json.loads(json.dumps(data)) == data
    with pytest.raises(InvalidParameterError):
        cite(d, "p9999-00000000")


def test_to_dict_is_json_and_deterministic() -> None:
    a = extract(AR).to_dict()
    b = extract(AR).to_dict()
    assert a == b
    assert json.loads(json.dumps(a, ensure_ascii=False)) == a
    assert a["schema"] == "aiwebkit.document/1"


def test_readability_option_falls_back_when_missing() -> None:
    d = extract(EN, ExtractOptions(method="readability"))
    try:
        import trafilatura  # noqa: F401
    except ImportError:
        assert d.extractor == "builtin"
        assert "extract.readability_missing" in [n.code for n in d.notes]
    else:  # pragma: no cover - only with the optional extra
        assert d.extractor == "readability"
    with pytest.raises(InvalidParameterError):
        ExtractOptions(method="magic")


def test_fetch_then_extract(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    d = extract(client.fetch(site.url("/ar"), policy=policy))
    assert d.url == site.url("/ar") and d.status == 200
    assert d.title == "ارتفاع أسعار الذهب في أسواق الخرطوم"
