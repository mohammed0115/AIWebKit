# Known limitations (v0, 0.1.0a1)

L1. **Extraction is heuristic.** The built-in extractor guesses the main content from
tags, ARIA roles, class/id words and paragraph text. It can keep a menu, drop a caption,
or pick the wrong container on unusual layouts (reported as `extract.whole_body` when no
container is found). Class-name heuristics are English-centred (`ad`, `sidebar`,
`related` ...); Arabic class names are not recognised. An id `widget_<digits>` and a
layout class `with-sidebar` / `has-sidebar` / `no-sidebar` /
`layout-left-sidebar` / `layout-right-sidebar` are not chrome. The optional `readability` extra
is a second opinion, not ground truth. Large pages take time: about 1.5 s for a page of
40 000 elements on a laptop; parsing stops at 200 000 elements.

L2. **JavaScript is never run.** v0 has no headless browser. Pages that build their
content in the browser (many single-page applications, some news sites) yield little or
no text (`extract.little_text`, `extract.script_heavy`). Look for another source or a
text/print/AMP version.

L3. **Paywalls, logins, cookie walls and bot checks** are not bypassed and never will be.
The library fetches what an anonymous visitor gets; a challenge page or a teaser is what
you get.

L4. **Signals are not truth.** Domain type is a suffix heuristic, not the Public Suffix
List and not a reputation score: `.gov.xx`, `.edu`, `.ac.xx`, `.org` and news words in
the host are matched; many reputable sources are `other` or `commercial`, and a
`gov`/`edu` page can be wrong, outdated or captured. Age needs a machine-readable date
or, failing that, an Arabic date in the opening text;
a page without one is "undated", not new. Near-duplicate detection compares extracted
text with MinHash (64 permutations, word 5-shingles, threshold 0.8): estimates vary by a
few points, short texts are less reliable, and paraphrased copies are not detected.

L1b. **`page_kind` and `article_links()` are heuristics.** A page of headlines, and a
thin page with several article URLs, is `listing`. Density ignores a sidebar when the
page also has prose. A dated article URL with real prose stays `article`. A declared
article type with a low link ratio stays `article`. `article_links()` keeps a numeric id,
a date plus a slug, or a
hyphenated slug of 12+ characters at depth 2+. It skips `/category/`, `/tag/`,
`/section/` and pagination. It still misses articles whose URLs are a single short word.
It is not search.

L3b. **No cookies.** A redirect that returns to a URL already requested is
`fetch.redirect_loop`. A consent wall that only stops once a cookie is stored is not
completed in v0. A TLS connection sends `Host` without `:443`; sending the port made
some sites redirect to their own canonical URL forever.

L5. **The scan is a heuristic.** Pattern lists in English and Arabic catch common phrasing;
other languages, paraphrases, images, encoded text and instructions split over elements
are not caught, and pages that discuss prompt injection are flagged. Hidden-text
detection reads inline styles, `<style>` blocks with simple class rules and common class
names; external stylesheets, computed layout, colours inherited through CSS rules and
text hidden behind other elements are not seen. Hidden menus and templates are reported
at `info` and do not raise the risk; a menu that does not look like navigation (no nav
tag, role or menu/template class, and not a list) can still be `scan.hidden_text`. A
clean scan is not a guarantee.

L6. **Dates and authors** come only from structured data, meta tags, `itemprop` and
`<time>`; dates written in running text (including Arabic month names) are not parsed.
Dates without a time zone are kept as written.

L7. **Content types:** HTML, XHTML and plain text. PDF, Office documents, images, audio
and video are refused (`fetch.unsupported_content_type`); PDF text extraction is not in
v0 (not even as an extra). Brotli and zstd compression are refused (the library asks for
gzip/deflate only).

L8. **Charsets:** the fallback for undeclared non-UTF-8 pages is Windows-1256. Undeclared
pages in other legacy encodings (for example Windows-1252 with accented letters) decode
wrongly; this is reported (`fetch.charset_fallback`) but not detected further.

L9. **Robots.txt and site terms.** robots.txt is obeyed by default (RFC 9309, product
token `AIWebKit`); `respect_robots=False` exists and is reported on every page. robots.txt
is not a licence: respect each site's terms of use. Copyright stays with the publishers:
quote briefly (`cite` cuts quotes to 300 characters), attribute and link; do not
republish pages or store them longer than the research needs.

L10. **Network:** no HTTP proxy support (environment proxy variables are ignored), no
cookies, no HTTP/2, no client certificates. The cache is in memory per client and is lost
when the process ends. Rate limiting is per process, not across processes.

L11. **Search** quality and coverage depend entirely on the configured provider. A
self-hosted SearXNG depends on upstream engines that may rate-limit it. Snippets are not
sources.

L12. **Language hint** is based on letter shares and a few English function words: Arabic
script is also Persian, Urdu and others; Latin-script pages that are not English are
`unknown`. Sudanese dialect is not identified here.

L13. **No real-world evaluation yet.** Every test uses invented pages served locally; the
heuristics are untested on a sample of real Arabic news and government sites.
