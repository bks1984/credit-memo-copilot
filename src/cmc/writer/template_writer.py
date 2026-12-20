"""Deterministic, offline memo writer (the default, and the fallback for the LLM writer).

Every figure is copied from a Fact or a RuleResult and tagged with its id; the
recommendation and reasons are the rules engine's. No numbers are computed here.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from cmc.models import Fact, Memo, MemoStatement, RuleResult, StatementKind
from cmc.rules.engine import FACT_DOC
from cmc.writer.base import (
    AI_DISCLOSURE,
    WriteOutcome,
    WriterContext,
    fact_text,
    fmt_value,
    scrub_digits,
)

S_SUMMARY = "Applicant & loan summary"
S_INCOME = "Income"
S_OBLIGATIONS = "Obligations & bureau"
S_PROPERTY = "Property / collateral"
S_POLICY = "Policy computations"
S_RISK = "Deviations & risk flags"
S_RECOMMENDATION = "Recommendation"

# Digit-free labels for fact names (some names such as ``max_dpd_12m`` contain digits).
FACT_LABELS: dict[str, str] = {
    "applicant_name": "applicant name",
    "applicant_dob": "date of birth",
    "product": "product",
    "requested_amount": "requested amount",
    "tenure_months": "tenure",
    "interest_rate_pa": "interest rate",
    "employment_type": "employment type",
    "avg_monthly_salary_credit": "average monthly salary credit",
    "emi_bounce_count_6m": "EMI/NACH returns in the statement window",
    "itr_gross_total_income": "ITR gross total income",
    "itr_tax_paid": "ITR tax paid",
    "bureau_score": "bureau score",
    "existing_emi_total": "existing EMIs",
    "max_dpd_12m": "maximum DPD in the bureau look-back window",
    "property_market_value": "property market value",
    "property_agreement_value": "property agreement value",
}

DOC_LABELS = {
    "app": "loan application",
    "bank": "bank statement",
    "itr": "income tax return (ITR)",
    "bureau": "bureau report",
    "prop": "property valuation",
}

_NOTE_LABELS = {
    "bank salary avg": "average bank salary credit",
    "(ITR GTI - tax paid) / 12": "ITR gross total income less tax paid, per month",
    "ITR GTI / 12": "ITR gross total income, per month",
    "value basis: lower of market and agreement value": "on the lower of market and "
    "agreement value",
}


def _label(name: str) -> str:
    return FACT_LABELS.get(name, scrub_digits(name.replace("_", " ")))


def _note(note: str) -> str:
    if note in _NOTE_LABELS:
        return _NOTE_LABELS[note]
    for name, label in FACT_LABELS.items():
        note = note.replace(name, label)
    return scrub_digits(note)


def _tags(*ids: str | None) -> str:
    return "".join(f"[{i}]" for i in ids if i)


class _Builder:
    def __init__(self, ctx: WriterContext) -> None:
        self.ctx = ctx
        self.facts: Mapping[str, Fact] = ctx.facts
        self.by_name = {f.name: f for f in ctx.facts.values()}
        self.rules: dict[str, RuleResult] = {r.rule_id: r for r in ctx.rule_results}
        self.out: list[MemoStatement] = []

    # ---- helpers
    def fid(self, name: str) -> str | None:
        f = self.by_name.get(name)
        return f.id if f is not None else None

    def fv(self, name: str) -> tuple[str, str | None]:
        f = self.by_name.get(name)
        return fact_text(f), (f.id if f is not None else None)

    def rule(self, rid: str) -> RuleResult | None:
        return self.rules.get(rid)

    def rv(self, rid: str) -> str:
        r = self.rules.get(rid)
        if r is None:
            return "not computed"
        if r.value is None:
            return f"not computed ({_note(r.note)})" if r.note else "not computed"
        return fmt_value(r.value, r.unit)

    def add(self, section: str, kind: StatementKind, text: str, ids: list[str | None]) -> None:
        refs = tuple(dict.fromkeys(i for i in ids if i))
        if kind in (StatementKind.FACT, StatementKind.RULE) and not refs:
            kind = StatementKind.NARRATIVE
        self.out.append(MemoStatement(text, refs, kind, section))

    def add_fact(self, section: str, label: str, name: str) -> None:
        text, fid = self.fv(name)
        if fid is None:
            return
        self.add(section, StatementKind.FACT, f"{label}: {text} {_tags(fid)}.", [fid])

    # ---- sections
    def summary(self) -> None:
        s = S_SUMMARY
        for label, name in (
            ("Applicant", "applicant_name"),
            ("Date of birth", "applicant_dob"),
            ("Employment type", "employment_type"),
            ("Product", "product"),
        ):
            self.add_fact(s, label, name)
        amt, a = self.fv("requested_amount")
        ten, t = self.fv("tenure_months")
        rate, r = self.fv("interest_rate_pa")
        ids = [a, t, r]
        if any(ids):
            self.add(
                s,
                StatementKind.FACT,
                f"Requested amount {amt} for a tenure of {ten} at an interest rate of {rate} "
                f"{_tags(*ids)}.",
                ids,
            )

    def income(self) -> None:
        s = S_INCOME
        employment = self.by_name.get("employment_type")
        salaried = employment is not None and str(employment.value).upper() == "SALARIED"
        if "avg_monthly_salary_credit" in self.by_name or salaried:
            self.add_fact(
                s, "Average monthly salary credit over the bank statement window",
                "avg_monthly_salary_credit",
            )  # fmt: skip
        gti, g = self.fv("itr_gross_total_income")
        tax, t = self.fv("itr_tax_paid")
        if g or t:
            self.add(
                s,
                StatementKind.FACT,
                f"ITR gross total income {gti} {_tags(g)}; tax paid {tax} {_tags(t)}.",
                [g, t],
            )
        r = self.rule("R_NET_INCOME")
        if r is not None:
            basis = f" ({_note(r.note)})" if r.value is not None and r.note else ""
            self.add(
                s,
                StatementKind.RULE,
                f"Net monthly income used for FOIR: {self.rv('R_NET_INCOME')}{basis} "
                f"{_tags('R_NET_INCOME')}.",
                ["R_NET_INCOME"],
            )
        r = self.rule("R_INCOME_MISMATCH")
        if r is not None:
            if r.value is None:
                text = f"Bank vs ITR income comparison: {_note(r.note) or 'not computed'}"
            else:
                verdict = (
                    "within the policy threshold" if r.passed else "above the policy threshold"
                )
                text = f"Bank vs ITR income variance {self.rv('R_INCOME_MISMATCH')}, {verdict}"
            self.add(s, StatementKind.RULE, f"{text} {_tags('R_INCOME_MISMATCH')}.", [
                "R_INCOME_MISMATCH"])  # fmt: skip

    def obligations(self) -> None:
        s = S_OBLIGATIONS
        self.add_fact(s, "Existing EMIs per bureau", "existing_emi_total")
        self.add_fact(s, "Bureau score", "bureau_score")
        self.add_fact(s, "Maximum DPD in the bureau look-back window", "max_dpd_12m")
        self.add_fact(s, "EMI/NACH returns in the bank statement window", "emi_bounce_count_6m")

    def unsecured(self) -> bool:
        """True when the engine marked LTV as not applicable (unsecured product such as PL)."""
        ltv = self.rule("R_LTV")
        return (
            ltv is not None
            and ltv.value is None
            and ltv.passed is None
            and ltv.note.endswith("not applicable")
        )

    def property(self) -> None:
        s = S_PROPERTY
        product = self.by_name.get("product")
        has_prop = any(n in self.by_name for n in ("property_market_value",
                                                   "property_agreement_value"))  # fmt: skip
        if not has_prop:
            pid = product.id if product is not None else None
            self.add(
                s,
                StatementKind.RULE if self.rule("R_LTV") else StatementKind.NARRATIVE,
                "Unsecured product: no property collateral; LTV not applicable "
                f"{_tags(pid, 'R_LTV' if self.rule('R_LTV') else None)}.",
                [pid, "R_LTV" if self.rule("R_LTV") else None],
            )
            return
        self.add_fact(s, "Market value", "property_market_value")
        self.add_fact(s, "Agreement / sale-deed value", "property_agreement_value")

    def policy(self) -> None:
        s = S_POLICY
        if self.rule("R_EMI"):
            self.add(s, StatementKind.RULE,
                     f"Proposed EMI {self.rv('R_EMI')} {_tags('R_EMI')}.", ["R_EMI"])  # fmt: skip
        self._vs_cap(s, "FOIR", "R_FOIR", "R_FOIR_CAP")
        if not self.unsecured():  # unsecured: "LTV not applicable" is stated under collateral
            self._vs_cap(s, "LTV", "R_LTV", "R_LTV_CAP")
        r = self.rule("R_ELIGIBLE")
        if r is not None:
            basis = (
                "lower of the FOIR-based amount and the product maximum"
                if self.unsecured()
                else "lowest of the FOIR-based amount, the LTV-based amount and the product maximum"
            )
            text = f"Eligible amount under policy {self.rv('R_ELIGIBLE')} ({basis})"
            ids = ["R_ELIGIBLE"]
            if r.passed is True:
                text += "; the requested amount is within it"
            elif r.passed is False:
                amt, a = self.fv("requested_amount")
                text += f"; the requested amount {amt} {_tags(a)} exceeds it"
                ids.append(a)  # type: ignore[arg-type]
            self.add(s, StatementKind.RULE, f"{text} {_tags('R_ELIGIBLE')}.", ids)  # type: ignore[arg-type]

    def _vs_cap(self, s: str, label: str, rid: str, cap_id: str) -> None:
        r, cap = self.rule(rid), self.rule(cap_id)
        if r is None:
            return
        ids = [rid, cap_id if cap is not None else None]
        if r.value is None:
            text = f"{label}: {self.rv(rid)}"
        else:
            text = f"{label} {self.rv(rid)}"
            if cap is not None and cap.value is not None:
                text += f" against a policy cap of {self.rv(cap_id)}"
                if r.note and label == "LTV":
                    text += f" ({_note(r.note)})"
            if r.passed is True:
                text += ": within cap"
            elif r.passed is False:
                text += ": above cap"
        self.add(s, StatementKind.RULE, f"{text} {_tags(*ids)}.", ids)

    # ---- risk
    def _flag_statement(self, flag: str) -> tuple[str, list[str | None]]:
        code, _, arg = flag.partition(":")
        rv = self.rv
        if code == "FOIR_ABOVE_CAP":
            return (f"FOIR above cap: {rv('R_FOIR')} against {rv('R_FOIR_CAP')} "
                    f"{_tags('R_FOIR', 'R_FOIR_CAP')}", ["R_FOIR", "R_FOIR_CAP"])  # fmt: skip
        if code == "LTV_ABOVE_CAP":
            return (f"LTV above cap: {rv('R_LTV')} against {rv('R_LTV_CAP')} "
                    f"{_tags('R_LTV', 'R_LTV_CAP')}", ["R_LTV", "R_LTV_CAP"])  # fmt: skip
        if code == "AMOUNT_ABOVE_ELIGIBLE":
            amt, a = self.fv("requested_amount")
            return (f"Requested amount {amt} {_tags(a)} exceeds the eligible amount "
                    f"{rv('R_ELIGIBLE')} {_tags('R_ELIGIBLE')}; the officer may consider the "
                    "eligible amount", [a, "R_ELIGIBLE"])  # fmt: skip
        if code == "INCOME_MISMATCH":
            return (f"Bank vs ITR income variance {rv('R_INCOME_MISMATCH')} is above the policy "
                    f"threshold {_tags('R_INCOME_MISMATCH')}", ["R_INCOME_MISMATCH"])  # fmt: skip
        if code == "LOW_BUREAU_SCORE":
            return (f"Bureau score {rv('R_BUREAU_SCORE')} is below the policy minimum "
                    f"{_tags('R_BUREAU_SCORE')}", ["R_BUREAU_SCORE"])  # fmt: skip
        if code == "DPD_30_PLUS_12M":
            return (f"Days past due of {rv('R_DPD')} in the bureau look-back window, at or above "
                    f"the policy DPD threshold {_tags('R_DPD')}", ["R_DPD"])  # fmt: skip
        if code == "EMI_BOUNCES":
            return (f"{rv('R_BOUNCES')} EMI/NACH returns in the bank statement window, at or "
                    f"above the policy bounce threshold {_tags('R_BOUNCES')}",
                    ["R_BOUNCES"])  # fmt: skip
        if code == "PROMPT_INJECTION_DETECTED":
            return (
                "Possible prompt-injection text was found in the applicant's documents. The "
                "line(s) were quarantined, treated as data and not followed; refer to fraud "
                "control. Locations are listed under Sources",
                [],
            )
        if code == "MISSING_DOC":
            label = DOC_LABELS.get(arg, scrub_digits(arg))
            ids = [f.id for f in self.facts.values() if FACT_DOC.get(f.name) == arg]
            return (f"Required document missing: {label}; obtain it before the file is decided "
                    f"{_tags(*ids)}", ids)  # type: ignore[return-value]  # fmt: skip
        if code in ("MISSING_FACT", "CONFLICT", "IMPLAUSIBLE_VALUE"):
            fid = self.fid(arg)
            what = {
                "MISSING_FACT": "value missing from the documents",
                "CONFLICT": "sources disagree; reconcile before deciding",
                "IMPLAUSIBLE_VALUE": "value outside plausible bounds (possible extraction error)",
            }[code]
            return f"{_label(arg).capitalize()}: {what} {_tags(fid)}", [fid]
        if code == "INSUFFICIENT_DATA":
            return f"Insufficient data to compute {_label(arg)}; human review needed", []
        if code == "NO_CREDIT_HISTORY":
            return ("No credit history at the bureau: score not usable "
                    f"{_tags(self.fid('bureau_score'))}", [self.fid("bureau_score")])  # fmt: skip
        if code == "UNSUPPORTED_PRODUCT":
            return "Product not covered by the credit policy; manual underwriting needed", []
        return scrub_digits(flag), []

    def risk(self) -> None:
        s = S_RISK
        flags = list(self.ctx.eval_result.risk_flags)
        if self.ctx.injection_findings and "PROMPT_INJECTION_DETECTED" not in flags:
            flags.append("PROMPT_INJECTION_DETECTED")
        if not flags:
            self.add(s, StatementKind.NARRATIVE,
                     "No deviations or risk flags raised by the rules engine.", [])  # fmt: skip
            return
        for flag in flags:
            text, ids = self._flag_statement(flag)
            self.add(s, StatementKind.RISK, text.strip() + ".", ids)

    def recommendation(self) -> None:
        ev = self.ctx.eval_result
        reasons = "; ".join(_reason_text(r) for r in ev.reasons) or "none given"
        self.add(
            S_RECOMMENDATION,
            StatementKind.RECOMMENDATION,
            f"Copilot recommendation: {ev.recommendation.value}. Reasons from the rules engine: "
            f"{reasons}.",
            [],
        )
        self.add(S_RECOMMENDATION, StatementKind.NARRATIVE, AI_DISCLOSURE, [])

    def build(self) -> list[MemoStatement]:
        self.summary()
        self.income()
        self.obligations()
        self.property()
        self.policy()
        self.risk()
        self.recommendation()
        return self.out


_REASON_PATTERNS = (
    (re.compile(r"^bureau score below \d+$"), "bureau score below the policy decline threshold"),
    (
        re.compile(r"^(FOIR|LTV) breaches cap by more than [\d.]+% relative$"),
        r"\1 above the cap by more than the policy decline margin",
    ),
)


def _reason_text(reason: str) -> str:
    for rx, repl in _REASON_PATTERNS:
        if rx.match(reason):
            return rx.sub(repl, reason)
    code, sep, arg = reason.partition(":")
    if sep and arg in FACT_LABELS:
        return f"{code}: {FACT_LABELS[arg]}"
    if code == "DPD_30_PLUS_12M":
        return "DPD at or above the policy threshold"
    return scrub_digits(reason)


def build_statements(ctx: WriterContext) -> list[MemoStatement]:
    return _Builder(ctx).build()


class TemplateWriter:
    """Offline, deterministic writer. Same input -> byte-identical memo."""

    name = "template"

    def write(self, context: WriterContext) -> Memo:
        ev = context.eval_result
        flags = list(ev.risk_flags)
        if context.injection_findings and "PROMPT_INJECTION_DETECTED" not in flags:
            flags.append("PROMPT_INJECTION_DETECTED")
        return Memo(
            case_id=context.case_id,
            statements=tuple(build_statements(context)),
            recommendation=ev.recommendation,
            risk_flags=tuple(flags),
            writer=self.name,
        )

    def write_with_info(self, context: WriterContext) -> WriteOutcome:
        return WriteOutcome(self.write(context), self.name)


__all__ = ["FACT_LABELS", "TemplateWriter", "build_statements"]
