"""Offline test helpers: a local HTTP site and the only policy that may reach it.

``LocalSite`` serves fixed routes from ``http.server`` in a thread on ``127.0.0.1`` (a
random free port), so tests, the offline demo and CI never touch the internet.

``local_test_policy(site)`` is the ONLY way past the SSRF guard's address rule, and it
opens loopback addresses only (private, link-local and every other blocked range stay
blocked, so a redirect from the local site to ``10.0.0.1`` or ``169.254.169.254`` is still
refused). The switch it sets (``FetchPolicy.test_allow_loopback``) is not a constructor
argument, is absent from every JSON schema, and the capability layer refuses any policy
that carries it, so no tool call can turn it on.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .fetch import FetchPolicy

__all__ = ["LocalSite", "Route", "local_test_policy"]


@dataclass(frozen=True)
class Route:
    """One answer of the local site. ``delay_s``: pause before the status line.
    ``chunks``: send the body in this many pieces with ``chunk_delay_s`` between them."""

    body: bytes = b""
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=lambda: {"Content-Type": "text/html"})
    delay_s: float = 0.0
    chunks: int = 1
    chunk_delay_s: float = 0.0


Handler = Callable[[Mapping[str, str]], Route]


class LocalSite:
    """A tiny HTTP server on 127.0.0.1 for tests (``with LocalSite(routes) as site``).

    ``routes``: path (with query, or without it to match any query) -> ``Route`` or a
    function of the request headers that returns one. Unknown paths answer 404.
    ``requests`` lists the ``(path, headers)`` seen.
    """

    def __init__(self, routes: Mapping[str, Route | Handler] | None = None) -> None:
        self.routes: dict[str, Route | Handler] = dict(routes or {})
        self.requests: list[tuple[str, dict[str, str]]] = []
        site = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                headers = {k.lower(): v for k, v in self.headers.items()}
                site.requests.append((self.path, headers))
                found = site.routes.get(self.path)
                if found is None:
                    found = site.routes.get(self.path.split("?")[0])
                route = (
                    Route(b"not found", 404, {"Content-Type": "text/plain"})
                    if found is None
                    else (found if isinstance(found, Route) else found(headers))
                )
                if route.delay_s:
                    time.sleep(route.delay_s)
                try:
                    self.send_response(route.status)
                    for k, v in route.headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(route.body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    n = max(1, route.chunks)
                    size = -(-len(route.body) // n) if route.body else 0
                    for i in range(n):
                        piece = route.body[i * size : (i + 1) * size]
                        if piece:
                            self.wfile.write(piece)
                            self.wfile.flush()
                        if route.chunk_delay_s and i < n - 1:
                            time.sleep(route.chunk_delay_s)
                except (BrokenPipeError, ConnectionResetError):
                    return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        """The port the site listens on."""
        return int(self._server.server_address[1])

    def url(self, path: str = "/") -> str:
        """The full URL of ``path`` on the site."""
        return f"http://127.0.0.1:{self.port}{path}"

    def __enter__(self) -> LocalSite:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def local_test_policy(site: LocalSite | int, **changes: Any) -> FetchPolicy:
    """A ``FetchPolicy`` that may reach the local test site (loopback only; its port plus 80
    and 443; no
    pause between requests). ``changes``: other policy fields."""
    port = site if isinstance(site, int) else site.port
    base = {"allowed_ports": (port, 80, 443), "allow_ip_literals": True, "min_host_interval_s": 0.0}
    policy = FetchPolicy(**{**base, **changes})
    object.__setattr__(policy, "test_allow_loopback", True)
    return policy
