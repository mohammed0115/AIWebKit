"""Web search behind one interface: ``SearchProvider.search(query, ...) -> SearchResults``.

Two providers ship:

* ``SearxngProvider(base_url)``: a self-hosted SearXNG instance's JSON API
  (``/search?q=...&format=json``; JSON output must be enabled in its settings);
* ``HttpJsonSearchProvider(endpoint, ...)``: any search API that answers a GET with JSON.
  Where the results live and which fields hold the title, URL and snippet is a
  ``ResultMapping``; ``MAPPINGS`` names the common shapes (see ``docs/USER_GUIDE.md``).

``provider_from_env()`` builds one from environment variables:

=================================  ===========================================================
``AIWEBKIT_SEARCH_PROVIDER``       ``searxng`` or ``http_json``
``AIWEBKIT_SEARXNG_URL``           base URL of the SearXNG instance
``AIWEBKIT_SEARCH_ENDPOINT``       endpoint of the JSON search API (``http_json``)
``AIWEBKIT_SEARCH_API_KEY``        its key (never logged, never in results or errors)
``AIWEBKIT_SEARCH_KEY_HEADER``     header that carries the key (default ``Authorization``,
                                   sent as ``Bearer <key>``); or
``AIWEBKIT_SEARCH_KEY_PARAM``      query parameter that carries the key instead
``AIWEBKIT_SEARCH_MAPPING``        a name in ``MAPPINGS`` (default ``results``)
``AIWEBKIT_SEARCH_PARAMS``         extra fixed query parameters, ``a=1&b=2``
=================================  ===========================================================

The endpoint is the operator's own configuration, so it may live on a private address
(a SearXNG container next to the agent); result URLs are never trusted that way: they go
through ``fetch`` and its SSRF guard like any other URL.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
from urllib.parse import parse_qsl, urlencode, urlsplit

from .errors import InvalidParameterError, SearchError, SearchNotConfiguredError
from .fetch import FetchLimits, WebClient, default_client, utc_now
from .guidance import Guidance, Note, guidance_from_notes, summary_text

__all__ = [
    "MAPPINGS",
    "SAFE_LEVELS",
    "SEARCH_SCHEMA",
    "HttpJsonSearchProvider",
    "ResultMapping",
    "SearchProvider",
    "SearchResult",
    "SearchResults",
    "SearxngProvider",
    "provider_from_env",
    "search",
]

#: Schema id of ``SearchResults.to_dict()``.
SEARCH_SCHEMA = "aiwebkit.search_results/1"
#: Values of ``safe``.
SAFE_LEVELS: tuple[str, ...] = ("off", "moderate", "strict")


@dataclass(frozen=True, slots=True)
class SearchResult:
    """One search hit: a pointer to a page, not a source (fetch it before citing)."""

    title: str
    url: str
    snippet: str
    engine: str
    rank: int
    retrieved_at: str

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "engine": self.engine,
            "rank": self.rank,
            "retrieved_at": self.retrieved_at,
        }


@dataclass(frozen=True, slots=True)
class SearchResults:
    """The results of one query. ``provider``: the provider's kind (never its key)."""

    query: str
    provider: str
    language: str | None
    region: str | None
    safe: str
    retrieved_at: str
    results: tuple[SearchResult, ...]
    notes: tuple[Note, ...] = ()

    @property
    def guidance(self) -> Guidance:
        """Plain-language guidance for these results."""
        summary = summary_text(
            "search", count=len(self.results), provider=self.provider, query=self.query
        )
        return guidance_from_notes(summary, self.notes, ("search.advice.fetch",))

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping (``schema`` ``aiwebkit.search_results/1``)."""
        return {
            "schema": SEARCH_SCHEMA,
            "query": self.query,
            "provider": self.provider,
            "language": self.language,
            "region": self.region,
            "safe": self.safe,
            "retrieved_at": self.retrieved_at,
            "results": [r.to_dict() for r in self.results],
            "notes": [n.to_dict() for n in self.notes],
            "guidance": self.guidance.to_dict(),
        }


@runtime_checkable
class SearchProvider(Protocol):
    """Anything that answers a query with ``SearchResults``."""

    kind: str

    def search(
        self,
        query: str,
        *,
        language: str | None = None,
        region: str | None = None,
        max_results: int = 10,
        safe: str = "moderate",
    ) -> SearchResults:
        """Search the web for ``query``."""
        ...


def _check(query: str, max_results: int, safe: str) -> str:
    q = " ".join(str(query).split())
    if not q:
        raise InvalidParameterError("the query is empty")
    if len(q) > 500:
        raise InvalidParameterError("the query is longer than 500 characters")
    if not 1 <= max_results <= 50:
        raise InvalidParameterError("max_results must be 1-50")
    if safe not in SAFE_LEVELS:
        raise InvalidParameterError(f"safe must be one of {list(SAFE_LEVELS)}")
    return q


def _dig(obj: Any, path: str) -> Any:
    for part in [p for p in path.split(".") if p]:
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, str | int | float) else ""


def _collect(
    items: Any,
    mapping: ResultMapping,
    engine_default: str,
    max_results: int,
) -> tuple[list[SearchResult], int]:
    if not isinstance(items, list):
        raise SearchError("the provider's answer has no result list where the mapping expects one")
    now = utc_now()
    out: list[SearchResult] = []
    dropped = 0
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            dropped += 1
            continue
        url = _text(_dig(item, mapping.url), 4000)
        if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
            dropped += 1
            continue
        if url in seen:
            continue
        seen.add(url)
        engine = _text(_dig(item, mapping.engine), 100) if mapping.engine else ""
        out.append(
            SearchResult(
                title=_text(_dig(item, mapping.title), 300),
                url=url,
                snippet=_text(_dig(item, mapping.snippet), 1000),
                engine=engine or engine_default,
                rank=len(out) + 1,
                retrieved_at=now,
            )
        )
        if len(out) >= max_results:
            break
    return out, dropped


def _results(
    query: str,
    provider: str,
    language: str | None,
    region: str | None,
    safe: str,
    found: list[SearchResult],
    dropped: int,
) -> SearchResults:
    notes: list[Note] = []
    if not found:
        notes.append(Note("search.no_results"))
    if dropped:
        notes.append(Note("search.dropped", {"count": dropped}))
    return SearchResults(
        query, provider, language, region, safe, utc_now(), tuple(found), tuple(notes)
    )


def _json(status: int, body: bytes, kind: str) -> Any:
    if status >= 400:
        raise SearchError(f"the {kind} search provider answered HTTP {status}")
    try:
        return json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise SearchError(f"the {kind} search provider did not answer with JSON") from None


class SearxngProvider:
    """A self-hosted SearXNG instance (JSON output enabled).

    ``base_url``: the instance, e.g. ``http://searxng:8080``. ``client``: the WebClient to
    use. ``timeout_s``: seconds for the whole request.
    """

    kind = "searxng"

    def __init__(
        self, base_url: str, *, client: WebClient | None = None, timeout_s: float = 20.0
    ) -> None:
        if urlsplit(base_url).scheme not in ("http", "https"):
            raise InvalidParameterError("the SearXNG base URL must be http or https")
        self._base = base_url.rstrip("/")
        self._client = client
        self._limits = FetchLimits(
            max_bytes=2_000_000,
            max_redirects=0,
            total_timeout_s=timeout_s,
            read_timeout_s=timeout_s,
        )

    def __repr__(self) -> str:
        return f"SearxngProvider({urlsplit(self._base).hostname!r})"

    def search(
        self,
        query: str,
        *,
        language: str | None = None,
        region: str | None = None,
        max_results: int = 10,
        safe: str = "moderate",
    ) -> SearchResults:
        """Search with SearXNG (``language`` and ``region`` become its ``language`` code,
        e.g. ``ar`` or ``ar-SD``)."""
        q = _check(query, max_results, safe)
        params: dict[str, str] = {
            "q": q,
            "format": "json",
            "safesearch": str(SAFE_LEVELS.index(safe)),
            "pageno": "1",
        }
        if language:
            params["language"] = f"{language}-{region}" if region else language
        client = self._client or default_client()
        status, body = client.get_json(
            f"{self._base}/search?{urlencode(params)}", limits=self._limits, trusted_endpoint=True
        )
        data = _json(status, body, self.kind)
        found, dropped = _collect(
            _dig(data, "results"), MAPPINGS["searxng"], self.kind, max_results
        )
        return _results(q, self.kind, language, region, safe, found, dropped)


@dataclass(frozen=True, slots=True)
class ResultMapping:
    """Where results live in a JSON answer (dotted paths). ``results``: the list.
    ``title`` / ``url`` / ``snippet``: fields of one item. ``engine``: optional field
    naming the engine of a hit."""

    results: str
    title: str
    url: str
    snippet: str
    engine: str = ""


#: Common answer shapes, named neutrally (the user guide says which services use them).
MAPPINGS: dict[str, ResultMapping] = {
    "searxng": ResultMapping("results", "title", "url", "content", "engine"),
    "results": ResultMapping("results", "title", "url", "snippet"),
    "web_results": ResultMapping("web.results", "title", "url", "description"),
    "items": ResultMapping("items", "title", "link", "snippet"),
    "organic_results": ResultMapping("organic_results", "title", "link", "snippet"),
    "web_pages": ResultMapping("webPages.value", "name", "url", "snippet"),
}


@dataclass(frozen=True)
class _Secret:
    value: str = field(repr=False)


class HttpJsonSearchProvider:
    """A search API answering a GET with JSON, configured in code or by
    ``provider_from_env``.

    ``endpoint``: the API URL. ``api_key``: its key (kept out of repr, logs, results and
    errors). ``key_header``: header carrying the key (``Authorization`` sends ``Bearer
    <key>``); ``key_param``: query parameter carrying it instead. ``mapping``: a
    ``ResultMapping`` or a name in ``MAPPINGS``. ``query_param`` / ``count_param`` /
    ``language_param`` / ``region_param`` / ``safe_param``: parameter names the API uses
    (empty: not sent). ``extra_params``: fixed parameters. ``name``: the provider name
    shown in results.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        api_key: str | None = None,
        key_header: str = "Authorization",
        key_param: str = "",
        mapping: ResultMapping | str = "results",
        query_param: str = "q",
        count_param: str = "count",
        language_param: str = "",
        region_param: str = "",
        safe_param: str = "",
        extra_params: Mapping[str, str] | None = None,
        name: str = "http_json",
        client: WebClient | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        if urlsplit(endpoint).scheme not in ("http", "https"):
            raise InvalidParameterError("the search endpoint must be http or https")
        if isinstance(mapping, str):
            if mapping not in MAPPINGS:
                raise InvalidParameterError(
                    f"unknown mapping {mapping!r}; use one of {sorted(MAPPINGS)}"
                )
            mapping = MAPPINGS[mapping]
        self.kind = name
        self._endpoint = endpoint
        self._key = _Secret(api_key or "")
        self._key_header = key_header
        self._key_param = key_param
        self._mapping = mapping
        self._names = (query_param, count_param, language_param, region_param, safe_param)
        self._extra = dict(extra_params or {})
        self._client = client
        self._limits = FetchLimits(
            max_bytes=2_000_000,
            max_redirects=0,
            total_timeout_s=timeout_s,
            read_timeout_s=timeout_s,
        )

    def __repr__(self) -> str:
        key = "set" if self._key.value else "none"
        return f"HttpJsonSearchProvider({urlsplit(self._endpoint).hostname!r}, key={key})"

    def search(
        self,
        query: str,
        *,
        language: str | None = None,
        region: str | None = None,
        max_results: int = 10,
        safe: str = "moderate",
    ) -> SearchResults:
        """Search with the configured API."""
        q = _check(query, max_results, safe)
        qp, cp, lp, rp, sp = self._names
        params = dict(parse_qsl(urlsplit(self._endpoint).query))
        params.update(self._extra)
        params[qp] = q
        if cp:
            params[cp] = str(max_results)
        if lp and language:
            params[lp] = language
        if rp and region:
            params[rp] = region
        if sp:
            params[sp] = safe
        headers: dict[str, str] = {}
        if self._key.value:
            if self._key_param:
                params[self._key_param] = self._key.value
            elif self._key_header.lower() == "authorization":
                headers["Authorization"] = f"Bearer {self._key.value}"
            else:
                headers[self._key_header] = self._key.value
        base = self._endpoint.split("?", 1)[0]
        client = self._client or default_client()
        try:
            status, body = client.get_json(
                f"{base}?{urlencode(params)}",
                headers=headers,
                limits=self._limits,
                trusted_endpoint=True,
            )
        except Exception as exc:  # never let the key travel in a message
            if self._key.value and self._key.value in str(exc):
                raise SearchError("the search request failed") from None
            raise
        data = _json(status, body, self.kind)
        found, dropped = _collect(
            _dig(data, self._mapping.results), self._mapping, self.kind, max_results
        )
        return _results(q, self.kind, language, region, safe, found, dropped)


def provider_from_env(env: Mapping[str, str] | None = None) -> SearchProvider:
    """The provider the environment configures (table in the module docstring);
    ``SearchNotConfiguredError`` when none is."""
    e = os.environ if env is None else env
    kind = e.get("AIWEBKIT_SEARCH_PROVIDER", "").strip().lower()
    if not kind:
        if e.get("AIWEBKIT_SEARXNG_URL"):
            kind = "searxng"
        elif e.get("AIWEBKIT_SEARCH_ENDPOINT"):
            kind = "http_json"
    if kind == "searxng":
        url = e.get("AIWEBKIT_SEARXNG_URL", "").strip()
        if not url:
            raise SearchNotConfiguredError("AIWEBKIT_SEARXNG_URL is not set")
        return SearxngProvider(url)
    if kind == "http_json":
        endpoint = e.get("AIWEBKIT_SEARCH_ENDPOINT", "").strip()
        if not endpoint:
            raise SearchNotConfiguredError("AIWEBKIT_SEARCH_ENDPOINT is not set")
        return HttpJsonSearchProvider(
            endpoint,
            api_key=e.get("AIWEBKIT_SEARCH_API_KEY") or None,
            key_header=e.get("AIWEBKIT_SEARCH_KEY_HEADER", "Authorization"),
            key_param=e.get("AIWEBKIT_SEARCH_KEY_PARAM", ""),
            mapping=e.get("AIWEBKIT_SEARCH_MAPPING", "results"),
            extra_params=dict(parse_qsl(e.get("AIWEBKIT_SEARCH_PARAMS", ""))),
        )
    if kind:
        raise SearchNotConfiguredError(
            f"AIWEBKIT_SEARCH_PROVIDER {kind!r} is not 'searxng' or 'http_json'"
        )
    raise SearchNotConfiguredError(
        "no search provider is configured: set AIWEBKIT_SEARXNG_URL or AIWEBKIT_SEARCH_ENDPOINT"
    )


def search(
    query: str,
    language: str | None = None,
    region: str | None = None,
    max_results: int = 10,
    safe: str = "moderate",
    provider: SearchProvider | None = None,
) -> SearchResults:
    """Search the web with the configured provider (results are pointers, not sources).

    ``query``: the search words. ``language``: a language code such as ``ar`` or ``en``.
    ``region``: a region code such as ``SD``. ``max_results``: 1-50. ``safe``: ``off``,
    ``moderate`` or ``strict``. ``provider``: a SearchProvider (default: from the
    environment, ``provider_from_env``).
    """
    chosen = provider if provider is not None else provider_from_env()
    return chosen.search(
        query, language=language, region=region, max_results=max_results, safe=safe
    )
