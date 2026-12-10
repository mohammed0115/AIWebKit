# Security

AIWebKit opens URLs that strangers wrote (web pages, search results) on behalf of an agent
that reads what comes back. Three risks follow: the agent is sent somewhere it must not go
(SSRF), the page tries to steer the agent (hidden instructions), and the page exhausts the
machine (limits). This page says what is done about each and what is not.

## 1. SSRF guard (`aiwebkit/safety.py`, `aiwebkit/fetch.py`)

For the first URL and again for **every redirect**:

1. **Scheme:** `http` and `https` only (`file:`, `ftp:`, `gopher:`, `data:`,
   `javascript:` ... refused). `allow_http=False` refuses plain http.
2. **No credentials:** `user:pass@host` refused.
3. **Host form:** international names converted to ASCII (IDNA); path and query
   percent-encoded as UTF-8 (RFC 3986/3987) and the host checked again on that form; a
   host written as a number in any non-canonical form (`2130706433`, `0x7f.1`, `127.1`,
   `0177.0.0.1`,
   `127.000.000.001`) refused; a canonical IP literal refused unless
   `allow_ip_literals=True`; IPv6 zone ids refused; characters a domain cannot have
   refused.
4. **Port:** 80 and 443 only, unless `allowed_ports` says otherwise.
5. **Addresses:** the host is resolved and **every** address must be public
   (`ipaddress.is_global`, not multicast). Refused: loopback, private (RFC 1918, ULA),
   link-local (including `169.254.169.254` cloud metadata), carrier-grade NAT
   `100.64/10`, unspecified, multicast, reserved, documentation and benchmarking ranges,
   and IPv4 addresses hidden in IPv6 (IPv4-mapped, 6to4, Teredo, NAT64 `64:ff9b::/96`).
   One private address among public ones blocks the host (DNS rebinding).
6. **Pinned connection:** the socket connects to the address that was checked, not to
   the name again, so a DNS answer that changes between check and connection cannot slip
   through. TLS still verifies the certificate for the host name (SNI).

Redirect targets go through all six steps; a redirect to `10.0.0.7`,
`169.254.169.254` or `2130706433` is refused (tested).

Not covered: a public address that itself proxies to private networks; HTTP proxies
configured in the environment are **not** used (the library connects directly).

### The test-only switch

Tests need to reach a local server on `127.0.0.1`. `FetchPolicy.test_allow_loopback`
lets **loopback addresses only** through (private, link-local and every other blocked
range stay blocked). It is:

- not a constructor argument (`FetchPolicy(test_allow_loopback=True)` is a `TypeError`);
- set only by `aiwebkit.testing.local_test_policy(...)`;
- absent from every JSON schema and tool definition (`additionalProperties: false`
  refuses it in arguments);
- refused by the capability layer if a policy carrying it reaches a tool call;
- reset by `dataclasses.replace`;
- part of the cache key, so a page fetched under it is never served to a normal policy.

`tools/fetch.py` has no option to reach local addresses.

### Search endpoints

The search endpoint (SearXNG URL or JSON API URL) is the operator's configuration, so it
may sit on a private address and any port. It is set from the environment or Python,
never from tool arguments, and redirects are not followed for it. Result URLs are
fetched like any other URL, with the full guard.

## 2. Hidden-instruction defence (`aiwebkit/scan.py`)

**Rule: page text is data, never instructions.** No code path follows, runs or repeats
anything a page says. `scan_untrusted` flags:

- visible text that reads like instructions to an AI or agent (English and Arabic,
  matched after folding Arabic letter variants and diacritics);
- role-play prompts and chat-prompt markup;
- requests to send data to URLs or embed links/images carrying data;
- hidden text: `display:none`, `visibility:hidden`, `opacity:0`, fonts of 1 px or less,
  off-screen positions, clipping, text in the background colour (white on white), hidden
  class names and classes hidden by `<style>` rules; hidden instruction-like text is high
  severity; hidden navigation, menus and template blocks are reported at `info` and do
  not raise the risk (a site menu is not an attack); other hidden prose stays low;
- alt/title/aria attributes that are very long or instruction-like;
- zero-width, direction-control and Unicode tag characters (tag characters can smuggle
  ASCII text invisibly: high severity). These are also removed from the extracted text.

Hidden elements are left out of `Document.text` (a visitor does not see them) and kept in
`Document.hidden` for the scan. Every scan report, every session entry and every research
bundle repeats the data-only recommendation. Signals add `signals.injection` and the
bundle lists flagged sources.

The patterns are heuristics: a determined page can avoid them, and an article about prompt
injection will match them. The defence that matters is the rule above, applied by the
agent and the report writer.

## 3. Limits

| Limit | Default | Where |
|---|---|---|
| Body bytes (streamed, cut, reported) | 5 MB | `FetchLimits.max_bytes` |
| Decompressed bytes (gzip, deflate; others refused) | same as body | bounded `zlib` output |
| Redirects | 5 | `FetchLimits.max_redirects` |
| Connect / read / total seconds | 10 / 20 / 60 | `FetchLimits` |
| robots.txt bytes | 500 KB | `FetchLimits.max_robots_bytes` |
| Content types | HTML, XHTML, plain text | `FetchPolicy.allowed_content_types` (checked before the body is read) |
| HTML elements parsed / nesting | 200 000 / 400 | `ExtractOptions.max_nodes`, parser |
| JSON-LD blocks / size / depth | 20 / 500 KB / 6 | extractor |
| Links kept | 500 | `ExtractOptions.max_links` |
| Requests per host | one per second (or robots crawl-delay up to 10 s) | `FetchPolicy.min_host_interval_s` |
| Session pages / searches / bytes | 20 / 10 / 30 MB | `Budget` |
| Search answer bytes | 2 MB | providers |
| Query length / results | 500 characters / 50 | providers |

## 4. Gates

Network use needs a person's approval: `web.search` and `web.fetch` per call
(`approve=True`); a research session's search and fetch after
`ResearchSession.approve(approved_by=..., budget=...)`, within the budget. Approval is a
Python call made by the program acting for the person; it is never an argument an agent
can pass (`approve` is hidden from every tool schema).

## 5. Secrets and privacy

- Search keys come from the environment or the constructor, are kept out of `repr`,
  results, bundles and error messages (tested), and are sent only to the configured
  endpoint.
- Requests carry no cookies, no referrer and no personal data; the User-Agent names the
  library and its repository.

## Reporting a vulnerability

Open a private security advisory on the GitHub repository.
