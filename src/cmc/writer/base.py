"""Memo writer interface, shared formatting helpers and Markdown rendering.

A :class:`MemoWriter` turns a :class:`WriterContext` (facts, rule outputs, guardrail
findings) into a :class:`~cmc.models.Memo`. Writers never compute numbers and never choose
the recommendation: both come from the deterministic rules engine.

Formatting rules (so that :func:`cmc.guardrails.citations.validate` can verify every number):

- money is shown in Indian grouping (``₹35,00,000``), paise only when non-zero;
- ratios are shown as ``ratio x 100`` with exactly two decimals (``0.4092`` -> ``40.92%``);
- the interest rate (stored in percent) is shown as ``8.50 (% p.a.)`` so it is a plain number;
- uncited constants (statement windows, policy thresholds) are written in words, never digits;
- document ids and flag codes that contain digits are never written into statement text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol, runtime_checkable

from cmc.guardrails import injection, pii
from cmc.guardrails.injection import InjectionFinding
from cmc.models import Document, Fact, FactStatus, Memo, RuleResult, Value
from cmc.rules.engine import EvalResult

AI_DISCLOSURE = "AI recommendation — credit officer decides."


@dataclass(frozen=True)
class WriterContext:
    """Everything a writer may use. Documents are the *quarantined* copies (never originals)."""

    case_id: str
    product: str | None
    facts: Mapping[str, Fact]
    eval_result: EvalResult
    injection_findings: tuple[InjectionFinding, ...] = ()
    missing_docs: tuple[str, ...] = ()
    quarantined_documents: tuple[Document, ...] = field(default=(), repr=False)

    @property
    def rule_results(self) -> tuple[RuleResult, ...]:
        return self.eval_result.rule_results


@dataclass(frozen=True)
class WriteOutcome:
    memo: Memo
    writer_used: str  # "template" | "claude" | ...
    fallback_reason: str | None = None
    attempts: int = 0  # LLM calls made (0 for the template)
    model: str | None = None
    prompt_version: str | None = None
    pii_redactions: Mapping[str, int] = field(default_factory=dict)


@runtime_checkable
class MemoWriter(Protocol):
    name: str

    def write(self, context: WriterContext) -> Memo: ...


def write_outcome(writer: MemoWriter, context: WriterContext) -> WriteOutcome:
    """Run ``writer``; use its ``write_with_info`` when available to learn about fallbacks."""
    detailed = getattr(writer, "write_with_info", None)
    if callable(detailed):
        return detailed(context)
    memo = writer.write(context)
    return WriteOutcome(memo, getattr(writer, "name", memo.writer))


# --------------------------------------------------------------------------- formatting


def _group_indian(digits: str) -> str:
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def fmt_inr(value: Decimal | int) -> str:
    """``Decimal('3500000.00')`` -> ``₹35,00,000``; ``Decimal('85000.50')`` -> ``₹85,000.50``."""
    d = Decimal(value)
    sign = "-" if d < 0 else ""
    d = abs(d)
    if d == d.to_integral_value():
        return f"{sign}₹{_group_indian(str(int(d)))}"
    whole, frac = f"{d:.2f}".split(".")
    return f"{sign}₹{_group_indian(whole)}.{frac}"


def fmt_pct(ratio: Decimal) -> str:
    """Ratio -> percent with two decimals: ``0.4092`` -> ``40.92%`` (exact for 4-dp ratios)."""
    return f"{(Decimal(ratio) * 100).quantize(Decimal('0.01'))}%"


def fmt_date(iso: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso.strip())
    return f"{m[3]}-{m[2]}-{m[1]}" if m else iso


def fmt_value(value: Value, unit: str) -> str:
    """Format a fact / rule value for memo text according to its unit."""
    if value is None:
        return "not available"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (Decimal, int)):
        if unit == "INR":
            return fmt_inr(value)
        if unit == "ratio":
            return fmt_pct(Decimal(value))
        if unit == "% p.a.":
            return f"{value} (% p.a.)"
        if unit in ("months", "days"):
            return f"{value} {unit}"
        return str(value)
    return fmt_date(value) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()) else value


def fact_text(fact: Fact | None) -> str:
    if fact is None:
        return "not provided"
    if fact.status is FactStatus.MISSING:
        return "not available (MISSING — obtain document)"
    if fact.status is FactStatus.CONFLICT:
        return "CONFLICT between sources — reconcile before deciding"
    return fmt_value(fact.value, fact.unit)


def scrub_digits(text: str) -> str:
    """For uncontrolled strings (engine notes, unknown flags): digits are replaced by ``N`` so
    no uncited figure can enter the memo."""
    return re.sub(r"\d+(?:[.,]\d+)*", "N", text)


# --------------------------------------------------------------------------- markdown

_TAG_RE = re.compile(r"\[(F\d+|R_[A-Z0-9_]+)\]")
_LEADING_MD = re.compile(r"^(?:-{3,}|[#>+*|-]|\d+\.)")


def anchor_id(*parts: object) -> str:
    """Anchor id restricted to ``[A-Za-z0-9_-]`` (other characters become ``-``)."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", "-".join(str(p) for p in parts))


def page_anchor(doc_id: str, page: int) -> str:
    return anchor_id("doc", doc_id, f"p{page}")


def _anchor_for_fact(fact: Fact | None, fid: str) -> str:
    if fact is not None and fact.citations:
        c = fact.citations[0]
        return page_anchor(c.doc_id, c.page)
    return anchor_id("fact", fid)


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _escape_plain(text: str) -> str:
    """HTML-escape and neutralise Markdown links, code and table pipes."""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for ch in ("\\", "[", "]", "`", "|"):
        text = text.replace(ch, "\\" + ch)
    return text


def _escape(text: str) -> str:
    """Escape statement text for Markdown; keep ``[F08]`` / ``[R_X]`` tags. Whitespace
    (including line breaks) is collapsed so text cannot start new blocks or headings."""
    text = _collapse(text)
    out = []
    pos = 0
    for m in _TAG_RE.finditer(text):
        out.append(_escape_plain(text[pos : m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_escape_plain(text[pos:]))
    result = "".join(out)
    return _LEADING_MD.sub(_escape_leading, result)


def _escape_leading(m: re.Match[str]) -> str:
    token = m.group(0)
    if token[0].isdigit():  # ordered-list marker "1." -> "1\."
        return token[:-1] + "\\."
    return "".join("\\" + c for c in token)


def _heading(text: str) -> str:
    """Escaped heading text; a bare "& " cannot start an HTML entity, so it stays readable."""
    return re.sub(r"&amp;(?=\s)", "&", _escape(text))


def safe_quote(quote: str) -> str:
    """A source quote for display: whitespace collapsed, PII-redacted, instruction-like text
    quarantined, Markdown-escaped."""
    quote = _collapse(quote)
    if injection.scan_line(quote):
        return injection.QUARANTINE_TEXT
    return _escape(pii.redact_text(quote))


def _link_tags(text: str, facts: Mapping[str, Fact], rules: Mapping[str, RuleResult]) -> str:
    def repl(m: re.Match[str]) -> str:
        ref = m.group(1)
        if ref in rules or ref.startswith("R_"):
            return f"[{ref}](#{anchor_id('rule', ref)})"
        return f"[{ref}](#{_anchor_for_fact(facts.get(ref), ref)})"

    return _TAG_RE.sub(repl, text)


def _conflict_lines(fact: Fact) -> list[str]:
    """Each candidate value of a CONFLICT fact, linked to its own source page."""
    return [
        f"  - candidate: “{safe_quote(c.quote)}” "
        f"[{_escape_plain(c.doc_id)} p.{c.page}](#{page_anchor(c.doc_id, c.page)})"
        for c in fact.citations
    ]


def render_markdown(
    memo: Memo,
    facts: Mapping[str, Fact] | Iterable[Fact],
    rule_results: Iterable[RuleResult] = (),
    injection_findings: Iterable[InjectionFinding] = (),
) -> str:
    """Render a memo to Markdown. Citation tags become links to a Sources appendix whose
    anchors (``doc-<doc_id>-p<page>``, ``rule-<rule_id>``, ``fact-<id>``; characters outside
    ``[A-Za-z0-9_-]`` replaced by ``-``) all resolve inside the same document. CONFLICT facts
    list every candidate source inline. Quotes are whitespace-collapsed, PII-redacted and
    quarantined if they look like instructions. The last line is always the decision note."""
    fact_map = dict(facts) if isinstance(facts, Mapping) else {f.id: f for f in facts}
    rule_map = {r.rule_id: r for r in rule_results}
    if memo.writer == "manual_checklist":
        banner = (
            "> AI drafting is disabled (kill-switch). Manual underwriting checklist; no AI "
            "recommendation. Synthetic, fictional data."
        )
    else:
        banner = (
            f"> AI-assisted draft ({_escape_plain(memo.writer)}). The AI recommends; the credit "
            "officer decides. Synthetic, fictional data."
        )
    lines = [f"# Credit memo (draft) — {_escape(memo.case_id)}", "", banner, ""]
    current = None
    cited: list[str] = []
    for st in memo.statements:
        section = st.section or "Memo"
        if section != current:
            if current is not None:
                lines.append("")
            lines += [f"## {_heading(section)}", ""]
            current = section
        text = _escape(st.text)
        missing_tags = [i for i in st.fact_ids if f"[{i}]" not in st.text]
        text += "".join(f" [{i}]" for i in missing_tags)
        bullet = "- [ ] " if section.lower().startswith("manual") else "- "
        lines.append(bullet + _link_tags(text, fact_map, rule_map))
        for ref in st.fact_ids:
            fact = fact_map.get(ref)
            if fact is not None and fact.status is FactStatus.CONFLICT:
                lines += _conflict_lines(fact)
            if ref not in cited:
                cited.append(ref)
    lines += ["", "## Sources", ""]

    # rule anchors
    for ref in cited:
        if ref in rule_map:
            r = rule_map[ref]
            inputs = ", ".join(r.input_fact_ids) or "none"
            value = fmt_value(r.value, r.unit) if r.value is not None else "not computed"
            lines.append(
                f'- <a id="{anchor_id("rule", ref)}"></a>**{ref}** {r.name} = {value} '
                f"(inputs: {inputs}; rules version {_escape_plain(r.rule_version)})"
            )
        elif ref.startswith("R_"):
            lines.append(
                f'- <a id="{anchor_id("rule", ref)}"></a>**{ref}** (not produced by the rules '
                "engine)"
            )
    # fact / page anchors
    pages: dict[tuple[str, int], list[str]] = {}
    for fid in cited:
        fact = fact_map.get(fid)
        if fid.startswith("R_"):
            continue
        if fact is None or not fact.citations:
            status = fact.status.value if fact is not None else "UNKNOWN"
            lines.append(
                f'- <a id="{anchor_id("fact", fid)}"></a>**{fid}** no source page ({status})'
            )
            continue
        for c in fact.citations:
            entry = f"{fid}: “{safe_quote(c.quote)}”"
            bucket = pages.setdefault((c.doc_id, c.page), [])
            if entry not in bucket:
                bucket.append(entry)
    for (doc_id, page), entries in sorted(pages.items()):
        lines.append(
            f'- <a id="{page_anchor(doc_id, page)}"></a>**{_escape_plain(doc_id)} p.{page}**'
        )
        lines += [f"  - {e}" for e in entries]
    findings = list(injection_findings)
    if findings:
        lines += ["", "### Quarantined lines (possible instruction text, not followed)", ""]
        for f in findings:
            lines.append(
                f"- {_escape_plain(f.doc_id)} p.{f.page} — patterns: {_escape_plain(f.pattern)}"
            )
    lines += ["", "---", "", memo.decision_note]
    return "\n".join(lines) + "\n"


__all__ = [
    "AI_DISCLOSURE",
    "anchor_id",
    "page_anchor",
    "safe_quote",
    "MemoWriter",
    "WriteOutcome",
    "WriterContext",
    "fact_text",
    "fmt_date",
    "fmt_inr",
    "fmt_pct",
    "fmt_value",
    "render_markdown",
    "scrub_digits",
    "write_outcome",
]
