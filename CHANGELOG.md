# Changelog

## Unreleased — branch `kits/w4-search`

### Fixed

- A section path such as `/category-ar/` is not an article link. A WordPress post id
  (`?p=206782`) is. `?cat=` stays a section.
- A class `layout-left-sidebar` or `layout-right-sidebar` is a page layout, so the
  article inside it is kept. A real `sidebar` class is still left out.
- When a page has no machine-readable date, the first Arabic date in the opening text
  is used. A meta or JSON-LD date still wins.

## Unreleased — branch `kits/w3-article-fixes`

### Fixed

- A single article with a sidebar of related links is `article`, not `listing`. Link
  density is measured on the main prose. A dated article URL stays `article`. A front
  page of headlines stays `listing`.
- A CMS slot id `widget_<digits>` and a layout class `with-sidebar` are not chrome, so
  the article body inside them is kept. A real sidebar is still left out.

## Unreleased — branch `kits/w2-real-sites`

### Changed

- Hidden navigation, menus and template blocks are `scan.hidden_chrome` at severity
  `info` and do not raise the scan risk. Instruction-like hidden text is still high.
- `Document.page_kind` (`article`, `listing`, `other`) and `article_links()` for
  same-site article URLs already on the page. Link density makes a front page of
  headlines a `listing`. `article_links()` requires an id, a date or a slug, and skips
  category, tag, section and pagination URLs.
- Non-ASCII paths and queries are percent-encoded before the request, and the SSRF
  guard is applied to that form.
- `fetch.redirect_loop` when a redirect returns to a URL already requested. Cookies are
  still not stored. A TLS connection no longer sends `Host: name:443`.

### Added

- `tools/eval_real_sites.py`, opt-in with `AIWEBKIT_EVAL_REAL_SITES=1`. It prints a
  summary and stores nothing. It is not part of CI.

## 0.1.0a1 — v0 (unreleased, branch `kits/w1-v0`)

First version of the web-reading kit.

### Added

- `fetch` / `WebClient`: SSRF guard (URL rules, every resolved address public, connection
  to the checked address, checks repeated on every redirect), robots.txt per RFC 9309
  with crawl-delay, polite per-host pauses, byte limit with cut-and-report, bounded
  gzip/deflate, connect/read/total timeouts, content-type allow-list, charset detection
  (BOM, header, meta, UTF-8, Windows-1256 fallback, mismatch report), in-memory cache with
  ETag / Last-Modified revalidation, stable error codes.
- `extract`: main-content extraction with `html.parser` (boilerplate and hidden elements
  removed, headings, paragraphs, lists, quotes, tables kept), title, author, published and
  modified dates (JSON-LD, meta, `itemprop`, `<time>`), canonical URL, outbound links,
  language hint and direction (Arabic aware), invisible and bidi characters removed and
  reported; optional `readability` extra.
- Passages with stable ids and exact offsets; `cite` citation records with short quotes,
  hashes and text-fragment links.
- `scan_untrusted`: instruction-like text (English and Arabic), role-play, chat markup,
  exfiltration requests, hidden CSS text, attribute stuffing, invisible Unicode.
- `source_signals`: https, domain type, age, author, date, citations, MinHash
  near-duplicates, scan risk; never a verdict.
- Search: `SearxngProvider`, `HttpJsonSearchProvider` with named result mappings,
  `provider_from_env`.
- `ResearchSession`: plan approval, budgets (pages, searches, bytes), deduplication by
  canonical URL and near-duplicate text, `aiwebkit.research_bundle` 1.0.0 export with its
  JSON Schema in `docs/`.
- Guidance block on every result from one wording table.
- Capability registry (`web.*`), gates per call or per approved plan, tool export in
  three shapes, coverage test.
- Tools: `tools/fetch.py`, `tools/search.py`, `tools/capabilities.py`,
  `tools/demo_offline.py`.
- Offline test suite on a local HTTP server; one opt-in live test.
