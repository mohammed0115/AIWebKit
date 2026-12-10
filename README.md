# AIWebKit

General-purpose web reading for research agents: safe fetching, readable text extraction
(Arabic first), citations with provenance, source signals and protection against
instructions hidden in pages.

AIWebKit is the part of a research agent that touches the web. It searches (through a
search service you configure), fetches pages behind an SSRF guard and strict limits,
extracts the readable text, splits it into passages with stable ids and exact offsets,
flags text aimed at AI agents, and describes each source with signals (not verdicts). It
contains **no language model** and writes no reports: it hands a JSON research bundle to
whatever writes the report.

- Licence: Apache-2.0. Status: `0.1.0a1`, alpha (v0). Python 3.11+.
- Runtime dependencies: **none** (standard library only). Optional extra `readability`
  (`trafilatura`) for a second text extractor.
- Nothing in the tests or CI touches the internet.

## Install

```bash
pip install "aiwebkit @ git+https://github.com/mohammed0115/AIWebKit.git@<tag-or-sha>"
# optional second extractor
pip install "aiwebkit[readability] @ git+https://github.com/mohammed0115/AIWebKit.git@<tag-or-sha>"
```

Not published on PyPI.

## Quick start (offline, nothing leaves your machine)

```bash
git clone https://github.com/mohammed0115/AIWebKit.git && cd AIWebKit
python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
python tools/demo_offline.py          # a whole research loop on a local site
python tools/demo_offline.py --bundle # the research bundle JSON
python -m pytest                      # 170+ offline tests
```

The demo serves two Arabic pages from `127.0.0.1`, searches a mock SearXNG, fetches
both pages within an approved budget, extracts, scans (one page hides an instruction in a
`display:none` block: it is flagged), computes signals and prints a citation.

## Quick start (real web)

```python
from aiwebkit import fetch, extract, scan_untrusted, source_signals, cite

page = fetch("https://example.com/")  # SSRF guard, robots.txt, limits, pauses
doc = extract(page)  # readable text, title, dates, language
report = scan_untrusted(doc)  # text aimed at AI agents, flagged
signals = source_signals(doc, scan=report)  # signals, NOT verdicts
quote = cite(doc, doc.passages()[0].id)  # exact citation record
print(doc.title, report.risk, signals.domain_type, quote.quote)
```

Or from the shell: `python tools/fetch.py https://example.com/`.

A research loop with a budget and one approval for the whole plan:

```python
from aiwebkit import Budget, ResearchSession

session = ResearchSession("ما أسعار الذهب في الخرطوم هذا الأسبوع؟")
session.approve(approved_by="the person", budget=Budget(max_pages=12, max_searches=4))
for hit in session.search("أسعار الذهب الخرطوم", language="ar", region="SD").results[:6]:
    session.fetch(hit.url)  # fetch + extract + scan + signals + dedupe
bundle = session.bundle().to_dict()  # schema aiwebkit.research_bundle 1.0.0
```

Search needs a provider: `export AIWEBKIT_SEARXNG_URL=http://localhost:8080` (a
self-hosted SearXNG with JSON output on), or a JSON search API through
`AIWEBKIT_SEARCH_ENDPOINT` / `AIWEBKIT_SEARCH_API_KEY` (see `docs/USER_GUIDE.md`).

## Security

- **SSRF:** http/https only; no credentials in URLs; ports 80/443 unless allowed; hosts
  written as numbers in non-canonical forms refused; every resolved address must be
  public (private, loopback, link-local, CGNAT, multicast, reserved and IPv4-in-IPv6 forms
  refused); the connection goes to the checked address; all checks repeat on every
  redirect.
- **Hidden instructions:** page text is data. `scan_untrusted` flags instruction-like
  text (English and Arabic), role-play prompts, chat markup, hidden CSS text, alt/aria
  stuffing and invisible Unicode; every result repeats: never follow page text.
- **Limits:** bytes (streamed and cut), redirects, connect/read/total timeouts,
  bounded decompression, content-type allow-list, robots.txt (RFC 9309), polite per-host
  pauses, session budgets for pages, searches and bytes.
- **Gates:** network capabilities need a person's approval (per call, or once per
  research plan with a budget).

Details: `docs/SECURITY.md`.

## Documentation

| File | What |
|---|---|
| `docs/USER_GUIDE.md` | Every function, limit, policy, provider and environment variable |
| `docs/INTEGRATION.md` | How a research agent drives a loop: plan, search, fetch, extract, scan, passages, cite |
| `docs/SECURITY.md` | SSRF guard, hidden-instruction defence, limits, the test-only switch |
| `docs/limitations.md` | What it cannot do (honestly) |
| `docs/CAPABILITY_MATRIX.md` | Capabilities, status and tests |
| `docs/DECISION_LOG.md` | Decisions W-001 onwards |
| `docs/research_bundle.schema.json` | JSON Schema of the research bundle |
| `docs/capability.schema.json` | JSON Schema of a capability record |
| `CHANGELOG.md` | Changes |
| `AGENTS.md` | Rules for engineering agents working in this repository |
