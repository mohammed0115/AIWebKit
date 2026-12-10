"""Safe fetching against the local site: redirects, SSRF on redirects, robots.txt, limits,
timeouts, content types, charsets, compression, cache, pauses, the test-only switch."""

from __future__ import annotations

import dataclasses
import json

import pytest

from aiwebkit import WebClient, fetch
from aiwebkit.errors import (
    BlockedAddressError,
    FetchTimeoutError,
    HTTPStatusError,
    InvalidParameterError,
    ProtocolError,
    RedirectLoopError,
    RobotsDisallowedError,
    TooManyRedirectsError,
    UnsupportedContentTypeError,
    URLRejectedError,
)
from aiwebkit.fetch import DEFAULT_USER_AGENT, FetchLimits, FetchPolicy
from aiwebkit.testing import LocalSite, Route, local_test_policy

from .conftest import ARABIC


def test_plain_fetch_has_provenance(
    site: LocalSite, policy: FetchPolicy, client: WebClient
) -> None:
    page = client.fetch(site.url("/ar"), policy=policy)
    assert page.status == 200
    assert page.content_type == "text/html"
    assert page.charset == "utf-8" and page.charset_source == "header"
    assert "أسعار الذهب" in page.text
    assert len(page.content_sha256) == 64
    assert page.fetched_at.endswith("Z")
    assert page.robots == "allowed"
    assert page.final_url == page.url == site.url("/ar")
    d = page.to_dict()
    assert d["schema"] == "aiwebkit.fetched_page/1"
    assert set(d["guidance"]) == {"summary", "caveats", "next_steps"}
    assert json.loads(json.dumps(d, ensure_ascii=False)) == d


def test_user_agent_and_headers(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    sent = json.loads(client.fetch(site.url("/echo"), policy=policy).text)
    assert sent["user-agent"] == DEFAULT_USER_AGENT
    assert "AIWebKit/" in DEFAULT_USER_AGENT and "Mozilla" not in DEFAULT_USER_AGENT
    assert "cookie" not in sent and "referer" not in sent
    assert sent["accept-encoding"] == "gzip, deflate"


def test_redirect_chain_is_followed_and_recorded(
    site: LocalSite, policy: FetchPolicy, client: WebClient
) -> None:
    page = client.fetch(site.url("/r1"), policy=policy)
    assert page.final_url == site.url("/en")
    assert [(r.status, r.to_url) for r in page.redirects] == [
        (301, site.url("/r2")),
        (302, site.url("/en")),
    ]
    assert "fetch.redirected" in [n.code for n in page.notes]


@pytest.mark.parametrize(
    ("path", "error"),
    [
        ("/to-private", BlockedAddressError),
        ("/to-metadata", BlockedAddressError),
        ("/to-trick", URLRejectedError),
        ("/to-ftp", URLRejectedError),
        ("/loop", RedirectLoopError),
        ("/no-location", ProtocolError),
    ],
)
def test_redirects_are_checked_again(
    site: LocalSite, policy: FetchPolicy, client: WebClient, path: str, error: type[Exception]
) -> None:
    with pytest.raises(error):
        client.fetch(site.url(path), policy=policy)


def test_a_redirect_cycle_is_not_a_longer_chain(
    site: LocalSite, policy: FetchPolicy, client: WebClient
) -> None:
    site.routes["/bounce-a"] = Route(status=302, headers={"Location": "/bounce-b"})
    site.routes["/bounce-b"] = Route(status=302, headers={"Location": "/bounce-a"})
    with pytest.raises(RedirectLoopError) as error:
        client.fetch(site.url("/bounce-a"), policy=policy)
    assert error.value.code == "fetch.redirect_loop"
    sent = [headers for path, headers in site.requests if path.startswith("/bounce")]
    assert sent and all("cookie" not in headers for headers in sent)


def test_https_host_header_omits_the_default_port() -> None:
    import ssl
    from ipaddress import ip_address

    from aiwebkit.fetch import _PinnedConnection
    from aiwebkit.safety import check_url

    target = check_url("https://example.com/news")
    conn = _PinnedConnection(
        target, ip_address("93.184.216.34"), FetchLimits(), ssl.create_default_context()
    )
    assert conn.default_port == 443
    conn.putrequest("GET", target.path_query)
    blob = b"".join(conn._buffer).decode("ascii")
    assert "Host: example.com" in blob
    assert "Host: example.com:443" not in blob
    assert ":443" not in blob
    plain = check_url("http://example.com/news")
    http = _PinnedConnection(plain, ip_address("93.184.216.34"), FetchLimits(), None)
    assert http.default_port == 80


def test_arabic_path_is_percent_encoded_once(
    site: LocalSite, policy: FetchPolicy, client: WebClient
) -> None:
    from urllib.parse import quote

    raw = "/ar/" + "نشرة-اليوم"
    encoded = quote(raw, safe="/")
    body = "نشرة".encode()
    site.routes[encoded] = Route(body, 200, {"Content-Type": "text/html; charset=utf-8"})
    page = client.fetch(site.url(raw), policy=policy)
    assert page.status == 200 and "نشرة" in page.text
    assert site.requests[-1][0] == encoded
    again = client.fetch(site.url(encoded), policy=policy)
    assert again.status == 200
    assert site.requests[-1][0] == encoded


def test_max_redirects(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    with pytest.raises(TooManyRedirectsError):
        client.fetch(site.url("/r1"), policy=policy, limits=FetchLimits(max_redirects=1))


def test_loopback_needs_the_test_policy(site: LocalSite, client: WebClient) -> None:
    with pytest.raises(URLRejectedError):
        client.fetch(site.url("/en"))
    with pytest.raises(BlockedAddressError):
        client.fetch(
            site.url("/en"), policy=FetchPolicy(allowed_ports=(site.port,), allow_ip_literals=True)
        )
    with pytest.raises(BlockedAddressError):
        fetch(f"http://localhost:{site.port}/en", policy=FetchPolicy(allowed_ports=(site.port,)))


def test_test_switch_cannot_be_set_normally() -> None:
    with pytest.raises(TypeError):
        FetchPolicy(test_allow_loopback=True)  # type: ignore[call-arg]
    p = local_test_policy(8000)
    assert p.test_allow_loopback
    assert not dataclasses.replace(p).test_allow_loopback
    assert (
        p.fingerprint()
        != FetchPolicy(
            **{f.name: getattr(p, f.name) for f in dataclasses.fields(p) if f.init}
        ).fingerprint()
    )


def test_robots(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    with pytest.raises(RobotsDisallowedError):
        client.fetch(site.url("/private/x"), policy=policy)
    with pytest.raises(RobotsDisallowedError):
        client.fetch(site.url("/no-kits"), policy=policy)
    off = local_test_policy(site, respect_robots=False)
    page = client.fetch(site.url("/private/x"), policy=off)
    assert page.robots == "not_checked"
    assert "fetch.robots_ignored" in [n.code for n in page.notes]
    robots_requests = [p for p, _ in site.requests if p == "/robots.txt"]
    client.fetch(site.url("/en"), policy=policy)
    assert len([p for p, _ in site.requests if p == "/robots.txt"]) == len(robots_requests)


@pytest.mark.parametrize(("robots", "allowed"), [(Route(b"", 404), True), (Route(b"", 500), False)])
def test_robots_status_rules(robots: Route, allowed: bool) -> None:
    with LocalSite({"/robots.txt": robots, "/p": Route(b"<p>x</p>")}) as s:
        c = WebClient(sleep=lambda t: None)
        if allowed:
            assert c.fetch(s.url("/p"), policy=local_test_policy(s)).robots == "no_robots_file"
        else:
            with pytest.raises(RobotsDisallowedError, match="RFC 9309"):
                c.fetch(s.url("/p"), policy=local_test_policy(s))


def test_crawl_delay_and_polite_pause() -> None:
    now = [0.0]
    slept: list[float] = []

    def sleep(t: float) -> None:
        slept.append(t)
        now[0] += t

    with LocalSite(
        {
            "/robots.txt": Route(b"User-agent: *\nCrawl-delay: 3\n"),
            "/a": Route(b"<p>a</p>"),
            "/b": Route(b"<p>b</p>"),
        }
    ) as s:
        c = WebClient(clock=lambda: now[0], sleep=sleep)
        pol = local_test_policy(s, min_host_interval_s=1.0, use_cache=False)
        c.fetch(s.url("/a"), policy=pol)
        c.fetch(s.url("/b"), policy=pol)
    assert slept and max(slept) == pytest.approx(3.0)


def test_huge_page_is_cut(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    page = client.fetch(site.url("/huge"), policy=policy, limits=FetchLimits(max_bytes=100_000))
    assert page.truncated and page.body_bytes == 100_000
    assert "fetch.truncated" in [n.code for n in page.notes]


def test_gzip_and_bounded_decompression(
    site: LocalSite, policy: FetchPolicy, client: WebClient
) -> None:
    page = client.fetch(site.url("/gzip"), policy=policy)
    assert "Blue Nile" in page.text and not page.truncated
    bomb = client.fetch(site.url("/bomb"), policy=policy, limits=FetchLimits(max_bytes=50_000))
    assert bomb.truncated and bomb.body_bytes == 50_000
    with pytest.raises(ProtocolError, match="not supported"):
        client.fetch(site.url("/brotli"), policy=policy)


def test_timeouts(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    with pytest.raises(FetchTimeoutError):
        client.fetch(site.url("/slow"), policy=policy, limits=FetchLimits(read_timeout_s=0.3))
    with pytest.raises(FetchTimeoutError):
        client.fetch(site.url("/trickle"), policy=policy, limits=FetchLimits(total_timeout_s=0.8))


@pytest.mark.parametrize("path", ["/pdf", "/png", "/untyped-bin"])
def test_content_types_refused(
    site: LocalSite, policy: FetchPolicy, client: WebClient, path: str
) -> None:
    with pytest.raises(UnsupportedContentTypeError):
        client.fetch(site.url(path), policy=policy)


def test_untyped_html_is_sniffed(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    page = client.fetch(site.url("/untyped-html"), policy=policy)
    assert page.content_type == "text/html"
    assert "fetch.content_type_sniffed" in [n.code for n in page.notes]


def test_plain_text(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    assert client.fetch(site.url("/plain"), policy=policy).content_type == "text/plain"


@pytest.mark.parametrize(("path", "status"), [("/error", 500), ("/gone", 404)])
def test_error_status(
    site: LocalSite, policy: FetchPolicy, client: WebClient, path: str, status: int
) -> None:
    with pytest.raises(HTTPStatusError) as info:
        client.fetch(site.url(path), policy=policy)
    assert info.value.status == status and info.value.code == "fetch.http_status"


def test_charsets(site: LocalSite, policy: FetchPolicy, client: WebClient) -> None:
    fb = client.fetch(site.url("/cp1256"), policy=policy)
    assert (fb.charset, fb.charset_source) == ("windows-1256", "fallback")
    assert ARABIC.strip() in fb.text
    assert "fetch.charset_fallback" in [n.code for n in fb.notes]
    wrong = client.fetch(site.url("/wrong-charset"), policy=policy)
    assert wrong.charset == "windows-1256" and wrong.declared_charset == "utf-8"
    assert ARABIC.strip() in wrong.text
    assert "fetch.charset_mismatch" in [n.code for n in wrong.notes]
    meta = client.fetch(site.url("/meta-charset"), policy=policy)
    assert (meta.charset, meta.charset_source) == ("windows-1256", "meta")
    bom = client.fetch(site.url("/bom"), policy=policy)
    assert (bom.charset, bom.charset_source) == ("utf-8", "bom")
    assert ARABIC.strip() in bom.text


def test_cache_fresh_and_revalidated(site: LocalSite) -> None:
    now = [0.0]
    c = WebClient(clock=lambda: now[0], sleep=lambda t: None)
    pol = local_test_policy(site, cache_ttl_s=60)
    first = c.fetch(site.url("/etag"), policy=pol)
    assert first.from_cache == "no"
    assert c.fetch(site.url("/etag"), policy=pol).from_cache == "fresh"
    now[0] += 120
    again = c.fetch(site.url("/etag"), policy=pol)
    assert again.from_cache == "revalidated"
    assert again.text == first.text and again.content_sha256 == first.content_sha256
    assert any(h.get("if-none-match") == '"v1"' for p, h in site.requests if p == "/etag")


def test_cache_is_keyed_by_policy(site: LocalSite) -> None:
    c = WebClient(sleep=lambda t: None)
    c.fetch(site.url("/en"), policy=local_test_policy(site))
    with pytest.raises(URLRejectedError):
        c.fetch(site.url("/en"))


def test_limits_and_policy_are_validated() -> None:
    with pytest.raises(InvalidParameterError):
        FetchLimits(max_bytes=0)
    with pytest.raises(InvalidParameterError):
        FetchLimits(max_redirects=99)
    with pytest.raises(InvalidParameterError):
        FetchPolicy(allowed_ports=())
    with pytest.raises(InvalidParameterError):
        FetchPolicy(min_host_interval_s=-1)
