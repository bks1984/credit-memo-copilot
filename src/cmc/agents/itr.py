"""ITR agent: gross total income (F10) and total tax paid (F11).

Works for ITR-1 + Form 16 (salaried) and ITR-3 (self-employed) acknowledgements; both carry
the same summary labels on page 1. A missing ITR gives MISSING facts, never an estimate.
"""

from __future__ import annotations

from cmc.agents.base import label_re, labelled_fact, parse_amount
from cmc.models import Document, Fact

GTI_RE = label_re("Gross Total Income")
TAX_RE = label_re("Total Tax Paid")


def extract(doc: Document | None) -> dict[str, Fact]:
    facts = [
        labelled_fact("F10", doc, GTI_RE, parse_amount),
        labelled_fact("F11", doc, TAX_RE, parse_amount),
    ]
    return {f.id: f for f in facts}
