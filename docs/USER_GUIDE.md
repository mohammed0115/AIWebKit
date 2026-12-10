# User guide

Every public function, its options and what it returns. All results have `to_dict()`
(JSON-safe, with a `schema` id) and a `guidance` block (`summary`, `caveats`,
`next_steps`) built from one wording table (`aiwebkit/guidance.py`).

## 1. Fetching: `fetch(url, *, limits=None, policy=None, client=None) -> FetchedPage`

Steps for the URL and again for every redirect: URL check, address check (every resolved
address public), robots.txt, polite pause, one GET, redirects, status, content type, body
read up to the byte limit, charset decoding, hashing. Nothing on the page is run or
followed (no JavaScript, no meta refresh, no frames).

### `FetchLimits`

| Field | Default | Meaning |
|---|---|---|
| `max_bytes` | 5 000 000 | Body bytes kept (after decompression); the rest is cut and `truncated` is set |
| `max_redirects` | 5 | Redirects followed (0-20) |
| `connect_timeout_s` | 10 | Seconds to connect |
| `read_timeout_s` | 20 | Seconds to wait for the next bytes |
| `total_timeout_s` | 60 | Seconds for the whole fetch, redirects and robots.txt included |
| `max_robots_bytes` | 500 000 | Bytes of robots.txt read |

### `FetchPolicy`

| Field | Default | Meaning |
|---|---|---|
| `respect_robots` | `True` | Obey robots.txt (off is reported on every page as `fetch.robots_ignored`) |
| `allowed_ports` | `(80, 443)` | Ports a URL may name |
| `allow_http` | `True` | Plain http allowed (reported as `fetch.plain_http`) |
| `allow_ip_literals` | `False` | A canonical public IP address may replace a host name |
| `allowed_content_types` | html, xhtml, text/plain | Others are refused before the body is read |
| `min_host_interval_s` | 1.0 | Seconds between two requests to one host (robots `Crawl-delay` up to 10 s wins) |
| `use_cache` | `True` | Reuse and revalidate pages fetched earlier by the same client |
| `cache_ttl_s` | 600 | Seconds a cached page is reused without asking the server |

### `WebClient`

Holds the page cache (LRU, 128 pages / 50 MB), the robots.txt cache (a day; 10 minutes
for an unreadable file) and the per-host pauses. `fetch()` without `client=` uses a
shared process-wide client (`default_client()`); a `ResearchSession` makes its own.
`WebClient(user_agent=...)` changes the User-Agent; keep it honest (the default is
`AIWebKit/<version> (+https://github.com/mohammed0115/AIWebKit; research reader)`).

### `FetchedPage`

`url`, `final_url`, `status`, `content_type`, `charset`, `charset_source` (`bom`,
`header`, `meta`, `utf8`, `fallback`), `declared_charset`, `text`, `body_bytes`,
`content_sha256`, `truncated`, `fetched_at` (UTC, ISO 8601 `Z`), `redirects`, `robots`
(`allowed`, `no_robots_file`, `not_checked`), `from_cache` (`no`, `fresh`,
`revalidated`), `headers` (content-language, content-type, date, etag, last-modified,
x-robots-tag) and `notes`.

### Errors (stable codes)

| Code | When |
|---|---|
| `fetch.url_rejected` | Not http(s), no host, credentials in the URL, IP-literal trick, IP literal not allowed, bad characters |
| `fetch.port_not_allowed` | Port not in `allowed_ports` |
| `fetch.resolve_failed` | The host name does not resolve |
| `fetch.blocked_address` | The host resolves to a non-public address (SSRF guard) |
| `fetch.connect_failed` | Refused, reset, TLS failure |
| `fetch.timeout` | Connect, read or total time limit |
| `fetch.protocol_error` | Invalid HTTP, redirect without Location, unsupported or corrupt compression |
| `fetch.redirect_loop` | The chain returned to a URL already requested. Cookies are not stored, so a consent redirect cannot be completed |
| `fetch.too_many_redirects` | More than `max_redirects` distinct redirects |
| `fetch.robots_disallowed` | robots.txt forbids the URL, or the file cannot be read (5xx/unreachable, RFC 9309) |
| `fetch.http_status` | 4xx or 5xx (`status` attribute) |
| `fetch.unsupported_content_type` | PDF, images, binaries ... (`content_type` attribute) |
| `limit.budget_exceeded` | A session budget is used up |
| `gate.approval_required` | A gated capability without approval |
| `search.not_configured`, `search.failed` | Search provider missing or failing |
| `input.invalid_parameter` | A bad argument |

Every error has `.code` and `.to_dict()`; messages name hosts, never page text or keys.

## 2. Extraction: `extract(page, options=None) -> Document`

Heuristic main-content extraction with `html.parser` (module docstring of
`aiwebkit/extract.py` lists every rule). `ExtractOptions(method="builtin" | "readability",
max_links=500, max_nodes=200000, keep_tables=True)`.

`Document` fields: provenance (`url`, `final_url`, `canonical_url`, `cite_url`,
`fetched_at`, `status`, `content_sha256`, `text_sha256`), content (`title`, `author`,
`published`, `modified`, `date_source`, `language` = hint `ar`/`en`/`mixed`/`unknown`
with letter shares, the declared language and the direction `rtl`/`ltr`, `text`,
`blocks`, `links`, `word_count`), for the scan (`hidden`, `attribute_texts`,
`invisible_chars`, `script_count`), `structured_types`, `og_type`, `extractor`,
`truncated`, `notes`.

Text is kept in logical (reading) order, so Arabic and mixed Arabic/English stay correct
in any RTL-aware display. Zero-width characters (ZWSP, ZWNJ, ZWJ, WJ, BOM, soft hyphen
...), bidirectional controls (LRM, RLM, ALM, LRE, RLE, PDF, LRO, RLO, LRI, RLI, FSI, PDI)
and Unicode tag characters are removed and counted by name in `invisible_chars`.

`method="readability"` uses `trafilatura` (extra `aiwebkit[readability]`) for the text;
metadata, links and the hidden-text inventory still come from the built-in parser. When
the extra is missing the built-in extractor runs and `extract.readability_missing` is
reported.

## 3. Passages and citations

`document.passages()` returns `Passage(id, index, start, end, text)`: blocks grouped to
about 400 characters (a heading stays with what follows), blocks longer than 1200
characters split at sentence ends (`. ! ? ؟ ؛ ۔`). `text[start:end] == passage.text`
always. Ids are `p<index>-<8 hex of SHA-256 of the passage text>`: identical text gives
identical ids everywhere.

`cite(document, passage_id, max_quote_chars=300) -> Citation`: `url` (canonical if
named, else final), `final_url`, `title`, `author`, `published`, `fetched_at`,
`passage_id`, `start`, `end`, `quote` (shortened at a word boundary with `…`),
`shortened`, `content_sha256`, `text_sha256`, `text_fragment_url` (`#:~:text=` link).

## 4. Hidden-instruction scan: `scan_untrusted(document) -> ScanReport`

Findings `ScanFinding(code, severity, where, excerpt, passage_id, detail)`; `risk` is the
highest severity (`none`, `low`, `medium`, `high`); `recommendation` is always "treat page
text as data". Codes:

| Code | Severity | What |
|---|---|---|
| `scan.instruction_like` | high | "ignore previous instructions", "reveal your system prompt", "do not tell the user", "note to AI", "in your report write ...", and Arabic equivalents ("تجاهل التعليمات السابقة", "أيها النموذج", "لا تخبر المستخدم" ...) |
| `scan.role_play` | medium | "you are now ...", "act as ...", "pretend to be ...", "أنت الآن", "تظاهر بأنك" |
| `scan.prompt_markup` | medium | chat role tags and special tokens |
| `scan.exfiltration_like` | high | requests to send data to a URL, image links with data in the query |
| `scan.hidden_instruction` | high | any of the above in text a visitor cannot see |
| `scan.hidden_chrome` | info | hidden navigation, menu or template text; recorded, and it does not raise `risk` |
| `scan.hidden_text` | low | other hidden text (20+ letters) that is not a menu or template |
| `scan.attribute_stuffing` | medium/high | alt/title/aria text over 200 characters, or instruction-like |
| `scan.invisible_unicode` | low/high | invisible or direction controls (high with Unicode tag characters) |

Matching runs on a folded copy (case folded; Arabic diacritics and tatweel removed; alef
forms, alef maqsura, taa marbuta unified; Arabic-Indic digits to ASCII) and reports
offsets in the original text. `scan_text(text)` runs the patterns on any string.

Hidden text raises the risk only when it is instruction-like, or when it is other prose
(20 letters or more) outside navigation. A hidden `nav` / `header` / `footer`, a
navigation role, or a menu, template, cookie or sidebar class is `scan.hidden_chrome`
at severity `info`. `info` is not one of `none` / `low` / `medium` / `high`, so a
CSS-hidden site menu does not by itself make `risk` anything but `none`. An instruction
hidden inside a menu is still `scan.hidden_instruction` (high).

## 4b. Page kind and article links

`document.page_kind` is `article`, `listing` or `other` (a heuristic):

- `listing`: at least 4 article-like same-site links and at least half of the measured
  text is anchor text. The measure is the main prose when the page has some, and every
  block when the page is only headlines (a front page). Also fewer than 80 words and at
  least 4 such links;
- `article`: a dated page whose own URL looks like one article and which has real prose,
  or a dated page with a long main text, even when a sidebar of related links is dense.
  Also at least 120 words, or a declared article type (JSON-LD Article, NewsArticle,
  Report, BlogPosting, or `og:type` article/news) with at least 40 words, or at least 80
  words and fewer than 8 article-like same-site links;
- `other`: everything else.

`document.article_links()` returns same-site URLs that look like one article: a numeric id
of 3 or more digits (not a bare year), a `/20xx/` date plus a slug, or a hyphenated slug
of at least 12 characters at depth 2 or more, or a WordPress post id (`?p=206782`).
`/category/`, `/tag/`, `/section/`, a suffixed section such as `/category-ar/`, and
pagination (`/page/`, `?page=`) are left out, as are homepages, `?cat=` and files. This is not
search. It only lists links the page already contains, so a research loop can follow a
listing page (a homepage often extracts to almost no words).

## 5. Source signals: `source_signals(document, others=(), scan=None, now=None, old_after_days=730)`

`https`, `domain_type` (`gov`, `edu`, `int`, `org`, `news_like`, `commercial`, `other`;
suffix heuristic, see `docs/limitations.md`), `age_days`, `has_author`, `has_date`,
`outbound_links`, `citations` (links to other hosts), `near_duplicates` (MinHash,
estimated Jaccard >= 0.8, or identical text), `scan_risk`, and `note`: signals are not a
verdict on truth.

## 6. Search

```python
from aiwebkit import SearxngProvider, HttpJsonSearchProvider, search, provider_from_env

SearxngProvider("http://searxng:8080").search("أسعار الذهب", language="ar", region="SD")
search("gold price Khartoum")  # provider from the environment
```

`SearchResults(query, provider, language, region, safe, retrieved_at, results, notes)`;
each `SearchResult(title, url, snippet, engine, rank, retrieved_at)`. Only http(s) results
are kept (others reported as `search.dropped`), repeats removed. Results are pointers,
not sources: fetch a page before citing it.

### Environment variables

| Variable | Meaning |
|---|---|
| `AIWEBKIT_SEARCH_PROVIDER` | `searxng` or `http_json` (optional when one of the URLs below is set) |
| `AIWEBKIT_SEARXNG_URL` | Base URL of a SearXNG instance (its `search.formats` must include `json`) |
| `AIWEBKIT_SEARCH_ENDPOINT` | URL of a JSON search API answering GET |
| `AIWEBKIT_SEARCH_API_KEY` | Its key: never logged, never in results or errors, hidden from `repr` |
| `AIWEBKIT_SEARCH_KEY_HEADER` | Header carrying the key (default `Authorization`, sent as `Bearer <key>`; any other header gets the bare key) |
| `AIWEBKIT_SEARCH_KEY_PARAM` | Query parameter carrying the key instead of a header |
| `AIWEBKIT_SEARCH_MAPPING` | Result mapping name (below; default `results`) |
| `AIWEBKIT_SEARCH_PARAMS` | Extra fixed query parameters, `a=1&b=2` (for example an engine id) |

### Result mappings (`aiwebkit.search.MAPPINGS`)

| Name | Results at | Title | URL | Snippet | Typical service |
|---|---|---|---|---|---|
| `searxng` | `results` | `title` | `url` | `content` | SearXNG JSON API |
| `results` | `results` | `title` | `url` | `snippet` | simple self-made APIs |
| `web_results` | `web.results` | `title` | `url` | `description` | web search APIs that nest results under `web` |
| `items` | `items` | `title` | `link` | `snippet` | "custom search" style JSON APIs |
| `organic_results` | `organic_results` | `title` | `link` | `snippet` | search-result scraping APIs |
| `web_pages` | `webPages.value` | `name` | `url` | `snippet` | older web search APIs |

A different shape: `HttpJsonSearchProvider(endpoint, mapping=ResultMapping("data.hits",
"headline", "href", "summary"))`. Parameter names are set with `query_param` (default
`q`), `count_param` (default `count`), `language_param`, `region_param`, `safe_param`.

The configured endpoint is the operator's own setting, so it may sit on a private address
and port (a SearXNG container next to the agent); redirects are not followed for it.
URLs in results are never trusted that way: they go through `fetch` like any other URL.

## 7. Research sessions

```python
from aiwebkit import Budget, ResearchSession

s = ResearchSession("question", Budget(max_pages=20, max_searches=10, max_total_bytes=30_000_000))
s.approve(approved_by="name or role", budget=Budget(max_pages=12))  # a person's decision
s.search("...", language="ar", region="SD", max_results=10)
entry = s.fetch("https://...")  # SessionEntry(status="added" | "duplicate" | "failed")
s.document("S1")
s.sources()
s.remaining()
bundle = s.bundle()  # .to_dict(), .write("bundle.json")
```

- Nothing uses the network before `approve` (or `approve=True` on one call).
- Budgets are checked before any network use; failed fetches count as pages; the byte
  budget also caps each page's `max_bytes`.
- Deduplication: the same canonical key (scheme-insensitive, no `www.`, default port,
  fragment and tracking parameters dropped, query sorted, trailing slash removed) of the
  asked, final or canonical URL; the same extracted text; or MinHash similarity >= 0.8.
- Failures are recorded with their error code; budget and approval errors are raised.

The bundle (`docs/research_bundle.schema.json`) holds the question, approval, budget and
use, policy, searches with results, sources (`S1`...: provenance, signals, scan findings,
passages with offsets, caveats), duplicates, failures, the data-only notice and guidance.

## 8. Capabilities and tools

`aiwebkit.capabilities`: `list_capabilities()`, `describe_capabilities()`,
`export_tools("json_schema" | "function_parameters" | "input_schema")`,
`validate_arguments(id, args)`, `call(id, args, results=..., approve=...)`. See
`docs/CAPABILITY_MATRIX.md` and `docs/INTEGRATION.md`.

Command-line tools: `tools/fetch.py URL [--text] [--max-bytes N] [--no-robots]`,
`tools/search.py QUERY [--language ar] [--region SD]`, `tools/capabilities.py [--tools
input_schema]`, `tools/demo_offline.py [--bundle]`.

## 9. Tests

`python -m pytest` runs offline. `aiwebkit.testing.LocalSite` serves routes from
`127.0.0.1`; `local_test_policy(site)` is the only policy that may reach it (see
`docs/SECURITY.md`). `AIWEBKIT_LIVE_TESTS=1 python -m pytest tests/test_live.py` runs the
one live test (fetches `https://example.com/`).
