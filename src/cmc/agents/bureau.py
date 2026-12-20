"""Bureau agent: credit score (F12), existing EMI total (F13) and max DPD (F14)."""

from __future__ import annotations

import re
from decimal import Decimal

from cmc.agents.base import (
    PAISE,
    ParseError,
    conflict,
    find,
    label_re,
    labelled_fact,
    make_fact,
    missing,
    parse_amount,
    parse_int,
    parse_money_cell,
)
from cmc.models import Document, Fact

SCORE_RE = label_re("Credit Score")
TOTAL_EMI_RE = label_re("Total monthly EMI (active accounts)")
MAX_DPD_RE = label_re("Maximum DPD in last 12 months (all accounts)")
# "Account 1: Auto Loan | Lender: ... | Status: Active | ... | EMI: ₹8,500"
ACCOUNT_RE = re.compile(
    r"^Account\s+\d+\s*:\s*[^|]+\|\s*Lender\s*:[^|]*\|\s*Status\s*:\s*(?P<status>[A-Za-z]+)\s*\|"
    r".*\|\s*EMI\s*:\s*(?P<emi>(?:₹|Rs\.?)?\s*[0-9][0-9,]*(?:\.[0-9]+)?)\s*$",
    re.IGNORECASE,
)
# Any line that looks like an account row ("Account N: ... | Lender ..."), parsed or not.
ACCOUNT_LIKE_RE = re.compile(r"^Account\s+\d+\s*:.*\|\s*Lender\b", re.IGNORECASE)


def parse_score(text: str) -> int:
    score = parse_int(text)
    if not 300 <= score <= 900:
        raise ParseError(f"score out of range 300-900: {text!r}")
    return score


def emi_fact(doc: Document | None) -> Fact:
    """F13: sum of EMIs on *active* accounts, cross-checked against the report total.

    Cites each active account line, then the total line. Closed accounts are ignored.
    If the account sum and the stated total disagree, the fact is a CONFLICT.
    An account-looking line that does not parse (e.g. unknown layout or status) is unreadable:
    with no total line to corroborate the sum, the fact is MISSING citing that line; with a
    total line, the sum/total cross-check decides (a mismatch is a CONFLICT).
    """
    if doc is None:
        return missing("F13")
    active = [
        (ref, parse_money_cell(m.group("emi")))
        for ref, m in find(doc, ACCOUNT_RE)
        if m.group("status").lower() == "active"
    ]
    unreadable = [
        ref.cite() for ref, _ in find(doc, ACCOUNT_LIKE_RE) if not ACCOUNT_RE.match(ref.text)
    ]
    totals = find(doc, TOTAL_EMI_RE)
    acct_cites = [ref.cite() for ref, _ in active]
    acct_sum = sum((emi for _, emi in active), Decimal(0)).quantize(PAISE)
    if not totals:
        if unreadable:
            return missing("F13", acct_cites + unreadable)
        return make_fact("F13", acct_sum, acct_cites) if active else missing("F13")
    total_cites = [ref.cite() for ref, _ in totals]
    try:
        stated = {parse_amount(m.group("value")) for _, m in totals}
    except ParseError:
        return missing("F13", total_cites)
    if len(stated) > 1 or stated != {acct_sum}:
        return conflict("F13", acct_cites + total_cites)
    return make_fact("F13", acct_sum, [*acct_cites, total_cites[0]])


def extract(doc: Document | None) -> dict[str, Fact]:
    facts = [
        labelled_fact("F12", doc, SCORE_RE, parse_score),
        emi_fact(doc),
        labelled_fact("F14", doc, MAX_DPD_RE, parse_int),
    ]
    return {f.id: f for f in facts}
