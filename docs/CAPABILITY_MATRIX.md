# Capability matrix (v0, 0.1.0a1)

Status values: **implemented** = code + unit tests; **verified (synthetic)** = checked
against expected values on invented pages served by a local HTTP server; **verified
(real)** = checked on real web pages with human expectations. Nothing is *verified (real)*
yet (L13).

## Functions

| # | Capability | API | Status | Tests (file) | Notes |
|---|---|---|---|---|---|
| w1 | URL rules: scheme, credentials, ports, IDNA, non-canonical numeric hosts, IP-literal policy | `check_url` | verified (synthetic) | test_safety | 21 rejected URL forms |
| w2 | Address rules incl. IPv4-in-IPv6; every resolved address must be public | `address_problem`, `resolve_host` | verified (synthetic) | test_safety | resolver replaced in tests; DNS-rebinding mix blocked |
| w3 | Pinned connection to the checked address, TLS with SNI | `WebClient` | implemented | test_fetch (local http) | TLS path not exercised offline |
| w4 | Redirects re-checked (private IP, metadata IP, numeric trick, ftp, loop, no Location, max) | `fetch` | verified (synthetic) | test_fetch | |
| w5 | robots.txt (RFC 9309: groups, 4xx allow, 5xx deny), crawl-delay, cache, switch reported | `fetch` | verified (synthetic) | test_fetch | |
| w6 | Polite per-host pause | `WebClient` | verified (synthetic) | test_fetch | fake clock |
| w7 | Byte limit, stream and cut; bounded gzip/deflate; br refused | `FetchLimits.max_bytes` | verified (synthetic) | test_fetch | gzip bomb 5 MB -> 50 KB |
| w8 | Read and total timeouts | `FetchLimits` | verified (synthetic) | test_fetch | slow and trickling server |
| w9 | Content-type allow-list, sniffing untyped HTML | `FetchPolicy.allowed_content_types` | verified (synthetic) | test_fetch | PDF/PNG/binary refused |
| w10 | Charset: BOM, header, meta, UTF-8, Windows-1256 fallback, mismatch | `decode_body` | verified (synthetic) | test_fetch | |
| w11 | Cache with ETag / Last-Modified revalidation, keyed by policy | `WebClient` | verified (synthetic) | test_fetch | |
| w12 | Error status, stable error codes, pickle | `ERROR_CODES` | verified (synthetic) | test_fetch, test_errors | |
| e1 | Main content (article/main/score/body), boilerplate removed | `extract` | verified (synthetic) | test_extract | Arabic and English fixtures |
| e2 | Hidden elements removed and kept (7 forms) | `Document.hidden` | verified (synthetic) | test_extract | |
| e3 | Invisible/bidi/tag characters removed and counted | `Document.invisible_chars` | verified (synthetic) | test_extract | |
| e4 | Title, author, dates (JSON-LD, meta, itemprop, time), canonical | `extract` | verified (synthetic) | test_extract | |
| e5 | Language hint and direction (Arabic aware) | `Document.language` | verified (synthetic) | test_extract | |
| e6 | Links (absolute, external flag, capped) | `Document.links` | verified (synthetic) | test_extract | |
| e7 | Plain-text pages; JavaScript-only pages reported | `extract` | verified (synthetic) | test_extract | |
| e8 | Optional second extractor | `ExtractOptions(method="readability")` | implemented | test_extract (CI extras job) | needs `aiwebkit[readability]` |
| p1 | Passages: stable ids, exact offsets, sentence splits (Arabic marks) | `Document.passages` | verified (synthetic) | test_extract | |
| p2 | Citation records with hashes, short quote, text fragment | `cite` | verified (synthetic) | test_extract | |
| s1 | Instruction-like, role-play, markup, exfiltration (EN + AR, folded) | `scan_text` | verified (synthetic) | test_scan | 14 + 8 phrases, 3 negatives |
| s2 | Hidden instructions, hidden text, attribute stuffing, invisible Unicode | `scan_untrusted` | verified (synthetic) | test_scan | |
| g1 | Signals: https, domain type, age, author, date, citations, scan risk | `source_signals` | verified (synthetic) | test_signals | 15 domain cases |
| g2 | MinHash near-duplicates, deterministic across processes | `minhash` | verified (synthetic) | test_signals | |
| q1 | SearXNG JSON provider | `SearxngProvider` | verified (synthetic) | test_search | mock answers |
| q2 | Generic JSON search provider, mappings, keys never leak | `HttpJsonSearchProvider` | verified (synthetic) | test_search | |
| q3 | Provider from environment | `provider_from_env` | verified (synthetic) | test_search | |
| r1 | Session: approval, budgets, dedupe (URL, text, near), failures | `ResearchSession` | verified (synthetic) | test_session | |
| r2 | Research bundle 1.0.0, schema in docs equal to code | `ResearchSession.bundle` | verified (synthetic) | test_session | |
| c1 | Capability registry from code, coverage, schemas, gates, tool export | `aiwebkit.capabilities` | verified (synthetic) | test_capabilities | |
| c2 | Guidance on every result, every code worded | `aiwebkit.guidance` | verified (synthetic) | test_guidance | |
| t1 | Tools: fetch, search, capabilities, offline demo | `tools/` | verified (synthetic) | test_tools | |
| x1 | Live fetch of a stable public page | — | opt-in | test_live | `AIWEBKIT_LIVE_TESTS=1` |

## Agent capabilities (`aiwebkit.capabilities`)

| Id | Gate | Side effects | Output |
|---|---|---|---|
| `web.search` | per call | network | `aiwebkit.search_results/1` |
| `web.fetch` | per call | network | `aiwebkit.fetched_page/1` |
| `web.extract` | — | none | `aiwebkit.document/1` |
| `web.scan` | — | none | `aiwebkit.scan_report/1` |
| `web.signals` | — | none | `aiwebkit.source_signals/1` |
| `web.passages` | — | none | passages of `aiwebkit.document/1` |
| `web.cite` | — | none | `aiwebkit.citation/1` |
| `web.session.create` | — | session_state | `ResearchSession` |
| `web.session.search` | approved plan | network, session_state | `aiwebkit.search_results/1` |
| `web.session.fetch` | approved plan | network, session_state | `SessionEntry` |
| `web.session.document` | — | none | `aiwebkit.document/1` |
| `web.session.bundle` | — | none | `aiwebkit.research_bundle/1.0.0` |

Rule (tested): a capability is gated exactly when it uses the network.
