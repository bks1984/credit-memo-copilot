"""Kill-switch (RBI MRM: override / suspension / kill-switch; RAAI: revert a loan category to
the conventional process if the AI needs excessive correction).

* ``CMC_AI_DISABLED`` in {"1", "true", "yes"} (case-insensitive) disables all AI drafting.
* ``CMC_AI_DISABLED_PRODUCTS`` = comma-separated products (e.g. ``"PL,LAP"``) disables AI for
  those loan categories only (per-category rollback).

When disabled, the orchestrator must not call any AI component and returns
:func:`manual_checklist` for the officer instead of an AI memo. Any other value (including
unset, "0", "false" or a typo such as "ture") leaves AI enabled, so operators should record
the effective switch state in the audit log and verify it after every change.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping

from cmc.models import Fact, FactStatus, encode_value

ENV_FLAG = "CMC_AI_DISABLED"
ENV_PRODUCTS = "CMC_AI_DISABLED_PRODUCTS"
_TRUE = {"1", "true", "yes"}


def ai_disabled(product: str | None = None, env: Mapping[str, str] | None = None) -> bool:
    """True when AI is switched off globally, or for ``product`` (HL / LAP / PL)."""
    env = os.environ if env is None else env
    if env.get(ENV_FLAG, "").strip().lower() in _TRUE:
        return True
    if product:
        disabled = {p.strip().upper() for p in env.get(ENV_PRODUCTS, "").split(",") if p.strip()}
        return product.strip().upper() in disabled
    return False


_CHECKS = (
    "Verify applicant identity and KYC against the application and bureau report.",
    "Compute net monthly income from salary credits (salaried) or ITR (self-employed).",
    "Compute proposed EMI, FOIR and LTV using the current policy calculator.",
    "Check bureau score, DPD history and EMI bounces against policy thresholds.",
    "Confirm property valuation and lower-of market / agreement value (HL / LAP).",
    "Record deviations, mitigants and your decision with reasons.",
)


def _fmt(fact: Fact) -> str:
    if fact.status is FactStatus.MISSING:
        return "MISSING - obtain document"
    value = encode_value(fact.value)["value"]
    unit = f" {fact.unit}" if fact.unit else ""
    flag = " (CONFLICT - reconcile sources)" if fact.status is FactStatus.CONFLICT else ""
    return f"{value}{unit}{flag}"


def manual_checklist(facts: Iterable[Fact] | Mapping[str, Fact], case_id: str | None = None) -> str:
    """Plain-text checklist for the manual (non-AI) process. Lists extracted facts with their
    source pages so the officer can verify them, but contains no AI narrative or
    recommendation."""
    fact_list = list(facts.values() if isinstance(facts, Mapping) else facts)
    lines = [
        f"MANUAL UNDERWRITING CHECKLIST{f' - {case_id}' if case_id else ''}",
        "AI drafting is disabled (kill-switch). No AI recommendation has been produced.",
        "",
        "Extracted facts to verify against source pages:",
    ]
    for f in fact_list:
        src = "; ".join(f"{c.doc_id} p.{c.page}" for c in f.citations) or "no source"
        lines.append(f"- [ ] {f.id} {f.name}: {_fmt(f)} [{src}]")
    lines += ["", "Officer checks:"]
    lines += [f"- [ ] {c}" for c in _CHECKS]
    lines += ["", "Decision: pending credit officer"]
    return "\n".join(lines)


__all__ = ["ENV_FLAG", "ENV_PRODUCTS", "ai_disabled", "manual_checklist"]
