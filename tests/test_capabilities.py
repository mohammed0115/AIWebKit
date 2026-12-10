"""Capability registry: coverage, schemas, the gate rule, tool export, calls and approval
(per call and per approved plan), and that no tool call can reach the test-only switch."""

from __future__ import annotations

import importlib
import inspect
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from aiwebkit import WebClient, guidance
from aiwebkit import capabilities as caps
from aiwebkit.capabilities.types import CAPABILITY_JSON_SCHEMA
from aiwebkit.errors import ERROR_CODES, ApprovalRequiredError, InvalidParameterError
from aiwebkit.session import ResearchSession
from aiwebkit.testing import LocalSite, local_test_policy

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_IDS = {
    "web.search",
    "web.fetch",
    "web.extract",
    "web.scan",
    "web.signals",
    "web.passages",
    "web.cite",
    "web.session.create",
    "web.session.search",
    "web.session.fetch",
    "web.session.document",
    "web.session.bundle",
}


def _public_functions() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in caps.PUBLIC_MODULES:
        mod = importlib.import_module(name)
        for attr in mod.__all__:
            obj = getattr(mod, attr)
            if inspect.isfunction(obj):
                out[f"{name}.{attr}"] = obj
    return out


def test_every_public_function_has_an_entry_or_a_reason() -> None:
    covered = {c.call for c in caps.list_capabilities()}
    funcs = _public_functions()
    missing = sorted(
        n for n, f in funcs.items() if f not in covered and n not in caps.NOT_CAPABILITIES
    )
    assert missing == []
    assert sorted(set(caps.NOT_CAPABILITIES) - set(funcs)) == []
    assert [n for n, f in funcs.items() if f in covered and n in caps.NOT_CAPABILITIES] == []
    assert all(len(r) > 10 for r in caps.NOT_CAPABILITIES.values())


def test_required_capabilities_are_listed() -> None:
    ids = [c.id for c in caps.list_capabilities()]
    assert set(ids) == REQUIRED_IDS and ids == sorted(ids)
    for c in caps.list_capabilities():
        assert caps.get_capability(caps.tool_name(c.id)) is c
    with pytest.raises(InvalidParameterError, match=r"web\.fetch"):
        caps.get_capability("web.fetchh")


def test_entries_match_the_schema_and_the_published_file() -> None:
    on_disk = json.loads((ROOT / "docs" / "capability.schema.json").read_text("utf-8"))
    assert on_disk == CAPABILITY_JSON_SCHEMA
    listing = caps.describe_capabilities()
    assert listing["schema"] == caps.CAPABILITY_LIST_SCHEMA
    assert json.loads(json.dumps(listing, allow_nan=False, ensure_ascii=False)) == listing
    for d in listing["capabilities"]:
        assert caps.validate_instance(CAPABILITY_JSON_SCHEMA, d) == [], d["id"]


def test_summaries_and_descriptions_come_from_the_code() -> None:
    for c in caps.list_capabilities():
        assert c.call is not None and c.summary
        names = set(inspect.signature(c.call).parameters) - {"self"}
        assert {p.name for p in c.params if p.name != c.bound_to} | set(c.hidden) == names
        for p in c.params:
            assert p.description, (c.id, p.name)


def test_codes_errors_and_outputs() -> None:
    schema_ids = {
        json.loads(p.read_text("utf-8"))["$id"] for p in (ROOT / "docs").glob("*.schema.json")
    }
    assert "aiwebkit.research_bundle/1.0.0" in schema_ids
    for c in caps.list_capabilities():
        assert set(c.errors) <= set(ERROR_CODES), c.id
        for family in c.codes:
            prefix = family.rstrip("*")
            assert any(code.startswith(prefix) for code in guidance.WORDING), (c.id, family)
    fetch_cap = caps.get_capability("web.fetch")
    assert fetch_cap.limits["FetchLimits"]["max_bytes"] == 5_000_000
    assert "test_allow_loopback" not in fetch_cap.limits["FetchPolicy"]


def test_gate_rule() -> None:
    """Gated exactly when a capability uses the network; per call for the standalone ones,
    per approved plan for the session's."""
    for c in caps.list_capabilities():
        assert c.gated == ("network" in c.side_effects), c.id
        assert bool(c.gate_reason) == c.gated
        assert (c.gate_scope is not None) == c.gated
        assert c.side_effects and c.privacy
        if c.gated:
            assert c.gate_scope == ("plan" if c.id.startswith("web.session.") else "call")


def test_examples_are_valid_arguments() -> None:
    for c in caps.list_capabilities():
        assert caps.validate_arguments(c.id, c.example) == [], c.id


def test_the_test_switch_is_unreachable_from_tool_calls() -> None:
    schema = json.dumps(caps.describe_capabilities())
    assert "test_allow_loopback" not in schema
    errs = caps.validate_arguments(
        "web.fetch", {"url": "http://127.0.0.1/", "policy": {"test_allow_loopback": True}}
    )
    assert errs == ["arguments.policy: unknown key 'test_allow_loopback'"]
    for hidden_name in ("approve", "client", "provider"):
        for c in caps.list_capabilities():
            assert c.param(hidden_name) is None


def test_tool_export_formats() -> None:
    plain = caps.export_tools("json_schema")
    assert plain["web.fetch"]["$schema"] == caps.DIALECT
    listed = caps.export_tools("input_schema")
    for t in listed:
        assert set(t) == {"name", "description", "input_schema"}
        assert t["name"].replace("_", "").isalnum() and len(t["name"]) <= 64
    fetch_tool = next(t for t in listed if t["name"] == "web__fetch")
    assert "approval" in fetch_tool["description"]
    plan_tool = next(t for t in listed if t["name"] == "web__session__fetch")
    assert "research plan" in plan_tool["description"]
    fn = caps.export_tools("function_parameters")
    assert fn[0]["type"] == "function"
    with pytest.raises(InvalidParameterError):
        caps.export_tools("xml")


def test_listing_imports_no_optional_package() -> None:
    code = (
        "import sys; from aiwebkit import capabilities as c; c.describe_capabilities(); "
        "c.export_tools('input_schema'); print('trafilatura' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_gated_calls_refuse_before_any_network(site: LocalSite) -> None:
    before = len(site.requests)
    with pytest.raises(ApprovalRequiredError):
        caps.call("web.fetch", {"url": site.url("/ar")})
    with pytest.raises(ApprovalRequiredError):
        caps.call("web.search", {"query": "gold"})
    assert len(site.requests) == before
    with pytest.raises(InvalidParameterError):
        caps.call(
            "web.fetch",
            {"url": site.url("/ar"), "policy": {"test_allow_loopback": True}},
            approve=True,
        )
    with pytest.raises(Exception, match="IP address"):
        caps.call("web.fetch", {"url": site.url("/ar")}, approve=True)
    with pytest.raises(Exception, match="resolves to a loopback"):
        caps.call(
            "web.fetch",
            {"url": f"http://localhost:{site.port}/ar", "policy": {"allowed_ports": [site.port]}},
            approve=True,
        )


def test_step_chain_and_plan_approval(site: LocalSite) -> None:
    session = ResearchSession(
        "q", policy=local_test_policy(site), client=WebClient(sleep=lambda t: None)
    )
    results: dict[str, Any] = {"s": session}
    with pytest.raises(ApprovalRequiredError, match="research plan"):
        caps.call(
            "web.session.fetch",
            {"session": {"$step": "s"}, "url": site.url("/ar")},
            results=results,
        )
    session.approve(approved_by="lead")
    entry = caps.call(
        "web.session.fetch", {"session": {"$step": "s"}, "url": site.url("/ar")}, results=results
    )
    assert entry.status == "added"
    results["doc"] = caps.call(
        "web.session.document", {"session": {"$step": "s"}, "source_id": "S1"}, results=results
    )
    results["scan"] = caps.call("web.scan", {"document": {"$step": "doc"}}, results=results)
    sig = caps.call(
        "web.signals", {"document": {"$step": "doc"}, "scan": {"$step": "scan"}}, results=results
    )
    assert sig.scan_risk == "none"
    passages = caps.result_to_json(
        caps.call("web.passages", {"document": {"$step": "doc"}}, results=results)
    )
    cite = caps.call(
        "web.cite", {"document": {"$step": "doc"}, "passage_id": passages[0]["id"]}, results=results
    )
    assert cite.passage_id == passages[0]["id"]
    bundle = caps.result_to_json(
        caps.call("web.session.bundle", {"session": {"$step": "s"}}, results=results)
    )
    assert bundle["sources"][0]["source_id"] == "S1"
    with pytest.raises(InvalidParameterError, match="expected a Document"):
        caps.call("web.scan", {"document": {"$step": "s"}}, results=results)
    created = caps.call("web.session.create", {"question": "q", "budget": {"max_pages": 3}})
    assert created.budget.max_pages == 3 and not created.approved
