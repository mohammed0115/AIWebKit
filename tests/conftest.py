"""Shared offline fixtures: one local HTTP site with every fixture page.

No test touches the internet: pages are served by ``aiwebkit.testing.LocalSite`` on
127.0.0.1, and only ``local_test_policy`` may reach it.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from aiwebkit import WebClient
from aiwebkit.fetch import FetchPolicy
from aiwebkit.testing import LocalSite, Route, local_test_policy

FIXTURES = Path(__file__).parent / "fixtures"
HTML = {"Content-Type": "text/html; charset=utf-8"}
ARABIC = (
    "تقرير عن أسعار الذهب في السوق العربي بالخرطوم ويقول التجار إن الأسعار ارتفعت هذا الأسبوع. "
)


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _etag_route(headers: Mapping[str, str]) -> Route:
    if headers.get("if-none-match") == '"v1"':
        return Route(b"", 304, {"ETag": '"v1"'})
    body = b"<html><body><p>" + b"cached page text " * 40 + b"</p></body></html>"
    return Route(
        body, 200, {**HTML, "ETag": '"v1"', "Last-Modified": "Tue, 01 Dec 2026 10:00:00 GMT"}
    )


def _echo_headers(headers: Mapping[str, str]) -> Route:
    return Route(json.dumps(dict(headers)).encode(), 200, {"Content-Type": "text/plain"})


SEARX = {
    "query": "gold",
    "results": [
        {
            "title": "Gold prices",
            "url": "https://news.example.sd/gold",
            "content": "Prices rose",
            "engine": "engine-a",
        },
        {"title": "Bad", "url": "javascript:alert(1)", "content": "x", "engine": "engine-a"},
        {
            "title": "Report",
            "url": "https://agency.example.com/r",
            "content": "A report",
            "engine": "engine-b",
        },
        {
            "title": "Dup",
            "url": "https://news.example.sd/gold",
            "content": "again",
            "engine": "engine-b",
        },
    ],
}


def _keyed(headers: Mapping[str, str]) -> Route:
    if headers.get("authorization") != "Bearer sekret-key-123":
        return Route(b'{"error": "no key"}', 401, {"Content-Type": "application/json"})
    data = {
        "web": {"results": [{"title": "T", "url": "https://a.example.org/x", "description": "D"}]}
    }
    return Route(json.dumps(data).encode(), 200, {"Content-Type": "application/json"})


def routes() -> dict[str, Route | object]:
    near = fixture_bytes("article_en.html").replace(b"Tuesday morning", b"Tuesday evening")
    return {
        "/robots.txt": Route(
            b"User-agent: AIWebKit\nDisallow: /no-kits\nDisallow: /private\n\n"
            b"User-agent: *\nDisallow: /private\nDisallow: /en-same-for-others\n",
            headers={"Content-Type": "text/plain"},
        ),
        "/ar": Route(fixture_bytes("article_ar.html"), headers=HTML),
        "/en": Route(fixture_bytes("article_en.html"), headers=HTML),
        "/en-copy": Route(near, headers=HTML),
        "/en-same": Route(fixture_bytes("article_en.html"), headers=HTML),
        "/inject": Route(fixture_bytes("injection.html"), headers=HTML),
        "/plain": Route(
            fixture_bytes("plain.txt"), headers={"Content-Type": "text/plain; charset=utf-8"}
        ),
        "/private/x": Route(b"<p>secret</p>", headers=HTML),
        "/no-kits": Route(b"<p>no</p>", headers=HTML),
        "/r1": Route(status=301, headers={"Location": "/r2"}),
        "/r2": Route(status=302, headers={"Location": "/en"}),
        "/loop": Route(status=302, headers={"Location": "/loop"}),
        "/to-private": Route(status=302, headers={"Location": "http://10.0.0.7/admin"}),
        "/to-metadata": Route(
            status=307, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
        ),
        "/to-trick": Route(status=302, headers={"Location": "http://2130706433/"}),
        "/to-ftp": Route(status=302, headers={"Location": "ftp://files.example.org/x"}),
        "/no-location": Route(status=302, headers={}),
        "/huge": Route(
            b"<html><body>" + b"<p>" + b"word " * 400_000 + b"</p></body></html>", headers=HTML
        ),
        "/gzip": Route(
            gzip.compress(fixture_bytes("article_en.html")),
            headers={**HTML, "Content-Encoding": "gzip"},
        ),
        "/bomb": Route(
            gzip.compress(b"a" * 5_000_000), headers={**HTML, "Content-Encoding": "gzip"}
        ),
        "/brotli": Route(b"xx", headers={**HTML, "Content-Encoding": "br"}),
        "/slow": Route(b"<p>late</p>", headers=HTML, delay_s=2.0),
        "/trickle": Route(
            b"<p>" + b"x" * 1000 + b"</p>", headers=HTML, chunks=10, chunk_delay_s=0.4
        ),
        "/pdf": Route(b"%PDF-1.7 ...", headers={"Content-Type": "application/pdf"}),
        "/png": Route(b"\x89PNG\r\n\x1a\n", headers={"Content-Type": "image/png"}),
        "/untyped-html": Route(b"<!DOCTYPE html><html><body><p>hi</p></body></html>", headers={}),
        "/untyped-bin": Route(b"\x00\x01\x02binary", headers={}),
        "/cp1256": Route(
            f"<html><body><p>{ARABIC * 3}</p></body></html>".encode("cp1256"),
            headers={"Content-Type": "text/html"},
        ),
        "/wrong-charset": Route(
            f"<html><body><p>{ARABIC * 3}</p></body></html>".encode("cp1256"),
            headers={"Content-Type": "text/html; charset=utf-8"},
        ),
        "/meta-charset": Route(
            f'<html><head><meta charset="windows-1256"></head><body><p>{ARABIC}</p></body></html>'.encode(
                "cp1256"
            ),
            headers={"Content-Type": "text/html"},
        ),
        "/bom": Route(
            b"\xef\xbb\xbf<html><body><p>" + ARABIC.encode() + b"</p></body></html>",
            headers={"Content-Type": "text/html; charset=windows-1256"},
        ),
        "/etag": _etag_route,
        "/echo": _echo_headers,
        "/error": Route(b"oops", 500, {"Content-Type": "text/plain"}),
        "/gone": Route(b"gone", 404, {"Content-Type": "text/plain"}),
        "/search": Route(json.dumps(SEARX).encode(), headers={"Content-Type": "application/json"}),
        "/api/search": _keyed,
        "/api/broken": Route(b"not json", headers={"Content-Type": "application/json"}),
        "/api/fail": Route(b"{}", 503, {"Content-Type": "application/json"}),
    }


@pytest.fixture(scope="session")
def site() -> Iterator[LocalSite]:
    with LocalSite(routes()) as s:  # type: ignore[arg-type]
        yield s


@pytest.fixture
def policy(site: LocalSite) -> FetchPolicy:
    return local_test_policy(site)


@pytest.fixture
def client() -> WebClient:
    return WebClient(sleep=lambda s: None)
