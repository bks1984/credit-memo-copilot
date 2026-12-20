"""Application-form agent: applicant identity and loan request (F01-F07)."""

from __future__ import annotations

import re
from decimal import Decimal

from cmc.agents.base import (
    ParseError,
    collapse_ws,
    label_re,
    labelled_fact,
    parse_amount,
    parse_ddmmyyyy,
    parse_int,
)
from cmc.models import Document, Fact

NAME_RE = label_re("Applicant Name")
DOB_RE = label_re("Date of Birth")
PRODUCT_RE = label_re("Product")
AMOUNT_RE = label_re("Loan Amount Requested")
TENURE_RE = label_re("Tenure")
RATE_RE = label_re("Rate of Interest")
EMPLOYMENT_RE = label_re("Employment Type")

PRODUCT_CODES = {"HL", "LAP", "PL"}
PRODUCT_NAMES = {
    "HOME LOAN": "HL",
    "LOAN AGAINST PROPERTY": "LAP",
    "PERSONAL LOAN": "PL",
}
EMPLOYMENT_TYPES = {"SALARIED": "SALARIED", "SELF-EMPLOYED": "SELF_EMPLOYED"}


def parse_name(text: str) -> str:
    name = collapse_ws(text)
    if not re.fullmatch(r"[A-Za-z][A-Za-z .'-]*", name):
        raise ParseError(f"not a name: {text!r}")
    return name


def parse_product(text: str) -> str:
    """``Home Loan (HL)`` -> ``HL``. The code in brackets wins; else the product name."""
    m = re.search(r"\(\s*([A-Za-z]+)\s*\)", text)
    if m and m.group(1).upper() in PRODUCT_CODES:
        return m.group(1).upper()
    key = collapse_ws(re.sub(r"\(.*?\)", "", text)).upper()
    if key in PRODUCT_NAMES:
        return PRODUCT_NAMES[key]
    raise ParseError(f"unknown product: {text!r}")


def parse_tenure(text: str) -> int:
    if not re.match(r"^\s*\d+\s*months?\b", text, re.IGNORECASE):
        raise ParseError(f"tenure not in months: {text!r}")
    return parse_int(text)


def parse_rate(text: str) -> Decimal:
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*%", text)
    if not m:
        raise ParseError(f"not a rate: {text!r}")
    return Decimal(m.group(1))


def parse_employment(text: str) -> str:
    key = collapse_ws(text).upper().replace(" ", "-")
    if key not in EMPLOYMENT_TYPES:
        raise ParseError(f"unknown employment type: {text!r}")
    return EMPLOYMENT_TYPES[key]


def extract(doc: Document | None) -> dict[str, Fact]:
    """Extract F01-F07 from the loan application (MISSING facts if ``doc`` is None)."""
    facts = [
        labelled_fact("F01", doc, NAME_RE, parse_name),
        labelled_fact("F02", doc, DOB_RE, parse_ddmmyyyy),
        labelled_fact("F03", doc, PRODUCT_RE, parse_product),
        labelled_fact("F04", doc, AMOUNT_RE, parse_amount),
        labelled_fact("F05", doc, TENURE_RE, parse_tenure),
        labelled_fact("F06", doc, RATE_RE, parse_rate),
        labelled_fact("F07", doc, EMPLOYMENT_RE, parse_employment),
    ]
    return {f.id: f for f in facts}
