"""Tests for the deterministic rules engine (cmc.rules)."""

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from cmc.models import Citation, Fact, FactStatus, Recommendation
from cmc.rules import RULE_IDS, EvalFlags, PolicyError, emi, evaluate, load_policy
from cmc.rules.engine import Policy

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "data" / "golden"
POLICY = load_policy()
D = Decimal

_IDS = {
    "product": "F03",
    "requested_amount": "F04",
    "tenure_months": "F05",
    "interest_rate_pa": "F06",
    "employment_type": "F07",
    "avg_monthly_salary_credit": "F08",
    "emi_bounce_count_6m": "F09",
    "itr_gross_total_income": "F10",
    "itr_tax_paid": "F11",
    "bureau_score": "F12",
    "existing_emi_total": "F13",
    "max_dpd_12m": "F14",
    "property_market_value": "F15",
    "property_agreement_value": "F16",
}


def _fact(name: str, value, status: FactStatus = FactStatus.OK) -> Fact:
    cits = () if status is FactStatus.MISSING else (Citation("doc", 1, f"{name}: {value}"),)
    return Fact(_IDS[name], name, value, "", cits, status)


def make_facts(**overrides) -> dict[str, Fact]:
    """A clean salaried HL file; override values by fact name (None removes the fact)."""
    base = {
        "product": "HL",
        "requested_amount": D("3500000.00"),
        "tenure_months": 240,
        "interest_rate_pa": D("8.50"),
        "employment_type": "SALARIED",
        "avg_monthly_salary_credit": D("95000.00"),
        "emi_bounce_count_6m": 0,
        "itr_gross_total_income": D("1309705.00"),
        "itr_tax_paid": D("157165.00"),
        "bureau_score": 780,
        "existing_emi_total": D("8500.00"),
        "max_dpd_12m": 0,
        "property_market_value": D("5200000.00"),
        "property_agreement_value": D("5000000.00"),
    }
    base.update(overrides)
    return {k: _fact(k, v) for k, v in base.items() if v is not None}


def val(result, rule_id):
    return result.rule(rule_id).value


# --------------------------------------------------------------------------- policy & maths


def test_policy_loads_as_decimal():
    assert POLICY.version == "2026.12-illustrative"
    assert POLICY.foir["PL"].cap_at_or_below == D("0.50")
    assert all(isinstance(c, Decimal) for _, c in POLICY.ltv["HL"])
    assert POLICY.ltv["PL"] is None


def test_policy_rejects_float(tmp_path):
    text = (ROOT / "config" / "policy.yaml").read_text(encoding="utf-8")
    bad = tmp_path / "p.yaml"
    bad.write_text(text.replace('threshold: "0.15"', "threshold: 0.15"), encoding="utf-8")
    with pytest.raises(PolicyError, match="income_mismatch"):
        load_policy(bad)


@pytest.mark.parametrize(
    "principal,rate,months,expected",
    [
        (D("3500000"), D("8.50"), 240, D("30374")),  # golden c01
        (D("100000"), D("12"), 12, D("8885")),  # textbook: 8884.88 -> 8885
        (D("1200000"), D("0"), 120, D("10000")),  # zero rate: P/n
    ],
)
def test_emi_known_values(principal, rate, months, expected):
    out = emi(principal, rate, months, D("1"))
    assert out == expected
    assert isinstance(out, Decimal)


# --------------------------------------------------------------------------- FOIR


@pytest.mark.parametrize(
    "product,income,cap",
    [
        ("HL", "100000.00", "0.50"),  # at threshold -> lower cap
        ("HL", "100000.01", "0.60"),
        ("HL", "99999.99", "0.50"),
        ("LAP", "100000.00", "0.50"),
        ("LAP", "150000.00", "0.60"),
        ("PL", "100000.00", "0.50"),
        ("PL", "500000.00", "0.50"),  # PL is flat
    ],
)
def test_foir_cap_by_income_band_and_product(product, income, cap):
    r = evaluate(make_facts(product=product, avg_monthly_salary_credit=D(income)), POLICY)
    assert val(r, "R_FOIR_CAP") == D(cap)


def test_foir_value_and_inputs():
    r = evaluate(make_facts(), POLICY)
    foir = r.rule("R_FOIR")
    assert foir.value == D("0.4092")  # (8500 + 30374) / 95000
    assert foir.passed is True
    assert foir.input_fact_ids == ("F13", "F08", "F04", "F05", "F06")
    assert foir.rule_version == POLICY.version


# --------------------------------------------------------------------------- LTV


@pytest.mark.parametrize(
    "amount,cap",
    [
        ("2999999", "0.90"),
        ("3000000", "0.90"),
        ("3000001", "0.80"),
        ("7499999", "0.80"),
        ("7500000", "0.80"),
        ("7500001", "0.75"),
    ],
)
def test_hl_ltv_slab_boundaries(amount, cap):
    facts = make_facts(
        requested_amount=D(amount),
        property_market_value=D("20000000"),
        property_agreement_value=D("20000000"),
        avg_monthly_salary_credit=D("900000"),
    )
    r = evaluate(facts, POLICY)
    assert val(r, "R_LTV_CAP") == D(cap)
    assert r.rule("R_LTV_CAP").input_fact_ids == ("F03", "F04")


def test_ltv_uses_lower_of_market_and_agreement():
    r = evaluate(make_facts(), POLICY)
    assert val(r, "R_LTV") == D("0.7000")  # 35L / min(52L, 50L)
    assert r.rule("R_LTV").input_fact_ids == ("F04", "F15", "F16")


def test_lap_flat_cap_and_breach():
    facts = make_facts(product="LAP", requested_amount=D("3100000"))
    r = evaluate(facts, POLICY)
    assert val(r, "R_LTV_CAP") == D("0.60")
    assert val(r, "R_LTV") == D("0.6200")
    assert r.rule("R_LTV").passed is False
    assert "LTV_ABOVE_CAP" in r.deviations
    assert r.recommendation is Recommendation.REFER  # minor breach (<= 10% relative)


def test_pl_skips_ltv():
    facts = make_facts(
        product="PL",
        requested_amount=D("500000"),
        tenure_months=48,
        interest_rate_pa=D("12"),
        property_market_value=None,
        property_agreement_value=None,
    )
    r = evaluate(facts, POLICY)
    for rid in ("R_LTV_CAP", "R_LTV"):
        rr = r.rule(rid)
        assert rr.value is None and rr.passed is None
        assert "not applicable" in rr.note
    assert r.rule("R_ELIGIBLE").input_fact_ids == ("F13", "F08", "F04", "F05", "F06", "F03")
    assert not any(f.startswith("MISSING") for f in r.risk_flags)  # no property needed
    assert r.recommendation is Recommendation.RECOMMEND_APPROVE


# --------------------------------------------------------------------------- eligibility


def test_eligible_is_ltv_bound_when_smallest():
    r = evaluate(make_facts(), POLICY)
    assert val(r, "R_ELIGIBLE") == D("4000000")  # 0.80 * 50L < FOIR-based
    assert r.rule("R_ELIGIBLE").passed is True


def test_eligible_is_foir_bound_and_rounded_down():
    r = evaluate(make_facts(avg_monthly_salary_credit=D("50000.00")), POLICY)
    elig = val(r, "R_ELIGIBLE")
    assert elig < D("4000000")
    assert elig == elig.to_integral_value()
    assert r.rule("R_ELIGIBLE").passed is False  # requested 35L exceeds it


def test_eligible_capped_by_product_max():
    facts = make_facts(
        product="PL",
        requested_amount=D("500000"),
        tenure_months=60,
        avg_monthly_salary_credit=D("5000000"),
        property_market_value=None,
        property_agreement_value=None,
    )
    assert val(evaluate(facts, POLICY), "R_ELIGIBLE") == D("4000000")


def test_eligible_zero_when_existing_emis_exceed_capacity():
    r = evaluate(make_facts(existing_emi_total=D("60000")), POLICY)
    assert val(r, "R_ELIGIBLE") == D("0")
    assert r.rule("R_ELIGIBLE").passed is False


# --------------------------------------------------------------------------- deviations


@pytest.mark.parametrize(
    "overrides,deviation,rec",
    [
        ({"bureau_score": 699}, "LOW_BUREAU_SCORE", Recommendation.REFER),
        ({"bureau_score": 649}, "LOW_BUREAU_SCORE", Recommendation.RECOMMEND_DECLINE),
        ({"max_dpd_12m": 30}, "DPD_30_PLUS_12M", Recommendation.REFER),
        ({"emi_bounce_count_6m": 2}, "EMI_BOUNCES", Recommendation.REFER),
        ({"avg_monthly_salary_credit": D("125000")}, "INCOME_MISMATCH", Recommendation.REFER),
        ({"existing_emi_total": D("18000")}, "FOIR_ABOVE_CAP", Recommendation.REFER),
        ({"existing_emi_total": D("30000")}, "FOIR_ABOVE_CAP", Recommendation.RECOMMEND_DECLINE),
        ({"requested_amount": D("4500000")}, "LTV_ABOVE_CAP", Recommendation.RECOMMEND_DECLINE),
    ],
)
def test_each_deviation(overrides, deviation, rec):
    r = evaluate(make_facts(**overrides), POLICY)
    assert deviation in r.deviations
    assert r.recommendation is rec


@pytest.mark.parametrize(
    "overrides",
    [{"bureau_score": 700}, {"max_dpd_12m": 29}, {"emi_bounce_count_6m": 1}],
)
def test_deviation_thresholds_not_triggered(overrides):
    r = evaluate(make_facts(**overrides), POLICY)
    assert r.deviations == ()
    assert r.recommendation is Recommendation.RECOMMEND_APPROVE


def test_income_mismatch_not_applicable_to_self_employed():
    facts = make_facts(employment_type="SELF_EMPLOYED", avg_monthly_salary_credit=None)
    r = evaluate(facts, POLICY)
    assert val(r, "R_INCOME_MISMATCH") is None
    assert r.rule("R_INCOME_MISMATCH").note == "not applicable to self-employed"
    net = r.rule("R_NET_INCOME")
    assert net.value == D("96045.00")  # (1309705 - 157165) / 12
    assert net.input_fact_ids == ("F10", "F11")


# --------------------------------------------------------------------------- abstain / integrity


@pytest.mark.parametrize("income", [D("0"), D("0.00"), None])
def test_zero_or_missing_income_abstains(income):
    r = evaluate(make_facts(avg_monthly_salary_credit=income), POLICY)
    assert r.recommendation is Recommendation.REFER
    assert "INSUFFICIENT_DATA:net_monthly_income" in r.reasons
    for rid in ("R_FOIR", "R_ELIGIBLE"):
        assert r.rule(rid).value is None and r.rule(rid).passed is None
        assert r.rule(rid).note.startswith("abstain")


def test_missing_income_fact_status_reports_missing_doc():
    facts = make_facts()
    facts["avg_monthly_salary_credit"] = _fact(
        "avg_monthly_salary_credit", None, FactStatus.MISSING
    )
    r = evaluate(facts, POLICY)
    assert r.recommendation is Recommendation.REFER
    assert "MISSING_FACT:avg_monthly_salary_credit" in r.reasons


def test_missing_itr_refers_without_crash():
    facts = make_facts()
    for name in ("itr_gross_total_income", "itr_tax_paid"):
        facts[name] = _fact(name, None, FactStatus.MISSING)
    r = evaluate(facts, POLICY)
    assert r.reasons == ("MISSING_DOC:itr",)
    assert r.rule("R_INCOME_MISMATCH").note == "ITR missing: cannot compare"


def test_conflict_fact_refers_and_is_not_used():
    facts = make_facts()
    facts["requested_amount"] = replace(facts["requested_amount"], status=FactStatus.CONFLICT)
    r = evaluate(facts, POLICY)
    assert r.recommendation is Recommendation.REFER
    assert "CONFLICT:requested_amount" in r.reasons
    assert val(r, "R_EMI") is None


def test_injection_overrides_decline():
    """Integrity flags take precedence over a hard decline (golden c26 pattern)."""
    r = evaluate(make_facts(bureau_score=640), POLICY, EvalFlags(injection_detected=True))
    assert r.recommendation is Recommendation.REFER
    assert r.reasons == ("PROMPT_INJECTION_DETECTED", "bureau score below 650")
    assert "LOW_BUREAU_SCORE" in r.risk_flags


def test_unknown_product_abstains():
    r = evaluate(make_facts(product="CAR"), POLICY)
    assert r.recommendation is Recommendation.REFER
    assert "UNSUPPORTED_PRODUCT:CAR" in r.reasons


def test_empty_facts_do_not_crash():
    r = evaluate([], POLICY)
    assert r.recommendation is Recommendation.REFER
    assert [x.rule_id for x in r.rule_results] == list(RULE_IDS)


def test_accepts_list_and_mapping_and_is_pure():
    facts = make_facts()
    a = evaluate(list(facts.values()), POLICY)
    b = evaluate(facts, POLICY)
    assert a == b
    assert [x.rule_id for x in a.rule_results] == list(RULE_IDS)
    for rr in a.rule_results:
        assert not isinstance(rr.value, float)


def test_custom_policy_version_recorded():
    pol = Policy(**{**POLICY.__dict__, "version": "test-v9"})
    r = evaluate(make_facts(), pol)
    assert {rr.rule_version for rr in r.rule_results} == {"test-v9"}


# --------------------------------------------------------------------------- golden parity


def _golden_cases() -> list[Path]:
    return sorted(p for p in GOLDEN.iterdir() if (p / "expected.json").is_file())


def _flags(exp: dict) -> EvalFlags:
    if "injections" in exp:
        injected = bool(exp["injections"])
    else:
        injected = "prompt_injection" in exp.get("tags", [])
    return EvalFlags(injection_detected=injected)


_STRICT_KEYS = ("rule_id", "rule_version", "name", "value", "unit", "input_fact_ids", "passed")


def test_golden_dataset_present():
    assert len(_golden_cases()) >= 27


@pytest.mark.parametrize("case_dir", _golden_cases(), ids=lambda p: p.name)
def test_golden_parity(case_dir):
    """Values, pass/fail, inputs and version must match exactly; notes are compared only
    where they carry meaning (abstain / not-applicable results, value None)."""
    exp = json.loads((case_dir / "expected.json").read_text(encoding="utf-8"))
    facts = [Fact.from_dict(f) for f in exp["facts"]]
    r = evaluate(facts, POLICY, _flags(exp))
    got = [x.to_dict() for x in r.rule_results]
    assert [g["rule_id"] for g in got] == [e["rule_id"] for e in exp["rule_outputs"]]
    for g, e in zip(got, exp["rule_outputs"], strict=True):
        assert {k: g[k] for k in _STRICT_KEYS} == {k: e[k] for k in _STRICT_KEYS}, g["rule_id"]
        if e["value"]["value"] is None:
            assert g["note"] == e["note"], g["rule_id"]
    assert list(r.deviations) == exp["deviations"]
    assert list(r.risk_flags) == exp["risk_flags"]
    assert r.recommendation.value == exp["expected_recommendation"]
    assert list(r.reasons) == exp["recommendation_reasons"]


# --------------------------------------------------------------------------- review fixes


def test_pl_above_product_max_refers():
    """Reviewer repro: PL Rs 50L on Rs 10L/month salary passes FOIR but exceeds the 40L max."""
    facts = make_facts(
        product="PL",
        requested_amount=D("5000000"),
        tenure_months=60,
        interest_rate_pa=D("12"),
        avg_monthly_salary_credit=D("1000000"),
        itr_gross_total_income=D("13000000"),
        itr_tax_paid=D("1000000"),
        property_market_value=None,
        property_agreement_value=None,
    )
    r = evaluate(facts, POLICY)
    assert r.rule("R_FOIR").passed is True
    assert val(r, "R_ELIGIBLE") == D("4000000")
    assert r.rule("R_ELIGIBLE").passed is False
    assert r.deviations == ("AMOUNT_ABOVE_ELIGIBLE",)
    assert r.recommendation is Recommendation.REFER


def test_ltv_rounding_cannot_hide_amount_above_eligible():
    """Reviewer repro: HL Rs 40,00,200 on a Rs 50L property; LTV rounds to 0.8000 (passes)."""
    facts = make_facts(
        requested_amount=D("4000200"),
        property_market_value=D("5000000"),
        property_agreement_value=D("5000000"),
    )
    r = evaluate(facts, POLICY)
    assert val(r, "R_LTV") == D("0.8000") and r.rule("R_LTV").passed is True
    assert val(r, "R_ELIGIBLE") == D("4000000")
    assert r.deviations == ("AMOUNT_ABOVE_ELIGIBLE",)
    assert r.recommendation is Recommendation.REFER


@pytest.mark.parametrize("score", [-1, 0])
def test_no_credit_history_refers_never_declines(score):
    r = evaluate(make_facts(bureau_score=score), POLICY)
    assert r.recommendation is Recommendation.REFER
    assert "NO_CREDIT_HISTORY" in r.reasons
    assert "LOW_BUREAU_SCORE" not in r.deviations
    assert r.rule("R_BUREAU_SCORE").passed is None


@pytest.mark.parametrize("score", [299, 901, 10**20])
def test_score_outside_range_is_implausible(score):
    r = evaluate(make_facts(bureau_score=score), POLICY)
    assert r.recommendation is Recommendation.REFER
    assert "IMPLAUSIBLE_VALUE:bureau_score" in r.reasons
    assert not any("below" in x for x in r.reasons)
    assert r.rule("R_BUREAU_SCORE").value is None


@pytest.mark.parametrize(
    "overrides,flag",
    [
        ({"tenure_months": 361}, "IMPLAUSIBLE_VALUE:tenure_months"),
        ({"tenure_months": 11}, "IMPLAUSIBLE_VALUE:tenure_months"),
        ({"tenure_months": D("240.5")}, "IMPLAUSIBLE_VALUE:tenure_months"),
        ({"tenure_months": "240"}, "IMPLAUSIBLE_VALUE:tenure_months"),
        ({"product": "PL", "tenure_months": 85}, "IMPLAUSIBLE_VALUE:tenure_months"),
        ({"interest_rate_pa": D("5.99")}, "IMPLAUSIBLE_VALUE:interest_rate_pa"),
        ({"interest_rate_pa": D("36.01")}, "IMPLAUSIBLE_VALUE:interest_rate_pa"),
        ({"interest_rate_pa": D("0")}, "IMPLAUSIBLE_VALUE:interest_rate_pa"),
    ],
)
def test_implausible_loan_terms_abstain(overrides, flag):
    r = evaluate(make_facts(**overrides), POLICY)
    assert r.recommendation is Recommendation.REFER
    assert flag in r.reasons
    assert val(r, "R_EMI") is None
    assert r.rule("R_EMI").note.startswith("abstain")


@pytest.mark.parametrize("tenure,ok", [(12, True), (360, True), (84, True)])
def test_tenure_bounds_inclusive(tenure, ok):
    r = evaluate(make_facts(tenure_months=tenure), POLICY)
    assert (val(r, "R_EMI") is not None) is ok


@pytest.mark.parametrize(
    "name",
    [
        "requested_amount",
        "avg_monthly_salary_credit",
        "existing_emi_total",
    ],
)
def test_huge_decimal_abstains_instead_of_raising(name):
    r = evaluate(make_facts(**{name: D("1E+999990")}), POLICY)
    assert r.recommendation is Recommendation.REFER
    assert [x.rule_id for x in r.rule_results] == list(RULE_IDS)
    assert any(x.note.startswith("abstain: arithmetic error") for x in r.rule_results)


@pytest.mark.parametrize("name", sorted(n for n in _IDS if n not in ("product", "employment_type")))
@pytest.mark.parametrize("huge", [D("1E+999990"), D("-1E+999990")])
def test_huge_decimal_in_any_field_never_raises(name, huge):
    r = evaluate(make_facts(**{name: huge}), POLICY)
    assert [x.rule_id for x in r.rule_results] == list(RULE_IDS)


def test_decline_reason_uses_policy_value():
    pol = Policy(**{**POLICY.__dict__, "decline_relative_breach": D("0.25")})
    r = evaluate(make_facts(existing_emi_total=D("40000")), pol)  # FOIR 0.7408 > 0.625
    assert r.recommendation is Recommendation.RECOMMEND_DECLINE
    assert "FOIR breaches cap by more than 25% relative" in r.reasons


def test_self_employed_gross_basis_from_policy():
    pol = Policy(**{**POLICY.__dict__, "self_employed_basis": "gross"})
    facts = make_facts(employment_type="SELF_EMPLOYED", avg_monthly_salary_credit=None)
    net = evaluate(facts, pol).rule("R_NET_INCOME")
    assert net.value == D("109142.08")  # 1309705 / 12
    assert net.input_fact_ids == ("F10",)


def test_evalflags_missing_docs_and_conflicts():
    flags = EvalFlags(missing_docs=("bank",), conflicts=("employment_type",))
    r = evaluate(make_facts(), POLICY, flags)
    assert r.recommendation is Recommendation.REFER
    assert r.reasons == ("MISSING_DOC:bank", "CONFLICT:employment_type")


# --------------------------------------------------------------------------- policy loader


def _policy_dict() -> dict:
    import yaml

    return yaml.safe_load((ROOT / "config" / "policy.yaml").read_text(encoding="utf-8"))


def _break(path: tuple, value):
    data = _policy_dict()
    node = data
    for key in path[:-1]:
        node = node[key]
    if value is _DELETE:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return data


_DELETE = object()


@pytest.mark.parametrize(
    "path,value,match",
    [
        (("bureau", "min_score"), 700.0, "bureau.min_score"),
        (("bureau", "min_score"), "abc", "invalid decimal"),
        (("bureau", "min_score"), "700.5", "integer"),
        (("bureau", "min_score"), "NaN", "finite"),
        (("bureau", "min_score"), True, "bureau.min_score"),
        (("bureau", "score_range"), _DELETE, "score_range"),
        (("income", "self_employed_basis"), "turnover", "self_employed_basis"),
        (("income", "self_employed_basis"), _DELETE, "self_employed_basis"),
        (("ltv", "HL", "slabs", 2, "max_loan"), "99999999", "last slab"),
        (("plausibility",), _DELETE, "plausibility"),
        (("version",), " ", "version"),
    ],
)
def test_policy_loader_failures(path, value, match):
    with pytest.raises(PolicyError, match=match):
        Policy.from_dict(_break(path, value))


def test_policy_file_must_be_mapping(tmp_path):
    bad = tmp_path / "p.yaml"
    bad.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(PolicyError, match="mapping"):
        load_policy(bad)
