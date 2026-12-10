"""Citation records: ``cite(document, passage_id) -> Citation``.

A citation says exactly where a quote comes from: the URL to cite (canonical when the page
names one), the final URL, title, author, dates, the UTC fetch time, the passage id and its
character offsets, and the SHA-256 of the fetched bytes and of the extracted text, so a
reader can check the quote later. The quote is shortened to ``max_quote_chars``
(300 by default): quote briefly and link the source; do not republish pages.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .errors import InvalidParameterError
from .extract import Document
from .guidance import Guidance, Note, guidance_from_notes, summary_text

__all__ = ["CITATION_SCHEMA", "Citation", "cite"]

#: Schema id of ``Citation.to_dict()``.
CITATION_SCHEMA = "aiwebkit.citation/1"


@dataclass(frozen=True, slots=True)
class Citation:
    """Where a quote comes from (see the module docstring). ``text_fragment_url`` links to
    the quote in browsers that support URL text fragments."""

    url: str
    final_url: str
    title: str
    author: str | None
    published: str | None
    fetched_at: str
    passage_id: str
    start: int
    end: int
    quote: str
    shortened: bool
    content_sha256: str
    text_sha256: str
    text_fragment_url: str
    notes: tuple[Note, ...] = ()

    @property
    def guidance(self) -> Guidance:
        """Plain-language guidance for this citation."""
        summary = summary_text(
            "citation", passage_id=self.passage_id, url=self.url, fetched_at=self.fetched_at
        )
        return guidance_from_notes(summary, self.notes)

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping (``schema`` ``aiwebkit.citation/1``)."""
        return {
            "schema": CITATION_SCHEMA,
            "url": self.url,
            "final_url": self.final_url,
            "title": self.title,
            "author": self.author,
            "published": self.published,
            "fetched_at": self.fetched_at,
            "passage_id": self.passage_id,
            "start": self.start,
            "end": self.end,
            "quote": self.quote,
            "shortened": self.shortened,
            "content_sha256": self.content_sha256,
            "text_sha256": self.text_sha256,
            "text_fragment_url": self.text_fragment_url,
            "notes": [n.to_dict() for n in self.notes],
            "guidance": self.guidance.to_dict(),
        }


def _fragment(text: str) -> str:
    words = text.split()
    if not words:
        return ""

    def enc(ws: list[str]) -> str:
        return quote(" ".join(ws), safe="").replace("-", "%2D")

    if len(words) <= 8:
        return "#:~:text=" + enc(words)
    return "#:~:text=" + enc(words[:4]) + "," + enc(words[-4:])


def cite(document: Document, passage_id: str, max_quote_chars: int = 300) -> Citation:
    """The citation record of one passage of ``document``.

    ``document``: the result of ``extract``. ``passage_id``: an id from
    ``document.passages()``. ``max_quote_chars``: the quote is cut to this many characters
    (at a word boundary, with an ellipsis).
    """
    if max_quote_chars < 20:
        raise InvalidParameterError("max_quote_chars must be at least 20")
    passage = next((p for p in document.passages() if p.id == passage_id), None)
    if passage is None:
        raise InvalidParameterError(
            f"no passage {passage_id!r} in this document (ids come from document.passages())"
        )
    text = passage.text
    notes: list[Note] = []
    shortened = len(text) > max_quote_chars
    if shortened:
        cut = text[: max_quote_chars - 1]
        space = cut.rfind(" ")
        text = (cut[:space] if space > max_quote_chars // 2 else cut).rstrip() + "…"
        notes.append(Note("citation.shortened", {"limit": max_quote_chars}))
    return Citation(
        url=document.cite_url,
        final_url=document.final_url,
        title=document.title,
        author=document.author,
        published=document.published,
        fetched_at=document.fetched_at,
        passage_id=passage.id,
        start=passage.start,
        end=passage.end,
        quote=text,
        shortened=shortened,
        content_sha256=document.content_sha256,
        text_sha256=document.text_sha256,
        text_fragment_url=document.final_url + _fragment(passage.text),
        notes=tuple(notes),
    )
