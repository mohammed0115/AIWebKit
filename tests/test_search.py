"""Search providers against mock JSON answers on the local site; keys never leak."""

from __future__ import annotations

import json

import pytest

from aiwebkit import HttpJsonSearchProvider, SearxngProvider, WebClient, provider_from_env, search
from aiwebkit.errors import InvalidParameterError, SearchError, SearchNotConfiguredError
from aiwebkit.search import MAPPINGS, SearchProvider
from aiwebkit.testing import LocalSite

KEY = "sekret-key-123"


def test_searxng(site: LocalSite, client: WebClient) -> None:
    p = SearxngProvider(f"http://127.0.0.1:{site.port}", client=client)
    assert isinstance(p, SearchProvider)
    r = p.search("أسعار الذهب", language="ar", region="SD", max_results=5)
    assert [x.url for x in r.results] == [
        "https://news.example.sd/gold",
        "https://agency.example.com/r",
    ]
    assert [x.rank for x in r.results] == [1, 2]
    assert r.results[0].engine == "engine-a" and r.results[0].snippet == "Prices rose"
    assert "search.dropped" in [n.code for n in r.notes]
    path, _ = next((p, h) for p, h in reversed(site.requests) if p.startswith("/search"))
    assert "format=json" in path and "language=ar-SD" in path
    data = r.to_dict()
    assert data["schema"] == "aiwebkit.search_results/1"
    assert json.loads(json.dumps(data)) == data


def test_http_json_with_header_key(site: LocalSite, client: WebClient) -> None:
    p = HttpJsonSearchProvider(
        f"http://127.0.0.1:{site.port}/api/search",
        api_key=KEY,
        mapping="web_results",
        client=client,
    )
    r = p.search("nile floods")
    assert [x.url for x in r.results] == ["https://a.example.org/x"]
    assert r.results[0].snippet == "D"
    assert KEY not in json.dumps(r.to_dict()) and KEY not in repr(p)


def test_http_json_key_as_parameter_never_leaks(site: LocalSite, client: WebClient) -> None:
    p = HttpJsonSearchProvider(
        f"http://127.0.0.1:{site.port}/api/fail", api_key=KEY, key_param="key", client=client
    )
    with pytest.raises(SearchError) as info:
        p.search("x")
    assert KEY not in str(info.value) and KEY not in repr(info.value.__reduce__())
    p = HttpJsonSearchProvider(
        f"http://127.0.0.1:{site.port}/api/search", api_key="wrong", client=client
    )
    with pytest.raises(SearchError, match="401"):
        p.search("x")


def test_bad_answers(site: LocalSite, client: WebClient) -> None:
    with pytest.raises(SearchError, match="JSON"):
        HttpJsonSearchProvider(f"http://127.0.0.1:{site.port}/api/broken", client=client).search(
            "x"
        )
    with pytest.raises(SearchError, match="result list"):
        HttpJsonSearchProvider(
            f"http://127.0.0.1:{site.port}/search", mapping="items", client=client
        ).search("x")


def test_arguments_are_checked() -> None:
    p = SearxngProvider("http://127.0.0.1:1")
    for kwargs in ({"max_results": 0}, {"max_results": 51}, {"safe": "maybe"}):
        with pytest.raises(InvalidParameterError):
            p.search("q", **kwargs)  # type: ignore[arg-type]
    with pytest.raises(InvalidParameterError):
        p.search("   ")
    with pytest.raises(InvalidParameterError):
        HttpJsonSearchProvider("http://x.example.org/", mapping="nope")
    assert set(MAPPINGS) >= {"searxng", "web_results", "items", "organic_results", "web_pages"}


def test_provider_from_env() -> None:
    with pytest.raises(SearchNotConfiguredError):
        provider_from_env({})
    assert isinstance(
        provider_from_env({"AIWEBKIT_SEARXNG_URL": "http://searx:8080"}), SearxngProvider
    )
    p = provider_from_env(
        {
            "AIWEBKIT_SEARCH_ENDPOINT": "https://api.example.org/search",
            "AIWEBKIT_SEARCH_API_KEY": KEY,
            "AIWEBKIT_SEARCH_MAPPING": "items",
            "AIWEBKIT_SEARCH_PARAMS": "cx=abc&lr=lang_ar",
        }
    )
    assert isinstance(p, HttpJsonSearchProvider) and KEY not in repr(p)
    with pytest.raises(SearchNotConfiguredError):
        provider_from_env({"AIWEBKIT_SEARCH_PROVIDER": "other"})
    with pytest.raises(SearchNotConfiguredError):
        provider_from_env({"AIWEBKIT_SEARCH_PROVIDER": "searxng"})


def test_module_search_uses_given_provider(
    site: LocalSite, client: WebClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AIWEBKIT_SEARXNG_URL", raising=False)
    monkeypatch.delenv("AIWEBKIT_SEARCH_ENDPOINT", raising=False)
    monkeypatch.delenv("AIWEBKIT_SEARCH_PROVIDER", raising=False)
    with pytest.raises(SearchNotConfiguredError):
        search("x")
    r = search("x", provider=SearxngProvider(f"http://127.0.0.1:{site.port}", client=client))
    assert r.provider == "searxng" and len(r.results) == 2
