"""Source signals: facts about a page that help weigh it. Signals, NOT verdicts.

``source_signals(document, others=(), scan=None, now=None, old_after_days=730)``:

* ``https``: the final URL uses https;
* ``domain_type`` (a suffix heuristic, not the Public Suffix List, see
  ``docs/limitations.md``): ``gov`` (``.gov``, ``.gov.xx``, ``.gouv.xx``, ``.gob.xx``,
  ``.go.xx``, ``.mil``), ``edu`` (``.edu``, ``.edu.xx``, ``.ac.xx``), ``int`` (``.int``),
  ``org`` (``.org``, ``.org.xx``, ``.ngo``), ``news_like`` (structured data or Open Graph
  says it is a news article, or the host or path has a news word), ``commercial``
  (``.com``, ``.com.xx``, ``.co.xx``, ``.biz``), else ``other``;
* ``age_days``: days since the published date (or the modified date), ``None`` if neither;
* ``has_author``, ``has_date``;
* ``outbound_links`` and ``citations`` (links to other hosts) of the main text;
* ``near_duplicates``: other fetched documents whose text is the same or nearly the same
  (MinHash over word 5-shingles, 64 deterministic hash functions; estimated Jaccard
  similarity >= ``DUPLICATE_THRESHOLD``); copies are not independent confirmation;
* ``scan_risk``: the hidden-instruction scan's risk, when a scan is given.

None of these says whether the page is TRUE. A government page can be wrong and a blog
right; the note in every result says so.
"""

from __future__ import annotations

import hashlib
import re
import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlsplit

from .extract import Document
from .guidance import Guidance, Note, guidance_from_notes, next_step_text, summary_text
from .scan import ScanReport
from .textutil import fold

__all__ = [
    "DOMAIN_TYPES",
    "DUPLICATE_THRESHOLD",
    "SIGNALS_SCHEMA",
    "MinHash",
    "SourceSignals",
    "domain_type",
    "minhash",
    "source_signals",
]

#: Schema id of ``SourceSignals.to_dict()``.
SIGNALS_SCHEMA = "aiwebkit.source_signals/1"
DOMAIN_TYPES: tuple[str, ...] = ("gov", "edu", "int", "org", "news_like", "commercial", "other")
#: Estimated Jaccard similarity at or above which two texts count as near-duplicates.
DUPLICATE_THRESHOLD = 0.8
_PERMUTATIONS = 64
_SHINGLE = 5
_PRIME = (1 << 61) - 1
_NEWS_WORDS = re.compile(
    r"(^|[.\-/])(news|akhbar|alakhbar|press|times|post|tribune|herald|gazette|daily|"
    r"journal|reuters|agency|akhbar|khabar|sahifa|jarida)([.\-/]|$)"
)
_NEWS_TYPES = frozenset(
    {"NewsArticle", "ReportageNewsArticle", "AnalysisNewsArticle", "LiveBlogPosting"}
)


def _coefficients() -> list[tuple[int, int]]:
    out = []
    for i in range(_PERMUTATIONS):
        digest = hashlib.sha256(f"aiwebkit-minhash-{i}".encode()).digest()
        a, b = struct.unpack(">QQ", digest[:16])
        out.append(((a % (_PRIME - 1)) + 1, b % _PRIME))
    return out


_COEF = _coefficients()


@dataclass(frozen=True, slots=True)
class MinHash:
    """A MinHash signature of a text (64 values; empty for a text without words)."""

    values: tuple[int, ...]

    def similarity(self, other: MinHash) -> float:
        """Estimated Jaccard similarity of the two shingle sets (0-1)."""
        if not self.values or not other.values:
            return 0.0
        same = sum(1 for a, b in zip(self.values, other.values, strict=True) if a == b)
        return same / len(self.values)


def minhash(text: str) -> MinHash:
    """The MinHash of ``text``'s word 5-shingles after folding (deterministic)."""
    words = fold(text)[0].split()
    words = [re.sub(r"[^\w]", "", w) for w in words]
    words = [w for w in words if w]
    if not words:
        return MinHash(())
    k = min(_SHINGLE, len(words))
    hashes = {
        int.from_bytes(
            hashlib.blake2b(" ".join(words[i : i + k]).encode(), digest_size=8).digest(), "big"
        )
        for i in range(len(words) - k + 1)
    }
    return MinHash(tuple(min((a * h + b) % _PRIME for h in hashes) for a, b in _COEF))


def domain_type(url: str, document: Document | None = None) -> str:
    """The domain type of ``url`` (see the module docstring)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    labels = host.split(".")
    tld = labels[-1] if labels else ""
    second = labels[-2] if len(labels) >= 2 else ""
    if tld in ("gov", "mil") or second in ("gov", "gouv", "gob", "go", "mil", "govt"):
        return "gov"
    if tld == "edu" or second in ("edu", "ac"):
        return "edu"
    if tld == "int":
        return "int"
    if tld in ("org", "ngo") or second in ("org", "ngo"):
        return "org"
    if document is not None and (set(document.structured_types) & _NEWS_TYPES):
        return "news_like"
    if _NEWS_WORDS.search(host) or _NEWS_WORDS.search(parts.path.lower()[:60]):
        return "news_like"
    if tld in ("com", "biz") or second in ("com", "co"):
        return "commercial"
    return "other"


@dataclass(frozen=True, slots=True)
class Duplicate:
    """Another document whose text is the same or nearly the same."""

    url: str
    similarity: float
    exact: bool

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {"url": self.url, "similarity": self.similarity, "exact": self.exact}


@dataclass(frozen=True, slots=True)
class SourceSignals:
    """Signals about one source (see the module docstring). Not a verdict."""

    url: str
    https: bool
    domain_type: str
    age_days: int | None
    has_author: bool
    has_date: bool
    outbound_links: int
    citations: int
    near_duplicates: tuple[Duplicate, ...]
    scan_risk: str | None
    notes: tuple[Note, ...]

    @property
    def note(self) -> str:
        """The fixed reminder that signals are not truth."""
        step = next_step_text("signals.advice.not_truth")
        assert step is not None
        return step

    @property
    def guidance(self) -> Guidance:
        """Plain-language guidance for these signals."""
        summary = summary_text(
            "signals",
            scheme="https" if self.https else "http",
            domain_type=self.domain_type,
            age="unknown" if self.age_days is None else f"{self.age_days} day(s)",
            author="named" if self.has_author else "not named",
            citations=self.citations,
        )
        return guidance_from_notes(summary, self.notes, ("signals.advice.not_truth",))

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping (``schema`` ``aiwebkit.source_signals/1``)."""
        return {
            "schema": SIGNALS_SCHEMA,
            "url": self.url,
            "https": self.https,
            "domain_type": self.domain_type,
            "age_days": self.age_days,
            "has_author": self.has_author,
            "has_date": self.has_date,
            "outbound_links": self.outbound_links,
            "citations": self.citations,
            "near_duplicates": [d.to_dict() for d in self.near_duplicates],
            "scan_risk": self.scan_risk,
            "note": self.note,
            "notes": [n.to_dict() for n in self.notes],
            "guidance": self.guidance.to_dict(),
        }


def _as_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def find_duplicates(
    document: Document, others: Iterable[Document], signature: MinHash | None = None
) -> tuple[Duplicate, ...]:
    """Documents in ``others`` whose text equals or nearly equals ``document``'s."""
    mine = signature or minhash(document.text)
    out: list[Duplicate] = []
    for other in others:
        if other is document:
            continue
        if other.text_sha256 == document.text_sha256 and document.text:
            out.append(Duplicate(other.cite_url, 1.0, True))
            continue
        sim = mine.similarity(minhash(other.text))
        if sim >= DUPLICATE_THRESHOLD:
            out.append(Duplicate(other.cite_url, round(sim, 4), False))
    return tuple(out)


def source_signals(
    document: Document,
    others: Sequence[Document] = (),
    scan: ScanReport | None = None,
    now: str | None = None,
    old_after_days: int = 730,
) -> SourceSignals:
    """Signals about one source (not a verdict; see the module docstring).

    ``document``: the result of ``extract``. ``others``: other documents of the same
    research, compared for near-duplicates. ``scan``: its ``scan_untrusted`` report.
    ``now``: the reference date (ISO 8601; default today, UTC). ``old_after_days``: age
    from which the content is called old.
    """
    url = document.final_url
    https = url.lower().startswith("https://")
    when = document.published or document.modified
    today = _as_date(now) if now else datetime.now(UTC).date()
    age: int | None = None
    if when and today:
        d = _as_date(when)
        if d is not None:
            age = max(0, (today - d).days)
    citations = sum(1 for link in document.links if link.external)
    dups = find_duplicates(document, others)
    notes: list[Note] = []
    if not https:
        notes.append(Note("signals.no_https"))
    if age is None:
        notes.append(Note("signals.undated"))
    elif age > old_after_days:
        notes.append(Note("signals.old_content", {"days": age}))
    if not document.author:
        notes.append(Note("signals.no_author"))
    if citations == 0:
        notes.append(Note("signals.no_citations"))
    if dups:
        notes.append(
            Note(
                "signals.duplicate",
                {"count": len(dups), "similarity": max(d.similarity for d in dups)},
            )
        )
    if scan is not None and scan.risk not in ("none", "low"):
        notes.append(Note("signals.injection", {"risk": scan.risk}))
    return SourceSignals(
        url=document.cite_url,
        https=https,
        domain_type=domain_type(url, document),
        age_days=age,
        has_author=bool(document.author),
        has_date=when is not None,
        outbound_links=len(document.links),
        citations=citations,
        near_duplicates=dups,
        scan_risk=None if scan is None else scan.risk,
        notes=tuple(notes),
    )
