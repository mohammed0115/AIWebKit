"""Turn the bytes of a page into text, saying how the character set was chosen.

Order (first that applies wins; every choice is reported in ``Decoded.source``):

1. a byte-order mark (UTF-8, UTF-16 LE/BE): ``bom``;
2. the ``charset`` of the HTTP ``Content-Type`` header: ``header``;
3. ``<meta charset>`` or ``<meta http-equiv="Content-Type" content="...charset=...">`` in
   the first 4096 bytes: ``meta``;
4. strict UTF-8: ``utf8``;
5. the fallback, Windows-1256 (the most common legacy encoding of Arabic web pages):
   ``fallback``, reported as a guess.

A declared charset that does not fit the bytes (decoding it produces replacement
characters while UTF-8 or the fallback decodes cleanly) is replaced and reported as a
mismatch. Labels follow the WHATWG Encoding Standard where Python differs: ``iso-8859-1``,
``latin1`` and ``us-ascii`` mean Windows-1252, and ``iso-8859-6`` stays Arabic ISO.
Decoding never fails: bytes that fit nothing become U+FFFD and are counted.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass

__all__ = ["FALLBACK_CHARSET", "Decoded", "decode_body", "normalise_label"]

#: The charset used when nothing is declared and the bytes are not UTF-8.
FALLBACK_CHARSET = "windows-1256"

_META = re.compile(
    rb"""<meta[^>]+?charset\s*=\s*["']?\s*([a-zA-Z0-9_\-:.]+)""",
    re.I,
)
_WHATWG = {
    "iso-8859-1": "windows-1252",
    "iso8859-1": "windows-1252",
    "latin1": "windows-1252",
    "latin-1": "windows-1252",
    "l1": "windows-1252",
    "us-ascii": "windows-1252",
    "ascii": "windows-1252",
    "cp1256": "windows-1256",
    "x-cp1256": "windows-1256",
    "utf8": "utf-8",
    "unicode-1-1-utf-8": "utf-8",
}


@dataclass(frozen=True, slots=True)
class Decoded:
    """Text decoded from bytes. ``charset``: the codec used. ``source``: how it was chosen
    (``bom``, ``header``, ``meta``, ``utf8``, ``fallback``). ``declared``: the charset the
    page declared, if any. ``mismatch``: the declared charset did not fit and was replaced.
    ``replaced``: number of U+FFFD characters introduced by decoding."""

    text: str
    charset: str
    source: str
    declared: str | None
    mismatch: bool
    replaced: int


def normalise_label(label: str) -> str | None:
    """A Python-usable codec name for a charset label, or ``None`` when it is unknown."""
    name = label.strip().strip("\"'").lower()
    name = _WHATWG.get(name, name)
    try:
        codecs.lookup(name)
    except LookupError:
        return None
    return name


def _bom(data: bytes) -> tuple[str, int] | None:
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8", 3
    if data.startswith(codecs.BOM_UTF16_LE):
        return "utf-16-le", 2
    if data.startswith(codecs.BOM_UTF16_BE):
        return "utf-16-be", 2
    return None


def _clean(data: bytes, charset: str) -> str | None:
    try:
        return data.decode(charset)
    except (UnicodeDecodeError, LookupError):
        return None


def _lossy(data: bytes, charset: str) -> tuple[str, int]:
    text = data.decode(charset, errors="replace")
    return text, text.count("�") - data.count("\xef\xbf\xbd".encode("latin-1"))


def decode_body(
    data: bytes, header_charset: str | None = None, *, sniff_meta: bool = True
) -> Decoded:
    """Decode ``data`` following the order in the module docstring.

    ``data``: the body bytes. ``header_charset``: the ``charset`` parameter of the HTTP
    Content-Type header, if any. ``sniff_meta``: look for a ``<meta>`` charset (HTML only).
    """
    bom = _bom(data)
    if bom is not None:
        charset, skip = bom
        text, bad = _lossy(data[skip:], charset)
        return Decoded(text, charset, "bom", charset, False, bad)
    declared: str | None = None
    source = ""
    if header_charset:
        declared, source = header_charset.strip().lower(), "header"
    elif sniff_meta:
        m = _META.search(data[:4096])
        if m:
            declared, source = m.group(1).decode("ascii", "replace").lower(), "meta"
    if declared is not None:
        codec = normalise_label(declared)
        if codec is not None:
            clean = _clean(data, codec)
            if clean is not None:
                return Decoded(clean, codec, source, declared, False, 0)
            for alternative in ("utf-8", FALLBACK_CHARSET):
                if alternative != codec:
                    other = _clean(data, alternative)
                    if other is not None and (alternative == "utf-8" or _arabic_share(other)):
                        return Decoded(other, alternative, source, declared, True, 0)
            text, bad = _lossy(data, codec)
            return Decoded(text, codec, source, declared, False, bad)
    utf8 = _clean(data, "utf-8")
    if utf8 is not None:
        return Decoded(utf8, "utf-8", "utf8", declared, declared is not None, 0)
    text, bad = _lossy(data, FALLBACK_CHARSET)
    return Decoded(text, FALLBACK_CHARSET, "fallback", declared, declared is not None, bad)


def _arabic_share(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    arabic = sum(1 for c in letters if "؀" <= c <= "ۿ")
    return arabic / len(letters) >= 0.2
