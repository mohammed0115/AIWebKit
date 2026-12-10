"""URL and address checks that stand between an agent and the network (the SSRF guard).

A research agent is told which URLs to open by web pages and search results, which anyone
can write. Without a guard, a page could send it to ``http://169.254.169.254/`` (cloud
metadata), ``http://localhost:8080/admin`` or a printer on the office network. The rules:

* ``check_url``: only ``http`` and ``https``; a host is required; user names and
  passwords in the URL are refused; the port must be in ``allowed_ports`` (80 and 443 by
  default); a host written as a number in any non-canonical form (``2130706433``,
  ``0x7f.1``, ``127.1``, ``0177.0.0.1``) is refused outright; a canonical IP literal is
  refused unless ``allow_ip_literals`` is on. Spaces and control characters are refused
  before any encoding. The path and query are percent-encoded (UTF-8, RFC 3986 / 3987)
  with ``%`` left as-is so an existing ``%XX`` is not encoded twice; international domain
  names are converted to ASCII (IDNA). The host and port are checked again on that
  encoded form, so the request line is ASCII and encoding cannot change the host that
  was allowed.
* ``check_address``: every address a host resolves to must be public (``is_global``)
  and not multicast. Private, loopback, link-local, carrier-grade NAT, reserved,
  unspecified and documentation ranges are refused, including IPv4 addresses hidden in
  IPv6 forms (IPv4-mapped, 6to4, Teredo, NAT64 ``64:ff9b::/96``).
* the connection is made to the address that was checked (not to the name again), so a
  DNS answer that changes between the check and the connection cannot slip through; the
  checks run again for every redirect.

The only way past the address rule is ``FetchPolicy``'s test-only switch, which is not a
constructor argument, cannot be set from JSON and opens loopback addresses only (see
``aiwebkit.testing``).
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import SplitResult, quote, urlsplit, urlunsplit

from .errors import BlockedAddressError, PortNotAllowedError, ResolveError, URLRejectedError

__all__ = [
    "IPAddress",
    "SafeTarget",
    "address_problem",
    "check_address",
    "check_url",
    "resolve_host",
    "resolve_trusted",
]

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_NUMERIC_HOST = re.compile(r"^(0x[0-9a-f]*|[0-9]+)(\.(0x[0-9a-f]*|[0-9]*))*\.?$", re.I)
_CANONICAL_V4 = re.compile(
    r"^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$"
)
_HOST_CHARS = re.compile(r"^[a-z0-9.-]+$")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
#: RFC 3986 path characters left as-is. ``%`` stays so an already-encoded URL is not
#: encoded twice. Everything else, including non-ASCII, becomes UTF-8 percent-encoding.
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"
_QUERY_SAFE = _PATH_SAFE + "?"


def _percent(text: str, safe: str) -> str:
    try:
        return quote(text, safe=safe, encoding="utf-8", errors="strict")
    except UnicodeError:
        raise URLRejectedError("the URL path could not be encoded") from None


@dataclass(frozen=True, slots=True)
class SafeTarget:
    """A URL that passed ``check_url``: its parts, normalised."""

    url: str
    scheme: str
    host: str
    port: int
    path_query: str
    ip_literal: IPAddress | None

    @property
    def origin(self) -> str:
        """``scheme://host[:port]`` (the default port left out)."""
        default = 443 if self.scheme == "https" else 80
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{self.scheme}://{host}" + ("" if self.port == default else f":{self.port}")


def _ascii_host(host: str) -> str:
    host = host.strip().rstrip(".").lower()
    if not host:
        raise URLRejectedError("the URL has no host")
    if host.isascii():
        return host
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        raise URLRejectedError("the host is not a valid international domain name") from None


def check_url(
    url: str,
    *,
    allowed_ports: Sequence[int] = (80, 443),
    allow_http: bool = True,
    allow_ip_literals: bool = False,
) -> SafeTarget:
    """Check ``url`` against the rules in the module docstring; the normalised target, or
    ``URLRejectedError`` / ``PortNotAllowedError``.

    ``url``: an absolute http or https URL. ``allowed_ports``: ports that may be named.
    ``allow_http``: plain ``http`` is allowed (reported where it is used).
    ``allow_ip_literals``: a canonical public IP address may stand in for a host name.
    """
    if not isinstance(url, str) or not url.strip():
        raise URLRejectedError("the URL is empty")
    if len(url) > 8192:
        raise URLRejectedError("the URL is longer than 8192 characters")
    if any(ord(c) < 0x21 or ord(c) == 0x7F for c in url.strip()):
        raise URLRejectedError("the URL contains spaces or control characters")
    try:
        parts: SplitResult = urlsplit(url.strip())
        port_value = parts.port
    except ValueError as exc:
        raise URLRejectedError(f"the URL cannot be parsed ({exc})") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise URLRejectedError(f"only http and https URLs are fetched, not {scheme or 'none'!r}")
    if scheme == "http" and not allow_http:
        raise URLRejectedError("plain http is not allowed by the policy")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise URLRejectedError("URLs with a user name or password are refused")
    raw_host = parts.hostname or ""
    host = _ascii_host(raw_host)
    ip: IPAddress | None = None
    if ":" in host:
        try:
            ip = ipaddress.IPv6Address(host.split("%", 1)[0])
        except ValueError:
            raise URLRejectedError("the host is not a valid IPv6 address") from None
        if "%" in host:
            raise URLRejectedError("IPv6 zone identifiers are refused")
    elif _NUMERIC_HOST.match(host):
        if not _CANONICAL_V4.match(host):
            raise URLRejectedError(
                f"the host {host!r} is a number in a non-canonical form (an IP-literal trick)"
            )
        ip = ipaddress.IPv4Address(host)
    elif not _HOST_CHARS.match(host) or ".." in host or host.startswith(("-", ".")):
        raise URLRejectedError("the host has characters a domain name cannot have")
    if ip is not None and not allow_ip_literals:
        raise URLRejectedError("an IP address instead of a host name is refused by the policy")
    port = port_value if port_value is not None else (443 if scheme == "https" else 80)
    if port not in allowed_ports:
        raise PortNotAllowedError(
            f"port {port} is not in the allowed ports {sorted(allowed_ports)}", host=host
        )
    path = _percent(parts.path or "/", _PATH_SAFE)
    if not path.startswith("/"):
        path = "/" + path
    query = _percent(parts.query, _QUERY_SAFE) if parts.query else ""
    path_query = path + (f"?{query}" if query else "")
    if not path_query.isascii():
        raise URLRejectedError("the URL path could not be encoded as ASCII")
    netloc_host = f"[{host}]" if ":" in host else host
    netloc = netloc_host if port_value is None else f"{netloc_host}:{port}"
    clean = urlunsplit((scheme, netloc, path, query, ""))
    try:
        again = urlsplit(clean)
        again_port = again.port
    except ValueError:
        raise URLRejectedError("the encoded URL cannot be parsed") from None
    again_host = _ascii_host(again.hostname or "")
    if (
        again.scheme != scheme
        or again_host != host
        or again_port != port_value
        or again.username is not None
        or again.password is not None
    ):
        raise URLRejectedError("the encoded URL does not keep the host that was checked")
    return SafeTarget(clean, scheme, host, port, path_query, ip)


def _embedded_v4(addr: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    if addr.sixtofour is not None:
        return addr.sixtofour
    if addr.teredo is not None:
        return addr.teredo[1]
    if addr in _NAT64:
        return ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    return None


def address_problem(addr: IPAddress) -> str | None:
    """Why ``addr`` may not be contacted (``loopback``, ``private``, ...), or ``None``."""
    if isinstance(addr, ipaddress.IPv6Address):
        inner = _embedded_v4(addr)
        if inner is not None:
            problem = address_problem(inner)
            return None if problem is None else f"{problem} (inside an IPv6 address)"
    for name in ("unspecified", "loopback", "link_local", "multicast", "private", "reserved"):
        if getattr(addr, f"is_{name}"):
            return name
    if not addr.is_global:
        return "not_global"
    return None


def check_address(addr: IPAddress, host: str, *, allow_loopback: bool = False) -> None:
    """``BlockedAddressError`` unless ``addr`` is public. ``allow_loopback`` (test-only)
    lets loopback addresses through, and nothing else."""
    problem = address_problem(addr)
    if problem is None:
        return
    if allow_loopback and addr.is_loopback:
        return
    raise BlockedAddressError(
        f"{host!r} resolves to a {problem} address, which is never fetched", host=host
    )


Resolver = Callable[[str, int], list[str]]


def _system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


#: The resolver used by ``resolve_host`` (tests replace it to simulate DNS answers).
RESOLVER: list[Resolver] = [_system_resolver]


def resolve_host(target: SafeTarget, *, allow_loopback: bool = False) -> list[IPAddress]:
    """Every address of ``target``'s host, each checked with ``check_address``. All of them
    must pass: one private address among public ones blocks the host (DNS-rebinding
    defence)."""
    if target.ip_literal is not None:
        check_address(target.ip_literal, target.host, allow_loopback=allow_loopback)
        return [target.ip_literal]
    try:
        answers = RESOLVER[0](target.host, target.port)
    except (OSError, UnicodeError) as exc:
        raise ResolveError(
            f"{target.host!r} could not be resolved ({type(exc).__name__})", host=target.host
        ) from None
    if not answers:
        raise ResolveError(f"{target.host!r} has no address", host=target.host)
    out: list[IPAddress] = []
    for text in answers:
        try:
            addr = ipaddress.ip_address(text.split("%", 1)[0])
        except ValueError:
            raise ResolveError(f"{target.host!r} resolved to an unreadable address") from None
        check_address(addr, target.host, allow_loopback=allow_loopback)
        out.append(addr)
    return out


def resolve_trusted(target: SafeTarget) -> list[IPAddress]:
    """Every address of an endpoint the operator configured (a self-hosted search
    service), without the public-address rule. Never use it for a URL that came from a
    page, a search result or an agent."""
    if target.ip_literal is not None:
        return [target.ip_literal]
    try:
        answers = RESOLVER[0](target.host, target.port)
    except (OSError, UnicodeError) as exc:
        raise ResolveError(
            f"{target.host!r} could not be resolved ({type(exc).__name__})", host=target.host
        ) from None
    return [ipaddress.ip_address(a.split("%", 1)[0]) for a in answers]
