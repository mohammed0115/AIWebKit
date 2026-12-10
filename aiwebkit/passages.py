"""Passages with stable ids and exact offsets, and citation records.

``split_passages(text, blocks)`` groups the blocks of a document into passages of about
``TARGET`` characters (a heading stays with the text that follows it; a block longer than
``MAX_CHARS`` is split at sentence ends, Arabic ``؟ ؛ ۔`` included). Every passage is a
span ``[start, end)`` of the document text, so ``text[start:end] == passage.text`` always
holds. Its id is ``p<index>-<first 8 hex of SHA-256 of the passage text>``: the same text
gives the same ids on every run and machine, and an id never silently points at changed
text.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

__all__ = ["MAX_CHARS", "TARGET", "Passage", "split_passages"]

#: Passages grow until they reach this many characters.
TARGET = 400
#: A block longer than this is split at sentence ends.
MAX_CHARS = 1200

_SENTENCE_END = re.compile(r"[.!?؟؛۔\n]+[\"'»”)]*\s+")


class _Span(Protocol):
    @property
    def kind(self) -> str: ...
    @property
    def start(self) -> int: ...
    @property
    def end(self) -> int: ...


@dataclass(frozen=True, slots=True)
class Passage:
    """One citable span of a document's text."""

    id: str
    index: int
    start: int
    end: int
    text: str

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {
            "id": self.id,
            "index": self.index,
            "start": self.start,
            "end": self.end,
            "text": self.text,
        }


def _pieces(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """``[start, end)`` cut at sentence ends into pieces of at most ``MAX_CHARS``."""
    if end - start <= MAX_CHARS:
        return [(start, end)]
    out: list[tuple[int, int]] = []
    cur = start
    while end - cur > MAX_CHARS:
        window = text[cur : cur + MAX_CHARS]
        cut = 0
        for m in _SENTENCE_END.finditer(window):
            if m.end() >= TARGET // 2:
                cut = m.end()
        if cut == 0:
            space = window.rfind(" ", TARGET // 2)
            cut = space + 1 if space > 0 else MAX_CHARS
        out.append((cur, cur + cut))
        cur += cut
    if cur < end:
        out.append((cur, end))
    return out


def split_passages(text: str, blocks: Sequence[_Span]) -> tuple[Passage, ...]:
    """The passages of ``text`` (see the module docstring)."""
    spans: list[tuple[int, int, bool]] = []
    for b in blocks:
        for s, e in _pieces(text, b.start, b.end):
            spans.append((s, e, b.kind == "heading"))
    groups: list[tuple[int, int]] = []
    cur: tuple[int, int] | None = None
    pending_heading = False
    for s, e, heading in spans:
        if cur is None:
            cur = (s, e)
        elif not pending_heading and (
            heading or cur[1] - cur[0] >= TARGET or e - cur[0] > MAX_CHARS
        ):
            groups.append(cur)
            cur = (s, e)
        else:
            cur = (cur[0], e)
        pending_heading = heading
    if cur is not None:
        groups.append(cur)
    out: list[Passage] = []
    for s, e in groups:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if s >= e:
            continue
        piece = text[s:e]
        digest = hashlib.sha256(piece.encode("utf-8")).hexdigest()[:8]
        out.append(Passage(f"p{len(out):04d}-{digest}", len(out), s, e, piece))
    return tuple(out)
