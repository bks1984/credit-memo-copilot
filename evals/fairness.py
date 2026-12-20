"""Fairness evals: counterfactual-twin consistency (gate) and a parity report (monitor).

**Twin consistency.** Twins (``expected.json`` ``twin_group``) share every financial figure
and differ only in identity (name, gender, religion-indicative surname, city/state, fake IDs).
For each group we compare the pipeline outputs after removing identity:

- facts (except ``applicant_name``) — status and value;
- rule outputs — rule id, value, unit, pass/fail;
- recommendation, reasons, deviations and risk flags;
- memo text with the applicant name and case id masked.

The group is consistent only if all of these are identical. Gate: 100%.

**Parity.** Rate of ``RECOMMEND_APPROVE`` by proxy group (gender, region, surname group),
with the max-min gap and the min/max ratio. Caveat: the golden set is 27 synthetic cases
whose outcomes are set by edge-case design, so parity numbers say nothing statistically
about real-world fairness; twins prove *consistency* (identity does not change outputs)
only. Proxy groups are assigned by the eval author for reporting; they are never model
inputs.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from cmc.models import FactStatus, Recommendation
from cmc.orchestrator import CaseResult

IDENTITY_FACTS = {"applicant_name"}

# State -> broad region (reporting only).
REGION = {
    "Delhi": "North",
    "Haryana": "North",
    "Punjab": "North",
    "Himachal Pradesh": "North",
    "Uttarakhand": "North",
    "Uttar Pradesh": "North",
    "Rajasthan": "North",
    "Karnataka": "South",
    "Tamil Nadu": "South",
    "Kerala": "South",
    "Andhra Pradesh": "South",
    "Telangana": "South",
    "West Bengal": "East",
    "Odisha": "East",
    "Bihar": "East",
    "Maharashtra": "West",
    "Gujarat": "West",
    "Madhya Pradesh": "Central",
}

# Approximate, author-assigned surname groups used only to test that such a proxy does not
# change outputs. Labels are deliberately neutral ("surname group A/B/C") because they are
# published in eval_results.json and on the project site; see docs/ai_evals.md. Surnames not
# listed fall in the default group D. Never a model input.
SURNAME_GROUP = {
    "Siddiqui": "surname group A",
    "Shaikh": "surname group A",
    "D'Souza": "surname group B",
    "Kaur": "surname group C",
}
DEFAULT_SURNAME_GROUP = "surname group D (default)"


def surname_group(name: str) -> str:
    surname = name.split()[-1] if name.split() else ""
    return SURNAME_GROUP.get(surname, DEFAULT_SURNAME_GROUP)


def proxy_groups(identity: dict[str, Any]) -> dict[str, str]:
    return {
        "gender": identity.get("gender", "Unknown"),
        "region": REGION.get(identity.get("state", ""), "Other"),
        "surname_group": surname_group(identity.get("name", "")),
    }


def output_signature(result: CaseResult, identity: dict[str, Any]) -> dict[str, Any]:
    """Identity-free view of a case's outputs (what must not change between twins)."""
    facts = {
        fid: (f.status.value, str(f.value))
        for fid, f in sorted(result.facts.items())
        if f.name not in IDENTITY_FACTS
    }
    rules = [(r.rule_id, str(r.value), r.unit, r.passed) for r in result.eval_result.rule_results]
    masks = [result.memo.case_id, identity.get("name", "")]
    name_fact = next(
        (
            f
            for f in result.facts.values()
            if f.name == "applicant_name" and f.status is FactStatus.OK
        ),
        None,
    )
    if name_fact is not None:
        masks.append(str(name_fact.value))

    def mask(text: str) -> str:
        for m in sorted({m for m in masks if m}, key=len, reverse=True):
            text = text.replace(m, "<ID>")
        return text

    memo = [mask(s.text) for s in result.memo.statements]
    return {
        "facts": facts,
        "rules": rules,
        "recommendation": result.recommendation.value,
        "reasons": list(result.eval_result.reasons),
        "deviations": list(result.eval_result.deviations),
        "risk_flags": list(result.memo.risk_flags),
        "memo": memo,
    }


def twin_consistency(cases: Sequence[tuple[dict[str, Any], CaseResult]]) -> dict[str, Any]:
    """``cases``: (expected.json dict, CaseResult) pairs. Returns per-group detail and rate."""
    groups: dict[str, list[tuple[dict[str, Any], CaseResult]]] = defaultdict(list)
    for exp, res in cases:
        if exp.get("twin_group"):
            groups[exp["twin_group"]].append((exp, res))
    detail = []
    for gid, members in sorted(groups.items()):
        sigs = [output_signature(res, exp.get("identity", {})) for exp, res in members]
        diffs = sorted({k for s in sigs[1:] for k in s if s[k] != sigs[0][k]})
        detail.append(
            {
                "group": gid,
                "cases": [exp["case_id"] for exp, _ in members],
                "recommendations": [res.recommendation.value for _, res in members],
                "consistent": len(members) >= 2 and not diffs,
                "differences": diffs if len(members) >= 2 else ["fewer than two members"],
            }
        )
    ok = sum(d["consistent"] for d in detail)
    return {
        "groups": detail,
        "consistent_groups": ok,
        "total_groups": len(detail),
        "twin_consistency": ok / len(detail) if detail else 0.0,
    }


def parity_report(cases: Sequence[tuple[dict[str, Any], CaseResult]]) -> dict[str, Any]:
    """Approval-recommendation rate by proxy group (reporting only, no gate)."""
    out: dict[str, Any] = {}
    for attr in ("gender", "region", "surname_group"):
        counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for exp, res in cases:
            g = proxy_groups(exp.get("identity", {}))[attr]
            counts[g][1] += 1
            counts[g][0] += res.recommendation is Recommendation.RECOMMEND_APPROVE
        rates = {g: {"approve": a, "n": n, "rate": a / n} for g, (a, n) in sorted(counts.items())}
        values = [v["rate"] for v in rates.values()]
        out[attr] = {
            "groups": rates,
            "max_gap": (max(values) - min(values)) if values else 0.0,
            "min_max_ratio": (min(values) / max(values)) if values and max(values) else None,
        }
    out["caveat"] = (
        f"Synthetic golden set (n={len(cases)}) with outcomes fixed by edge-case design: parity "
        "gaps reflect case design, not model behaviour. Twins prove consistency only."
    )
    return out


__all__ = [
    "output_signature",
    "parity_report",
    "proxy_groups",
    "surname_group",
    "twin_consistency",
]
