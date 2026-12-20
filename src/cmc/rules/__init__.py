"""Deterministic Decimal rules engine. The LLM never computes EMI, FOIR, LTV or eligibility."""

from cmc.rules.engine import (
    RULE_IDS,
    EvalFlags,
    EvalResult,
    Policy,
    PolicyError,
    emi,
    evaluate,
    load_policy,
    pv_of_payment,
)

__all__ = [
    "RULE_IDS",
    "EvalFlags",
    "EvalResult",
    "Policy",
    "PolicyError",
    "emi",
    "evaluate",
    "load_policy",
    "pv_of_payment",
]
