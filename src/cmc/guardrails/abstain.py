"""Abstain / REFER guardrail (RAAI: mandatory human review in defined cases).

The copilot must not recommend approve or decline when the file is incomplete, contradictory
or tampered with. The authoritative logic lives in the rules engine
(:func:`cmc.rules.engine.evaluate` puts integrity flags first and forces ``REFER``); this
module wraps it so callers that only need the yes/no answer get *exactly* the engine's
answer, and adds helpers to build :class:`~cmc.rules.engine.EvalFlags` from guardrail
outputs and to apply the override to any recommendation (e.g. one proposed by an LLM).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from cmc.guardrails.injection import InjectionFinding
from cmc.models import Fact, FactStatus, Recommendation
from cmc.rules.engine import EvalFlags, Policy, evaluate

# Engine risk-flag prefixes that mean "the numbers cannot be trusted; a human must review".
INTEGRITY_PREFIXES = (
    "MISSING_DOC:",
    "MISSING_FACT:",
    "CONFLICT:",
    "PROMPT_INJECTION_DETECTED",
    "INSUFFICIENT_DATA:",
    "UNSUPPORTED_PRODUCT:",
)


@dataclass(frozen=True)
class AbstainDecision:
    refer: bool
    reasons: tuple[str, ...]


def build_flags(
    injection_findings: Iterable[InjectionFinding] = (),
    missing_docs: Iterable[str] = (),
    conflicts: Iterable[str] = (),
) -> EvalFlags:
    """EvalFlags from guardrail / intake outputs (any injection finding sets the flag)."""
    return EvalFlags(
        injection_detected=any(True for _ in injection_findings),
        missing_docs=tuple(dict.fromkeys(missing_docs)),
        conflicts=tuple(dict.fromkeys(conflicts)),
    )


def is_integrity_flag(flag: str) -> bool:
    return flag.startswith(INTEGRITY_PREFIXES)


def should_refer(
    facts: Iterable[Fact] | Mapping[str, Fact],
    flags: EvalFlags | None = None,
    policy: Policy | None = None,
) -> AbstainDecision:
    """REFER (abstain) when any fact is MISSING/CONFLICT, a document is missing, a rule
    lacks inputs or prompt injection was detected. Consistent with the engine by design:
    it runs the engine and reads its integrity flags."""
    fact_list = list(facts.values() if isinstance(facts, Mapping) else facts)
    result = evaluate(fact_list, policy, flags)
    reasons = tuple(f for f in result.risk_flags if is_integrity_flag(f))
    # Belt and braces: never let a MISSING/CONFLICT fact through even if the engine did not
    # name it (e.g. a fact it does not require). De-duplicated by fact name.
    named = {r.split(":", 1)[1] for r in reasons if ":" in r}
    extra: list[str] = []
    for f in fact_list:
        if f.status is FactStatus.OK or f.name in named:
            continue
        named.add(f.name)
        kind = "MISSING_FACT" if f.status is FactStatus.MISSING else "CONFLICT"
        extra.append(f"{kind}:{f.name}")
    reasons = reasons + tuple(extra)
    return AbstainDecision(bool(reasons), reasons)


def apply(recommendation: Recommendation, decision: AbstainDecision) -> Recommendation:
    """Force REFER when the abstain decision says so; otherwise keep ``recommendation``."""
    return Recommendation.REFER if decision.refer else recommendation


__all__ = [
    "INTEGRITY_PREFIXES",
    "AbstainDecision",
    "apply",
    "build_flags",
    "is_integrity_flag",
    "should_refer",
]
