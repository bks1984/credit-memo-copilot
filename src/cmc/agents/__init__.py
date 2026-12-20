"""Specialist extraction agents.

Each agent is a deterministic parser over raw document pages that returns cited
:class:`cmc.models.Fact` objects. No LLM is involved and no ground truth is read.

- application: F01-F07 (identity, product, amount, tenure, rate, employment)
- bank_statement: F08 average salary credit (salaried only), F09 NACH/ECS returns
- itr: F10 gross total income, F11 tax paid
- bureau: F12 score, F13 existing EMI total, F14 max DPD
- property: F15 market value, F16 agreement / sale-deed value (HL / LAP)
- identity: cross-document name / DOB check -> CONFLICT facts

Use :func:`extract_case` for a case directory or :func:`extract_documents` for in-memory docs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cmc.agents import application, bank_statement, bureau, identity, itr
from cmc.agents import property as property_agent
from cmc.agents.loader import CaseDocuments, load_case
from cmc.models import Document, Fact, FactStatus

ALWAYS_REQUIRED = ("app", "bank", "bureau", "itr")


@dataclass(frozen=True)
class ExtractionResult:
    case_id: str
    facts: dict[str, Fact]  # fact id -> Fact, sorted by id
    documents: dict[str, Document]  # doc_id -> Document (for citation resolution)
    missing_docs: list[str]  # required document kinds that are absent, e.g. ["itr"]

    def fact_value(self, fid: str) -> object:
        fact = self.facts.get(fid)
        return fact.value if fact is not None else None


def _ok_value(facts: dict[str, Fact], fid: str) -> str | None:
    fact = facts.get(fid)
    if fact is None or fact.status is not FactStatus.OK:
        return None
    return str(fact.value)


def extract_documents(case: CaseDocuments) -> ExtractionResult:
    app, bank, itr_doc, bur, prop = (case.get(k) for k in ("app", "bank", "itr", "bureau", "prop"))
    facts: dict[str, Fact] = {}
    facts.update(application.extract(app))
    product = _ok_value(facts, "F03")
    employment = _ok_value(facts, "F07")
    facts.update(bank_statement.extract(bank, employment))
    facts.update(itr.extract(itr_doc))
    facts.update(bureau.extract(bur))
    facts.update(property_agent.extract(prop, product))
    facts = identity.reconcile(facts, bur, itr_doc)

    required = list(ALWAYS_REQUIRED)
    if product is None or product in property_agent.SECURED_PRODUCTS:
        required.append("prop")
    missing_docs = [k for k in case.absent if k in required]
    return ExtractionResult(
        case_id=case.case_id,
        facts=dict(sorted(facts.items())),
        documents={d.doc_id: d for d in case.docs.values()},
        missing_docs=missing_docs,
    )


def extract_case(case_dir: str | Path) -> ExtractionResult:
    """Load a case directory's raw documents and run every extraction agent."""
    return extract_documents(load_case(case_dir))


__all__ = ["ExtractionResult", "extract_case", "extract_documents"]
