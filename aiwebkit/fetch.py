"""Fetch one web page safely: ``fetch(url, *, limits, policy) -> FetchedPage``.

What happens, in order, for the URL and again for every redirect:

1. ``check_url`` (``aiwebkit.safety``): http/https only, no credentials, allowed ports,
   no IP-literal tricks;
2. robots.txt of the origin (cached per origin for a day; RFC 9309: a missing file allows
   everything, a server error or unreachable file allows nothing), unless
   ``FetchPolicy.respect_robots`` is off, which is reported;
3. the host is resolved and every address must be public; the connection goes to the
   address that was checked (TLS still verifies the host name);
4. a polite pause so one host gets at most one request every ``min_host_interval_s``
   seconds (or the robots ``Crawl-delay``, capped at 10 s);
5. one GET with the library's User-Agent, ``Accept-Encoding: gzip, deflate`` and, when the
   cache holds the page, ``If-None-Match`` / ``If-Modified-Since``;
6. redirects (301, 302, 303, 307, 308) go back to step 1, at most
   ``FetchLimits.max_redirects`` times; a hop that repeats a URL already
   requested raises ``RedirectLoopError`` instead. An https connection uses
   port 443 as its default so the Host header omits ``:443``;
7. an error status (4xx, 5xx) raises ``HTTPStatusError``; a content type outside
   ``FetchPolicy.allowed_content_types`` raises ``UnsupportedContentTypeError`` before
   the body is read;
8. the body is read in chunks until ``FetchLimits.max_bytes`` (after decompression); the
   rest is cut off and ``truncated`` is set; the whole transfer must finish within
   ``total_timeout_s``;
9. the bytes are decoded (``aiwebkit.charset``), hashed (SHA-256) and returned with the
   redirect chain, the robots status, the cache status and guidance.

Nothing on the page is run or followed: no JavaScript, no meta refresh, no frames.
"""

from __future__ import annotations

import dataclasses
import hashlib
import http.client
import socket
import ssl
import threading
import time
import urllib.robotparser
import zlib
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import Message
from typing import Any
from urllib.parse import urljoin

from ._version import __version__
from .charset import decode_body
from .errors import (
    ConnectError,
    FetchError,
    FetchTimeoutError,
    HTTPStatusError,
    InvalidParameterError,
    ProtocolError,
    RedirectLoopError,
    RobotsDisallowedError,
    TooManyRedirectsError,
    UnsupportedContentTypeError,
)
from .guidance import Guidance, Note, guidance_from_notes, summary_text
from .safety import IPAddress, SafeTarget, check_url, resolve_host, resolve_trusted

__all__ = [
    "DEFAULT_USER_AGENT",
    "FETCHED_PAGE_SCHEMA",
    "ROBOTS_TOKEN",
    "FetchLimits",
    "FetchPolicy",
    "FetchedPage",
    "Redirect",
    "WebClient",
    "default_client",
    "fetch",
    "utc_now",
]

#: Schema id of ``FetchedPage.to_dict()``.
FETCHED_PAGE_SCHEMA = "aiwebkit.fetched_page/1"
#: The product token matched against robots.txt ``User-agent`` lines.
ROBOTS_TOKEN = "AIWebKit"
#: Names the library and where to read about it; no personal data, no browser imitation.
DEFAULT_USER_AGENT = (
    f"{ROBOTS_TOKEN}/{__version__} (+https://github.com/mohammed0115/AIWebKit; research reader)"
)
_REDIRECTS = (301, 302, 303, 307, 308)
_CHUNK = 65536
_MAX_CRAWL_DELAY_S = 10.0
_ROBOTS_TTL_S = 86400.0
_KEPT_HEADERS = (
    "content-language",
    "content-type",
    "date",
    "etag",
    "last-modified",
    "x-robots-tag",
)


def utc_now() -> str:
    """The current time in UTC, ISO 8601 with a ``Z``, to the second."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True, slots=True)
class FetchLimits:
    """Resource limits of one fetch.

    ``max_bytes``: body bytes kept (after decompression); the rest is cut off and reported.
    ``max_redirects``: redirects followed. ``connect_timeout_s`` / ``read_timeout_s``:
    seconds to connect / to wait for the next bytes. ``total_timeout_s``: seconds for the
    whole fetch, redirects included. ``max_robots_bytes``: bytes of robots.txt read.
    """

    max_bytes: int = 5_000_000
    max_redirects: int = 5
    connect_timeout_s: float = 10.0
    read_timeout_s: float = 20.0
    total_timeout_s: float = 60.0
    max_robots_bytes: int = 500_000

    def __post_init__(self) -> None:
        for name in ("max_bytes", "max_robots_bytes"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise InvalidParameterError(f"FetchLimits.{name} must be a positive integer")
        if not isinstance(self.max_redirects, int) or not 0 <= self.max_redirects <= 20:
            raise InvalidParameterError("FetchLimits.max_redirects must be an integer 0-20")
        for name in ("connect_timeout_s", "read_timeout_s", "total_timeout_s"):
            value = getattr(self, name)
            if not isinstance(value, int | float) or isinstance(value, bool) or value <= 0:
                raise InvalidParameterError(f"FetchLimits.{name} must be a positive number")


@dataclass(frozen=True, slots=True)
class FetchPolicy:
    """What a fetch may do.

    ``respect_robots``: obey robots.txt (switching it off is reported on every page).
    ``allowed_ports``: ports a URL may name. ``allow_http``: plain http is allowed.
    ``allow_ip_literals``: a canonical public IP address may replace a host name.
    ``allowed_content_types``: media types that are read; others are refused before the
    body is downloaded. ``min_host_interval_s``: seconds between two requests to one host.
    ``use_cache``: reuse and revalidate pages fetched earlier by the same client.
    ``cache_ttl_s``: seconds a cached page is reused without asking the server.
    """

    respect_robots: bool = True
    allowed_ports: tuple[int, ...] = (80, 443)
    allow_http: bool = True
    allow_ip_literals: bool = False
    allowed_content_types: tuple[str, ...] = ("text/html", "application/xhtml+xml", "text/plain")
    min_host_interval_s: float = 1.0
    use_cache: bool = True
    cache_ttl_s: float = 600.0
    #: Test-only: loopback addresses pass the address check. Not a constructor argument and
    #: not in any JSON schema; only ``aiwebkit.testing.local_test_policy`` sets it.
    test_allow_loopback: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.allowed_ports or not all(
            isinstance(p, int) and 0 < p < 65536 for p in self.allowed_ports
        ):
            raise InvalidParameterError("FetchPolicy.allowed_ports must be ports 1-65535")
        if not self.allowed_content_types:
            raise InvalidParameterError("FetchPolicy.allowed_content_types cannot be empty")
        for name in ("min_host_interval_s", "cache_ttl_s"):
            value = getattr(self, name)
            if not isinstance(value, int | float) or isinstance(value, bool) or value < 0:
                raise InvalidParameterError(f"FetchPolicy.{name} must be a number >= 0")
        object.__setattr__(self, "allowed_ports", tuple(self.allowed_ports))
        object.__setattr__(
            self,
            "allowed_content_types",
            tuple(t.strip().lower() for t in self.allowed_content_types),
        )

    def fingerprint(self) -> str:
        """A short hash of every field (the test switch included): the cache key part."""
        values = [repr(getattr(self, f.name)) for f in dataclasses.fields(self)]
        return hashlib.sha256("|".join(values).encode()).hexdigest()[:16]


def _derive(policy: FetchPolicy, **changes: Any) -> FetchPolicy:
    """``policy`` with ``changes``, keeping the test-only switch (``replace`` resets it)."""
    new = dataclasses.replace(policy, **changes)
    if policy.test_allow_loopback:
        object.__setattr__(new, "test_allow_loopback", True)
    return new


@dataclass(frozen=True, slots=True)
class Redirect:
    """One redirect hop."""

    from_url: str
    to_url: str
    status: int

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {"from_url": self.from_url, "to_url": self.to_url, "status": self.status}


@dataclass(frozen=True, slots=True)
class FetchedPage:
    """One fetched page with its provenance.

    ``url``: the URL asked for (normalised). ``final_url``: where the page was found after
    redirects. ``status``: HTTP status of the final answer. ``content_type``: its media
    type. ``charset`` / ``charset_source`` / ``declared_charset``: how the bytes were
    decoded. ``text``: the decoded body. ``body_bytes``: bytes kept. ``content_sha256``:
    SHA-256 of those bytes. ``truncated``: the body was cut at ``max_bytes``.
    ``fetched_at``: UTC time of the transfer. ``redirects``: the chain followed.
    ``robots``: ``allowed`` / ``no_robots_file`` / ``not_checked``. ``from_cache``: ``no``,
    ``fresh`` or ``revalidated``. ``headers``: a few response headers kept for provenance.
    ``notes``: what happened that a reader should know (codes in the guidance table).
    """

    url: str
    final_url: str
    status: int
    content_type: str
    charset: str
    charset_source: str
    declared_charset: str | None
    text: str
    body_bytes: int
    content_sha256: str
    truncated: bool
    fetched_at: str
    redirects: tuple[Redirect, ...] = ()
    robots: str = "allowed"
    from_cache: str = "no"
    headers: Mapping[str, str] = field(default_factory=dict)
    notes: tuple[Note, ...] = ()

    @property
    def guidance(self) -> Guidance:
        """Plain-language guidance for this page."""
        summary = summary_text(
            "fetch",
            status=self.status,
            content_type=self.content_type,
            kb=round(self.body_bytes / 1024, 1),
            charset=self.charset,
            redirects=len(self.redirects),
        )
        return guidance_from_notes(summary, self.notes, ("fetch.advice.extract",))

    def to_dict(self, *, include_text: bool = True) -> dict[str, Any]:
        """JSON-safe mapping (``schema`` ``aiwebkit.fetched_page/1``)."""
        out: dict[str, Any] = {
            "schema": FETCHED_PAGE_SCHEMA,
            "url": self.url,
            "final_url": self.final_url,
            "status": self.status,
            "content_type": self.content_type,
            "charset": self.charset,
            "charset_source": self.charset_source,
            "declared_charset": self.declared_charset,
            "body_bytes": self.body_bytes,
            "content_sha256": self.content_sha256,
            "truncated": self.truncated,
            "fetched_at": self.fetched_at,
            "redirects": [r.to_dict() for r in self.redirects],
            "robots": self.robots,
            "from_cache": self.from_cache,
            "headers": dict(self.headers),
            "notes": [n.to_dict() for n in self.notes],
            "guidance": self.guidance.to_dict(),
        }
        if include_text:
            out["text"] = self.text
        return out


# ---- low-level transfer ---------------------------------------------------------------


class _PinnedConnection(http.client.HTTPConnection):
    """An HTTP(S) connection to an address that was already checked, with the host name
    kept for the Host header and for TLS certificate checks."""

    def __init__(
        self,
        target: SafeTarget,
        address: IPAddress,
        limits: FetchLimits,
        tls: ssl.SSLContext | None,
    ) -> None:
        super().__init__(target.host, target.port, timeout=limits.read_timeout_s)
        if tls is not None:
            # This class is an HTTPConnection, whose default port is 80. Leaving
            # that in place sends ``Host: name:443``. A site whose canonical URL
            # has no port then answers 301 to that URL, and the next request
            # sends ``:443`` again.
            self.default_port = 443
        self._address = str(address)
        self._connect_timeout = limits.connect_timeout_s
        self._read_timeout = limits.read_timeout_s
        self._tls = tls

    def connect(self) -> None:
        sock = socket.create_connection((self._address, self.port), timeout=self._connect_timeout)
        try:
            if self._tls is not None:
                sock = self._tls.wrap_socket(sock, server_hostname=self.host)
            sock.settimeout(self._read_timeout)
        except BaseException:
            sock.close()
            raise
        self.sock = sock


@dataclass(slots=True)
class _Raw:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    body: bytes
    truncated: bool
    redirects: list[Redirect]
    robots: str
    notes: list[Note]


def _media_type(value: str) -> tuple[str, str | None]:
    msg = Message()
    msg["content-type"] = value
    params = msg.get_params() or []
    mime = (params[0][0] if params else "").strip().lower()
    charset = msg.get_param("charset")
    return mime, (str(charset) if isinstance(charset, str) else None)


def _sniff_html(head: bytes) -> bool:
    start = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return start.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<!--"))


class _Decoder:
    """Bounded decompression of a gzip or deflate body."""

    def __init__(self, encoding: str) -> None:
        self.encoding = encoding
        self._raw_tried = False
        self._z: Any = None
        if encoding in ("gzip", "x-gzip"):
            self._z = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            self._z = zlib.decompressobj()
        elif encoding not in ("", "identity"):
            raise ProtocolError(f"content encoding {encoding!r} is not supported")

    def feed(self, chunk: bytes, room: int) -> tuple[bytes, bool]:
        """Decoded bytes (at most ``room``) and whether output was cut."""
        if self._z is None:
            return chunk[:room], len(chunk) > room
        try:
            out = self._z.decompress(chunk, room)
        except zlib.error:
            if self.encoding == "deflate" and not self._raw_tried:
                self._raw_tried = True
                self._z = zlib.decompressobj(-zlib.MAX_WBITS)
                return self.feed(chunk, room)
            raise ProtocolError("the compressed body is corrupt") from None
        return bytes(out), bool(self._z.unconsumed_tail)


class _RateLimiter:
    def __init__(self, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._last: dict[str, float] = {}
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()

    def wait(self, host: str, interval: float) -> float:
        with self._lock:
            now = self._clock()
            last = self._last.get(host)
            pause = 0.0 if last is None else max(0.0, interval - (now - last))
            self._last[host] = now + pause
        if pause > 0:
            self._sleep(pause)
        return pause


@dataclass(slots=True)
class _Robots:
    parser: urllib.robotparser.RobotFileParser | None
    verdict: str  # "parsed", "allow_all", "deny_all"
    stored: float


@dataclass(slots=True)
class _CacheEntry:
    page: FetchedPage
    etag: str | None
    last_modified: str | None
    stored: float


class WebClient:
    """Holds what outlives one fetch: the response cache, the robots.txt cache and the
    per-host pause. One client per research session (or the shared ``default_client()``).

    ``user_agent``: the User-Agent header (keep it honest and generic).
    ``cache_entries`` / ``cache_bytes``: size of the page cache (least recently used out).
    ``clock`` / ``sleep``: monotonic clock and sleep function (tests replace them).
    """

    def __init__(
        self,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        cache_entries: int = 128,
        cache_bytes: int = 50_000_000,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.user_agent = user_agent
        self._clock = clock
        self._rate = _RateLimiter(clock, sleep)
        self._robots: dict[tuple[str, str], _Robots] = {}
        self._cache: OrderedDict[tuple[str, str], _CacheEntry] = OrderedDict()
        self._cache_entries = cache_entries
        self._cache_bytes = cache_bytes
        self._tls = ssl.create_default_context()
        self._lock = threading.Lock()

    # -- cache ---------------------------------------------------------------------------

    def clear_cache(self) -> None:
        """Forget cached pages and robots.txt files."""
        with self._lock:
            self._cache.clear()
            self._robots.clear()

    def _cache_get(self, key: tuple[str, str]) -> _CacheEntry | None:
        with self._lock:
            entry = self._cache.get(key)
            if entry is not None:
                self._cache.move_to_end(key)
            return entry

    def _cache_put(self, key: tuple[str, str], entry: _CacheEntry) -> None:
        with self._lock:
            self._cache[key] = entry
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_entries or (
                sum(e.page.body_bytes for e in self._cache.values()) > self._cache_bytes
                and len(self._cache) > 1
            ):
                self._cache.popitem(last=False)

    # -- transport -----------------------------------------------------------------------

    def _open(
        self,
        target: SafeTarget,
        addresses: list[IPAddress],
        headers: Mapping[str, str],
        limits: FetchLimits,
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        tls = self._tls if target.scheme == "https" else None
        last: Exception | None = None
        for address in addresses:
            conn = _PinnedConnection(target, address, limits, tls)
            try:
                conn.request("GET", target.path_query, headers=dict(headers))
                return conn, conn.getresponse()
            except TimeoutError:
                conn.close()
                raise FetchTimeoutError(
                    f"{target.host!r} did not answer in time", host=target.host
                ) from None
            except ssl.SSLError as exc:
                conn.close()
                raise ConnectError(
                    f"TLS with {target.host!r} failed ({exc.reason or type(exc).__name__})",
                    host=target.host,
                ) from None
            except (http.client.HTTPException, ValueError) as exc:
                conn.close()
                raise ProtocolError(
                    f"{target.host!r} sent an invalid answer ({type(exc).__name__})",
                    host=target.host,
                ) from None
            except OSError as exc:
                conn.close()
                last = exc
        raise ConnectError(
            f"could not connect to {target.host!r} ({type(last).__name__})", host=target.host
        )

    def _read(
        self,
        resp: http.client.HTTPResponse,
        host: str,
        max_bytes: int,
        deadline: float,
    ) -> tuple[bytes, bool]:
        decoder = _Decoder((resp.getheader("content-encoding") or "").strip().lower())
        parts: list[bytes] = []
        kept = 0
        wire = 0
        truncated = False
        try:
            while True:
                if self._clock() > deadline:
                    raise FetchTimeoutError(
                        f"reading from {host!r} took longer than the total limit", host=host
                    )
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                wire += len(chunk)
                data, cut = decoder.feed(chunk, max_bytes - kept)
                parts.append(data)
                kept += len(data)
                if cut or kept >= max_bytes or wire > max_bytes:
                    truncated = cut or bool(resp.read(1)) or wire > max_bytes
                    break
        except TimeoutError:
            raise FetchTimeoutError(f"{host!r} stopped sending data", host=host) from None
        except (http.client.HTTPException, OSError) as exc:
            raise ProtocolError(
                f"the answer from {host!r} broke off ({type(exc).__name__})", host=host
            ) from None
        return b"".join(parts), truncated

    def _robots_verdict(
        self, target: SafeTarget, policy: FetchPolicy, limits: FetchLimits, deadline: float
    ) -> _Robots:
        key = (target.origin, policy.fingerprint())
        cached = self._robots.get(key)
        ttl = _ROBOTS_TTL_S if cached is None or cached.verdict != "deny_all" else 600.0
        if cached is not None and self._clock() - cached.stored < ttl:
            return cached
        robots_url = f"{target.origin}/robots.txt"
        try:
            raw = self._transfer(
                robots_url,
                _derive(policy, allowed_content_types=("*",)),
                dataclasses.replace(limits, max_bytes=limits.max_robots_bytes),
                deadline,
                robots_check=False,
                accept_errors=True,
            )
        except FetchError:
            verdict = _Robots(None, "deny_all", self._clock())
        else:
            if 200 <= raw.status < 300:
                parser = urllib.robotparser.RobotFileParser()
                text = decode_body(raw.body, None, sniff_meta=False).text
                parser.parse(text.splitlines())
                verdict = _Robots(parser, "parsed", self._clock())
            elif 400 <= raw.status < 500:
                verdict = _Robots(None, "allow_all", self._clock())
            else:
                verdict = _Robots(None, "deny_all", self._clock())
        self._robots[key] = verdict
        return verdict

    def _transfer(
        self,
        url: str,
        policy: FetchPolicy,
        limits: FetchLimits,
        deadline: float,
        *,
        robots_check: bool,
        accept_errors: bool = False,
        extra_headers: Mapping[str, str] | None = None,
        trusted_endpoint: bool = False,
        cached: _CacheEntry | None = None,
    ) -> _Raw:
        current = url
        redirects: list[Redirect] = []
        notes: list[Note] = []
        robots_state = "not_checked"
        first: SafeTarget | None = None
        seen: set[str] = set()
        for _hop in range(limits.max_redirects + 1):
            target = check_url(
                current,
                allowed_ports=policy.allowed_ports,
                allow_http=policy.allow_http,
                allow_ip_literals=policy.allow_ip_literals,
            )
            if target.url in seen:
                raise RedirectLoopError(
                    f"{target.host!r} sent the fetch back to a URL already requested",
                    host=target.host,
                )
            seen.add(target.url)
            first = first or target
            if trusted_endpoint:
                addresses = resolve_trusted(target)
            else:
                addresses = resolve_host(target, allow_loopback=policy.test_allow_loopback)
            interval = policy.min_host_interval_s
            if robots_check and policy.respect_robots:
                rules = self._robots_verdict(target, policy, limits, deadline)
                if rules.verdict == "deny_all":
                    raise RobotsDisallowedError(
                        f"robots.txt of {target.host!r} could not be read (server error or "
                        "unreachable): nothing is fetched there (RFC 9309)",
                        host=target.host,
                    )
                if rules.parser is not None:
                    if not rules.parser.can_fetch(ROBOTS_TOKEN, target.url):
                        raise RobotsDisallowedError(
                            f"robots.txt of {target.host!r} does not allow this URL",
                            host=target.host,
                        )
                    delay = rules.parser.crawl_delay(ROBOTS_TOKEN)
                    if delay is not None:
                        interval = max(interval, min(float(delay), _MAX_CRAWL_DELAY_S))
                    robots_state = "allowed"
                else:
                    robots_state = "no_robots_file"
            self._rate.wait(target.host, interval)
            headers = {
                "User-Agent": self.user_agent,
                "Accept": ", ".join(policy.allowed_content_types) + ";q=1.0, */*;q=0.1",
                "Accept-Encoding": "gzip, deflate",
                "Accept-Language": "ar, en;q=0.8, *;q=0.5",
                "Connection": "close",
            }
            if cached is not None and current == url:
                if cached.etag:
                    headers["If-None-Match"] = cached.etag
                if cached.last_modified:
                    headers["If-Modified-Since"] = cached.last_modified
            headers.update(extra_headers or {})
            if self._clock() > deadline:
                raise FetchTimeoutError("the total time limit was reached", host=target.host)
            conn, resp = self._open(target, addresses, headers, limits)
            try:
                status = resp.status
                head = {k.lower(): v for k, v in resp.getheaders()}
                if status in _REDIRECTS:
                    location = head.get("location", "").strip()
                    if not location:
                        raise ProtocolError(
                            f"{target.host!r} redirected without a Location", host=target.host
                        )
                    nxt = urljoin(target.url, location).split("#", 1)[0]
                    redirects.append(Redirect(target.url, nxt, status))
                    if target.scheme == "https" and nxt.lower().startswith("http:"):
                        notes.append(Note("fetch.downgraded", {"host": target.host}))
                    current = nxt
                    continue
                if status == 304 and cached is not None:
                    return _Raw(
                        url, target.url, 304, head, b"", False, redirects, robots_state, notes
                    )
                if status >= 400 and not accept_errors:
                    raise HTTPStatusError(
                        f"{target.host!r} answered HTTP {status}", host=target.host, status=status
                    )
                if status >= 400:
                    return _Raw(
                        url, target.url, status, head, b"", False, redirects, robots_state, notes
                    )
                mime, _charset = _media_type(head.get("content-type", ""))
                if "*" not in policy.allowed_content_types:
                    if not mime:
                        head_bytes, _ = self._read(resp, target.host, 1024, deadline)
                        if not _sniff_html(head_bytes):
                            raise UnsupportedContentTypeError(
                                f"{target.host!r} sent no content type and the bytes are not HTML",
                                host=target.host,
                            )
                        rest, cut = self._read(
                            resp, target.host, limits.max_bytes - len(head_bytes), deadline
                        )
                        head["content-type"] = "text/html"
                        notes.append(Note("fetch.content_type_sniffed", {}))
                        body = head_bytes + rest
                        return _Raw(
                            url, target.url, status, head, body, cut, redirects, robots_state, notes
                        )
                    if mime not in policy.allowed_content_types:
                        raise UnsupportedContentTypeError(
                            f"{target.host!r} sent {mime!r}, which is not read (allowed: "
                            f"{', '.join(policy.allowed_content_types)})",
                            host=target.host,
                            content_type=mime,
                        )
                body, truncated = self._read(resp, target.host, limits.max_bytes, deadline)
                return _Raw(
                    url, target.url, status, head, body, truncated, redirects, robots_state, notes
                )
            finally:
                conn.close()
        raise TooManyRedirectsError(
            f"more than {limits.max_redirects} redirect(s)", host=first.host if first else ""
        )

    # -- public --------------------------------------------------------------------------

    def fetch(
        self,
        url: str,
        *,
        limits: FetchLimits | None = None,
        policy: FetchPolicy | None = None,
    ) -> FetchedPage:
        """Fetch ``url`` (see the module docstring for every step)."""
        limits = limits or FetchLimits()
        policy = policy or FetchPolicy()
        target = check_url(
            url,
            allowed_ports=policy.allowed_ports,
            allow_http=policy.allow_http,
            allow_ip_literals=policy.allow_ip_literals,
        )
        key = (target.url, policy.fingerprint())
        cached = self._cache_get(key) if policy.use_cache else None
        if cached is not None and self._clock() - cached.stored < policy.cache_ttl_s:
            return dataclasses.replace(
                cached.page,
                from_cache="fresh",
                notes=(*cached.page.notes, Note("fetch.from_cache", {"how": "fresh"})),
            )
        deadline = self._clock() + limits.total_timeout_s
        raw = self._transfer(target.url, policy, limits, deadline, robots_check=True, cached=cached)
        if raw.status == 304 and cached is not None:
            page = dataclasses.replace(
                cached.page,
                from_cache="revalidated",
                notes=(*cached.page.notes, Note("fetch.from_cache", {"how": "revalidated"})),
            )
            cached.stored = self._clock()
            return page
        page = self._page(raw, policy, limits)
        if policy.use_cache and not raw.truncated:
            self._cache_put(
                key,
                _CacheEntry(
                    page, raw.headers.get("etag"), raw.headers.get("last-modified"), self._clock()
                ),
            )
        return page

    def _page(self, raw: _Raw, policy: FetchPolicy, limits: FetchLimits) -> FetchedPage:
        mime, header_charset = _media_type(raw.headers.get("content-type", ""))
        decoded = decode_body(raw.body, header_charset, sniff_meta=mime != "text/plain")
        notes = list(raw.notes)
        if raw.redirects:
            final_host = check_url(
                raw.final_url,
                allowed_ports=policy.allowed_ports,
                allow_ip_literals=policy.allow_ip_literals,
            ).host
            notes.append(
                Note("fetch.redirected", {"count": len(raw.redirects), "host": final_host})
            )
        if not policy.respect_robots:
            notes.append(Note("fetch.robots_ignored", {}))
        if raw.truncated:
            notes.append(Note("fetch.truncated", {"limit": limits.max_bytes}))
        if decoded.source == "fallback":
            notes.append(Note("fetch.charset_fallback", {"charset": decoded.charset}))
        if decoded.mismatch:
            notes.append(
                Note(
                    "fetch.charset_mismatch",
                    {"declared": decoded.declared or "", "charset": decoded.charset},
                )
            )
        if decoded.replaced:
            notes.append(Note("fetch.charset_errors", {"count": decoded.replaced}))
        if raw.final_url.startswith("http:"):
            notes.append(Note("fetch.plain_http", {}))
        return FetchedPage(
            url=raw.url,
            final_url=raw.final_url,
            status=raw.status,
            content_type=mime,
            charset=decoded.charset,
            charset_source=decoded.source,
            declared_charset=decoded.declared,
            text=decoded.text,
            body_bytes=len(raw.body),
            content_sha256=hashlib.sha256(raw.body).hexdigest(),
            truncated=raw.truncated,
            fetched_at=utc_now(),
            redirects=tuple(raw.redirects),
            robots=raw.robots if policy.respect_robots else "not_checked",
            from_cache="no",
            headers={k: raw.headers[k] for k in _KEPT_HEADERS if k in raw.headers},
            notes=tuple(notes),
        )

    def get_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        limits: FetchLimits | None = None,
        trusted_endpoint: bool = False,
    ) -> tuple[int, bytes]:
        """GET a JSON API (a search provider): status and body bytes. No robots check, no
        cache. ``trusted_endpoint``: the URL comes from the operator's configuration (a
        self-hosted search service may live on a private address and any port); never set
        it for a URL that came from a page or a search result."""
        limits = limits or FetchLimits(max_bytes=2_000_000, max_redirects=0)
        target = check_url(
            url,
            allowed_ports=range(1, 65536) if trusted_endpoint else (80, 443),
            allow_ip_literals=trusted_endpoint,
        )
        policy = FetchPolicy(
            respect_robots=False,
            allowed_ports=(target.port,),
            allow_ip_literals=trusted_endpoint,
            allowed_content_types=("*",),
            min_host_interval_s=0.0,
            use_cache=False,
        )
        deadline = self._clock() + limits.total_timeout_s
        raw = self._transfer(
            target.url,
            policy,
            limits,
            deadline,
            robots_check=False,
            accept_errors=True,
            extra_headers={"Accept": "application/json", **(headers or {})},
            trusted_endpoint=trusted_endpoint,
        )
        return raw.status, raw.body


_DEFAULT: list[WebClient] = []
_DEFAULT_LOCK = threading.Lock()


def default_client() -> WebClient:
    """The process-wide client used when none is given (shared cache and pauses)."""
    with _DEFAULT_LOCK:
        if not _DEFAULT:
            _DEFAULT.append(WebClient())
        return _DEFAULT[0]


def fetch(
    url: str,
    *,
    limits: FetchLimits | None = None,
    policy: FetchPolicy | None = None,
    client: WebClient | None = None,
) -> FetchedPage:
    """Fetch one web page safely (SSRF guard, robots.txt, limits, polite pauses, cache).

    ``url``: an absolute http or https URL. ``limits``: FetchLimits fields to change.
    ``policy``: FetchPolicy fields to change. ``client``: the WebClient whose cache and
    pauses to use (default: the shared one).
    """
    return (client or default_client()).fetch(url, limits=limits, policy=policy)
