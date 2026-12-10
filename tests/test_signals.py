"""Source signals: domain types, age, author, citations, near-duplicates (MinHash,
deterministic). Signals are not verdicts."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys

import pytest

from aiwebkit import domain_type, extract, minhash, scan_untrusted, source_signals

from .test_extract import AR, EN, INJ


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://www.moh.gov.sd/a", "gov"),
        ("https://data.gov/x", "gov"),
        ("https://www.service.gouv.fr/", "gov"),
        ("https://www.army.mil/", "gov"),
        ("https://www.uofk.edu.sd/", "edu"),
        ("https://www.ox.ac.uk/", "edu"),
        ("https://mit.edu/", "edu"),
        ("https://www.who.int/", "int"),
        ("https://redcross.org/", "org"),
        ("https://charity.org.sd/", "org"),
        ("https://www.alakhbar.example/x", "news_like"),
        ("https://site.example.com/news/2026/x", "news_like"),
        ("https://shop.example.com/", "commercial"),
        ("https://shop.com.sd/", "commercial"),
        ("https://example.sd/", "other"),
    ],
)
def test_domain_types(url: str, kind: str) -> None:
    assert domain_type(url) == kind


def test_signals_of_a_dated_authored_article() -> None:
    d = extract(AR)
    s = source_signals(d, scan=scan_untrusted(d), now="2026-12-10")
    assert s.https and s.domain_type == "news_like"
    assert s.age_days == 20 and s.has_author and s.has_date
    assert s.citations == 2 and s.outbound_links == 2
    assert s.scan_risk == "none"
    assert "not" in s.note and "true" in s.note
    data = s.to_dict()
    assert data["schema"] == "aiwebkit.source_signals/1"
    assert data["note"] in data["guidance"]["next_steps"]


def test_old_and_flagged() -> None:
    d = extract(EN)
    s = source_signals(d, now="2030-01-01")
    assert "signals.old_content" in [n.code for n in s.notes]
    inj = extract(INJ)
    s = source_signals(inj, scan=scan_untrusted(inj))
    codes = [n.code for n in s.notes]
    assert {
        "signals.undated",
        "signals.no_author",
        "signals.no_citations",
        "signals.injection",
    } <= set(codes)


def test_minhash_is_deterministic_and_finds_near_copies() -> None:
    a = extract(EN)
    b = dataclasses.replace(
        a,
        text=a.text.replace("Tuesday morning", "Tuesday evening"),
        url="https://copy.example.org/",
    )
    c = extract(AR)
    assert minhash(a.text).values == minhash(a.text).values
    assert minhash(a.text).similarity(minhash(b.text)) >= 0.8
    assert minhash(a.text).similarity(minhash(c.text)) < 0.1
    s = source_signals(a, others=[b, c])
    assert len(s.near_duplicates) == 1 and not s.near_duplicates[0].exact
    same = dataclasses.replace(
        a,
        url="https://mirror.example.org/",
        canonical_url=None,
        final_url="https://mirror.example.org/",
    )
    s = source_signals(a, others=[same])
    assert s.near_duplicates[0].exact and s.near_duplicates[0].similarity == 1.0
    assert minhash("").values == ()


def test_minhash_is_the_same_in_another_process() -> None:
    text = extract(AR).text
    code = "import sys; from aiwebkit import minhash; print(minhash(sys.stdin.read()).values[:5])"
    env = {**os.environ, "PYTHONHASHSEED": "123", "PYTHONIOENCODING": "utf-8"}
    out = subprocess.run(
        [sys.executable, "-c", code],
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
    )
    assert out.stdout.strip() == str(minhash(text).values[:5])
