"""Property-valuation agent: market value (F15) and agreement / sale-deed value (F16)."""

from __future__ import annotations

import re

from cmc.agents.base import label_re, labelled_fact, missing, parse_amount
from cmc.models import Document, Fact

MARKET_RE = label_re("Fair market value (as on date of inspection)")
# HL reports state the sale-agreement cost; LAP reports state the registered sale-deed value.
AGREEMENT_RE = re.compile(
    r"^(?:Agreement\s+value\s*/\s*cost\s+as\s+per\s+sale\s+agreement"
    r"|Value\s+as\s+per\s+registered\s+sale\s+deed)\s*:\s*(?P<value>.+?)\s*$",
    re.IGNORECASE,
)
SECURED_PRODUCTS = {"HL", "LAP"}


def extract(doc: Document | None, product: str | None = None) -> dict[str, Fact]:
    """Extract F15/F16.

    Unsecured products (PL) need no property: with no report, no property facts are produced.
    For HL/LAP (or an unknown product) a missing report gives MISSING facts.
    """
    if doc is None:
        if product is not None and product not in SECURED_PRODUCTS:
            return {}
        return {"F15": missing("F15"), "F16": missing("F16")}
    facts = [
        labelled_fact("F15", doc, MARKET_RE, parse_amount),
        labelled_fact("F16", doc, AGREEMENT_RE, parse_amount),
    ]
    return {f.id: f for f in facts}
