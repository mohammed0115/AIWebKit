"""The command-line tools run offline: registry listing, the offline demo, and clean JSON
errors for a refused URL and a missing search provider."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(*args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AIWEBKIT_")}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=ROOT,
        timeout=120,
    )


def test_capabilities_tool() -> None:
    out = run("tools/capabilities.py", "--tools", "input_schema")
    assert out.returncode == 0
    names = {t["name"] for t in json.loads(out.stdout)}
    assert {"web__fetch", "web__session__bundle"} <= names


def test_offline_demo() -> None:
    out = run("tools/demo_offline.py", "--bundle")
    assert out.returncode == 0, out.stderr
    bundle = json.loads(out.stdout)
    assert [s["source_id"] for s in bundle["sources"]] == ["S1", "S2"]
    assert bundle["sources"][1]["scan"]["risk"] == "high"


def test_fetch_tool_refuses_local_addresses() -> None:
    for url in (
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
    ):
        out = run("tools/fetch.py", url)
        assert out.returncode == 2
        assert json.loads(out.stdout)["error"]["code"] == "fetch.url_rejected"


def test_search_tool_needs_a_provider() -> None:
    out = run("tools/search.py", "gold")
    assert out.returncode == 2
    assert json.loads(out.stdout)["error"]["code"] == "search.not_configured"
