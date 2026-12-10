"""The SSRF guard: URL rules, address rules, resolution (no network: the resolver is
replaced)."""

from __future__ import annotations

import ipaddress

import pytest

from aiwebkit import safety
from aiwebkit.errors import BlockedAddressError, PortNotAllowedError, ResolveError, URLRejectedError
from aiwebkit.safety import address_problem, check_url, resolve_host


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.org/",
        "file:///etc/passwd",
        "gopher://example.org/",
        "javascript:alert(1)",
        "data:text/html,hi",
        "//example.org/x",
        "http://user:pass@example.org/",
        "http://user@example.org/",
        "http:///nohost",
        "",
        "http://exa mple.org/",
        "http://example.org/\x00",
        "http://2130706433/",
        "http://0x7f.1/",
        "http://0x7f000001/",
        "http://127.1/",
        "http://0177.0.0.1/",
        "http://017700000001/",
        "http://127.000.000.001/",
        "http://exa_mple.org/",
        "http://[fe80::1%25eth0]/",
    ],
)
def test_rejected_urls(url: str) -> None:
    with pytest.raises(URLRejectedError):
        check_url(url, allow_ip_literals=True)


def test_arabic_path_is_encoded_and_the_host_is_checked_again() -> None:
    target = check_url("https://مثال.example/نشرة?q=حدود")
    assert target.url.isascii() and target.path_query.isascii()
    assert target.host.startswith("xn--")
    assert "نشرة" not in target.path_query and "%" in target.path_query
    assert "حدود" not in target.path_query
    again = check_url(target.url)
    assert again.host == target.host and again.path_query == target.path_query
    once = check_url("https://example.com/ar/%D9%86%D8%B4%D8%B1%D8%A9")
    assert "%25" not in once.path_query
    assert once.path_query == "/ar/%D9%86%D8%B4%D8%B1%D8%A9"


def test_ip_literals_need_the_policy() -> None:
    with pytest.raises(URLRejectedError, match="IP address"):
        check_url("http://93.184.215.14/")
    with pytest.raises(URLRejectedError, match="IP address"):
        check_url("http://[2606:2800:21f:cb07:6820:80da:af6b:8b2c]/")
    t = check_url("http://93.184.215.14/", allow_ip_literals=True)
    assert t.ip_literal == ipaddress.ip_address("93.184.215.14")


def test_ports() -> None:
    assert check_url("https://example.org/a?b=1#frag").url == "https://example.org/a?b=1"
    assert check_url("https://example.org:443/").port == 443
    with pytest.raises(PortNotAllowedError):
        check_url("http://example.org:8080/")
    with pytest.raises(PortNotAllowedError):
        check_url("http://example.org:22/")
    assert check_url("http://example.org:8080/", allowed_ports=(8080,)).port == 8080
    with pytest.raises(URLRejectedError):
        check_url("http://example.org:99999/")


def test_normalisation_and_idna() -> None:
    t = check_url("HTTPS://Example.ORG./path")
    assert (t.scheme, t.host, t.path_query) == ("https", "example.org", "/path")
    t = check_url("https://مثال.السودان/")
    assert t.host.startswith("xn--")
    with pytest.raises(URLRejectedError, match="plain http"):
        check_url("http://example.org/", allow_http=False)


@pytest.mark.parametrize(
    ("addr", "problem"),
    [
        ("127.0.0.1", "loopback"),
        ("10.1.2.3", "private"),
        ("172.16.0.1", "private"),
        ("192.168.1.1", "private"),
        ("169.254.169.254", "link_local"),
        ("100.64.0.1", "not_global"),
        ("0.0.0.0", "unspecified"),
        ("224.0.0.1", "multicast"),
        ("240.0.0.1", "reserved"),
        ("255.255.255.255", "reserved"),
        ("192.0.2.1", "private"),
        ("198.18.0.1", "private"),
        ("::1", "loopback"),
        ("::", "unspecified"),
        ("fe80::1", "link_local"),
        ("fc00::1", "private"),
        ("ff02::1", "multicast"),
        ("::ffff:127.0.0.1", "loopback (inside an IPv6 address)"),
        ("::ffff:10.0.0.1", "private (inside an IPv6 address)"),
        ("2002:7f00:1::1", "loopback (inside an IPv6 address)"),
        ("64:ff9b::a9fe:a9fe", "link_local (inside an IPv6 address)"),
        ("2001:0:4136:e378:8000:63bf:f5ff:fffe", "private (inside an IPv6 address)"),
    ],
)
def test_blocked_addresses(addr: str, problem: str) -> None:
    """Every listed address is blocked. Python versions disagree on which flag some ranges
    carry (``is_private`` vs ``is_reserved``), so only the unambiguous names are exact."""
    found = address_problem(ipaddress.ip_address(addr))
    assert found is not None
    if problem.split(" ")[0] in ("loopback", "link_local", "multicast", "unspecified"):
        assert found == problem
    if "inside" in problem:
        assert found.endswith("(inside an IPv6 address)")


@pytest.mark.parametrize("addr", ["93.184.215.14", "8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses(addr: str) -> None:
    assert address_problem(ipaddress.ip_address(addr)) is None


def test_resolution_checks_every_address(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        "good.example.org": ["93.184.215.14"],
        "rebind.example.org": ["93.184.215.14", "127.0.0.1"],
        "meta.example.org": ["169.254.169.254"],
        "v6.example.org": ["::1"],
    }

    def fake(host: str, port: int) -> list[str]:
        if host not in answers:
            raise OSError("no such host")
        return answers[host]

    monkeypatch.setattr(safety, "RESOLVER", [fake])
    assert resolve_host(check_url("https://good.example.org/")) == [
        ipaddress.ip_address("93.184.215.14")
    ]
    for host in ("rebind", "meta", "v6"):
        with pytest.raises(BlockedAddressError):
            resolve_host(check_url(f"https://{host}.example.org/"))
    with pytest.raises(ResolveError):
        resolve_host(check_url("https://missing.example.org/"))
    # the test-only switch opens loopback and nothing else
    assert resolve_host(check_url("https://v6.example.org/"), allow_loopback=True)
    with pytest.raises(BlockedAddressError):
        resolve_host(check_url("https://meta.example.org/"), allow_loopback=True)
