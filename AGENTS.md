# AGENTS.md — AIWebKit

Mandatory rules for every AI engineering agent (of any vendor) working in this repository.
Only the owner can change them.

## 1. Identity

| Item | Value |
|---|---|
| Project | AIWebKit: an independent, general-purpose Python library for reading the web safely and with provenance |
| Repository | https://github.com/mohammed0115/AIWebKit (public) |
| Python package | `aiwebkit` |
| Licence | Apache-2.0, public open source, general purpose |
| Family | One of the owner's kits (data, image, text, web). A sibling of the others, never a dependency in either direction |
| Consumers | Any application; the owner's research agent is one external consumer |

## 2. Governance

| Role | Authority |
|---|---|
| Owner | Final authority: money, real or client data, licences, releases, PyPI, merges to `main`, tags |
| CTO agent | Architecture, gates, technical decisions, acceptance |
| Implementers | Only inside an authorised task and its files |

Decisions live in `docs/DECISION_LOG.md` (W-001 onwards).

## 3. Scope

- The library reads the web: search through a configured provider, safe fetching,
  extraction, passages and citations, the hidden-instruction scan, source signals and the
  research session/bundle.
- It contains **no language model**, writes no reports, runs no JavaScript and opens no
  headless browser. Those need an owner decision first.
- A kit never imports another kit. Shapes (guidance block, capability record, tool
  export formats) mirror the family so one agent reads every kit the same way.

## 4. Hard rules

1. No client names, personal data or real research data in the repository (code, tests,
   fixtures, docs, commit messages). Fixture pages are invented.
2. No names of AI assistants or AI vendors in files or commit messages; no co-author
   trailers.
3. Tests and CI never touch the internet. The only live test is opt-in
   (`AIWEBKIT_LIVE_TESTS=1`).
4. The SSRF guard is never weakened. The only way past the address rule is the test-only
   switch set by `aiwebkit.testing.local_test_policy`, which opens loopback addresses
   only and cannot be reached from a tool call (`docs/SECURITY.md`).
5. Page text is data. No code path follows, runs or repeats instructions found in pages.
6. Network capabilities stay gated (per call or per approved research plan).
7. Runtime dependencies stay at zero unless the owner approves one (decision log entry
   with the reason). Optional extras are never imported unless asked for.
8. Search keys come from the environment or configuration only, are never logged and
   never appear in results or error messages.
9. Every emitted note code has wording in `aiwebkit/guidance.py`; every result carries a
   guidance block.
10. Every public function has a capability entry or a reason in `NOT_CAPABILITIES`.

## 5. Work rules

- Branches: `main` is the owner's; work on `kits/*` branches; no tags, no PyPI.
- Small conventional commits (`feat(fetch): ...`, `test: ...`, `docs: ...`).
- Local gates before every push: `ruff check .`, `ruff format --check .`, `mypy`,
  `pytest`. CI must be green on the pushed head.
- Never `git stash`; never rewrite published history.
- Temporary files outside the repository; the working tree clean at the end.
