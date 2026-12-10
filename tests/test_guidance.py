"""Guidance: every emitted code has wording, every template fills, every result carries
a guidance block of the shared shape."""

from __future__ import annotations

import re
import string
from pathlib import Path

import pytest

from aiwebkit import guidance
from aiwebkit._jsonschema import validate_instance

PKG = Path(__file__).resolve().parent.parent / "aiwebkit"


def _emitted() -> set[str]:
    codes: set[str] = set()
    for path in PKG.rglob("*.py"):
        text = path.read_text("utf-8")
        codes |= set(re.findall(r'Note\(\s*"([a-z_.]+)"', text))
        codes |= set(re.findall(r'"([a-z_]+\.advice\.[a-z_]+)"', text))
        codes |= set(re.findall(r'summary_text\(\s*"([a-z_.]+)"', text))
    return codes


def test_every_emitted_code_has_wording() -> None:
    emitted = _emitted()
    assert len(emitted) > 40
    for code in emitted:
        key = code if code in guidance.WORDING else f"{code}.summary"
        assert key in guidance.WORDING, code


def test_scan_codes_have_wording() -> None:
    from aiwebkit.scan import _PATTERNS, _SEVERITY

    for code in set(_PATTERNS) | set(_SEVERITY):
        assert guidance.WORDING[code].kind == "caveat"


def test_templates_fill() -> None:
    class Anything:
        def __format__(self, spec: str) -> str:
            return "1"

        def __repr__(self) -> str:
            return "'x'"

    for code, w in guidance.WORDING.items():
        for template in (w.text, w.next_step):
            if template is None:
                continue
            names = {f for _, f, _, _ in string.Formatter().parse(template) if f}
            template.format(**{n: Anything() for n in names})
        assert w.meaning, code
        assert w.kind in guidance.KINDS


def test_unknown_code_raises() -> None:
    with pytest.raises(KeyError):
        guidance.meaning("no.such.code")
    with pytest.raises(KeyError):
        guidance.caveat_text("scan.advice.data_only")


def test_guidance_shape() -> None:
    g = guidance.build_guidance("s", ["a", None, "a"], ["n"])
    assert g.to_dict() == {"summary": "s", "caveats": ["a"], "next_steps": ["n"]}
    assert validate_instance(guidance.GUIDANCE_JSON_SCHEMA, g.to_dict()) == []
