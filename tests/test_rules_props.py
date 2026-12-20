"""Property-based tests for the rules engine (Hypothesis)."""

from decimal import Decimal

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from cmc.models import Citation, Fact, FactStatus, Recommendation  # noqa: E402
from cmc.rules import RULE_IDS, EvalFlags, evaluate, load_policy  # noqa: E402
from cmc.rules.engine import FACT_DOC  # noqa: E402

POLICY = load_policy()
CIT = (Citation("doc", 1, "q"),)

decimals = st.one_of(
    st.decimals(
        allow_nan=False, allow_infinity=False, min_value=-(10**9), max_value=10**9, places=2
    ),
    st.sampled_from([Decimal("0"), Decimal("1E+999990"), Decimal("-1E+999990"), Decimal("1E-50")]),
)
ints = st.one_of(st.integers(-5, 1000), st.integers(-(10**30), 10**30))
values = st.one_of(
    decimals,
    ints,
    st.sampled_from(["HL", "LAP", "PL", "CAR", "SALARIED", "SELF_EMPLOYED", "x", ""]),
    st.booleans(),
)


@st.composite
def fact_sets(draw):
    facts = []
    for i, name in enumerate(FACT_DOC):
        kind = draw(st.sampled_from(["ok", "ok", "ok", "absent", "missing", "conflict"]))
        fid = f"F{i + 1:02d}"
        if kind == "absent":
            continue
        if kind == "missing":
            facts.append(Fact(fid, name, None, "", (), FactStatus.MISSING))
            continue
        value = draw(values)
        status = FactStatus.CONFLICT if kind == "conflict" else FactStatus.OK
        facts.append(Fact(fid, name, value, "", CIT, status))
    return facts


flag_sets = st.builds(
    EvalFlags,
    injection_detected=st.booleans(),
    missing_docs=st.lists(st.sampled_from(["itr", "bank", "prop"]), max_size=2).map(tuple),
    conflicts=st.lists(st.sampled_from(["applicant_name", "product"]), max_size=2).map(tuple),
)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(facts=fact_sets(), flags=flag_sets)
def test_evaluate_never_raises_and_is_well_formed(facts, flags):
    r = evaluate(facts, POLICY, flags)
    assert [x.rule_id for x in r.rule_results] == list(RULE_IDS)
    assert all(not isinstance(x.value, float) for x in r.rule_results)
    if any(x.passed is False for x in r.rule_results):
        assert r.recommendation is not Recommendation.RECOMMEND_APPROVE
    if r.recommendation is Recommendation.RECOMMEND_APPROVE:
        assert not r.risk_flags
        assert all(x.value is not None or "not applicable" in x.note for x in r.rule_results)
    if flags.injection_detected or flags.missing_docs or flags.conflicts:
        assert r.recommendation is Recommendation.REFER
    for d in flags.missing_docs:
        assert f"MISSING_DOC:{d}" in r.reasons
    for c in flags.conflicts:
        assert f"CONFLICT:{c}" in r.reasons


def _clean(**over):
    base = {
        "product": "HL",
        "requested_amount": Decimal("3500000"),
        "tenure_months": 240,
        "interest_rate_pa": Decimal("8.5"),
        "employment_type": "SALARIED",
        "avg_monthly_salary_credit": Decimal("95000"),
        "emi_bounce_count_6m": 0,
        "itr_gross_total_income": Decimal("1309705"),
        "itr_tax_paid": Decimal("157165"),
        "bureau_score": 780,
        "existing_emi_total": Decimal("8500"),
        "max_dpd_12m": 0,
        "property_market_value": Decimal("5200000"),
        "property_agreement_value": Decimal("5000000"),
    }
    base.update(over)
    ids = {n: f"F{i + 1:02d}" for i, n in enumerate(FACT_DOC)}
    return [Fact(ids[n], n, v, "", CIT) for n, v in base.items()]


@settings(max_examples=200, deadline=None)
@given(
    amount=st.integers(100_000, 60_000_000),
    income=st.integers(10_000, 2_000_000),
    existing=st.integers(0, 200_000),
    score=st.integers(300, 900),
    product=st.sampled_from(["HL", "LAP", "PL"]),
)
def test_plausible_files_never_approve_with_a_failed_check(
    amount, income, existing, score, product
):
    over = {
        "product": product,
        "requested_amount": Decimal(amount),
        "avg_monthly_salary_credit": Decimal(income),
        "existing_emi_total": Decimal(existing),
        "bureau_score": score,
        "itr_gross_total_income": Decimal(income * 12) + Decimal("157165"),
    }
    if product == "PL":
        over["tenure_months"] = 60
    r = evaluate(_clean(**over), POLICY)
    failed = [x.rule_id for x in r.rule_results if x.passed is False]
    if failed:
        assert r.recommendation is not Recommendation.RECOMMEND_APPROVE
    else:
        assert r.recommendation is Recommendation.RECOMMEND_APPROVE
    eligible = r.rule("R_ELIGIBLE")
    if eligible.value is not None and Decimal(amount) > eligible.value:
        assert "AMOUNT_ABOVE_ELIGIBLE" in r.deviations
