"""A research session: fetched sources within a budget, exported as one JSON bundle.

``ResearchSession`` holds what a research loop gathers: search results, documents (each
with its passages, scan report and signals), duplicates that were skipped and URLs that
failed. It enforces a ``Budget`` (pages, searches, total bytes) BEFORE any network use,
deduplicates by canonical URL and by near-duplicate text (MinHash), and exports
``bundle()``: the ``aiwebkit.research_bundle`` 1.0.0 document a report writer reads
(``docs/research_bundle.schema.json``, kept equal to ``RESEARCH_BUNDLE_JSON_SCHEMA`` by a
test).

Approval: network use needs a person's approval. The program acting for the person calls
``session.approve(...)`` once for a whole research plan (with its budget); after that the
session's search and fetch run without a per-call approval, and stop at the budget. An
approval is never granted through a tool call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ._version import __version__
from .errors import AIWebKitError, ApprovalRequiredError, BudgetExceededError, InvalidParameterError
from .extract import Document, ExtractOptions, extract
from .fetch import FetchLimits, FetchPolicy, WebClient, utc_now
from .guidance import (
    GUIDANCE_JSON_SCHEMA,
    Guidance,
    Note,
    guidance_from_notes,
    next_step_text,
    summary_text,
)
from .scan import RISK_LEVELS, ScanReport, scan_untrusted
from .search import SearchProvider, SearchResults, provider_from_env
from .signals import DUPLICATE_THRESHOLD, MinHash, SourceSignals, minhash, source_signals

__all__ = [
    "BUNDLE_SCHEMA",
    "BUNDLE_VERSION",
    "RESEARCH_BUNDLE_JSON_SCHEMA",
    "Budget",
    "PlanApproval",
    "ResearchBundle",
    "ResearchSession",
    "SessionEntry",
    "canonical_key",
    "create_session",
]

BUNDLE_SCHEMA = "aiwebkit.research_bundle"
BUNDLE_VERSION = "1.0.0"
_TRACKING = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "ref_src", "igshid")


@dataclass(frozen=True, slots=True)
class Budget:
    """Limits of one research session. ``max_pages``: fetch attempts (failures count:
    they used the network). ``max_searches``: search calls. ``max_total_bytes``: body
    bytes over all pages."""

    max_pages: int = 20
    max_searches: int = 10
    max_total_bytes: int = 30_000_000

    def __post_init__(self) -> None:
        for name in ("max_pages", "max_searches", "max_total_bytes"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise InvalidParameterError(f"Budget.{name} must be an integer >= 0")

    def to_dict(self) -> dict[str, int]:
        """JSON-safe mapping."""
        return {
            "max_pages": self.max_pages,
            "max_searches": self.max_searches,
            "max_total_bytes": self.max_total_bytes,
        }


@dataclass(frozen=True, slots=True)
class PlanApproval:
    """A person's approval of a research plan: network use within ``budget``.
    ``approved_by``: who approved (a role or a name the host program records)."""

    budget: Budget
    approved_by: str
    approved_at: str
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {
            "budget": self.budget.to_dict(),
            "approved_by": self.approved_by,
            "approved_at": self.approved_at,
            "note": self.note,
        }


def canonical_key(url: str) -> str:
    """The deduplication key of a URL: lower-case scheme and host, no ``www.``, no default
    port, no fragment, tracking parameters (``utm_*``, ``fbclid`` ...) removed, the rest of
    the query sorted, a trailing slash removed."""
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower().removeprefix("www.")
    port = p.port
    if port is not None and port not in (80, 443):
        host = f"{host}:{port}"
    query = sorted(
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=True)
        if not k.lower().startswith(_TRACKING)
    )
    path = p.path.rstrip("/") or "/"
    return urlunsplit(
        (
            "https" if p.scheme.lower() in ("http", "https") else p.scheme.lower(),
            host,
            path,
            urlencode(query),
            "",
        )
    )


@dataclass(frozen=True, slots=True)
class SessionEntry:
    """What happened to one URL in a session. ``status``: ``added``, ``duplicate`` or
    ``failed``. ``source_id``: ``S1``, ``S2`` ... for added sources."""

    url: str
    status: str
    source_id: str | None = None
    document: Document | None = None
    scan: ScanReport | None = None
    signals: SourceSignals | None = None
    duplicate_of: str | None = None
    duplicate_kind: str | None = None
    similarity: float | None = None
    error_code: str | None = None
    error_message: str | None = None

    @property
    def notes(self) -> tuple[Note, ...]:
        """What a reader should know about this entry."""
        if self.status == "duplicate":
            return (
                Note(
                    "session.duplicate",
                    {"kind": self.duplicate_kind, "duplicate_of": self.duplicate_of},
                ),
            )
        if self.status == "failed":
            return (Note("session.failed", {"error_code": self.error_code}),)
        out: list[Note] = []
        if self.document is not None:
            out += list(self.document.notes)
        if self.scan is not None:
            out += list(self.scan.notes())
        if self.signals is not None:
            out += list(self.signals.notes)
        return tuple(out)

    @property
    def guidance(self) -> Guidance:
        """Plain-language guidance for this entry."""
        if self.status == "added" and self.document is not None and self.scan is not None:
            summary = summary_text(
                "session.entry",
                source_id=self.source_id,
                words=self.document.word_count,
                passages=len(self.document.passages()),
                risk=self.scan.risk,
            )
            return guidance_from_notes(summary, self.notes, ("scan.advice.data_only",))
        return guidance_from_notes(f"{self.url}: {self.status}.", self.notes)

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        out: dict[str, Any] = {
            "url": self.url,
            "status": self.status,
            "source_id": self.source_id,
            "duplicate_of": self.duplicate_of,
            "duplicate_kind": self.duplicate_kind,
            "similarity": self.similarity,
            "error_code": self.error_code,
            "error_message": self.error_message,
        }
        if self.document is not None:
            out["source"] = _source_dict(self)
        out["guidance"] = self.guidance.to_dict()
        return out


def _source_dict(entry: SessionEntry) -> dict[str, Any]:
    doc, scan, sig = entry.document, entry.scan, entry.signals
    assert doc is not None
    assert scan is not None
    assert sig is not None
    return {
        "source_id": entry.source_id,
        "url": doc.url,
        "final_url": doc.final_url,
        "canonical_url": doc.canonical_url,
        "cite_url": doc.cite_url,
        "title": doc.title,
        "author": doc.author,
        "published": doc.published,
        "modified": doc.modified,
        "fetched_at": doc.fetched_at,
        "status": doc.status,
        "content_sha256": doc.content_sha256,
        "text_sha256": doc.text_sha256,
        "language": doc.language.hint,
        "word_count": doc.word_count,
        "truncated": doc.truncated,
        "extractor": doc.extractor,
        "signals": {
            k: v
            for k, v in sig.to_dict().items()
            if k not in ("schema", "notes", "guidance", "url")
        },
        "scan": {
            "risk": scan.risk,
            "findings": [f.to_dict() for f in scan.findings],
        },
        "passages": [p.to_dict() for p in doc.passages()],
        "caveats": [n.to_dict()["text"] for n in entry.notes],
    }


@dataclass(frozen=True, slots=True)
class ResearchBundle:
    """The JSON bundle of a session (``to_dict``; schema ``aiwebkit.research_bundle``)."""

    data: dict[str, Any] = field(repr=False)

    def to_dict(self) -> dict[str, Any]:
        """The bundle as JSON-safe data."""
        return self.data

    def write(self, path: str | Path) -> Path:
        """Write the bundle as UTF-8 JSON to ``path``; returns the path."""
        target = Path(path)
        target.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8"
        )
        return target


class ResearchSession:
    """Sources of one research question within a budget (see the module docstring).

    ``question``: the research question (kept in the bundle). ``budget``: the Budget asked
    for; an approval may set a smaller one. ``policy`` / ``limits``: fetch policy and limits
    for every page. ``client``: the WebClient (its cache and polite pauses).
    ``provider``: the search provider (default: from the environment when first needed).
    ``extract_options``: ExtractOptions for every page.
    """

    def __init__(
        self,
        question: str = "",
        budget: Budget | None = None,
        *,
        policy: FetchPolicy | None = None,
        limits: FetchLimits | None = None,
        client: WebClient | None = None,
        provider: SearchProvider | None = None,
        extract_options: ExtractOptions | None = None,
    ) -> None:
        self.question = question
        self.budget = budget or Budget()
        self.policy = policy or FetchPolicy()
        self.limits = limits or FetchLimits()
        self.client = client or WebClient()
        self._provider = provider
        self.extract_options = extract_options or ExtractOptions()
        self.created_at = utc_now()
        self.approval: PlanApproval | None = None
        self.entries: list[SessionEntry] = []
        self.searches: list[SearchResults] = []
        self.pages_used = 0
        self.searches_used = 0
        self.bytes_used = 0
        self._keys: dict[str, str] = {}
        self._hashes: list[tuple[str, MinHash, str]] = []

    # -- approval ------------------------------------------------------------------------

    def approve(
        self, *, approved_by: str, budget: Budget | None = None, note: str = ""
    ) -> PlanApproval:
        """Record a person's approval of the research plan: network use within
        ``budget`` (default: the session's). Python only, never a tool call."""
        if not approved_by.strip():
            raise InvalidParameterError("approved_by must name who approved")
        chosen = budget or self.budget
        self.budget = chosen
        self.approval = PlanApproval(chosen, approved_by.strip(), utc_now(), note)
        return self.approval

    @property
    def approved(self) -> bool:
        """Whether a person approved this session's plan."""
        return self.approval is not None

    def _need_approval(self, approve: bool) -> None:
        if not (approve or self.approved):
            raise ApprovalRequiredError(
                "network use needs a person's approval: call session.approve(...) for the "
                "research plan (or approve this call)"
            )

    # -- budget --------------------------------------------------------------------------

    def _spend(self, name: str, used: int, limit: int) -> None:
        if used >= limit:
            raise BudgetExceededError(
                f"the {name} budget is used up ({used} of {limit})",
                limit_name=f"Budget.max_{name}",
                limit_value=limit,
                observed_value=used,
                unit=name,
            )

    def remaining(self) -> dict[str, int]:
        """What is left of each budget."""
        return {
            "pages": self.budget.max_pages - self.pages_used,
            "searches": self.budget.max_searches - self.searches_used,
            "bytes": self.budget.max_total_bytes - self.bytes_used,
        }

    # -- work ----------------------------------------------------------------------------

    def search(
        self,
        query: str,
        language: str | None = None,
        region: str | None = None,
        max_results: int = 10,
        approve: bool = False,
    ) -> SearchResults:
        """Search within the session's budget (needs the plan approval).

        ``query``: the search words. ``language``: e.g. ``ar``. ``region``: e.g. ``SD``.
        ``max_results``: 1-50. ``approve``: a person approved this one call.
        """
        self._need_approval(approve)
        self._spend("searches", self.searches_used, self.budget.max_searches)
        provider = self._provider or provider_from_env()
        self._provider = provider
        self.searches_used += 1
        results = provider.search(query, language=language, region=region, max_results=max_results)
        self.searches.append(results)
        return results

    def fetch(self, url: str, approve: bool = False) -> SessionEntry:
        """Fetch, extract, scan and weigh one URL, and add it unless it duplicates a source
        already held. Failures are recorded, not raised (budget and approval errors are).

        ``url``: the page to read. ``approve``: a person approved this one call.
        """
        self._need_approval(approve)
        key = canonical_key(url)
        if key in self._keys:
            return self._record(
                SessionEntry(
                    url,
                    "duplicate",
                    duplicate_of=self._keys[key],
                    duplicate_kind="same_url",
                    similarity=1.0,
                )
            )
        self._spend("pages", self.pages_used, self.budget.max_pages)
        room = self.budget.max_total_bytes - self.bytes_used
        if room <= 0:
            self._spend("total_bytes", self.bytes_used, self.budget.max_total_bytes)
        limits = FetchLimits(
            **{**_fields(self.limits), "max_bytes": max(1, min(self.limits.max_bytes, room))}
        )
        self.pages_used += 1
        try:
            page = self.client.fetch(url, limits=limits, policy=self.policy)
        except AIWebKitError as exc:
            return self._record(
                SessionEntry(url, "failed", error_code=exc.code, error_message=str(exc))
            )
        self.bytes_used += page.body_bytes
        doc = extract(page, self.extract_options)
        for other_key in {canonical_key(doc.final_url), canonical_key(doc.cite_url)}:
            if other_key in self._keys:
                self._keys.setdefault(key, self._keys[other_key])
                return self._record(
                    SessionEntry(
                        url,
                        "duplicate",
                        duplicate_of=self._keys[other_key],
                        duplicate_kind="same_url",
                        similarity=1.0,
                    )
                )
        signature = minhash(doc.text)
        for source_id, other_sig, text_hash in self._hashes:
            if text_hash == doc.text_sha256 and doc.text:
                return self._record(
                    SessionEntry(
                        url,
                        "duplicate",
                        duplicate_of=source_id,
                        duplicate_kind="same_text",
                        similarity=1.0,
                    )
                )
            sim = signature.similarity(other_sig)
            if sim >= DUPLICATE_THRESHOLD:
                return self._record(
                    SessionEntry(
                        url,
                        "duplicate",
                        duplicate_of=source_id,
                        duplicate_kind="near_duplicate",
                        similarity=round(sim, 4),
                    )
                )
        source_id = f"S{len(self._hashes) + 1}"
        scan = scan_untrusted(doc)
        signals = source_signals(doc, scan=scan)
        for k in {key, canonical_key(doc.final_url), canonical_key(doc.cite_url)}:
            self._keys[k] = source_id
        self._hashes.append((source_id, signature, doc.text_sha256))
        return self._record(SessionEntry(url, "added", source_id, doc, scan, signals))

    def _record(self, entry: SessionEntry) -> SessionEntry:
        self.entries.append(entry)
        return entry

    def sources(self) -> list[SessionEntry]:
        """The added sources, in the order they were added."""
        return [e for e in self.entries if e.status == "added"]

    def document(self, source_id: str) -> Document:
        """The document of one added source.

        ``source_id``: ``S1``, ``S2`` ... as given when the source was added.
        """
        for e in self.sources():
            if e.source_id == source_id and e.document is not None:
                return e.document
        raise InvalidParameterError(f"no source {source_id!r} in this session")

    # -- export --------------------------------------------------------------------------

    def bundle(self) -> ResearchBundle:
        """The session as one JSON bundle (``aiwebkit.research_bundle`` 1.0.0)."""
        sources = self.sources()
        duplicates = [e for e in self.entries if e.status == "duplicate"]
        failures = [e for e in self.entries if e.status == "failed"]
        flagged = [
            e.source_id
            for e in sources
            if e.scan is not None and RISK_LEVELS.index(e.scan.risk) >= RISK_LEVELS.index("medium")
        ]
        notes: list[Note] = []
        if len(sources) < 2:
            notes.append(Note("session.few_sources", {"count": len(sources)}))
        if flagged:
            notes.append(
                Note(
                    "session.flagged",
                    {"count": len(flagged), "sources": ", ".join(str(s) for s in flagged)},
                )
            )
        if duplicates:
            notes.append(Note("session.duplicates", {"count": len(duplicates)}))
        if failures:
            notes.append(Note("session.failures", {"count": len(failures)}))
        for name, used, limit in (
            ("pages", self.pages_used, self.budget.max_pages),
            ("searches", self.searches_used, self.budget.max_searches),
            ("total bytes", self.bytes_used, self.budget.max_total_bytes),
        ):
            if used >= limit:
                notes.append(Note("session.budget", {"budget": name, "used": used, "limit": limit}))
        passages = sum(len(e.document.passages()) for e in sources if e.document is not None)
        summary = summary_text(
            "session",
            sources=len(sources),
            passages=passages,
            duplicates=len(duplicates),
            failures=len(failures),
            pages_used=self.pages_used,
            max_pages=self.budget.max_pages,
        )
        guidance = guidance_from_notes(
            summary, notes, ("session.advice.compare", "scan.advice.data_only")
        )
        notice = next_step_text("scan.advice.data_only")
        data: dict[str, Any] = {
            "schema": BUNDLE_SCHEMA,
            "schema_version": BUNDLE_VERSION,
            "library": {"name": "aiwebkit", "version": __version__},
            "created_at": self.created_at,
            "exported_at": utc_now(),
            "question": self.question,
            "approval": None if self.approval is None else self.approval.to_dict(),
            "budget": {
                **self.budget.to_dict(),
                "pages_used": self.pages_used,
                "searches_used": self.searches_used,
                "bytes_used": self.bytes_used,
            },
            "policy": {
                "respect_robots": self.policy.respect_robots,
                "allow_http": self.policy.allow_http,
                "user_agent": self.client.user_agent,
            },
            "searches": [
                {
                    "query": s.query,
                    "provider": s.provider,
                    "language": s.language,
                    "region": s.region,
                    "retrieved_at": s.retrieved_at,
                    "results": [r.to_dict() for r in s.results],
                }
                for s in self.searches
            ],
            "sources": [_source_dict(e) for e in sources],
            "duplicates": [
                {
                    "url": e.url,
                    "duplicate_of": e.duplicate_of,
                    "kind": e.duplicate_kind,
                    "similarity": e.similarity,
                }
                for e in duplicates
            ],
            "failures": [
                {"url": e.url, "error_code": e.error_code, "message": e.error_message}
                for e in failures
            ],
            "notice": notice,
            "guidance": guidance.to_dict(),
        }
        return ResearchBundle(data)


def _fields(obj: Any) -> dict[str, Any]:
    return {f: getattr(obj, f) for f in obj.__dataclass_fields__}


def create_session(
    question: str = "", budget: Budget | None = None, respect_robots: bool = True
) -> ResearchSession:
    """Start a research session (no network use; search and fetch need the plan approval).

    ``question``: the research question, kept in the bundle. ``budget``: Budget fields to
    change. ``respect_robots``: obey robots.txt (switching it off is reported).
    """
    return ResearchSession(question, budget, policy=FetchPolicy(respect_robots=respect_robots))


_S: dict[str, Any] = {"type": "string"}
_NS: dict[str, Any] = {"type": ["string", "null"]}
_I: dict[str, Any] = {"type": "integer", "minimum": 0}
_NI: dict[str, Any] = {"type": ["integer", "null"]}
_B: dict[str, Any] = {"type": "boolean"}
_SS: dict[str, Any] = {"type": "array", "items": _S}


def _obj(props: dict[str, Any], *, extra: bool = False) -> dict[str, Any]:
    return {
        "type": "object",
        "required": sorted(props),
        "properties": props,
        "additionalProperties": extra,
    }


_PASSAGE = _obj(
    {
        "id": {"type": "string", "pattern": r"^p\d{4}-[0-9a-f]{8}$"},
        "index": _I,
        "start": _I,
        "end": _I,
        "text": _S,
    }
)
_FINDING = _obj(
    {
        "code": {"type": "string", "pattern": r"^scan\."},
        "severity": {"enum": ["info", "low", "medium", "high"]},
        "where": {"enum": ["text", "hidden", "attribute", "characters"]},
        "passage_id": _NS,
        "detail": _S,
        "excerpt": _S,
    }
)
_SIGNALS = _obj(
    {
        "https": _B,
        "domain_type": {"enum": ["gov", "edu", "int", "org", "news_like", "commercial", "other"]},
        "age_days": _NI,
        "has_author": _B,
        "has_date": _B,
        "outbound_links": _I,
        "citations": _I,
        "near_duplicates": {
            "type": "array",
            "items": _obj({"url": _S, "similarity": {"type": "number"}, "exact": _B}),
        },
        "scan_risk": {"type": ["string", "null"]},
        "note": _S,
    }
)
_SOURCE = _obj(
    {
        "source_id": {"type": "string", "pattern": r"^S\d+$"},
        "url": _S,
        "final_url": _S,
        "canonical_url": _NS,
        "cite_url": _S,
        "title": _S,
        "author": _NS,
        "published": _NS,
        "modified": _NS,
        "fetched_at": _S,
        "status": _I,
        "content_sha256": {"type": "string", "pattern": r"^[0-9a-f]{64}$"},
        "text_sha256": {"type": "string", "pattern": r"^[0-9a-f]{64}$"},
        "language": {"enum": ["ar", "en", "mixed", "unknown"]},
        "word_count": _I,
        "truncated": _B,
        "extractor": {"enum": ["builtin", "readability", "plain_text"]},
        "signals": _SIGNALS,
        "scan": _obj(
            {"risk": {"enum": list(RISK_LEVELS)}, "findings": {"type": "array", "items": _FINDING}}
        ),
        "passages": {"type": "array", "items": _PASSAGE},
        "caveats": _SS,
    }
)
_RESULT = _obj(
    {"title": _S, "url": _S, "snippet": _S, "engine": _S, "rank": _I, "retrieved_at": _S}
)

#: JSON Schema (draft 2020-12) of ``ResearchBundle.to_dict()``
#: (``docs/research_bundle.schema.json``).
RESEARCH_BUNDLE_JSON_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": f"{BUNDLE_SCHEMA}/{BUNDLE_VERSION}",
    "title": "AIWebKit research bundle",
    **_obj(
        {
            "schema": {"const": BUNDLE_SCHEMA},
            "schema_version": {"const": BUNDLE_VERSION},
            "library": _obj({"name": {"const": "aiwebkit"}, "version": _S}),
            "created_at": _S,
            "exported_at": _S,
            "question": _S,
            "approval": {
                "anyOf": [
                    {"type": "null"},
                    _obj(
                        {
                            "budget": {"type": "object"},
                            "approved_by": _S,
                            "approved_at": _S,
                            "note": _S,
                        }
                    ),
                ]
            },
            "budget": _obj(
                {
                    "max_pages": _I,
                    "max_searches": _I,
                    "max_total_bytes": _I,
                    "pages_used": _I,
                    "searches_used": _I,
                    "bytes_used": _I,
                }
            ),
            "policy": _obj({"respect_robots": _B, "allow_http": _B, "user_agent": _S}),
            "searches": {
                "type": "array",
                "items": _obj(
                    {
                        "query": _S,
                        "provider": _S,
                        "language": _NS,
                        "region": _NS,
                        "retrieved_at": _S,
                        "results": {"type": "array", "items": _RESULT},
                    }
                ),
            },
            "sources": {"type": "array", "items": _SOURCE},
            "duplicates": {
                "type": "array",
                "items": _obj(
                    {
                        "url": _S,
                        "duplicate_of": _S,
                        "kind": {"enum": ["same_url", "same_text", "near_duplicate"]},
                        "similarity": {"type": ["number", "null"]},
                    }
                ),
            },
            "failures": {
                "type": "array",
                "items": _obj({"url": _S, "error_code": _S, "message": _S}),
            },
            "notice": _S,
            "guidance": GUIDANCE_JSON_SCHEMA,
        }
    ),
}
