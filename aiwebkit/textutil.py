"""Small text helpers shared by extraction, scanning and signals (Arabic first).

* ``strip_invisible``: removes zero-width characters, bidirectional controls and Unicode
  tag characters, counting each kind by name (the sets follow the sister text kit's
  normalisation, written here again: kits never import each other, W-011);
* ``fold``: a matching key (case folded, Arabic diacritics and tatweel removed, alef forms,
  alef maqsura and taa marbuta unified, Arabic-Indic digits to ASCII), with a map back to
  the original offsets so a match can be shown in the original text;
* ``script_shares`` / ``language_hint``: Arabic and Latin letter shares and a hint;
* ``word_count``: tokens holding at least one letter.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any

__all__ = [
    "BIDI_CONTROLS",
    "ZERO_WIDTH",
    "LanguageHint",
    "fold",
    "is_arabic",
    "language_hint",
    "script_shares",
    "strip_invisible",
    "word_count",
]

#: Bidirectional formatting controls: they can make text display differently from what it
#: contains.
BIDI_CONTROLS: dict[str, str] = {
    "‎": "LRM",
    "‏": "RLM",
    "؜": "ALM",
    "‪": "LRE",
    "‫": "RLE",
    "‬": "PDF",
    "‭": "LRO",
    "‮": "RLO",
    "⁦": "LRI",
    "⁧": "RLI",
    "⁨": "FSI",
    "⁩": "PDI",
}
#: Zero-width and other invisible characters.
ZERO_WIDTH: dict[str, str] = {
    "​": "ZWSP",
    "‌": "ZWNJ",
    "‍": "ZWJ",
    "⁠": "WJ",
    "﻿": "BOM",
    "­": "SHY",
    "᠎": "MVS",
    "⁡": "FUNCTION APPLICATION",
    "⁢": "INVISIBLE TIMES",
    "⁣": "INVISIBLE SEPARATOR",
    "⁤": "INVISIBLE PLUS",
}
_TAG_CHARS = re.compile("[\U000e0000-\U000e007f]")
_INVISIBLE = re.compile(
    "[" + "".join(BIDI_CONTROLS) + "".join(ZERO_WIDTH) + "\U000e0000-\U000e007f]"
)


def strip_invisible(text: str, counts: Counter[str] | None = None) -> str:
    """``text`` without invisible and direction-control characters; each removed kind is
    added to ``counts`` by name (``TAG`` for Unicode tag characters, which can carry hidden
    ASCII)."""
    if not _INVISIBLE.search(text):
        return text
    if counts is not None:
        for ch in _INVISIBLE.findall(text):
            name = BIDI_CONTROLS.get(ch) or ZERO_WIDTH.get(ch) or "TAG"
            counts[name] += 1
    return _INVISIBLE.sub("", text)


_FOLD_MAP = {
    "أ": "ا",
    "إ": "ا",
    "آ": "ا",
    "ٱ": "ا",
    "ى": "ي",
    "ة": "ه",
    "ک": "ك",
    "ی": "ي",
    **{chr(0x0660 + i): str(i) for i in range(10)},
    **{chr(0x06F0 + i): str(i) for i in range(10)},
}
_DROP = frozenset(
    [chr(c) for c in range(0x064B, 0x0660)] + ["ٰ", "ـ"]  # tashkeel, dagger, tatweel
)


def fold(text: str) -> tuple[str, list[int]]:
    """A matching key of ``text`` and, for each of its characters, the index of the
    original character it came from. Lossy by design: use it to find, never to show."""
    out: list[str] = []
    where: list[int] = []
    for i, ch in enumerate(text):
        if ch in _DROP:
            continue
        mapped = _FOLD_MAP.get(ch, ch)
        for m in mapped.casefold():
            if m.isspace():
                if out and out[-1] == " ":
                    continue
                m = " "
            out.append(m)
            where.append(i)
    return "".join(out), where


def is_arabic(ch: str) -> bool:
    """Whether ``ch`` is in an Arabic-script block."""
    o = ord(ch)
    return (
        0x0600 <= o <= 0x06FF
        or 0x0750 <= o <= 0x077F
        or 0x08A0 <= o <= 0x08FF
        or 0xFB50 <= o <= 0xFDFF
        or 0xFE70 <= o <= 0xFEFF
    )


def script_shares(text: str) -> tuple[int, float, float]:
    """Letters, Arabic share and Latin share of ``text``."""
    letters = arabic = latin = 0
    for ch in text:
        if not ch.isalpha():
            continue
        letters += 1
        if is_arabic(ch):
            arabic += 1
        elif ch.isascii() or "LATIN" in unicodedata.name(ch, ""):
            latin += 1
    if not letters:
        return 0, 0.0, 0.0
    return letters, arabic / letters, latin / letters


_EN_WORDS = frozenset(
    (
        "the of and to in is that for it on with as was are be by this from at or an have not "
        "which but has were they their its"
    ).split()
)


@dataclass(frozen=True, slots=True)
class LanguageHint:
    """``hint``: ``ar``, ``en``, ``mixed`` or ``unknown`` from letter shares (and common
    English words); ``declared``: the page's own ``lang`` or Content-Language;
    ``direction``: ``rtl`` or ``ltr``. A hint, not a language detector: Arabic script is
    also used by Persian and Urdu."""

    hint: str
    declared: str | None
    arabic_share: float
    latin_share: float
    direction: str

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {
            "hint": self.hint,
            "declared": self.declared,
            "arabic_share": round(self.arabic_share, 4),
            "latin_share": round(self.latin_share, 4),
            "direction": self.direction,
        }


def language_hint(
    text: str, declared: str | None = None, dir_attr: str | None = None
) -> LanguageHint:
    """The language hint of ``text`` (see ``LanguageHint``)."""
    letters, ar, la = script_shares(text)
    if letters < 20:
        hint = "unknown"
    elif ar >= 0.6:
        hint = "ar"
    elif la >= 0.6:
        words = re.findall(r"[a-z]+", text.lower())
        common = sum(1 for w in words if w in _EN_WORDS)
        hint = "en" if words and common / len(words) >= 0.08 else "unknown"
    elif ar >= 0.2 and la >= 0.2:
        hint = "mixed"
    else:
        hint = "unknown"
    direction = (dir_attr or "").lower()
    if direction not in ("rtl", "ltr"):
        direction = (
            "rtl"
            if hint == "ar" or (declared or "").lower().startswith(("ar", "fa", "ur", "he"))
            else "ltr"
        )
    return LanguageHint(hint, declared, ar, la, direction)


def word_count(text: str) -> int:
    """Whitespace-separated tokens that hold at least one letter."""
    return sum(1 for t in text.split() if any(c.isalpha() for c in t))
