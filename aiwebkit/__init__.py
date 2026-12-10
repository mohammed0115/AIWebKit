"""AIWebKit: web reading for research agents, safely and with provenance.

    from aiwebkit import fetch, extract, scan_untrusted, source_signals, cite

    page = fetch("https://example.org/article")   # SSRF guard, robots.txt, limits
    doc = extract(page)                            # readable text, dates, passages
    report = scan_untrusted(doc)                   # text aimed at AI agents, flagged
    signals = source_signals(doc, scan=report)     # signals, not verdicts
    quote = cite(doc, doc.passages()[0].id)        # exact citation record

``ResearchSession`` runs the same steps for many pages within a budget and exports the
``aiwebkit.research_bundle`` JSON a report writer reads. There is no language model here.
"""

from ._version import __version__
from .charset import decode_body
from .citations import Citation, cite
from .errors import (
    ERROR_CODES,
    AIWebKitError,
    ApprovalRequiredError,
    BlockedAddressError,
    BudgetExceededError,
    FetchError,
    InvalidParameterError,
    RobotsDisallowedError,
    SearchError,
    SearchNotConfiguredError,
)
from .extract import Document, ExtractOptions, extract
from .fetch import FetchedPage, FetchLimits, FetchPolicy, WebClient, default_client, fetch
from .guidance import Guidance
from .passages import Passage, split_passages
from .safety import check_url
from .scan import ScanReport, scan_text, scan_untrusted
from .search import (
    HttpJsonSearchProvider,
    SearchProvider,
    SearchResult,
    SearchResults,
    SearxngProvider,
    provider_from_env,
    search,
)
from .session import (
    Budget,
    ResearchBundle,
    ResearchSession,
    SessionEntry,
    canonical_key,
    create_session,
)
from .signals import SourceSignals, domain_type, minhash, source_signals

__all__ = [
    "ERROR_CODES",
    "AIWebKitError",
    "ApprovalRequiredError",
    "BlockedAddressError",
    "Budget",
    "BudgetExceededError",
    "Citation",
    "Document",
    "ExtractOptions",
    "FetchError",
    "FetchLimits",
    "FetchPolicy",
    "FetchedPage",
    "Guidance",
    "HttpJsonSearchProvider",
    "InvalidParameterError",
    "Passage",
    "ResearchBundle",
    "ResearchSession",
    "RobotsDisallowedError",
    "ScanReport",
    "SearchError",
    "SearchNotConfiguredError",
    "SearchProvider",
    "SearchResult",
    "SearchResults",
    "SearxngProvider",
    "SessionEntry",
    "SourceSignals",
    "WebClient",
    "__version__",
    "canonical_key",
    "check_url",
    "cite",
    "create_session",
    "decode_body",
    "default_client",
    "domain_type",
    "extract",
    "fetch",
    "minhash",
    "provider_from_env",
    "scan_text",
    "scan_untrusted",
    "search",
    "source_signals",
    "split_passages",
]
