"""Bank-statement agent: average salary credit (F08) and EMI bounces (F09).

Transaction lines have the fixed layout ``dd-mm-yyyy | narration | debit | credit | balance``.
The last three columns are split from the right, so a narration containing ``|`` (or text that
looks like an instruction) stays inside the narration and is only ever classified as one of:
salary credit, NACH/ECS return, or "other" (ignored).

Fail-safe rules (income is never overstated):

- F08 needs exactly one salary credit in every statement month. Two or more in one month ->
  CONFLICT citing every salary line; a month without salary -> MISSING citing the lines found.
- F09 counts NACH/ECS returns dated within the last 6 months of the statement. The statement's
  own summary line is cross-checked against all return lines; a disagreement is a CONFLICT.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from cmc.agents.base import (
    PAISE,
    LineRef,
    ParseError,
    conflict,
    iter_lines,
    make_fact,
    missing,
    parse_ddmmyyyy,
    parse_int,
    parse_money_cell,
)
from cmc.models import Citation, Document, Fact

BOUNCE_WINDOW_MONTHS = 6

_TX_START = re.compile(r"^\d{2}-\d{2}-\d{4}\s*\|")
_MONEY = re.compile(r"^[0-9][0-9,]*(?:\.[0-9]{1,2})?$")
# Salary: an inward NEFT/RTGS/IMPS credit whose narration ends in "-SALARY <MON> <YYYY>".
SALARY_RE = re.compile(r"^(?:NEFT|RTGS|IMPS)\s*CR\b.*-SALARY\s+[A-Z]{3}\s+\d{4}$", re.IGNORECASE)
# EMI bounce: NACH or ECS return (e.g. "NACH RTN-INSUFFICIENT FUNDS-...").
BOUNCE_RE = re.compile(r"^(?:NACH|ECS)\s*RTN\b", re.IGNORECASE)
SUMMARY_RE = re.compile(
    r"^Summary\s*:\s*NACH\s*/\s*ECS\s+debit\s+returns\s+during\s+period\s*:\s*(?P<value>.+?)\s*$",
    re.IGNORECASE,
)
PERIOD_RE = re.compile(
    r"^Statement\s+Period\s*:\s*(?P<start>\d{2}-\d{2}-\d{4})\s+to\s+(?P<end>\d{2}-\d{2}-\d{4})\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Transaction:
    ref: LineRef
    date: date
    narration: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal

    @property
    def month(self) -> int:
        return _month_index(self.date)


def _month_index(d: date) -> int:
    return d.year * 12 + d.month - 1


def _money(cell: str) -> Decimal | None:
    cell = cell.strip()
    if not cell:
        return None
    if not _MONEY.match(cell):
        raise ParseError(f"not a money cell: {cell!r}")
    return parse_money_cell(cell)


def parse_transaction(ref: LineRef) -> Transaction | None:
    """Parse a statement line; returns None for headers, totals and other non-transactions."""
    if not _TX_START.match(ref.text):
        return None
    parts = ref.text.split("|")
    if len(parts) < 5:
        return None
    try:
        tx_date = date.fromisoformat(parse_ddmmyyyy(parts[0]))
        debit, credit, balance = (_money(c) for c in parts[-3:])
    except ParseError:
        return None
    if balance is None:
        return None
    narration = "|".join(parts[1:-3]).strip()
    return Transaction(ref, tx_date, narration, debit, credit, balance)


def transactions(doc: Document) -> list[Transaction]:
    return [t for t in (parse_transaction(r) for r in iter_lines(doc)) if t is not None]


def statement_months(doc: Document, txs: list[Transaction]) -> tuple[list[int], LineRef | None]:
    """Month indices covered by the statement, from its period line (else from transactions)."""
    for ref in iter_lines(doc):
        m = PERIOD_RE.match(ref.text)
        if m:
            try:
                start = date.fromisoformat(parse_ddmmyyyy(m.group("start")))
                end = date.fromisoformat(parse_ddmmyyyy(m.group("end")))
            except ParseError:
                break
            if start <= end:
                return list(range(_month_index(start), _month_index(end) + 1)), ref
            break
    months = sorted({t.month for t in txs})
    if not months:
        return [], None
    return list(range(months[0], months[-1] + 1)), None


def salary_fact(doc: Document | None) -> Fact:
    """F08: mean of monthly salary credits (half-up to paise), citing every credit line."""
    if doc is None:
        return missing("F08")
    txs = transactions(doc)
    credits = [
        t for t in txs if t.credit is not None and t.debit is None and SALARY_RE.match(t.narration)
    ]
    if not credits:
        return missing("F08")
    cites = [t.ref.cite() for t in credits]
    by_month: dict[int, list[Transaction]] = {}
    for t in credits:
        by_month.setdefault(t.month, []).append(t)
    if any(len(v) > 1 for v in by_month.values()):
        return conflict("F08", cites)  # two salaries in one month: officer must explain
    months, _ = statement_months(doc, txs)
    if not months or any(m not in by_month for m in months):
        return missing("F08", cites)  # a month without salary: do not average a partial set
    total = sum((t.credit for t in credits), Decimal(0))  # type: ignore[misc]
    mean = (total / len(credits)).quantize(PAISE, rounding=ROUND_HALF_UP)
    return make_fact("F08", mean, cites)


def bounce_fact(doc: Document | None) -> Fact:
    """F09: NACH/ECS returns in the last 6 statement months.

    Citations: the summary line (when it states the same count) then each return line.
    """
    if doc is None:
        return missing("F09")
    txs = transactions(doc)
    all_returns = [t for t in txs if BOUNCE_RE.match(t.narration)]
    months, period_ref = statement_months(doc, txs)
    if months:
        last = months[-1]
        recent = [t for t in all_returns if 0 <= last - t.month < BOUNCE_WINDOW_MONTHS]
    else:
        recent = list(all_returns)
    recent_cites = [t.ref.cite() for t in recent]

    summaries: list[tuple[LineRef, int | None]] = []
    for ref in iter_lines(doc):
        m = SUMMARY_RE.match(ref.text)
        if m:
            try:
                summaries.append((ref, parse_int(m.group("value"))))
            except ParseError:
                summaries.append((ref, None))
    if not summaries:
        if recent:
            return make_fact("F09", len(recent), recent_cites)
        return missing("F09")
    summary_cites: list[Citation] = [ref.cite() for ref, _ in summaries]
    counts = {n for _, n in summaries}
    if None in counts:
        return missing("F09", summary_cites)
    if len(counts) > 1 or counts != {len(all_returns)}:
        return conflict("F09", summary_cites + [t.ref.cite() for t in all_returns])
    if len(recent) == len(all_returns):
        return make_fact("F09", len(recent), [summary_cites[0], *recent_cites])
    # statement longer than the window: cite the in-window returns (or the period line)
    anchor = recent_cites or ([period_ref.cite()] if period_ref else summary_cites[:1])
    return make_fact("F09", len(recent), anchor)


def extract(doc: Document | None, employment_type: str | None = None) -> dict[str, Fact]:
    """Extract F08 (salaried applicants only) and F09.

    For self-employed applicants bank credits are business turnover, not salary, so F08 is
    not produced (income comes from the ITR instead).
    """
    facts: dict[str, Fact] = {}
    if employment_type != "SELF_EMPLOYED":
        facts["F08"] = salary_fact(doc)
    facts["F09"] = bounce_fact(doc)
    return facts
