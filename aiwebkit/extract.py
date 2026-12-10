"""Readable text and provenance from a fetched page: ``extract(page) -> Document``.

The built-in extractor uses only ``html.parser`` (heuristic, documented in
``docs/limitations.md``):

1. the page is parsed into a small tree (at most ``ExtractOptions.max_nodes`` elements;
   deeper than 400 levels is flattened); ``<title>``, ``<meta>``, ``<link rel=canonical>``,
   ``<html lang dir>``, JSON-LD blocks and ``<style>`` rules are collected;
2. never content: script, style, noscript, template, svg, canvas, iframe, object, embed,
   forms and form controls, dialogs; boilerplate: nav, footer, aside, a page-level header,
   ARIA roles navigation / banner / contentinfo / complementary / search, and elements
   whose id or class has a boilerplate word (ad, ads, advert, sponsor, promo, banner,
   cookie, newsletter, share, social, related, comment(s), breadcrumb(s), sidebar, menu,
   nav, footer, popup, modal, subscribe, widget). An id ``widget_<digits>`` is a content
   slot, not chrome. A class ``with-sidebar`` / ``has-sidebar`` / ``no-sidebar`` /
   ``layout-left-sidebar`` / ``layout-right-sidebar`` is a layout, not a sidebar;
3. hidden elements (``hidden`` attribute, ``display:none``, ``visibility:hidden``,
   ``opacity:0``, a font size of 1 px or less, off-screen positions, clipping, text in the
   background colour, hidden-text class names, and classes hidden by a ``<style>`` rule)
   are left out of the text and kept in ``Document.hidden`` for ``scan_untrusted``;
4. the main container is the largest ``<article>`` (or ``<main>`` / ``role=main`` /
   ``itemprop=articleBody``) when it holds a fair share of the text, else the element whose
   paragraphs hold the most non-link text, else the body (reported);
5. headings, paragraphs, list items, quotes, preformatted text and table rows become
   ``Block``s; short blocks made mostly of links are dropped as menus;
6. invisible and direction-control characters are removed and counted; the text keeps
   its logical (reading) order, so Arabic and mixed text stay correct;
7. ``page_kind`` is a heuristic, not a promise. Link density is measured on the main
   prose when the page has some, and on every block when the page is only headlines.
   A dated page whose own URL looks like an article, or a dated page with a long main
   text, is ``article`` even when a sidebar of related links is dense. Otherwise
   ``listing`` when at least 4 article-like same-site links and at least half of that
   measured text is anchor text (a front page of long headlines), or when there are
   fewer than 80 words and at least 4 such links. ``article`` also when the page has
   at least 120 words, or a declared article type (JSON-LD Article/NewsArticle/Report/
   BlogPosting, or ``og:type`` article/news) and at least 40 words, or at least 80
   words and fewer than 8 article-like links. ``other`` otherwise.
   ``article_links()`` returns same-site URLs that look like one article: a numeric id,
   a date plus a slug, or a hyphenated slug of at least 12 characters at depth 2 or
   more. ``/category/``, ``/tag/``, ``/section/`` and pagination are left out. It is a
   list of links already on the page, not a search.

Dates (``published``, ``modified``) come from JSON-LD, Open Graph / article meta tags,
other date meta tags, ``itemprop`` and ``<time datetime>``, in that order, with the
source named. Nothing found is reported, never guessed from the text.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from .errors import InvalidParameterError
from .fetch import FetchedPage
from .guidance import Guidance, Note, guidance_from_notes, summary_text
from .passages import Passage, split_passages
from .textutil import LanguageHint, language_hint, strip_invisible, word_count

__all__ = [
    "DOCUMENT_SCHEMA",
    "AttributeText",
    "Block",
    "Document",
    "ExtractOptions",
    "HiddenFragment",
    "Link",
    "extract",
]

#: Schema id of ``Document.to_dict()``.
DOCUMENT_SCHEMA = "aiwebkit.document/1"

_VOID = frozenset(("area base br col embed hr img input link meta param source track wbr").split())
_NEVER = frozenset(
    (
        "script style noscript template svg math canvas iframe frame frameset object embed form "
        "button select option textarea input dialog head"
    ).split()
)
_BOILER_TAGS = frozenset({"nav", "footer", "aside"})
_BOILER_ROLES = frozenset({"navigation", "banner", "contentinfo", "complementary", "search"})
_BOILER_WORDS = frozenset(
    (
        "ad ads advert adverts advertisement advertising sponsor sponsored promo promoted banner "
        "cookie cookies newsletter share sharing social related comment comments breadcrumb "
        "breadcrumbs sidebar menu nav navbar footer popup modal subscribe widget"
    ).split()
)
_HIDDEN_CLASSES = frozenset(
    (
        "sr-only visually-hidden screen-reader-text screenreader hidden d-none invisible hide is- "
        "hidden"
    ).split()
)
_BLOCKS = frozenset(
    (
        "p div section article main h1 h2 h3 h4 h5 h6 li ul ol dl dt dd blockquote pre table "
        "thead tbody tfoot tr td th figure figcaption header address details summary center hr br"
    ).split()
)
_CLOSES_P = _BLOCKS - {"br", "td", "th", "tr", "li", "dt", "dd", "thead", "tbody", "tfoot"}
_HEADINGS = {f"h{i}": i for i in range(1, 7)}
_DATE_META = (
    "article:published_time",
    "og:published_time",
    "datepublished",
    "pubdate",
    "publishdate",
    "publish-date",
    "date",
    "dc.date",
    "dc.date.issued",
    "dcterms.created",
    "dcterms.issued",
    "sailthru.date",
    "parsely-pub-date",
)
_MOD_META = (
    "article:modified_time",
    "og:updated_time",
    "datemodified",
    "dcterms.modified",
    "last-modified",
)
_AUTHOR_META = (
    "author",
    "article:author",
    "dc.creator",
    "dcterms.creator",
    "byl",
    "parsely-author",
)


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    """Extraction settings. ``method``: ``builtin`` or ``readability`` (the optional
    extra; falls back to builtin, reported, when it is not installed). ``max_links``:
    outbound links kept. ``max_nodes``: HTML elements parsed (the rest is ignored).
    ``keep_tables``: table rows become text."""

    method: str = "builtin"
    max_links: int = 500
    max_nodes: int = 200_000
    keep_tables: bool = True

    def __post_init__(self) -> None:
        if self.method not in ("builtin", "readability"):
            raise InvalidParameterError("ExtractOptions.method must be 'builtin' or 'readability'")
        if self.max_links < 0 or self.max_nodes < 1:
            raise InvalidParameterError("ExtractOptions limits must be positive")


@dataclass(frozen=True, slots=True)
class Block:
    """One block of readable text: ``kind`` (``heading``, ``paragraph``, ``list_item``,
    ``quote``, ``pre``, ``table_row``), ``level`` (1-6 for headings), and its character
    span ``[start, end)`` in ``Document.text``."""

    kind: str
    text: str
    start: int
    end: int
    level: int = 0

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {
            "kind": self.kind,
            "level": self.level,
            "start": self.start,
            "end": self.end,
            "text": self.text,
        }


@dataclass(frozen=True, slots=True)
class Link:
    """An outbound link of the main content. ``external``: another host."""

    url: str
    text: str
    external: bool

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {"url": self.url, "text": self.text, "external": self.external}


@dataclass(frozen=True, slots=True)
class HiddenFragment:
    """Text a human visitor does not see. ``reason``: why it counts as hidden.
    ``chrome``: the element (or an ancestor) is navigation, a menu or a template block."""

    reason: str
    tag: str
    text: str
    chrome: bool = False

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {"reason": self.reason, "tag": self.tag, "text": self.text, "chrome": self.chrome}


@dataclass(frozen=True, slots=True)
class AttributeText:
    """Text of an ``alt``, ``title``, ``aria-label`` or ``aria-description`` attribute."""

    attribute: str
    tag: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {"attribute": self.attribute, "tag": self.tag, "text": self.text}


@dataclass(frozen=True, slots=True)
class Document:
    """Readable text of one page with everything needed to cite it.

    Provenance: ``url``, ``final_url``, ``canonical_url``, ``fetched_at`` (UTC),
    ``status``, ``content_sha256`` (of the fetched bytes), ``text_sha256`` (of ``text``).
    Content: ``title``, ``author``, ``published`` / ``modified`` (ISO 8601) with
    ``date_source``, ``language``, ``text``, ``blocks``, ``links``, ``word_count``.
    For the scan: ``hidden``, ``attribute_texts``, ``invisible_chars``, ``script_count``.
    ``passages()`` gives stable passage ids with offsets into ``text``.
    """

    url: str
    final_url: str
    canonical_url: str | None
    fetched_at: str
    status: int
    content_sha256: str
    content_type: str
    title: str
    author: str | None
    published: str | None
    modified: str | None
    date_source: str | None
    language: LanguageHint
    text: str
    blocks: tuple[Block, ...]
    links: tuple[Link, ...]
    word_count: int
    hidden: tuple[HiddenFragment, ...] = ()
    attribute_texts: tuple[AttributeText, ...] = ()
    invisible_chars: dict[str, int] = field(default_factory=dict)
    script_count: int = 0
    structured_types: tuple[str, ...] = ()
    og_type: str | None = None
    extractor: str = "builtin"
    truncated: bool = False
    notes: tuple[Note, ...] = ()
    #: ``article``, ``listing`` or ``other``. Heuristic; see the module docstring.
    page_kind: str = "other"
    #: Every non-hidden link on the page (content and boilerplate), capped like ``links``.
    site_links: tuple[Link, ...] = ()

    @property
    def text_sha256(self) -> str:
        """SHA-256 of ``text`` (UTF-8): ties passage offsets to this exact text."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def cite_url(self) -> str:
        """The URL to cite: the canonical URL when the page names one, else ``final_url``."""
        return self.canonical_url or self.final_url

    def passages(self) -> tuple[Passage, ...]:
        """The text split into passages with stable ids and ``[start, end)`` offsets."""
        return split_passages(self.text, self.blocks)

    def article_links(self) -> tuple[str, ...]:
        """Same-site URLs on this page that look like articles (see the module docstring).

        A research loop follows these when ``page_kind`` is ``listing``. This is not
        search: only links the page itself already contains are returned.
        """
        host = (urlsplit(self.final_url).hostname or "").lower().removeprefix("www.")
        found: list[str] = []
        seen: set[str] = set()
        for link in self.site_links:
            if link.external or link.url in seen:
                continue
            if not looks_like_article(link.url, host):
                continue
            seen.add(link.url)
            found.append(link.url)
        return tuple(found)

    @property
    def guidance(self) -> Guidance:
        """Plain-language guidance for this document."""
        summary = summary_text(
            "document",
            words=self.word_count,
            passages=len(self.passages()),
            language=self.language.hint,
            title=self.title[:80],
            published=self.published or "unknown",
        )
        return guidance_from_notes(summary, self.notes, ("document.advice.cite",))

    def to_dict(self, *, include_text: bool = True) -> dict[str, Any]:
        """JSON-safe mapping (``schema`` ``aiwebkit.document/1``)."""
        out: dict[str, Any] = {
            "schema": DOCUMENT_SCHEMA,
            "url": self.url,
            "final_url": self.final_url,
            "canonical_url": self.canonical_url,
            "fetched_at": self.fetched_at,
            "status": self.status,
            "content_sha256": self.content_sha256,
            "text_sha256": self.text_sha256,
            "content_type": self.content_type,
            "title": self.title,
            "author": self.author,
            "published": self.published,
            "modified": self.modified,
            "date_source": self.date_source,
            "language": self.language.to_dict(),
            "word_count": self.word_count,
            "page_kind": self.page_kind,
            "links": [link.to_dict() for link in self.links],
            "hidden": [h.to_dict() for h in self.hidden],
            "attribute_texts": [a.to_dict() for a in self.attribute_texts],
            "invisible_chars": dict(sorted(self.invisible_chars.items())),
            "script_count": self.script_count,
            "structured_types": list(self.structured_types),
            "og_type": self.og_type,
            "extractor": self.extractor,
            "truncated": self.truncated,
            "notes": [n.to_dict() for n in self.notes],
            "passages": [p.to_dict() for p in self.passages()],
            "guidance": self.guidance.to_dict(),
        }
        if include_text:
            out["text"] = self.text
            out["blocks"] = [b.to_dict() for b in self.blocks]
        return out


# ---- parsing -------------------------------------------------------------------------


@dataclass(eq=False, slots=True)
class _Node:
    tag: str
    attrs: dict[str, str]
    parent: _Node | None
    children: list[_Node | str] = field(default_factory=list)


class _TreeBuilder(HTMLParser):
    def __init__(self, max_nodes: int) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {}, None)
        self.stack: list[_Node] = [self.root]
        self.nodes = 0
        self.max_nodes = max_nodes
        self.capped = False
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self.links_rel: list[dict[str, str]] = []
        self.json_ld: list[str] = []
        self.styles: list[str] = []
        self.scripts = 0
        self.html_attrs: dict[str, str] = {}
        self.base_href: str | None = None
        self._raw: str | None = None
        self._raw_buf: list[str] = []
        self._raw_is_ld = False

    def _close(self, tags: frozenset[str] | set[str], stop: frozenset[str] = frozenset()) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[i].tag
            if tag in stop:
                return
            if tag in tags:
                del self.stack[i:]
                return

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.html_attrs = a
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and "content" in a and key not in self.meta:
                self.meta[key] = a["content"]
            if a.get("http-equiv", "").lower() == "content-language" and "content" in a:
                self.meta.setdefault("content-language", a["content"])
        elif tag == "link":
            self.links_rel.append(a)
        elif tag == "base" and self.base_href is None:
            self.base_href = a.get("href")
        if tag in ("script", "style", "title"):
            self._raw = tag
            self._raw_buf = []
            self._raw_is_ld = tag == "script" and "ld+json" in a.get("type", "").lower()
            if tag == "script":
                self.scripts += 1
            if tag != "title":
                return
        if tag in _CLOSES_P:
            self._close(
                {"p"}, frozenset({"td", "th", "li", "blockquote", "div", "section", "article"})
            )
        if tag == "li":
            self._close({"li"}, frozenset({"ul", "ol"}))
        elif tag in ("dt", "dd"):
            self._close({"dt", "dd"}, frozenset({"dl"}))
        elif tag == "tr":
            self._close({"tr"}, frozenset({"table"}))
        elif tag in ("td", "th"):
            self._close({"td", "th"}, frozenset({"tr", "table"}))
        if self.nodes >= self.max_nodes:
            self.capped = True
            return
        self.nodes += 1
        parent = self.stack[-1]
        node = _Node(tag, a, parent)
        parent.children.append(node)
        if tag not in _VOID and len(self.stack) < 400:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and self.stack[-1].tag == tag and len(self.stack) > 1:
            self.stack.pop()

    def handle_endtag(self, tag: str) -> None:
        if self._raw is not None and tag == self._raw:
            text = "".join(self._raw_buf)
            if tag == "title":
                self.title_parts.append(text)
            elif tag == "style":
                self.styles.append(text)
            elif self._raw_is_ld:
                self.json_ld.append(text)
            self._raw = None
            if tag != "title":
                return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        if self._raw is not None:
            if sum(len(p) for p in self._raw_buf) < 1_000_000:
                self._raw_buf.append(data)
            return
        self.stack[-1].children.append(data)


# ---- hidden-element and boilerplate rules ---------------------------------------------

_STYLE_DECL = re.compile(r"([a-z-]+)\s*:\s*([^;]+)", re.I)
_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_NUM = re.compile(r"(-?\d*\.?\d+)\s*(px|pt|em|rem|%)?")
_COLOR_NAMES = {"white": "#ffffff", "black": "#000000", "transparent": "transparent"}


def _style(value: str) -> dict[str, str]:
    return {
        k.lower(): v.strip().lower().replace("!important", "").strip()
        for k, v in _STYLE_DECL.findall(value)
    }


def _color(value: str) -> str | None:
    v = value.strip().lower()
    if v in _COLOR_NAMES:
        return _COLOR_NAMES[v]
    if re.fullmatch(r"#[0-9a-f]{3}", v):
        return "#" + "".join(c * 2 for c in v[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", v):
        return v
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)", v)
    if m:
        if m.group(4) is not None and float(m.group(4)) == 0:
            return "transparent"
        return "#" + "".join(f"{min(int(m.group(i)), 255):02x}" for i in (1, 2, 3))
    return None


def _length(value: str) -> float | None:
    m = _NUM.match(value.strip())
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2) or "px"
    return (
        n * 16
        if unit in ("em", "rem")
        else (n * 1.33 if unit == "pt" else n if unit == "px" else None)
    )


def _style_hidden(st: dict[str, str]) -> str | None:
    if st.get("display", "").startswith("none"):
        return "display_none"
    if st.get("visibility", "") in ("hidden", "collapse"):
        return "visibility_hidden"
    try:
        if "opacity" in st and float(st["opacity"]) <= 0.05:
            return "opacity_zero"
    except ValueError:
        pass
    size = _length(st["font-size"]) if "font-size" in st else None
    if size is not None and size <= 1:
        return "tiny_font"
    for side in ("left", "top", "right", "text-indent", "margin-left", "margin-top"):
        if side in st:
            n = _length(st[side])
            if n is not None and n <= -500:
                return "off_screen"
    if "clip" in st and re.search(r"rect\(\s*0", st["clip"]):
        return "clipped"
    if "clip-path" in st and "inset(50%" in st["clip-path"].replace(" ", ""):
        return "clipped"
    if st.get("overflow") == "hidden":
        for dim in ("height", "width", "max-height"):
            n = _length(st.get(dim, "x"))
            if n is not None and n <= 1:
                return "clipped"
    if _color(st.get("color", "")) == "transparent":
        return "same_color"
    return None


def _hidden_rules(styles: list[str]) -> dict[str, str]:
    """``class name -> reason`` for simple ``.name { ... }`` rules that hide text."""
    out: dict[str, str] = {}
    for css in styles:
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        for selectors, body in _CSS_RULE.findall(css):
            reason = _style_hidden(_style(body))
            if reason is None:
                continue
            for sel in selectors.split(","):
                m = re.fullmatch(r"\s*\.([a-zA-Z0-9_-]+)\s*", sel)
                if m:
                    out[m.group(1).lower()] = reason
    return out


_SLOT_ID = re.compile(r"widget[_-]?\d+", re.I)
#: ``page--with-sidebar`` names a layout, not the sidebar column itself.
_LAYOUT_SIDEBAR = re.compile(
    r"(?:^|[\s_-])(?:with|has|no)[\s_-]*sidebar(?:$|[\s_-])"
    r"|(?:^|[\s_-])layout[\s_-](?:left|right)[\s_-]sidebar(?:$|[\s_-])",
    re.I,
)


def _tokens(node: _Node) -> set[str]:
    """Class and id words. A CMS slot id and a layout-sidebar class are not chrome."""
    ident = node.attrs.get("id", "").strip()
    if _SLOT_ID.fullmatch(ident):
        ident = ""
    raw = f"{node.attrs.get('class', '')} {ident}".lower()
    tokens = set(re.split(r"[\s_-]+", raw)) - {""}
    if _LAYOUT_SIDEBAR.search(node.attrs.get("class", "")):
        tokens.discard("sidebar")
    return tokens


def _is_boiler(node: _Node, in_article: bool) -> bool:
    if node.tag in _BOILER_TAGS:
        return True
    if node.tag == "header" and not in_article:
        return True
    if node.attrs.get("role", "").lower() in _BOILER_ROLES:
        return True
    if node.tag in ("body", "html", "main", "article"):
        return False
    return bool(_tokens(node) & _BOILER_WORDS)


# ---- the walk -------------------------------------------------------------------------

_WS = re.compile(r"\s+")


@dataclass(slots=True)
class _Info:
    hidden: str | None
    dropped: bool
    text_len: int = 0
    link_len: int = 0
    p_score: float = 0.0


_CHROME_TAGS = frozenset({"nav", "header", "footer"})
_CHROME_ROLES = frozenset({"navigation", "menu", "menubar", "banner", "contentinfo"})
_CHROME_CLASS = re.compile(
    r"(^|[\s_-])(nav|navbar|menu|submenu|footer|header|cookie|breadcrumb|sidebar|"
    r"widget|template|site-header|site-footer)([\s_-]|$)",
    re.I,
)


def _node_chrome(node: _Node) -> bool:
    """True when ``node`` or an ancestor is navigation, a menu or a template block."""
    current: _Node | None = node
    while current is not None and current.tag != "#root":
        if current.tag in _CHROME_TAGS:
            return True
        if current.attrs.get("role", "").lower().strip() in _CHROME_ROLES:
            return True
        blob = f"{current.attrs.get('class', '')} {current.attrs.get('id', '')}"
        if _CHROME_CLASS.search(blob):
            return True
        current = current.parent
    return False


class _Analyzer:
    def __init__(self, tree: _TreeBuilder, base: str, options: ExtractOptions) -> None:
        self.tree = tree
        self.base = base
        self.options = options
        self.hidden_classes = _hidden_rules(tree.styles)
        self.info: dict[int, _Info] = {}
        self.hidden: list[HiddenFragment] = []
        self.attr_texts: list[AttributeText] = []
        self.invisible: Counter[str] = Counter()

    def mark(
        self, node: _Node, hidden: str | None, dropped: bool, bg: str | None, in_article: bool
    ) -> _Info:
        st = _style(node.attrs.get("style", "")) if node.attrs.get("style") else {}
        own_hidden: str | None = None
        if node.tag != "#root":
            if "hidden" in node.attrs and node.tag not in ("input",):
                own_hidden = "hidden_attribute"
            own_hidden = own_hidden or _style_hidden(st)
            classes = set(node.attrs.get("class", "").lower().split())
            if own_hidden is None and classes & _HIDDEN_CLASSES:
                own_hidden = "hidden_class"
            if own_hidden is None:
                for c in classes:
                    if c in self.hidden_classes:
                        own_hidden = self.hidden_classes[c]
                        break
            node_bg = (
                _color(st.get("background-color", st.get("background", "").split(" ")[0])) or bg
            )
            fg = _color(st.get("color", ""))
            if own_hidden is None and fg is not None and node_bg is not None and fg == node_bg:
                own_hidden = "same_color"
            bg = node_bg
        now_hidden = hidden or own_hidden
        in_article = in_article or node.tag in ("article", "main")
        now_dropped = dropped or node.tag in _NEVER or _is_boiler(node, in_article)
        info = _Info(now_hidden, now_dropped)
        self.info[id(node)] = info
        if own_hidden is not None and hidden is None and node.tag not in _NEVER:
            text = self.plain(node, include_hidden=True)
            if text:
                self.hidden.append(
                    HiddenFragment(own_hidden, node.tag, text[:2000], chrome=_node_chrome(node))
                )
        for attr in ("alt", "title", "aria-label", "aria-description"):
            value = node.attrs.get(attr, "").strip()
            if value and node.tag not in ("html", "link", "meta", "abbr"):
                self.attr_texts.append(
                    AttributeText(attr, node.tag, strip_invisible(value, self.invisible)[:2000])
                )
        p_text = 0
        for child in node.children:
            if isinstance(child, str):
                n = len(child.strip())
                if not (now_hidden or now_dropped):
                    info.text_len += n
                    if node.tag == "a":
                        info.link_len += n
                    p_text += n
                continue
            ci = self.mark(child, now_hidden, now_dropped, bg, in_article)
            info.text_len += ci.text_len
            info.link_len += ci.text_len if node.tag == "a" else ci.link_len
            if child.tag in ("p", "pre", "blockquote", "li", "h2", "h3", "td") and not (
                ci.hidden or ci.dropped
            ):
                p_text += ci.text_len - ci.link_len
        # paragraph text held directly by this element (its own text and its p-like
        # children): the container score of step 4
        info.p_score = float(p_text)
        return info

    def plain(
        self,
        node: _Node,
        include_hidden: bool = False,
        *,
        count_invisible: bool = True,
    ) -> str:
        parts: list[str] = []

        def walk(n: _Node) -> None:
            for child in n.children:
                if isinstance(child, str):
                    parts.append(child)
                elif child.tag not in _NEVER and (
                    include_hidden or not self.info.get(id(child), _Info(None, False)).hidden
                ):
                    if child.tag in _BLOCKS:
                        parts.append(" ")
                    walk(child)

        walk(node)
        sink = self.invisible if count_invisible else Counter()
        return strip_invisible(_WS.sub(" ", "".join(parts)).strip(), sink)

    def ok(self, node: _Node) -> bool:
        info = self.info.get(id(node))
        return info is not None and not info.hidden and not info.dropped


def _iter_nodes(node: _Node) -> Iterator[_Node]:
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed([c for c in n.children if isinstance(c, _Node)]))


def _choose_root(an: _Analyzer, body: _Node) -> tuple[_Node, bool]:
    body_info = an.info[id(body)]
    total = max(1, body_info.text_len - body_info.link_len)
    best_container: _Node | None = None
    best_len = 0
    for n in _iter_nodes(body):
        if not an.ok(n):
            continue
        if (
            n.tag in ("article", "main")
            or n.attrs.get("role", "").lower() == "main"
            or n.attrs.get("itemprop", "").lower() == "articlebody"
        ):
            i = an.info[id(n)]
            useful = i.text_len - i.link_len
            if useful > best_len:
                best_container, best_len = n, useful
    if best_container is not None and best_len >= 0.25 * total:
        return best_container, False
    best: _Node | None = None
    best_score = 0.0
    for n in _iter_nodes(body):
        if n is body or not an.ok(n) or n.tag not in ("div", "section", "td", "article", "main"):
            continue
        score = an.info[id(n)].p_score
        if score > best_score:
            best, best_score = n, score
    if best is not None and best_score >= 0.4 * total:
        return best, False
    return body, True


class _Blocks:
    def __init__(self, an: _Analyzer, base: str, host: str, options: ExtractOptions) -> None:
        self.an = an
        self.base = base
        self.host = host
        self.options = options
        self.blocks: list[
            tuple[str, str, int, int, int]
        ] = []  # kind, text, level, chars, link chars
        self.links: dict[str, Link] = {}
        self.links_capped = False
        self._buf: list[str] = []
        self._link_chars = 0
        self._kind = ("paragraph", 0)

    def flush(self) -> None:
        raw = "".join(self._buf)
        self._buf = []
        kind, level = self._kind
        text = raw.strip("\n ") if kind == "pre" else _WS.sub(" ", raw).strip()
        text = strip_invisible(text, self.an.invisible)
        if text:
            self.blocks.append((kind, text, level, len(text), min(self._link_chars, len(text))))
        self._link_chars = 0

    def add_link(self, node: _Node, text: str) -> None:
        href = node.attrs.get("href", "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            return
        url = urljoin(self.base, href).split("#", 1)[0]
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return
        if url in self.links:
            return
        if len(self.links) >= self.options.max_links:
            self.links_capped = True
            return
        host = parts.hostname.lower().removeprefix("www.")
        self.links[url] = Link(url, _WS.sub(" ", text).strip()[:300], host != self.host)

    def walk(self, node: _Node, kind: tuple[str, int], in_link: bool = False) -> None:
        for child in node.children:
            if isinstance(child, str):
                self._buf.append(child)
                if in_link:
                    self._link_chars += len(child.strip())
                continue
            if not self.an.ok(child):
                continue
            tag = child.tag
            if tag == "br":
                if kind[0] == "pre":
                    self._buf.append("\n")
                else:
                    self.flush()
                continue
            if tag == "tr" and self.options.keep_tables:
                self.flush()
                cells = [
                    self.an.plain(c)
                    for c in child.children
                    if isinstance(c, _Node) and c.tag in ("td", "th") and self.an.ok(c)
                ]
                cells = [c for c in cells if c]
                if cells:
                    self._kind = ("table_row", 0)
                    self._buf.append(" | ".join(cells))
                    self.flush()
                for a in _iter_nodes(child):
                    if a.tag == "a" and self.an.ok(a):
                        self.add_link(a, self.an.plain(a))
                self._kind = kind
                continue
            if tag == "table" and not self.options.keep_tables:
                continue
            new_kind = kind
            if tag in _HEADINGS:
                new_kind = ("heading", _HEADINGS[tag])
            elif tag in ("li", "dt", "dd"):
                new_kind = ("list_item", 0)
            elif tag == "blockquote":
                new_kind = ("quote", 0)
            elif tag == "pre":
                new_kind = ("pre", 0)
            elif tag in _BLOCKS:
                new_kind = ("paragraph", 0) if kind[0] in ("paragraph", "table_row") else kind
            if tag in _BLOCKS:
                self.flush()
                self._kind = new_kind
                self.walk(child, new_kind, in_link)
                self.flush()
                self._kind = kind
            else:
                if tag == "a":
                    self.add_link(child, self.an.plain(child))
                elif kind[0] != "pre" and tag not in (
                    "b",
                    "i",
                    "em",
                    "strong",
                    "span",
                    "a",
                    "small",
                    "sub",
                    "sup",
                    "mark",
                    "u",
                    "s",
                    "code",
                    "time",
                    "abbr",
                    "cite",
                    "q",
                    "font",
                    "bdi",
                    "bdo",
                ):
                    self._buf.append(" ")
                self.walk(child, kind, in_link or tag == "a")


# ---- metadata -------------------------------------------------------------------------


def _parse_date(value: str) -> str | None:
    v = value.strip()
    if not v:
        return None
    candidate = v.replace("Z", "+00:00").replace(" ", "T", 1) if len(v) > 10 else v
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", v)
        if not m:
            return None
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        return dt.date().isoformat() if _plausible(dt) else None
    if not _plausible(dt):
        return None
    if dt.tzinfo is None:
        return dt.date().isoformat() if len(v) <= 10 else dt.strftime("%Y-%m-%dT%H:%M:%S")
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _plausible(dt: datetime) -> bool:
    return 1990 <= dt.year <= datetime.now(UTC).year + 1


def _fold_ar(value: str) -> str:
    return value.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")


_AR_MONTHS = {
    "يناير": 1,
    "فبراير": 2,
    "مارس": 3,
    "ابريل": 4,
    "مايو": 5,
    "يونيو": 6,
    "يوليو": 7,
    "اغسطس": 8,
    "سبتمبر": 9,
    "اكتوبر": 10,
    "نوفمبر": 11,
    "ديسمبر": 12,
    "كانون الثاني": 1,
    "شباط": 2,
    "اذار": 3,
    "نيسان": 4,
    "ايار": 5,
    "حزيران": 6,
    "تموز": 7,
    "اب": 8,
    "ايلول": 9,
    "تشرين الاول": 10,
    "تشرين الثاني": 11,
    "كانون الاول": 12,
}
_AR_NAMES = "|".join(re.escape(name) for name in sorted(_AR_MONTHS, key=len, reverse=True))
_AR_DATE = re.compile(rf"(\d{{1,2}})\s+({_AR_NAMES})\s+(\d{{4}})")


def _arabic_date(text: str) -> str | None:
    """The first Arabic calendar date in ``text``, as ``YYYY-MM-DD``."""
    match = _AR_DATE.search(_fold_ar(text))
    if match is None:
        return None
    try:
        month = _AR_MONTHS[match.group(2)]
        found = datetime(int(match.group(3)), month, int(match.group(1)))
    except ValueError:
        return None
    if not _plausible(found):
        return None
    return found.date().isoformat()


def _ld_objects(blocks: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def visit(obj: Any, depth: int) -> None:
        if depth > 6 or len(out) > 50:
            return
        if isinstance(obj, list):
            for item in obj[:50]:
                visit(item, depth + 1)
        elif isinstance(obj, dict):
            out.append(obj)
            graph = obj.get("@graph")
            if graph is not None:
                visit(graph, depth + 1)

    for raw in blocks[:20]:
        if len(raw) > 500_000:
            continue
        try:
            visit(json.loads(raw), 0)
        except (ValueError, RecursionError):
            continue
    return out


def _ld_types(obj: dict[str, Any]) -> list[str]:
    t = obj.get("@type")
    if isinstance(t, str):
        return [t]
    if isinstance(t, list):
        return [x for x in t if isinstance(x, str)]
    return []


def _ld_author(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        name = value.get("name")
        return name.strip() if isinstance(name, str) and name.strip() else None
    if isinstance(value, list):
        names = [n for n in (_ld_author(v) for v in value[:10]) if n]
        return ", ".join(dict.fromkeys(names)) or None
    return None


@dataclass(slots=True)
class _Meta:
    title: str = ""
    author: str | None = None
    published: str | None = None
    modified: str | None = None
    date_source: str | None = None
    canonical: str | None = None
    types: list[str] = field(default_factory=list)
    og_type: str | None = None


def _metadata(tree: _TreeBuilder, an: _Analyzer, body: _Node, base: str) -> _Meta:
    m = _Meta()
    meta = tree.meta
    lds = _ld_objects(tree.json_ld)
    article = next(
        (
            o
            for o in lds
            if any(t.endswith(("Article", "Posting", "Report", "WebPage")) for t in _ld_types(o))
        ),
        None,
    )
    m.types = sorted({t for o in lds for t in _ld_types(o)})
    m.og_type = meta.get("og:type")
    title = meta.get("og:title") or " ".join(tree.title_parts)
    if not title.strip():
        h1 = next((n for n in _iter_nodes(body) if n.tag == "h1"), None)
        title = an.plain(h1) if h1 is not None else ""
    if not title.strip() and article is not None and isinstance(article.get("headline"), str):
        title = article["headline"]
    m.title = strip_invisible(_WS.sub(" ", title).strip(), an.invisible)[:500]
    if article is not None:
        m.author = _ld_author(article.get("author"))
    for key in _AUTHOR_META:
        if m.author:
            break
        value = meta.get(key, "").strip()
        if value and not value.startswith(("http://", "https://")):
            m.author = value
    if not m.author:
        for n in _iter_nodes(body):
            if n.tag == "a" and "author" in n.attrs.get("rel", "").lower().split():
                m.author = an.plain(n) or None
                break
            if (
                _tokens(n) & {"byline", "author"}
                and an.info.get(id(n), _Info(None, False)).hidden is None
            ):
                text = an.plain(n)
                if 0 < len(text) <= 100:
                    m.author = text
                    break
    if m.author:
        m.author = strip_invisible(m.author, an.invisible)[:200]
    candidates: list[tuple[str, str | None]] = []
    if article is not None:
        candidates.append(("json_ld", _parse_date(str(article.get("datePublished", "")))))
    candidates += [(f"meta:{k}", _parse_date(meta[k])) for k in _DATE_META if k in meta]
    for n in _iter_nodes(body):
        if n.attrs.get("itemprop", "").lower() == "datepublished":
            candidates.append(
                ("itemprop", _parse_date(n.attrs.get("content") or n.attrs.get("datetime", "")))
            )
        elif n.tag == "time" and n.attrs.get("datetime") and an.ok(n):
            candidates.append(("time", _parse_date(n.attrs["datetime"])))
    found = next(((s, d) for s, d in candidates if d), None)
    if found:
        m.date_source, m.published = found
    else:
        arabic = _arabic_date(an.plain(body, count_invisible=False)[:1500])
        if arabic:
            m.date_source, m.published = "arabic", arabic
    mods: list[str | None] = []
    if article is not None:
        mods.append(_parse_date(str(article.get("dateModified", ""))))
    mods += [_parse_date(meta[k]) for k in _MOD_META if k in meta]
    m.modified = next((d for d in mods if d), None)
    if m.published is None and m.modified is not None:
        m.date_source = "modified_only"
    for rel in tree.links_rel:
        if "canonical" in rel.get("rel", "").lower().split() and rel.get("href"):
            url = urljoin(base, rel["href"].strip()).split("#", 1)[0]
            if urlsplit(url).scheme in ("http", "https"):
                m.canonical = url
                break
    if m.canonical is None and meta.get("og:url", "").startswith(("http://", "https://")):
        m.canonical = meta["og:url"].split("#", 1)[0]
    return m


# ---- public ---------------------------------------------------------------------------


def _assemble(raw_blocks: list[tuple[str, str, int, int, int]]) -> tuple[str, tuple[Block, ...]]:
    parts: list[str] = []
    blocks: list[Block] = []
    pos = 0
    for kind, text, level, chars, link_chars in raw_blocks:
        if kind in ("paragraph", "list_item") and chars < 200 and link_chars / max(chars, 1) > 0.6:
            continue
        if parts:
            parts.append("\n\n")
            pos += 2
        blocks.append(Block(kind, text, pos, pos + len(text), level))
        parts.append(text)
        pos += len(text)
    return "".join(parts), tuple(blocks)


def _plain_document(
    page: FetchedPage, invisible: Counter[str], *, lines: bool = False
) -> tuple[str, tuple[Block, ...]]:
    """Blocks of a plain-text body: paragraphs split at blank lines (``lines``: at every
    line break, as the optional extractor writes them)."""
    raw = strip_invisible(page.text.replace("\r\n", "\n"), invisible)
    paras = [p.strip() for p in re.split(r"\n" if lines else r"\n\s*\n", raw)]
    items = [("paragraph", _WS.sub(" ", p), 0, len(p), 0) for p in paras if p]
    return _assemble(items)


def _readability_text(html: str) -> str | None:
    if importlib.util.find_spec("trafilatura") is None:
        return None
    module: Any = importlib.import_module("trafilatura")
    text = module.extract(html, include_comments=False, include_tables=True, favor_precision=True)
    return text if isinstance(text, str) else None


_ARTICLE_TYPES = frozenset(
    {"article", "newsarticle", "report", "blogposting", "analysisnewsarticle"}
)
_SKIP_FIRST = frozenset(
    {
        "tag",
        "tags",
        "category",
        "categories",
        "author",
        "authors",
        "search",
        "login",
        "signin",
        "signup",
        "wp-admin",
        "wp-json",
        "feed",
        "rss",
        "page",
        "topics",
        "topic",
        "comment",
        "comments",
        "user",
        "users",
        "account",
    }
)
_FILE_EXT = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".svg",
        ".pdf",
        ".css",
        ".js",
        ".xml",
        ".zip",
        ".mp4",
        ".mp3",
        ".ico",
    }
)
_HOME = frozenset({"", "/", "/ar", "/en", "/index.html", "/index.php", "/home"})
#: Path segments that are a section, a tag or a page of links, in any position.
_EXCLUDE = frozenset(
    {
        "category",
        "categories",
        "tag",
        "tags",
        "section",
        "sections",
        "topic",
        "topics",
        "author",
        "authors",
        "search",
        "page",
        "pages",
        "paged",
        "login",
        "signin",
        "signup",
        "feed",
        "rss",
        "comment",
        "comments",
        "user",
        "users",
        "account",
        "wp-admin",
        "wp-json",
        "تصنيف",
        "قسم",
        "اقسام",
        "أقسام",
        "وسم",
        "وسوم",
        "صفحة",
    }
)
_PAGE_QUERY = frozenset({"page", "paged", "page_id"})
#: A hyphenated last segment must be at least this long, and not the only segment.
_MIN_SLUG = 12
#: Kept text that is at least this fraction of anchor text, with several article links,
#: is a front page of headlines rather than an article.
_LINK_DENSITY = 0.5


def _excluded_segment(segment: str) -> bool:
    """A section segment, including a suffixed one such as ``category-ar``."""
    if segment in _EXCLUDE:
        return True
    head, sep, _rest = segment.partition("-")
    return bool(sep) and head in _EXCLUDE


def looks_like_article(url: str, host: str) -> bool:
    """A same-site URL that is probably one article, not a section, a file or the homepage.

    Documented heuristic (docs/USER_GUIDE.md): the host matches ``host`` (already without
    ``www.``). A numeric id (3+ digits, not a bare year), a ``/20xx/`` date plus a slug,
    a hyphenated slug of at least 12 characters at depth 2 or more, or a WordPress
    ``?p=`` id. A section segment (``category``, ``category-ar``, ``tag``, ``section``)
    or a pagination query is excluded.
    """
    parts = urlsplit(url)
    link_host = (parts.hostname or "").lower().removeprefix("www.")
    if not host or link_host != host:
        return False
    path = parts.path or "/"
    query = {key.casefold(): value for key, value in parse_qsl(parts.query)}
    # WordPress short links (``/?p=206782``). A category query (``?cat=``) is not one.
    if re.fullmatch(r"\d{3,}", query.get("p", "")):
        return True
    if path.rstrip("/").lower() in _HOME or path == "/":
        return False
    name = path.lower().rsplit("/", 1)[-1]
    suffix = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if suffix in _FILE_EXT:
        return False
    segments = [unquote(s) for s in path.split("/") if s]
    low = [s.casefold() for s in segments]
    if not low or low[0] in _SKIP_FIRST:
        return False
    if any(_excluded_segment(s) for s in low):
        return False
    if any(key.casefold() in _PAGE_QUERY for key, _value in parse_qsl(parts.query)):
        return False
    last = low[-1]
    if re.fullmatch(r"20\d{2}", last) or re.fullmatch(r"page-?\d+", last, re.I):
        return False
    # A numeric id is the last segment (``/article/322176``), not a year and not a
    # directory that merely contains digits.
    if re.fullmatch(r"\d{3,}", last):
        return True
    slug = "-" in last and len(last) >= _MIN_SLUG
    dated = any(re.fullmatch(r"20\d{2}", s) for s in low[:-1])
    if dated and (slug or (len(last) >= 8 and not last.isdigit())):
        return True
    return len(low) >= 2 and slug


def classify_page(
    *,
    word_count: int,
    structured_types: tuple[str, ...],
    og_type: str | None,
    article_urls: Sequence[str],
    link_density: float = 0.0,
    published: str | None = None,
    page_url: str = "",
    host: str = "",
    main_prose_chars: int = 0,
) -> str:
    """``article``, ``listing`` or ``other``. The rules are in the module docstring."""
    kinds = {t.lower() for t in structured_types}
    typed = bool(kinds & _ARTICLE_TYPES) or (og_type or "").lower() in {"article", "news"}
    n = len(article_urls)
    dated = bool((published or "").strip())
    url_article = bool(page_url and host and looks_like_article(page_url, host))
    # A dated article URL is one story even when the body did not extract or a
    # sidebar is dense. A dated page with real prose is too. A front page of
    # headlines has neither, so the density rule below still marks it a listing.
    if dated and url_article:
        return "article"
    if dated and (typed or main_prose_chars >= 400) and main_prose_chars >= 200:
        return "article"
    if n >= 4 and link_density >= _LINK_DENSITY:
        return "listing"
    if word_count >= 120 or (typed and word_count >= 40):
        return "article"
    if word_count >= 80 and n < 8:
        return "article"
    if n >= 4 and word_count < 80:
        return "listing"
    if word_count >= 80:
        return "article"
    return "other"


def _content_density(raw_blocks: list[tuple[str, str, int, int, int]]) -> tuple[float, int]:
    """Link density of the main prose, and how many characters that prose has.

    A block that is mostly anchors is a link list: a sidebar, or a front page of
    headlines. When the page also has prose, density is the prose only, so related
    links do not make an article look like a listing. A page of headlines alone keeps
    the density of every block.
    """
    prose_chars = 0
    prose_links = 0
    all_chars = 0
    all_links = 0
    for _kind, _text, _level, nchars, link_chars in raw_blocks:
        linked = min(link_chars, nchars)
        all_chars += nchars
        all_links += linked
        if nchars > 0 and linked / nchars < 0.5:
            prose_chars += nchars
            prose_links += linked
    # Prose-only density when the prose is the bulk of the page. A front page of
    # headlines keeps the density of every block, so a short non-link intro cannot
    # hide the links.
    if prose_chars >= 400 and all_chars > 0 and prose_chars * 2 >= all_chars:
        return prose_links / prose_chars, prose_chars
    if all_chars <= 0:
        return 0.0, prose_chars
    return all_links / all_chars, prose_chars


def _collect_site_links(
    an: _Analyzer, root: _Node, base: str, host: str, limit: int
) -> tuple[Link, ...]:
    """Non-hidden links anywhere on the page, including boilerplate the text drops."""
    found: dict[str, Link] = {}
    for node in _iter_nodes(root):
        if node.tag != "a":
            continue
        info = an.info.get(id(node))
        if info is not None and info.hidden:
            continue
        href = node.attrs.get("href", "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        url = urljoin(base, href).split("#", 1)[0]
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or url in found:
            continue
        if len(found) >= limit:
            break
        link_host = parts.hostname.lower().removeprefix("www.")
        found[url] = Link(url, an.plain(node)[:300], link_host != host)
    return tuple(found.values())


def _article_urls(links: tuple[Link, ...], host: str) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for link in links:
        if link.external or link.url in seen or not looks_like_article(link.url, host):
            continue
        seen.add(link.url)
        out.append(link.url)
    return tuple(out)


def extract(page: FetchedPage, options: ExtractOptions | None = None) -> Document:
    """Readable text, metadata and provenance of a fetched page (heuristic; see the module
    docstring). Nothing in the page is run or followed.

    ``page``: the result of ``fetch``. ``options``: ExtractOptions fields to change.
    """
    options = options or ExtractOptions()
    notes: list[Note] = []
    link_density = 0.0
    main_prose = 0
    final_host = (urlsplit(page.final_url).hostname or "").lower().removeprefix("www.")
    invisible: Counter[str] = Counter()
    site_links: tuple[Link, ...] = ()
    if page.content_type == "text/plain":
        text, blocks = _plain_document(page, invisible)
        lang = language_hint(text, page.headers.get("content-language"))
        meta = _Meta()
        links: tuple[Link, ...] = ()
        hidden: tuple[HiddenFragment, ...] = ()
        attrs: tuple[AttributeText, ...] = ()
        scripts = 0
        extractor = "plain_text"
    else:
        tree = _TreeBuilder(options.max_nodes)
        try:
            tree.feed(page.text)
            tree.close()
        except (AssertionError, ValueError):
            pass
        base = page.final_url
        if tree.base_href:
            candidate = urljoin(page.final_url, tree.base_href)
            if urlsplit(candidate).scheme in ("http", "https"):
                base = candidate
        an = _Analyzer(tree, base, options)
        an.invisible = invisible
        an.mark(tree.root, None, False, None, False)
        body = next((n for n in _iter_nodes(tree.root) if n.tag == "body"), tree.root)
        root, whole = _choose_root(an, body)
        if whole:
            notes.append(Note("extract.whole_body"))
        walker = _Blocks(an, base, final_host, options)
        walker.walk(root, ("paragraph", 0))
        walker.flush()
        text, blocks = _assemble(walker.blocks)
        meta = _metadata(tree, an, body, base)
        extractor = "builtin"
        if options.method == "readability":
            alt = _readability_text(page.text)
            if alt is None:
                notes.append(Note("extract.readability_missing"))
            else:
                text, blocks = _plain_document(
                    FetchedPage(
                        **{**_page_fields(page), "text": alt, "content_type": "text/plain"}
                    ),
                    invisible,
                    lines=True,
                )
                extractor = "readability"
        declared = (
            tree.html_attrs.get("lang")
            or tree.meta.get("content-language")
            or page.headers.get("content-language")
        )
        lang = language_hint(text, declared or None, tree.html_attrs.get("dir"))
        links = tuple(walker.links.values())
        if walker.links_capped:
            notes.append(Note("extract.links_capped", {"limit": options.max_links}))
        hidden = tuple(an.hidden)
        attrs = tuple(an.attr_texts)
        scripts = tree.scripts
        site_links = _collect_site_links(an, tree.root, base, final_host, options.max_links)
        link_density, main_prose = _content_density(walker.blocks)
        if hidden:
            notes.append(Note("extract.hidden_removed", {"count": len(hidden)}))
    words = word_count(text)
    if words < 50:
        notes.insert(0, Note("extract.little_text", {"words": words}))
        if scripts >= 5:
            notes.insert(1, Note("extract.script_heavy", {"scripts": scripts}))
    if invisible:
        listed = ", ".join(f"{k} x{v}" for k, v in sorted(invisible.items()))
        notes.append(
            Note("extract.invisible_chars", {"count": sum(invisible.values()), "listed": listed})
        )
    if page.truncated:
        notes.append(Note("extract.truncated_source"))
    if meta.published is None and meta.modified is None:
        notes.append(Note("extract.no_date"))
    if not meta.author:
        notes.append(Note("extract.no_author"))
    article_urls = _article_urls(site_links, final_host)
    kind = classify_page(
        word_count=words,
        structured_types=tuple(meta.types),
        og_type=meta.og_type,
        article_urls=article_urls,
        link_density=link_density,
        published=meta.published,
        page_url=page.final_url,
        host=final_host,
        main_prose_chars=main_prose,
    )
    return Document(
        url=page.url,
        final_url=page.final_url,
        canonical_url=meta.canonical,
        fetched_at=page.fetched_at,
        status=page.status,
        content_sha256=page.content_sha256,
        content_type=page.content_type,
        title=meta.title,
        author=meta.author,
        published=meta.published,
        modified=meta.modified,
        date_source=meta.date_source,
        language=lang,
        text=text,
        blocks=blocks,
        links=links,
        word_count=words,
        hidden=hidden,
        attribute_texts=attrs,
        invisible_chars=dict(invisible),
        script_count=scripts,
        structured_types=tuple(meta.types),
        og_type=meta.og_type,
        extractor=extractor,
        truncated=page.truncated,
        notes=tuple(notes),
        page_kind=kind,
        site_links=site_links,
    )


def _page_fields(page: FetchedPage) -> dict[str, Any]:
    return {f: getattr(page, f) for f in page.__dataclass_fields__}
