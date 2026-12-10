"""Research sessions: approval, budgets, deduplication, failures and the JSON bundle
(schema kept equal to docs/research_bundle.schema.json)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aiwebkit import (
    Budget,
    ResearchSession,
    SearxngProvider,
    WebClient,
    canonical_key,
    create_session,
)
from aiwebkit._jsonschema import KEYWORDS, validate_instance
from aiwebkit.errors import ApprovalRequiredError, BudgetExceededError, InvalidParameterError
from aiwebkit.session import RESEARCH_BUNDLE_JSON_SCHEMA
from aiwebkit.testing import LocalSite, local_test_policy

ROOT = Path(__file__).resolve().parent.parent


def make(site: LocalSite, client: WebClient, **budget: int) -> ResearchSession:
    return ResearchSession(
        "كيف تغيرت أسعار الذهب في الخرطوم؟",
        Budget(**budget) if budget else None,
        policy=local_test_policy(site),
        client=client,
        provider=SearxngProvider(f"http://127.0.0.1:{site.port}", client=client),
    )


def test_nothing_runs_without_approval(site: LocalSite, client: WebClient) -> None:
    s = make(site, client)
    before = len(site.requests)
    with pytest.raises(ApprovalRequiredError):
        s.fetch(site.url("/ar"))
    with pytest.raises(ApprovalRequiredError):
        s.search("gold")
    assert len(site.requests) == before
    with pytest.raises(InvalidParameterError):
        s.approve(approved_by=" ")
    s.approve(approved_by="research lead", budget=Budget(max_pages=5, max_searches=1))
    assert s.approved and s.budget.max_pages == 5


def test_research_loop_and_bundle(site: LocalSite, client: WebClient) -> None:
    s = make(site, client)
    s.approve(approved_by="research lead", note="gold prices plan")
    results = s.search("gold", language="ar", region="SD")
    assert len(results.results) == 2
    a = s.fetch(site.url("/ar"))
    b = s.fetch(site.url("/en"))
    inj = s.fetch(site.url("/inject"))
    assert (a.status, a.source_id, b.source_id, inj.source_id) == ("added", "S1", "S2", "S3")
    assert s.fetch(site.url("/ar")).duplicate_kind == "same_url"
    assert s.fetch(site.url("/ar?utm_source=x")).duplicate_kind == "same_url"
    assert s.fetch(site.url("/r1")).duplicate_kind == "same_url"  # redirects to /en
    assert s.fetch(site.url("/en-same")).duplicate_kind == "same_text"
    near = s.fetch(site.url("/en-copy"))
    assert near.duplicate_kind == "near_duplicate" and near.duplicate_of == "S2"
    failed = s.fetch(site.url("/private/x"))
    assert failed.status == "failed" and failed.error_code == "fetch.robots_disallowed"
    assert s.fetch(site.url("/pdf")).error_code == "fetch.unsupported_content_type"
    assert s.document("S1").title.startswith("ارتفاع")
    bundle = s.bundle().to_dict()
    assert validate_instance(RESEARCH_BUNDLE_JSON_SCHEMA, bundle, "bundle") == []
    assert bundle["schema"] == "aiwebkit.research_bundle" and bundle["schema_version"] == "1.0.0"
    assert [src["source_id"] for src in bundle["sources"]] == ["S1", "S2", "S3"]
    assert len(bundle["duplicates"]) == 5 and len(bundle["failures"]) == 2
    s3 = bundle["sources"][2]
    assert s3["scan"]["risk"] == "high"
    assert any("automated readers" in c for c in bundle["guidance"]["caveats"])
    assert bundle["notice"] in bundle["guidance"]["next_steps"]
    for src in bundle["sources"]:
        for p in src["passages"]:
            assert s.document(src["source_id"]).text[p["start"] : p["end"]] == p["text"]
    assert bundle["approval"]["approved_by"] == "research lead"
    assert json.loads(json.dumps(bundle, ensure_ascii=False)) == bundle
    entry = a.to_dict()
    assert entry["source"]["source_id"] == "S1" and "guidance" in entry


def test_budgets(site: LocalSite, client: WebClient) -> None:
    s = make(site, client, max_pages=2, max_searches=1)
    s.approve(approved_by="lead")
    s.fetch(site.url("/ar"))
    s.fetch(site.url("/gone"))  # failures use the budget too
    with pytest.raises(BudgetExceededError) as info:
        s.fetch(site.url("/en"))
    assert (
        info.value.limit_name == "Budget.max_pages" and info.value.code == "limit.budget_exceeded"
    )
    s.search("x")
    with pytest.raises(BudgetExceededError):
        s.search("y")
    assert s.remaining() == {
        "pages": 0,
        "searches": 0,
        "bytes": s.budget.max_total_bytes - s.bytes_used,
    }
    caveats = s.bundle().to_dict()["guidance"]["caveats"]
    assert any("budget is used up" in c for c in caveats)


def test_byte_budget_cuts_pages(site: LocalSite, client: WebClient) -> None:
    s = make(site, client, max_total_bytes=3000)
    s.approve(approved_by="lead")
    e = s.fetch(site.url("/ar"))
    assert e.document is not None and e.document.truncated
    assert s.bytes_used == 3000
    with pytest.raises(BudgetExceededError):
        s.fetch(site.url("/en"))


def test_canonical_key() -> None:
    assert (
        canonical_key("http://WWW.Example.org:80/a/?utm_source=x&b=2&a=1#f")
        == "https://example.org/a?a=1&b=2"
    )
    assert canonical_key("https://example.org") == "https://example.org/"
    assert canonical_key("https://example.org:8443/x") == "https://example.org:8443/x"


def test_create_session_uses_a_normal_policy() -> None:
    s = create_session("q", Budget(max_pages=3), respect_robots=False)
    assert not s.policy.test_allow_loopback and not s.policy.respect_robots
    assert not s.approved


def test_schema_file_equals_code() -> None:
    on_disk = json.loads((ROOT / "docs" / "research_bundle.schema.json").read_text("utf-8"))
    assert on_disk == RESEARCH_BUNDLE_JSON_SCHEMA

    def keywords(node: object) -> set[str]:
        if isinstance(node, dict):
            out = set()
            for k, v in node.items():
                if k == "properties":
                    for sub in v.values():
                        out |= keywords(sub)
                else:
                    out.add(k)
                    out |= keywords(v)
            return out
        if isinstance(node, list):
            return set().union(*(keywords(x) for x in node)) if node else set()
        return set()

    assert keywords(RESEARCH_BUNDLE_JSON_SCHEMA) <= KEYWORDS
