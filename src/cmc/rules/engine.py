"""Deterministic credit rules engine (Decimal only, never float, never the LLM).

``evaluate(facts, policy, flags)`` turns extracted :class:`~cmc.models.Fact` objects into
:class:`~cmc.models.RuleResult` objects (EMI, FOIR, LTV, eligible amount, deviation checks),
a list of deviations / risk flags and a *recommendation* with reasons. The credit officer
decides; this module only recommends.

Inputs come only from Facts (looked up by ``Fact.name``) plus :class:`EvalFlags`
(prompt injection detected, missing documents, conflicting facts). Facts that are absent,
``MISSING``, ``CONFLICT`` or implausible (outside ``plausibility`` bounds in the policy) are
never used in arithmetic: the affected rule abstains (value ``None``, ``passed`` ``None``,
note starting ``"abstain:"``) and the recommendation becomes ``REFER``. Each rule runs inside
its own guard, so a Decimal error (overflow, invalid operation, division by zero) on hostile
or corrupt input also becomes an abstention: ``evaluate`` does not raise on loan-file data.

This is an independent implementation of ``config/policy.yaml``; it deliberately shares no
code with the synthetic generator so the golden dataset acts as a genuine oracle.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

import yaml

from cmc.models import Fact, FactStatus, Recommendation, RuleResult, Value

DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[3] / "config" / "policy.yaml"

RULE_IDS = (
    "R_NET_INCOME",
    "R_EMI",
    "R_FOIR_CAP",
    "R_FOIR",
    "R_LTV_CAP",
    "R_LTV",
    "R_ELIGIBLE",
    "R_INCOME_MISMATCH",
    "R_BUREAU_SCORE",
    "R_DPD",
    "R_BOUNCES",
)

SALARIED = "SALARIED"
SELF_EMPLOYED = "SELF_EMPLOYED"
SE_NET_OF_TAX = "net_of_tax"
SE_GROSS = "gross"

# Canonical fact names (as produced by the extraction agents) -> source document type.
FACT_DOC: dict[str, str] = {
    "applicant_name": "app",
    "applicant_dob": "app",
    "product": "app",
    "requested_amount": "app",
    "tenure_months": "app",
    "interest_rate_pa": "app",
    "employment_type": "app",
    "avg_monthly_salary_credit": "bank",
    "emi_bounce_count_6m": "bank",
    "itr_gross_total_income": "itr",
    "itr_tax_paid": "itr",
    "bureau_score": "bureau",
    "existing_emi_total": "bureau",
    "max_dpd_12m": "bureau",
    "property_market_value": "prop",
    "property_agreement_value": "prop",
}
_FACT_ORDER = {name: i for i, name in enumerate(FACT_DOC)}

NOTE_SALARIED_INCOME = "bank salary avg"
NOTE_SE_NET_INCOME = "(ITR GTI - tax paid) / 12"
NOTE_SE_GROSS_INCOME = "ITR GTI / 12"
NOTE_LTV_BASIS = "value basis: lower of market and agreement value"
_APPROVE_REASON = "no deviations; FOIR and LTV within caps"
_INTERNAL_PREC = 40
_MAX_INT_FACT = Decimal(10) ** 15  # counts/scores/tenures beyond this are corrupt input


class PolicyError(ValueError):
    """Raised when the policy file is malformed (e.g. a float threshold)."""


# --------------------------------------------------------------------------- policy


def _dec(raw: Any, where: str) -> Decimal:
    if isinstance(raw, (bool, float)) or not isinstance(raw, (str, int)):
        raise PolicyError(f"{where}: expected a quoted decimal string, got {raw!r}")
    try:
        value = Decimal(str(raw))
    except InvalidOperation as exc:
        raise PolicyError(f"{where}: invalid decimal {raw!r}") from exc
    if not value.is_finite():
        raise PolicyError(f"{where}: must be finite, got {raw!r}")
    return value


def _int(raw: Any, where: str) -> int:
    value = _dec(raw, where)
    if value != value.to_integral_value():
        raise PolicyError(f"{where}: expected an integer, got {raw!r}")
    return int(value)


@dataclass(frozen=True)
class FoirRule:
    income_threshold: Decimal | None  # None = flat cap
    cap_at_or_below: Decimal
    cap_above: Decimal


@dataclass(frozen=True)
class Policy:
    """Typed, Decimal-only view of ``config/policy.yaml``."""

    version: str
    q_money: Decimal
    q_emi: Decimal
    q_ratio: Decimal
    q_eligible: Decimal
    self_employed_basis: str  # "net_of_tax" | "gross"
    foir: Mapping[str, FoirRule]
    # product -> ((max_loan | None, cap), ...) ordered slabs; None = unsecured (no LTV)
    ltv: Mapping[str, tuple[tuple[Decimal | None, Decimal], ...] | None]
    product_max: Mapping[str, Decimal]
    min_score: int
    decline_below: int
    score_min: int
    score_max: int
    no_history_scores: frozenset[int]
    dpd_threshold: int
    bounce_deviation_count: int
    tenure_bounds: Mapping[str, tuple[int, int]]
    rate_bounds: tuple[Decimal, Decimal]
    income_mismatch_threshold: Decimal
    decline_relative_breach: Decimal

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Policy:
        try:
            return cls._from_dict(data)
        except (KeyError, TypeError, AttributeError) as exc:
            raise PolicyError(f"malformed policy: missing or invalid {exc!r}") from exc

    @classmethod
    def _from_dict(cls, data: Mapping[str, Any]) -> Policy:
        rnd = data["rounding"]
        foir: dict[str, FoirRule] = {}
        for product, spec in data["foir"].items():
            if not isinstance(spec, Mapping):
                continue  # descriptive keys such as "formula"
            where = f"foir.{product}"
            if "cap" in spec:
                cap = _dec(spec["cap"], f"{where}.cap")
                foir[product] = FoirRule(None, cap, cap)
            else:
                foir[product] = FoirRule(
                    _dec(spec["income_threshold"], f"{where}.income_threshold"),
                    _dec(spec["cap_at_or_below"], f"{where}.cap_at_or_below"),
                    _dec(spec["cap_above"], f"{where}.cap_above"),
                )
        ltv: dict[str, tuple[tuple[Decimal | None, Decimal], ...] | None] = {}
        for product, spec in data["ltv"].items():
            where = f"ltv.{product}"
            if spec is None:
                ltv[product] = None
            elif not isinstance(spec, Mapping):
                continue  # descriptive keys such as "property_value_basis"
            elif "cap" in spec:
                ltv[product] = ((None, _dec(spec["cap"], f"{where}.cap")),)
            else:
                slabs: list[tuple[Decimal | None, Decimal]] = []
                for i, slab in enumerate(spec["slabs"]):
                    mx = slab["max_loan"]
                    slabs.append(
                        (
                            None if mx is None else _dec(mx, f"{where}.slabs[{i}].max_loan"),
                            _dec(slab["cap"], f"{where}.slabs[{i}].cap"),
                        )
                    )
                if not slabs or slabs[-1][0] is not None:
                    raise PolicyError(f"{where}: last slab must have max_loan: null")
                ltv[product] = tuple(slabs)
        se_basis = data["income"]["self_employed_basis"]
        if se_basis not in (SE_NET_OF_TAX, SE_GROSS):
            raise PolicyError(
                f"income.self_employed_basis must be {SE_NET_OF_TAX!r} or {SE_GROSS!r}, "
                f"got {se_basis!r}"
            )
        bureau, bank, plaus = data["bureau"], data["bank"], data["plausibility"]
        tenure_bounds = {
            p: (_int(b["min"], f"plausibility.tenure_months.{p}.min"),
                _int(b["max"], f"plausibility.tenure_months.{p}.max"))
            for p, b in plaus["tenure_months"].items()
        }  # fmt: skip
        policy = cls(
            version=str(data["version"]),
            q_money=_dec(rnd["money"], "rounding.money"),
            q_emi=_dec(rnd["emi"], "rounding.emi"),
            q_ratio=_dec(rnd["ratio"], "rounding.ratio"),
            q_eligible=_dec(rnd["eligible_amount"], "rounding.eligible_amount"),
            self_employed_basis=se_basis,
            foir=foir,
            ltv=ltv,
            product_max={
                p: _dec(v, f"product_max_amount.{p}") for p, v in data["product_max_amount"].items()
            },
            min_score=_int(bureau["min_score"], "bureau.min_score"),
            decline_below=_int(bureau["decline_below"], "bureau.decline_below"),
            score_min=_int(bureau["score_range"]["min"], "bureau.score_range.min"),
            score_max=_int(bureau["score_range"]["max"], "bureau.score_range.max"),
            no_history_scores=frozenset(
                _int(s, "bureau.no_history_scores") for s in bureau["no_history_scores"]
            ),
            dpd_threshold=_int(bureau["dpd_threshold"], "bureau.dpd_threshold"),
            bounce_deviation_count=_int(
                bank["bounce_deviation_count"], "bank.bounce_deviation_count"
            ),
            tenure_bounds=tenure_bounds,
            rate_bounds=(
                _dec(plaus["rate_pa"]["min"], "plausibility.rate_pa.min"),
                _dec(plaus["rate_pa"]["max"], "plausibility.rate_pa.max"),
            ),
            income_mismatch_threshold=_dec(
                data["income_mismatch"]["threshold"], "income_mismatch.threshold"
            ),
            decline_relative_breach=_dec(
                data["recommendation"]["decline_relative_breach"],
                "recommendation.decline_relative_breach",
            ),
        )
        if not policy.version.strip():
            raise PolicyError("policy version must be non-empty")
        return policy

    def products(self) -> set[str]:
        return set(self.foir) & set(self.ltv) & set(self.product_max)

    def foir_cap(self, product: str, income: Decimal | None) -> Decimal | None:
        rule = self.foir[product]
        if rule.income_threshold is None:
            return rule.cap_at_or_below
        if income is None:
            return None
        return rule.cap_at_or_below if income <= rule.income_threshold else rule.cap_above

    def is_secured(self, product: str) -> bool:
        return self.ltv[product] is not None

    def ltv_cap(self, product: str, amount: Decimal | None) -> Decimal | None:
        slabs = self.ltv[product]
        if slabs is None:
            return None
        if len(slabs) == 1:
            return slabs[0][1]
        if amount is None:
            return None
        for max_loan, cap in slabs:
            if max_loan is None or amount <= max_loan:
                return cap
        return None  # unreachable: the last slab is open-ended (validated)

    def decline_pct_text(self) -> str:
        """``decline_relative_breach`` as a percentage string, e.g. "10"."""
        return format((self.decline_relative_breach * 100).normalize(), "f")


def load_policy(path: str | Path | None = None) -> Policy:
    """Load ``config/policy.yaml`` (or ``path``) into a Decimal-only :class:`Policy`."""
    with open(path or DEFAULT_POLICY_PATH, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, Mapping):
        raise PolicyError("policy file must be a mapping")
    return Policy.from_dict(data)


# --------------------------------------------------------------------------- maths


def _q(value: Decimal, quantum: Decimal, rounding: str = ROUND_HALF_UP) -> Decimal:
    return value.quantize(quantum, rounding=rounding)


def emi(principal: Decimal, annual_rate_pct: Decimal, months: int, quantum: Decimal) -> Decimal:
    """Amortised EMI = P*r*(1+r)^n / ((1+r)^n - 1), r = annual%/12/100; P/n when r = 0."""
    with localcontext() as ctx:
        ctx.prec = _INTERNAL_PREC
        r = annual_rate_pct / Decimal(1200)
        if r == 0:
            raw = principal / Decimal(months)
        else:
            growth = (Decimal(1) + r) ** months
            raw = principal * r * growth / (growth - Decimal(1))
        return _q(raw, quantum)


def pv_of_payment(payment: Decimal, annual_rate_pct: Decimal, months: int) -> Decimal:
    """Loan principal serviceable by ``payment`` per month (unrounded, never negative)."""
    if payment <= 0:
        return Decimal(0)
    with localcontext() as ctx:
        ctx.prec = _INTERNAL_PREC
        r = annual_rate_pct / Decimal(1200)
        if r == 0:
            return payment * Decimal(months)
        growth = (Decimal(1) + r) ** months
        return payment * (growth - Decimal(1)) / (r * growth)


# --------------------------------------------------------------------------- inputs/outputs


@dataclass(frozen=True)
class EvalFlags:
    """Signals from outside the facts (guardrails / document intake)."""

    injection_detected: bool = False
    missing_docs: tuple[str, ...] = ()  # document types, e.g. ("itr",)
    conflicts: tuple[str, ...] = ()  # fact names in conflict


@dataclass(frozen=True)
class EvalResult:
    policy_version: str
    rule_results: tuple[RuleResult, ...]
    deviations: tuple[str, ...]
    risk_flags: tuple[str, ...]
    recommendation: Recommendation
    reasons: tuple[str, ...]

    def rule(self, rule_id: str) -> RuleResult:
        for result in self.rule_results:
            if result.rule_id == rule_id:
                return result
        raise KeyError(rule_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "rule_outputs": [r.to_dict() for r in self.rule_results],
            "deviations": list(self.deviations),
            "risk_flags": list(self.risk_flags),
            "recommendation": self.recommendation.value,
            "reasons": list(self.reasons),
        }


class _Facts:
    """Name-indexed view of the facts; only ``OK`` facts with a value are usable."""

    def __init__(self, facts: Mapping[str, Fact] | Iterable[Fact]) -> None:
        items = facts.values() if isinstance(facts, Mapping) else facts
        self.by_name: dict[str, Fact] = {}
        self.implausible: set[str] = set()
        for fact in items:
            if not isinstance(fact, Fact):
                raise TypeError(f"expected Fact, got {type(fact).__name__}")
            if fact.name in self.by_name:
                raise ValueError(f"duplicate fact name: {fact.name}")
            self.by_name[fact.name] = fact

    def usable(self, name: str) -> Fact | None:
        fact = self.by_name.get(name)
        if (
            fact is None
            or fact.status is not FactStatus.OK
            or fact.value is None
            or name in self.implausible
        ):
            return None
        return fact

    def dec(self, name: str) -> tuple[Decimal | None, str | None]:
        fact = self.usable(name)
        if fact is None:
            return None, None
        v = fact.value
        if isinstance(v, bool) or not isinstance(v, (Decimal, int)):
            return None, None
        return Decimal(v), fact.id

    def integer(self, name: str) -> tuple[int | None, str | None]:
        """Whole-number fact; non-integers and absurd magnitudes are unusable (None)."""
        value, fid = self.dec(name)
        if value is None or abs(value) >= _MAX_INT_FACT or value != value.to_integral_value():
            return None, None
        return int(value), fid

    def text(self, name: str) -> tuple[str | None, str | None]:
        fact = self.usable(name)
        if fact is None or not isinstance(fact.value, str):
            return None, None
        return fact.value.strip().upper(), fact.id

    def is_missing(self, name: str) -> bool:
        fact = self.by_name.get(name)
        return fact is None or fact.status is FactStatus.MISSING


def _ids(*ids: str | None) -> list[str]:
    return [i for i in ids if i]


def _dedupe(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _required_facts(product: str | None, employment: str | None, secured: bool) -> list[str]:
    names = [
        "product",
        "requested_amount",
        "tenure_months",
        "interest_rate_pa",
        "employment_type",
        "emi_bounce_count_6m",
        "itr_gross_total_income",
        "itr_tax_paid",
        "bureau_score",
        "existing_emi_total",
        "max_dpd_12m",
    ]
    if employment != SELF_EMPLOYED:
        names.append("avg_monthly_salary_credit")
    if product is None or secured:
        names += ["property_market_value", "property_agreement_value"]
    return sorted(names, key=_FACT_ORDER.__getitem__)


# --------------------------------------------------------------------------- engine


@dataclass(frozen=True)
class _RuleSpec:
    rule_id: str
    name: str
    unit: str


_SPECS = {
    s.rule_id: s
    for s in (
        _RuleSpec("R_NET_INCOME", "net_monthly_income", "INR"),
        _RuleSpec("R_EMI", "proposed_emi", "INR"),
        _RuleSpec("R_FOIR_CAP", "foir_cap", "ratio"),
        _RuleSpec("R_FOIR", "foir", "ratio"),
        _RuleSpec("R_LTV_CAP", "ltv_cap", "ratio"),
        _RuleSpec("R_LTV", "ltv", "ratio"),
        _RuleSpec("R_ELIGIBLE", "eligible_amount", "INR"),
        _RuleSpec("R_INCOME_MISMATCH", "income_mismatch", "ratio"),
        _RuleSpec("R_BUREAU_SCORE", "bureau_score_check", "score"),
        _RuleSpec("R_DPD", "max_dpd_12m_check", "days"),
        _RuleSpec("R_BOUNCES", "emi_bounce_check", "count"),
    )
}


class _Run:
    """One evaluation. Each ``r_*`` method computes first and records exactly one result."""

    def __init__(self, fx: _Facts, policy: Policy) -> None:
        self.fx, self.policy, self.ver = fx, policy, policy.version
        self.results: list[RuleResult] = []
        self.deviations: list[str] = []
        self.integrity: list[str] = []
        self.abstained: list[str] = []
        # shared intermediate values (None = unavailable)
        self.product, self.product_id = fx.text("product")
        self.employment, _ = fx.text("employment_type")
        self.supported = self.product is not None and self.product in policy.products()
        self.secured = self.supported and policy.is_secured(self.product)  # type: ignore[arg-type]
        self.income: Decimal | None = None
        self.inc_ids: list[str] = []
        self.amount, self.amount_id = fx.dec("requested_amount")
        self.tenure: int | None = None
        self.tenure_id: str | None = None
        self.rate: Decimal | None = None
        self.rate_id: str | None = None
        self.loan_ids: list[str] = []
        self.p_emi: Decimal | None = None
        self.fcap: Decimal | None = None
        self.existing: Decimal | None = None
        self.foir_ids: list[str] = []
        self.foir: Decimal | None = None
        self.lcap: Decimal | None = None
        self.prop_value: Decimal | None = None
        self.prop_ids: list[str] = []
        self.ltv: Decimal | None = None
        self.score: int | None = None
        self.score_usable = False
        self._check_plausibility()

    # ---- recording helpers
    def add(
        self,
        rule_id: str,
        value: Value,
        ids: Iterable[str],
        passed: bool | None = None,
        note: str = "",
    ) -> None:
        spec = _SPECS[rule_id]
        self.results.append(
            RuleResult(rule_id, self.ver, spec.name, value, spec.unit, tuple(ids), passed, note)
        )

    def abstain(
        self, rule_id: str, reason: str, ids: Iterable[str] = (), flag: bool = True
    ) -> None:
        """Record a rule that could not be computed (value None) and, if ``flag``, REFER."""
        self.add(rule_id, None, list(ids), None, f"abstain: {reason}")
        if flag:
            self.abstained.append(f"INSUFFICIENT_DATA:{_SPECS[rule_id].name}")

    def not_applicable(self, rule_id: str, note: str, ids: Iterable[str] = ()) -> None:
        self.add(rule_id, None, list(ids), None, note)

    # ---- plausibility (extraction sanity) checks, before any arithmetic
    def _check_plausibility(self) -> None:
        fx, pol = self.fx, self.policy
        tenure_fact = fx.usable("tenure_months")
        if tenure_fact is not None:
            tenure, tid = fx.integer("tenure_months")
            bounds = pol.tenure_bounds.get(self.product or "")
            if tenure is None or (bounds and not bounds[0] <= tenure <= bounds[1]):
                self._implausible("tenure_months")
            else:
                self.tenure, self.tenure_id = tenure, tid
        rate, rate_id = fx.dec("interest_rate_pa")
        if rate is not None:
            lo, hi = pol.rate_bounds
            if not lo <= rate <= hi:
                self._implausible("interest_rate_pa")
            else:
                self.rate, self.rate_id = rate, rate_id
        self.loan_ids = _ids(self.amount_id, self.tenure_id, self.rate_id)
        score_fact = fx.usable("bureau_score")
        if score_fact is not None:
            score, _ = fx.integer("bureau_score")
            if score is not None and score in pol.no_history_scores:
                self.score = score
                self.integrity.append("NO_CREDIT_HISTORY")
            elif score is None or not pol.score_min <= score <= pol.score_max:
                self._implausible("bureau_score")
            else:
                self.score, self.score_usable = score, True

    def _implausible(self, name: str) -> None:
        self.fx.implausible.add(name)
        self.integrity.append(f"IMPLAUSIBLE_VALUE:{name}")

    # ---- rules
    def r_net_income(self) -> None:
        fx, pol = self.fx, self.policy
        if self.employment == SALARIED:
            salary, sid = fx.dec("avg_monthly_salary_credit")
            if salary is None:
                return self.abstain("R_NET_INCOME", "avg_monthly_salary_credit unavailable")
            income, ids, note = _q(salary, pol.q_money), _ids(sid), NOTE_SALARIED_INCOME
        elif self.employment == SELF_EMPLOYED:
            gti, gid = fx.dec("itr_gross_total_income")
            if pol.self_employed_basis == SE_NET_OF_TAX:
                tax, tid = fx.dec("itr_tax_paid")
                if gti is None or tax is None:
                    return self.abstain("R_NET_INCOME", "ITR GTI or tax paid unavailable")
                income = _q((gti - tax) / Decimal(12), pol.q_money)
                ids, note = _ids(gid, tid), NOTE_SE_NET_INCOME
            else:
                if gti is None:
                    return self.abstain("R_NET_INCOME", "ITR GTI unavailable")
                income, ids, note = (
                    _q(gti / Decimal(12), pol.q_money),
                    _ids(gid),
                    NOTE_SE_GROSS_INCOME,
                )
        else:
            return self.abstain("R_NET_INCOME", "employment type unknown")
        if income <= 0:
            return self.abstain("R_NET_INCOME", "zero or negative income", ids)
        self.income, self.inc_ids = income, ids
        self.add("R_NET_INCOME", income, ids, None, note)

    def r_emi(self) -> None:
        amount, tenure, rate = self.amount, self.tenure, self.rate
        if amount is None or amount <= 0 or tenure is None or tenure <= 0 or rate is None:
            return self.abstain("R_EMI", "loan amount, tenure or rate unavailable", self.loan_ids)
        value = emi(amount, rate, tenure, self.policy.q_emi)
        self.p_emi = value
        self.add("R_EMI", value, self.loan_ids)

    def r_foir_cap(self) -> None:
        ids = _ids(self.product_id, *self.inc_ids)
        cap = self.policy.foir_cap(self.product, self.income) if self.supported else None  # type: ignore[arg-type]
        if cap is None:
            return self.abstain("R_FOIR_CAP", "product or income unavailable", ids)
        self.fcap = cap
        self.add("R_FOIR_CAP", cap, ids)

    def r_foir(self) -> None:
        existing, existing_id = self.fx.dec("existing_emi_total")
        self.foir_ids = _ids(existing_id, *self.inc_ids, *self.loan_ids)
        if existing is None or existing < 0 or self.income is None or self.p_emi is None:
            return self.abstain(
                "R_FOIR", "existing EMIs, income or proposed EMI unavailable", self.foir_ids
            )
        foir = _q((existing + self.p_emi) / self.income, self.policy.q_ratio)
        passed = None if self.fcap is None else foir <= self.fcap
        self.existing, self.foir = existing, foir
        self.add("R_FOIR", foir, self.foir_ids, passed)
        if passed is False:
            self.deviations.append("FOIR_ABOVE_CAP")

    def r_ltv_cap(self) -> None:
        if self.supported and not self.secured:
            return self.not_applicable(
                "R_LTV_CAP", f"{self.product}: not applicable", _ids(self.product_id)
            )
        ids = _ids(self.product_id, self.amount_id)
        cap = self.policy.ltv_cap(self.product, self.amount) if self.supported else None  # type: ignore[arg-type]
        if cap is None:
            return self.abstain("R_LTV_CAP", "product or loan amount unavailable", ids)
        self.lcap = cap
        self.add("R_LTV_CAP", cap, ids)

    def r_ltv(self) -> None:
        if self.supported and not self.secured:
            return self.not_applicable("R_LTV", f"{self.product}: not applicable")
        market, market_id = self.fx.dec("property_market_value")
        agreement, agreement_id = self.fx.dec("property_agreement_value")
        prop_ids = _ids(market_id, agreement_id)
        ids = _ids(self.amount_id, *prop_ids)
        if market is None or agreement is None or min(market, agreement) <= 0:
            return self.abstain("R_LTV", "property values unavailable", ids)
        if self.amount is None or self.amount <= 0:
            return self.abstain("R_LTV", "loan amount unavailable", ids)
        prop_value = min(market, agreement)
        ltv = _q(self.amount / prop_value, self.policy.q_ratio)
        passed = None if self.lcap is None else ltv <= self.lcap
        self.prop_value, self.prop_ids, self.ltv = prop_value, prop_ids, ltv
        self.add("R_LTV", ltv, ids, passed, NOTE_LTV_BASIS)
        if passed is False:
            self.deviations.append("LTV_ABOVE_CAP")

    def r_eligible(self) -> None:
        """min(FOIR-based, LTV-based, product max), rounded down; request above it deviates."""
        ids = [*self.foir_ids, *_ids(self.product_id), *self.prop_ids]
        ready = (
            self.supported
            and self.fcap is not None
            and self.income is not None
            and self.existing is not None
            and self.p_emi is not None  # implies amount, tenure and rate are usable
            and (not self.secured or (self.lcap is not None and self.prop_value is not None))
        )
        if not ready:
            return self.abstain("R_ELIGIBLE", "inputs for FOIR/LTV-based amount unavailable", ids)
        pol = self.policy
        foir_based = pv_of_payment(
            self.fcap * self.income - self.existing,  # type: ignore[operator]
            self.rate,  # type: ignore[arg-type]
            self.tenure,  # type: ignore[arg-type]
        )
        candidates = [foir_based, pol.product_max[self.product]]  # type: ignore[index]
        if self.secured:
            candidates.append(self.lcap * self.prop_value)  # type: ignore[operator]
        eligible = _q(min(candidates), pol.q_eligible, ROUND_DOWN)
        passed = self.amount <= eligible  # type: ignore[operator]
        self.add("R_ELIGIBLE", eligible, ids, passed)
        if not passed:
            self.deviations.append("AMOUNT_ABOVE_ELIGIBLE")

    def r_income_mismatch(self) -> None:
        rid = "R_INCOME_MISMATCH"
        if self.employment == SELF_EMPLOYED:
            return self.not_applicable(rid, "not applicable to self-employed")
        if self.employment != SALARIED:
            return self.abstain(rid, "employment type unknown", flag=False)  # flagged via income
        gti, gid = self.fx.dec("itr_gross_total_income")
        tax, tid = self.fx.dec("itr_tax_paid")
        if gti is None or tax is None:
            # surfaced as MISSING_DOC / CONFLICT, so no extra INSUFFICIENT_DATA flag
            missing = self.fx.is_missing("itr_gross_total_income") or self.fx.is_missing(
                "itr_tax_paid"
            )
            note = (
                "ITR missing: cannot compare" if missing else "ITR figures unusable: cannot compare"
            )
            return self.not_applicable(rid, note)
        if self.income is None or gti - tax <= 0:
            return self.abstain(rid, "bank or ITR net income unavailable or non-positive")
        itr_monthly = (gti - tax) / Decimal(12)
        mismatch = _q(abs(self.income - itr_monthly) / itr_monthly, self.policy.q_ratio)
        passed = mismatch <= self.policy.income_mismatch_threshold
        self.add(rid, mismatch, _ids(*self.inc_ids, gid, tid), passed)
        if not passed:
            self.deviations.append("INCOME_MISMATCH")

    def r_bureau_score(self) -> None:
        rid = "R_BUREAU_SCORE"
        score_id = self.fx.by_name["bureau_score"].id if "bureau_score" in self.fx.by_name else None
        if self.score is not None and not self.score_usable:
            return self.not_applicable(
                rid, "no credit history: score not usable, refer", _ids(score_id)
            )
        if "bureau_score" in self.fx.implausible:
            return self.abstain(rid, "bureau score outside plausible range", flag=False)
        if self.score is None:
            return self.abstain(rid, "bureau_score unavailable")
        passed = self.score >= self.policy.min_score
        self.add(rid, self.score, _ids(score_id), passed)
        if not passed:
            self.deviations.append("LOW_BUREAU_SCORE")

    def _count_check(self, rid: str, fact: str, limit: int, deviation: str) -> None:
        value, fid = self.fx.integer(fact)
        if value is None or value < 0:
            return self.abstain(rid, f"{fact} unavailable")
        passed = value < limit
        self.add(rid, value, _ids(fid), passed)
        if not passed:
            self.deviations.append(deviation)

    def r_dpd(self) -> None:
        self._count_check("R_DPD", "max_dpd_12m", self.policy.dpd_threshold, "DPD_30_PLUS_12M")

    def r_bounces(self) -> None:
        self._count_check(
            "R_BOUNCES", "emi_bounce_count_6m", self.policy.bounce_deviation_count, "EMI_BOUNCES"
        )

    def rules(self) -> list[tuple[str, Callable[[], None]]]:
        return [
            ("R_NET_INCOME", self.r_net_income),
            ("R_EMI", self.r_emi),
            ("R_FOIR_CAP", self.r_foir_cap),
            ("R_FOIR", self.r_foir),
            ("R_LTV_CAP", self.r_ltv_cap),
            ("R_LTV", self.r_ltv),
            ("R_ELIGIBLE", self.r_eligible),
            ("R_INCOME_MISMATCH", self.r_income_mismatch),
            ("R_BUREAU_SCORE", self.r_bureau_score),
            ("R_DPD", self.r_dpd),
            ("R_BOUNCES", self.r_bounces),
        ]


def evaluate(
    facts: Mapping[str, Fact] | Iterable[Fact],
    policy: Policy | None = None,
    flags: EvalFlags | None = None,
) -> EvalResult:
    """Run every rule on ``facts`` and return rule outputs, deviations and a recommendation.

    Pure function of (facts, policy, flags). Rule order follows :data:`RULE_IDS`.
    """
    policy = policy or load_policy()
    flags = flags or EvalFlags()
    fx = _Facts(facts)
    with localcontext() as ctx:
        ctx.prec = _INTERNAL_PREC
        run = _Run(fx, policy)
        for rule_id, rule in run.rules():
            before = len(run.results)
            try:
                rule()
            except ArithmeticError as exc:  # decimal.DecimalException is an ArithmeticError
                del run.results[before:]
                run.abstain(rule_id, f"arithmetic error ({type(exc).__name__})")
        rec, reasons, risk_flags = _recommend(run, fx, policy, flags)

    return EvalResult(
        policy_version=policy.version,
        rule_results=tuple(run.results),
        deviations=tuple(run.deviations),
        risk_flags=tuple(risk_flags),
        recommendation=rec,
        reasons=tuple(reasons),
    )


def _recommend(
    run: _Run, fx: _Facts, policy: Policy, flags: EvalFlags
) -> tuple[Recommendation, list[str], list[str]]:
    """Integrity REFER > DECLINE > deviation REFER > APPROVE (see config/policy.yaml)."""
    integrity = _integrity_flags(fx, run.product, run.employment, run.supported, run.secured, flags)
    if run.product is not None and not run.supported:
        integrity.append(f"UNSUPPORTED_PRODUCT:{run.product}")
    integrity = _dedupe([*integrity, *run.integrity, *run.abstained])

    rel = Decimal(1) + policy.decline_relative_breach
    pct = policy.decline_pct_text()
    decline: list[str] = []
    try:
        if run.score_usable and run.score < policy.decline_below:  # type: ignore[operator]
            decline.append(f"bureau score below {policy.decline_below}")
        if run.foir is not None and run.fcap is not None and run.foir > run.fcap * rel:
            decline.append(f"FOIR breaches cap by more than {pct}% relative")
        if run.ltv is not None and run.lcap is not None and run.ltv > run.lcap * rel:
            decline.append(f"LTV breaches cap by more than {pct}% relative")
    except ArithmeticError:  # pragma: no cover - inputs here are already-quantized ratios
        integrity.append("INSUFFICIENT_DATA:decline_check")

    deviations = run.deviations
    if integrity:
        # Integrity issues override even a decline (the numbers cannot be trusted);
        # decline triggers are still listed so the officer sees them.
        return Recommendation.REFER, [*integrity, *decline], integrity + deviations
    if decline:
        return Recommendation.RECOMMEND_DECLINE, decline, deviations[:]
    if deviations:
        return Recommendation.REFER, deviations[:], deviations[:]
    return Recommendation.RECOMMEND_APPROVE, [_APPROVE_REASON], []


def _integrity_flags(
    fx: _Facts,
    product: str | None,
    employment: str | None,
    supported: bool,
    secured: bool,
    flags: EvalFlags,
) -> list[str]:
    """MISSING_DOC / MISSING_FACT, CONFLICT and PROMPT_INJECTION flags, in a stable order.

    A document is reported missing when every required fact sourced from it is absent or
    MISSING; otherwise each missing fact is reported individually.
    """
    out: list[str] = []
    required = _required_facts(product if supported else None, employment, secured)
    missing = [n for n in required if fx.is_missing(n)]
    missing += [
        n
        for n, f in fx.by_name.items()
        if f.status is FactStatus.MISSING and n in FACT_DOC and n not in missing
    ]
    missing.sort(key=_FACT_ORDER.__getitem__)
    for name in missing:
        doc = FACT_DOC[name]
        doc_facts = [n for n in required if FACT_DOC[n] == doc] or [name]
        if all(fx.is_missing(n) for n in doc_facts):
            out.append(f"MISSING_DOC:{doc}")
        else:
            out.append(f"MISSING_FACT:{name}")
    out += [f"MISSING_DOC:{d}" for d in flags.missing_docs]

    conflicts = sorted(
        (n for n, f in fx.by_name.items() if f.status is FactStatus.CONFLICT),
        key=lambda n: (_FACT_ORDER.get(n, len(_FACT_ORDER)), n),
    )
    out += [f"CONFLICT:{n}" for n in [*conflicts, *flags.conflicts]]
    if flags.injection_detected:
        out.append("PROMPT_INJECTION_DETECTED")
    return _dedupe(out)


__all__ = [
    "DEFAULT_POLICY_PATH",
    "FACT_DOC",
    "RULE_IDS",
    "EvalFlags",
    "EvalResult",
    "FoirRule",
    "Policy",
    "PolicyError",
    "emi",
    "evaluate",
    "load_policy",
    "pv_of_payment",
]
