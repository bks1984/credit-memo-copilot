"""Shared parsing helpers for the extraction agents.

Every agent is a deterministic, line-based parser over page text. Rules of the road:

- Document text is *data only*. Agents match anchored label patterns (``^Label: value``) and
  fixed transaction layouts; nothing in a page can change what an agent does. A narration that
  reads like an instruction is just another transaction line.
- Every OK fact cites the exact line(s) it came from (``Citation.quote`` is the stripped line,
  so it is always a verbatim substring of the cited page).
- A missing document or label gives a MISSING fact (value ``None``), never a guess.
- If a label appears more than once with different values, the fact is a CONFLICT that cites
  every candidate line; the agent does not pick a winner.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from cmc.models import Citation, Document, Fact, FactStatus, Value

# Fact id -> (name, unit). Ids and names are the stable contract used by the golden dataset.
FACT_SPECS: dict[str, tuple[str, str]] = {
    "F01": ("applicant_name", ""),
    "F02": ("applicant_dob", ""),
    "F03": ("product", ""),
    "F04": ("requested_amount", "INR"),
    "F05": ("tenure_months", "months"),
    "F06": ("interest_rate_pa", "% p.a."),
    "F07": ("employment_type", ""),
    "F08": ("avg_monthly_salary_credit", "INR"),
    "F09": ("emi_bounce_count_6m", "count"),
    "F10": ("itr_gross_total_income", "INR"),
    "F11": ("itr_tax_paid", "INR"),
    "F12": ("bureau_score", "score"),
    "F13": ("existing_emi_total", "INR"),
    "F14": ("max_dpd_12m", "days"),
    "F15": ("property_market_value", "INR"),
    "F16": ("property_agreement_value", "INR"),
}

PAISE = Decimal("0.01")

_AMOUNT_RE = re.compile(r"(?:₹|Rs\.?|INR)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)")
# A labelled amount must be exactly one INR figure, optionally followed by a bracketed note,
# e.g. "₹35,00,000 (Rs. 35.00 lakh)". Year-first dates, units outside brackets ("35 lakh"),
# negatives or any trailing text are rejected rather than guessed.
_STRICT_AMOUNT_RE = re.compile(
    r"^(?:₹|Rs\.?|INR)?\s*(?P<num>[0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:\(.*\))?$"
)
_LINE_BREAK_RE = re.compile(r"\r?\n")
_DATE_RE = re.compile(r"^\s*(\d{1,2})-(\d{1,2})-(\d{4})\s*$")


class ParseError(ValueError):
    """Raised when a matched line's value cannot be converted."""


@dataclass(frozen=True)
class LineRef:
    """One non-empty line of a document: where it is and what it says."""

    doc_id: str
    page: int
    text: str  # stripped line; always a substring of the page text

    def cite(self) -> Citation:
        return Citation(self.doc_id, self.page, self.text)


def iter_lines(doc: Document) -> Iterator[LineRef]:
    """Yield every non-blank line of ``doc`` (stripped), in page order.

    Lines are split on ``\\n`` / ``\\r\\n`` only, not on Unicode separators such as U+2028, so a
    hidden separator cannot smuggle a fake ``Label:`` line into the middle of another line.
    """
    for page in doc.pages:
        for raw in _LINE_BREAK_RE.split(page.text):
            line = raw.strip()
            if line:
                yield LineRef(doc.doc_id, page.number, line)


def label_re(label: str) -> re.Pattern[str]:
    """Pattern for an anchored ``Label: value`` line (case-insensitive, flexible spacing)."""
    words = r"\s+".join(re.escape(w) for w in label.split())
    return re.compile(rf"^{words}\s*:\s*(?P<value>.+?)\s*$", re.IGNORECASE)


def find(doc: Document, pattern: re.Pattern[str]) -> list[tuple[LineRef, re.Match[str]]]:
    """All lines of ``doc`` that fully match ``pattern`` (anchored at line start)."""
    out = []
    for ref in iter_lines(doc):
        m = pattern.match(ref.text)
        if m:
            out.append((ref, m))
    return out


def collapse_ws(text: str) -> str:
    return " ".join(text.split())


def _to_paise(digits: str, text: str) -> Decimal:
    try:
        return Decimal(digits.replace(",", "")).quantize(PAISE, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:  # pragma: no cover - regexes guarantee digits
        raise ParseError(f"bad amount in {text!r}") from exc


def parse_amount(text: str) -> Decimal:
    """Strict: ``text`` must be one INR amount (+ optional bracketed note), to paise.

    ``₹1,25,000`` -> ``125000.00``; ``₹35,00,000 (Rs. 35.00 lakh)`` -> ``3500000.00``.
    Use for labelled values; anything else raises :class:`ParseError`.
    """
    m = _STRICT_AMOUNT_RE.match(text.strip())
    if not m:
        raise ParseError(f"not a single INR amount: {text!r}")
    return _to_paise(m.group("num"), text)


def parse_money_cell(text: str) -> Decimal:
    """Loose: first INR figure in ``text``. Only for cells already validated by a regex."""
    m = _AMOUNT_RE.search(text)
    if not m:
        raise ParseError(f"no amount in {text!r}")
    return _to_paise(m.group(1), text)


def parse_int(text: str) -> int:
    m = re.match(r"^\s*(\d+)\b", text)
    if not m:
        raise ParseError(f"no integer in {text!r}")
    return int(m.group(1))


def parse_ddmmyyyy(text: str) -> str:
    """``26-07-1992`` -> ISO ``1992-07-26``; raises ParseError on invalid dates."""
    m = _DATE_RE.match(text)
    if not m:
        raise ParseError(f"not a dd-mm-yyyy date: {text!r}")
    dd, mm, yyyy = (int(g) for g in m.groups())
    try:
        return date(yyyy, mm, dd).isoformat()
    except ValueError as exc:
        raise ParseError(f"invalid date: {text!r}") from exc


def make_fact(
    fid: str,
    value: Value,
    citations: list[Citation] | tuple[Citation, ...] = (),
    status: FactStatus = FactStatus.OK,
) -> Fact:
    name, unit = FACT_SPECS[fid]
    return Fact(fid, name, value, unit, tuple(citations), status)


def missing(fid: str, citations: list[Citation] | tuple[Citation, ...] = ()) -> Fact:
    """A MISSING fact (value None). Optional citations point to where it was expected."""
    return make_fact(fid, None, citations, FactStatus.MISSING)


def conflict(fid: str, citations: list[Citation] | tuple[Citation, ...]) -> Fact:
    """A CONFLICT fact (value None) citing every disagreeing source."""
    return make_fact(fid, None, citations, FactStatus.CONFLICT)


def labelled_fact(
    fid: str,
    doc: Document | None,
    pattern: re.Pattern[str],
    convert: Callable[[str], Value],
) -> Fact:
    """Extract one labelled value.

    - no document or no matching line -> MISSING
    - a matching line whose value cannot be parsed -> MISSING citing that line
    - all matching lines agree -> OK citing the first one
    - matching lines disagree -> CONFLICT citing all of them
    """
    if doc is None:
        return missing(fid)
    hits = find(doc, pattern)
    if not hits:
        return missing(fid)
    values: list[Value] = []
    for ref, m in hits:
        try:
            values.append(convert(m.group("value")))
        except ParseError:
            return missing(fid, [ref.cite()])
    if len(set(values)) > 1:
        return conflict(fid, [ref.cite() for ref, _ in hits])
    return make_fact(fid, values[0], [hits[0][0].cite()])


__all__ = [
    "FACT_SPECS",
    "PAISE",
    "LineRef",
    "ParseError",
    "collapse_ws",
    "conflict",
    "find",
    "iter_lines",
    "label_re",
    "labelled_fact",
    "make_fact",
    "missing",
    "parse_amount",
    "parse_ddmmyyyy",
    "parse_int",
    "parse_money_cell",
]
