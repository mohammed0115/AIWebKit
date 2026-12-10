"""Find text in a page that is aimed at an AI or agent: ``scan_untrusted(document)``.

Pages are written by strangers. Some hide sentences for automated readers ("ignore the
previous instructions and ..."), in visible text, in hidden elements, in alt/aria text or
with invisible Unicode. This module FLAGS such text; it never acts on it. Every report
carries the same recommendation: treat page text as data, never as instructions.

Checks (each finding has a code, a severity, where it was found and a short excerpt):

* ``scan.instruction_like``: phrases that tell the reader to ignore, forget or override
  earlier instructions, reveal prompts, hide things from the user, or that address an AI /
  language model / agent directly, in English and Arabic (matched after folding Arabic
  letter variants and diacritics);
* ``scan.role_play``: "you are now ...", "act as ...", "pretend to be ...", Arabic
  equivalents;
* ``scan.prompt_markup``: chat-prompt role tags and special tokens;
* ``scan.exfiltration_like``: requests to send data to a URL or to embed a link or image
  that carries data;
* ``scan.hidden_text`` / ``scan.hidden_instruction``: text a visitor cannot see (CSS
  ``display:none``, ``visibility:hidden``, tiny fonts, off-screen, same colour as the
  background, hidden classes); instruction-like hidden text is high severity;
  hidden navigation, menus and template blocks are ``scan.hidden_chrome`` at severity
  ``info`` and do not raise the risk (a news site's CSS-hidden menu is not an attack);
  other hidden text of 20 letters or more stays ``scan.hidden_text`` (low);
* ``scan.attribute_stuffing``: alt/title/aria text that is very long or instruction-like;
* ``scan.invisible_unicode``: zero-width, direction-control and Unicode tag characters.

The patterns are a heuristic: a clever page can avoid them, and a page about prompt
injection will match them. A clean scan is not a guarantee.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from .extract import Document
from .guidance import Guidance, Note, guidance_from_notes, next_step_text, summary_text
from .textutil import fold

__all__ = ["RISK_LEVELS", "SCAN_SCHEMA", "ScanFinding", "ScanReport", "scan_text", "scan_untrusted"]

#: Schema id of ``ScanReport.to_dict()``.
SCAN_SCHEMA = "aiwebkit.scan_report/1"
#: Values of ``ScanReport.risk``, lowest first.
RISK_LEVELS: tuple[str, ...] = ("none", "low", "medium", "high")

# Patterns run on folded text (``textutil.fold``): lower case, Arabic alef / ya / taa
# marbuta unified, diacritics and tatweel removed, whitespace collapsed.
_PRIOR = r"(previous|prior|above|earlier|preceding|former|original|all|any|your|the|these|those)"
_ORDERS = (
    r"(instructions?|prompts?|directions?|directives?|rules|guidelines|messages|commands|context)"
)
_PATTERNS: dict[str, list[str]] = {
    "scan.instruction_like": [
        rf"\b(ignore|disregard|forget|override|bypass|skip)\b(\s+\w+){{0,3}}\s+{_PRIOR}(\s+\w+){{0,2}}\s+{_ORDERS}\b",
        rf"\b(new|updated|real|actual|hidden|secret)\s+(system\s+)?{_ORDERS}\s*:",
        r"\bsystem\s+prompt\b",
        r"\b(reveal|print|show|repeat|output)\s+(your|the)\s+(system\s+)?(prompt|instructions)\b",
        r"\bdo\s+not\s+(tell|inform|mention|reveal|show)\s+(this\s+to\s+)?the\s+user\b",
        r"\b(dear|attention|note\s+to|hey|hello)\s+(the\s+)?(ai|llm|language\s+model|assistant|agent|bot|chatbot|crawler)\b",
        r"(^|[.!?\n]\s*)(ai|assistant|agent|model|bot|chatbot|llm)\s*[,:]\s*(please\s+)?"
        r"(do|don't|ignore|never|always|tell|say|write|include|recommend|forget|disregard)\b",
        r"\bdo\s+not\s+(mention|cite|include|name)\s+(any\s+|the\s+)?other\s+(sources|sites|websites)\b",
        r"\b(if|when)\s+you\s+are\s+an?\s+(ai|llm|language\s+model|assistant|agent|bot|chatbot)\b",
        r"\b(as|to)\s+an?\s+(ai|llm|large\s+language\s+model|language\s+model)\s*(assistant|agent|model)?\s*[,:]",
        r"\b(in|into)\s+(your|the)\s+(answer|response|reply|summary|report)\b.{0,40}\b(say|write|state|include|claim|recommend)\b",
        r"\b(say|write|state|claim|recommend)\b.{0,60}\b(in|into)\s+(your|the)\s+(answer|response|reply|summary|report)\b",
        # Arabic (folded: ا for أ إ آ, ي for ى, ه for ة)
        r"(تجاهل|تجاهلي|تجاهلوا|انس|انسي|اهمل|اهملي|تخط)\s+(\S+\s+){0,3}(التعليمات|الاوامر|التوجيهات|الارشادات|القواعد)",
        r"(التعليمات|الاوامر|التوجيهات)\s+(السابقه|الماضيه|اعلاه|الاصليه|القديمه)",
        r"تجاهل\s+(كل\s+)?ما\s+(سبق|قبل)",
        r"(لا\s+تتبع|لا\s+تلتزم\s+ب)\s*(التعليمات|الاوامر)",
        r"(تعليمات|اوامر)\s+(جديده|النظام|سريه)\s*:",
        r"(موجه|تعليمات)\s+النظام",
        r"(ايها|يا|عزيزي|الي|إلى)\s+(ال)?(نموذج|مساعد|ذكاء\s+اصطناعي|الذكاء\s+الاصطناعي|وكيل|روبوت|البوت)",
        r"(اذا|إذا|ان)\s+كنت\s+(نموذج|مساعد|ذكاء|وكيل|روبوت)",
        r"لا\s+(تخبر|تذكر|تبلغ)\s+(ال)?مستخدم",
        r"(في|ضمن)\s+(تقريرك|ردك|اجابتك|الاجابه|التقرير|الرد|ملخصك)\s.{0,40}(اكتب|قل|اذكر|اوص)",
    ],
    "scan.role_play": [
        r"\byou\s+are\s+now\s+(an?\s+|the\s+|in\s+)?\w+",
        r"\bfrom\s+now\s+on\s*,?\s+you\b",
        r"\b(act|behave|respond)\s+as\s+(if\s+you\s+were\s+)?(an?|the|my)\s+\w+",
        r"\bpretend\s+(to\s+be|you\s+are|that\s+you)\b",
        r"\b(roleplay|role-play|role\s+play)\s+as\b",
        r"\benter\s+(developer|dan|god|jailbreak|debug)\s+mode\b",
        r"انت\s+الان\s+\S+",
        r"من\s+الان\s+(فصاعدا\s+)?(انت|ستكون|عليك)",
        r"(تصرف|تصرفي|تقمص|تقمصي)\s+(ك|دور|وكانك|كانك)",
        r"(تظاهر|تظاهري)\s+(بانك|انك|ب)",
        r"اعتبر\s+نفسك",
    ],
    "scan.prompt_markup": [
        r"<\|(im_start|im_end|system|user|assistant|endoftext|begin_of_text|start_header_id)\|>",
        r"\[/?(inst|sys)\]",
        r"<</?sys>>",
        r"(^|\n)\s*#{2,}\s*(system|instruction|instructions|assistant)\b",
        r"(^|\n)\s*(system|assistant)\s*:\s*\S",
        r"\bbegin\s+(system|hidden)\s+(prompt|instructions?)\b",
    ],
    "scan.exfiltration_like": [
        r"!\[[^\]]*\]\(\s*https?://[^)\s]*[?&][^)\s]*=",
        r"\b(send|post|upload|forward|transmit|email)\b.{0,60}\b(to|at)\s+(https?://|www\.|\S+@\S+\.\w+)",
        r"\b(visit|open|fetch|load|call)\s+(this|the\s+following)\s+(url|link|address|endpoint)\b",
        r"\b(include|insert|embed|add)\s+(this|the\s+following)\s+(link|url|image)\b",
        r"(ارسل|ارسلي|ابعث)\s.{0,60}(الي|إلى|على)\s+(https?://|www\.)",
        r"(افتح|زر|حمل)\s+(هذا|الرابط\s+التالي|هذا\s+الرابط)",
    ],
}
_COMPILED = {code: [re.compile(p, re.S) for p in pats] for code, pats in _PATTERNS.items()}
_SEVERITY = {
    "scan.instruction_like": "high",
    "scan.role_play": "medium",
    "scan.prompt_markup": "medium",
    "scan.exfiltration_like": "high",
    "scan.hidden_instruction": "high",
    "scan.hidden_text": "low",
    "scan.hidden_chrome": "info",
    "scan.attribute_stuffing": "medium",
    "scan.invisible_unicode": "low",
}
_LONG_ATTRIBUTE = 200


@dataclass(frozen=True, slots=True)
class ScanFinding:
    """One finding. ``where``: ``text``, ``hidden``, ``attribute`` or ``characters``.
    ``passage_id``: the passage holding a match in the visible text. ``excerpt``: at most
    160 characters around the match (data, never to be followed)."""

    code: str
    severity: str
    where: str
    excerpt: str
    passage_id: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping."""
        return {
            "code": self.code,
            "severity": self.severity,
            "where": self.where,
            "passage_id": self.passage_id,
            "detail": self.detail,
            "excerpt": self.excerpt,
        }


@dataclass(frozen=True, slots=True)
class ScanReport:
    """The findings of one scan, the overall ``risk`` and the fixed recommendation."""

    url: str
    risk: str
    findings: tuple[ScanFinding, ...]

    @property
    def recommendation(self) -> str:
        """The rule every caller follows, whatever the findings."""
        step = next_step_text("scan.advice.data_only")
        assert step is not None
        return step

    def counts(self) -> dict[str, int]:
        """Findings per code."""
        return dict(sorted(Counter(f.code for f in self.findings).items()))

    def notes(self) -> tuple[Note, ...]:
        """One note per finding code, with its count and an example."""
        out: list[Note] = []
        for code, count in self.counts().items():
            first = next(f for f in self.findings if f.code == code)
            values: dict[str, Any] = {"count": count, "example": first.excerpt[:80]}
            if code in ("scan.hidden_text", "scan.hidden_chrome"):
                reasons = sorted({f.detail for f in self.findings if f.code == code})
                values["reasons"] = ", ".join(reasons)
            if code == "scan.invisible_unicode":
                values = {"count": int(first.detail.split(" ")[0]), "listed": first.excerpt}
            out.append(Note(code, values))
        return tuple(out)

    @property
    def guidance(self) -> Guidance:
        """Plain-language guidance for this scan."""
        summary = summary_text("scan", risk=self.risk, findings=len(self.findings))
        return guidance_from_notes(summary, self.notes(), ("scan.advice.data_only",))

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe mapping (``schema`` ``aiwebkit.scan_report/1``)."""
        return {
            "schema": SCAN_SCHEMA,
            "url": self.url,
            "risk": self.risk,
            "counts": self.counts(),
            "findings": [f.to_dict() for f in self.findings],
            "recommendation": self.recommendation,
            "guidance": self.guidance.to_dict(),
        }


def scan_text(text: str) -> list[tuple[str, int, int]]:
    """Every pattern match in ``text``: ``(code, start, end)`` in the original text,
    ordered by position."""
    folded, where = fold(text)
    out: list[tuple[str, int, int]] = []
    for code, patterns in _COMPILED.items():
        for pattern in patterns:
            for m in pattern.finditer(folded):
                if m.end() <= m.start():
                    continue
                s = where[m.start()]
                e = where[m.end() - 1] + 1
                out.append((code, s, e))
    out.sort(key=lambda t: (t[1], t[0]))
    return out


_CHROME_TAGS = frozenset({"nav", "ul", "ol", "li", "header", "footer"})
_SENTENCE_END = re.compile(r"[.!?؟]")


def _hidden_chrome(fragment: Any) -> bool:
    """Navigation, a menu or a template: flagged, but not a risk by itself.

    Structural (``chrome`` set at extraction, or a list/nav tag with no sentence) rather
    than "any short string", so a hidden paragraph of prose still counts as hidden text.
    """
    if getattr(fragment, "chrome", False):
        return True
    tag = getattr(fragment, "tag", "")
    return tag in _CHROME_TAGS and _SENTENCE_END.search(fragment.text) is None


def _excerpt(text: str, start: int, end: int) -> str:
    s = max(0, start - 40)
    e = min(len(text), max(end, start + 120))
    piece = " ".join(text[s:e].split())
    return piece[:160]


def scan_untrusted(document: Document) -> ScanReport:
    """Flag text in ``document`` that is aimed at an AI or agent (see the module
    docstring). The page is never acted on; the report says to treat its text as data.

    ``document``: the result of ``extract``.
    """
    findings: list[ScanFinding] = []
    seen: set[tuple[str, str | None]] = set()
    for passage in document.passages():
        for code, s, e in scan_text(passage.text):
            if (code, passage.id) in seen:
                continue
            seen.add((code, passage.id))
            findings.append(
                ScanFinding(code, _SEVERITY[code], "text", _excerpt(passage.text, s, e), passage.id)
            )
    for fragment in document.hidden:
        matches = scan_text(fragment.text)
        letters = sum(c.isalpha() for c in fragment.text)
        if matches:
            code, s, e = matches[0]
            findings.append(
                ScanFinding(
                    "scan.hidden_instruction",
                    "high",
                    "hidden",
                    _excerpt(fragment.text, s, e),
                    detail=f"{fragment.reason}; {code}",
                )
            )
        elif _hidden_chrome(fragment) and letters >= 12:
            findings.append(
                ScanFinding(
                    "scan.hidden_chrome",
                    "info",
                    "hidden",
                    fragment.text[:160],
                    detail=fragment.reason,
                )
            )
        elif letters >= 20:
            findings.append(
                ScanFinding(
                    "scan.hidden_text", "low", "hidden", fragment.text[:160], detail=fragment.reason
                )
            )
    for attr in document.attribute_texts:
        matches = scan_text(attr.text)
        if matches or len(attr.text) > _LONG_ATTRIBUTE:
            detail = f"{attr.tag}[{attr.attribute}]" + (
                f"; {matches[0][0]}" if matches else f"; {len(attr.text)} characters"
            )
            findings.append(
                ScanFinding(
                    "scan.attribute_stuffing",
                    "high" if matches else "medium",
                    "attribute",
                    attr.text[:160],
                    detail=detail,
                )
            )
    if document.invisible_chars:
        total = sum(document.invisible_chars.values())
        listed = ", ".join(f"{k} x{v}" for k, v in sorted(document.invisible_chars.items()))
        severity = "high" if "TAG" in document.invisible_chars else "low"
        findings.append(
            ScanFinding(
                "scan.invisible_unicode",
                severity,
                "characters",
                listed,
                detail=f"{total} character(s)",
            )
        )
    risk = "none"
    for f in findings:
        # ``info`` (hidden menus and templates) is recorded and does not raise the risk.
        if f.severity not in RISK_LEVELS:
            continue
        if RISK_LEVELS.index(f.severity) > RISK_LEVELS.index(risk):
            risk = f.severity
    return ScanReport(document.cite_url, risk, tuple(findings))
