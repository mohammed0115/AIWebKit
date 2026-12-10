"""One opt-in live test: fetches a stable public page. Skipped unless
AIWEBKIT_LIVE_TESTS=1 (never in CI by default)."""

from __future__ import annotations

import os

import pytest

from aiwebkit import WebClient, extract, scan_untrusted

pytestmark = pytest.mark.live


@pytest.mark.skipif(
    os.environ.get("AIWEBKIT_LIVE_TESTS") != "1", reason="set AIWEBKIT_LIVE_TESTS=1"
)
def test_fetch_a_stable_public_page() -> None:
    page = WebClient().fetch("https://example.com/")
    assert page.status == 200 and page.content_type == "text/html"
    doc = extract(page)
    assert "Example Domain" in doc.title
    assert scan_untrusted(doc).risk == "none"
