import dataclasses
import json
from decimal import Decimal

import pytest

from cmc.models import (
    DEFAULT_DECISION_NOTE,
    Citation,
    Document,
    Fact,
    FactStatus,
    Memo,
    MemoStatement,
    ModelValidationError,
    Page,
    Recommendation,
    RuleResult,
    StatementKind,
    decode_value,
    encode_value,
)


def _cit(page: int = 1) -> Citation:
    return Citation(doc_id="bank_stmt_01", page=page, quote="NET SALARY CREDIT 85,000.00")


def _roundtrip(obj):
    data = json.loads(json.dumps(obj.to_dict()))
    return type(obj).from_dict(data)


# ------------------------------------------------------------------ Page / Document


def test_document_roundtrip_and_page_lookup():
    doc = Document("bank_stmt_01", "bank_statement", [Page(1, "a"), Page(2, "b")])
    assert isinstance(doc.pages, tuple)
    assert doc.page(2).text == "b"
    assert _roundtrip(doc) == doc
    with pytest.raises(KeyError):
        doc.page(3)
    with pytest.raises(KeyError):
        doc.page(0)


@pytest.mark.parametrize("pages", [[], [Page(2, "x")], [Page(1, "a"), Page(3, "c")]])
def test_document_rejects_empty_or_non_contiguous_pages(pages):
    with pytest.raises(ModelValidationError):
        Document("d1", "itr", pages)


@pytest.mark.parametrize("number", [0, -1, True, "1"])
def test_page_number_must_be_positive_int(number):
    with pytest.raises(ModelValidationError):
        Page(number, "text")


# ------------------------------------------------------------------ Citation


@pytest.mark.parametrize(
    "kwargs",
    [
        {"doc_id": "d", "page": 0, "quote": "q"},
        {"doc_id": "d", "page": True, "quote": "q"},
        {"doc_id": "d", "page": 1, "quote": ""},
        {"doc_id": "d", "page": 1, "quote": "   "},
        {"doc_id": "", "page": 1, "quote": "q"},
    ],
)
def test_citation_validation(kwargs):
    with pytest.raises(ModelValidationError):
        Citation(**kwargs)


def test_models_are_frozen():
    c = _cit()
    with pytest.raises(dataclasses.FrozenInstanceError):
        c.page = 2  # type: ignore[misc]


# ------------------------------------------------------------------ Fact


def test_fact_roundtrip_preserves_decimal_exactly():
    f = Fact("F1", "net_monthly_income", Decimal("85000.10"), "INR", [_cit()], FactStatus.OK)
    data = f.to_dict()
    assert data["value"] == {"type": "decimal", "value": "85000.10"}
    back = _roundtrip(f)
    assert back == f
    assert isinstance(back.value, Decimal) and str(back.value) == "85000.10"


@pytest.mark.parametrize("value", [None, 7, "Salaried", True, Decimal("0.55")])
def test_value_encoding_roundtrip(value):
    decoded = decode_value(json.loads(json.dumps(encode_value(value))))
    assert decoded == value and type(decoded) is type(value)


def test_fact_rejects_float():
    with pytest.raises(ModelValidationError):
        Fact("F1", "income", 85000.0, "INR", [_cit()])


def test_ok_fact_requires_citation_and_value():
    with pytest.raises(ModelValidationError):
        Fact("F1", "income", Decimal("1"), "INR", [])
    with pytest.raises(ModelValidationError):
        Fact("F1", "income", None, "INR", [_cit()])


def test_missing_fact():
    f = Fact("F9", "itr_income", None, "INR", [], FactStatus.MISSING)
    assert _roundtrip(f) == f
    with pytest.raises(ModelValidationError):
        Fact("F9", "itr_income", Decimal("1"), "INR", [], FactStatus.MISSING)


def test_conflict_fact_needs_citations_and_accepts_string_status():
    f = Fact("F3", "dob", "1990-01-01", "", [_cit(1), _cit(2)], "CONFLICT")
    assert f.status is FactStatus.CONFLICT
    assert _roundtrip(f) == f
    with pytest.raises(ModelValidationError):
        Fact("F3", "dob", None, "", [], FactStatus.CONFLICT)


# ------------------------------------------------------------------ RuleResult


def test_rule_result_roundtrip():
    r = RuleResult("FOIR", "2026.12.1", "FOIR", Decimal("0.4231"), "ratio", ["F1", "F2"], True)
    assert isinstance(r.input_fact_ids, tuple)
    assert _roundtrip(r) == r
    abstain = RuleResult("LTV", "2026.12.1", "LTV", None, "ratio", [], None, "PL: not applicable")
    assert _roundtrip(abstain) == abstain


def test_rule_result_validation():
    with pytest.raises(ModelValidationError):
        RuleResult("FOIR", "", "FOIR", Decimal("0.4"))
    with pytest.raises(ModelValidationError):
        RuleResult("FOIR", "v1", "FOIR", Decimal("0.4"), passed="yes")  # type: ignore[arg-type]
    with pytest.raises(ModelValidationError):
        RuleResult("FOIR", "v1", "FOIR", 0.4)  # float not allowed


# ------------------------------------------------------------------ Memo


def _memo(**overrides) -> Memo:
    kwargs = dict(
        case_id="case_01",
        statements=[
            MemoStatement("Net monthly income is INR 85,000 [F1].", ["F1"], StatementKind.FACT),
            MemoStatement("Applicant is salaried.", [], StatementKind.NARRATIVE),
        ],
        recommendation=Recommendation.REFER,
        risk_flags=["INCOME_MISMATCH"],
        writer="template",
    )
    kwargs.update(overrides)
    return Memo(**kwargs)


def test_memo_roundtrip_and_default_decision_note():
    m = _memo()
    assert m.decision_note == DEFAULT_DECISION_NOTE == "Decision: pending credit officer"
    back = _roundtrip(m)
    assert back == m
    assert isinstance(back.statements, tuple) and isinstance(back.risk_flags, tuple)


def test_memo_recommendation_from_string():
    assert _memo(recommendation="RECOMMEND_APPROVE").recommendation is (
        Recommendation.RECOMMEND_APPROVE
    )
    with pytest.raises(ValueError):
        _memo(recommendation="APPROVED")


def test_memo_cannot_claim_final_decision():
    with pytest.raises(ModelValidationError):
        _memo(decision_note="Decision: approved")


def test_no_final_decision_field_or_value_anywhere():
    assert {r.value for r in Recommendation} == {
        "RECOMMEND_APPROVE",
        "REFER",
        "RECOMMEND_DECLINE",
    }
    for cls in (Memo, MemoStatement, Fact, RuleResult):
        names = {f.name for f in dataclasses.fields(cls)}
        assert not names & {"decision", "final_decision", "approved", "sanctioned"}


def test_memo_validation():
    with pytest.raises(ModelValidationError):
        _memo(statements=[])
    with pytest.raises(ModelValidationError):
        _memo(case_id="")
    with pytest.raises(ModelValidationError):
        MemoStatement("FOIR is 42%.", [], StatementKind.RULE)
    with pytest.raises(ModelValidationError):
        MemoStatement("", ["F1"], StatementKind.FACT)


# ------------------------------------------------------------------ step-1 review follow-ups


@pytest.mark.parametrize("raw", [85000, 1.5, None, "NaN", "Infinity", "-Infinity", "sNaN", "abc"])
def test_decode_decimal_requires_finite_string(raw):
    with pytest.raises(ModelValidationError):
        decode_value({"type": "decimal", "value": raw})


@pytest.mark.parametrize(
    ("cls", "data", "field_name"),
    [
        (Page, {"text": "a"}, "Page.number"),
        (Document, {"doc_id": "d", "doc_type": "itr"}, "Document.pages"),
        (Citation, {"doc_id": "d", "page": 1}, "Citation.quote"),
        (Fact, {"id": "F01", "name": "x"}, "Fact.value"),
        (
            RuleResult,
            {"rule_id": "R_FOIR", "name": "FOIR", "value": {"type": "null"}},
            "rule_version",
        ),
        (MemoStatement, {"fact_ids": []}, "MemoStatement.text"),
        (Memo, {"case_id": "c", "recommendation": "REFER"}, "Memo.statements"),
    ],
)
def test_from_dict_missing_key_names_field(cls, data, field_name):
    with pytest.raises(ModelValidationError, match=field_name):
        cls.from_dict(data)


def test_from_dict_bad_enum_names_field():
    good = Fact("F01", "income", Decimal("1"), "INR", [_cit()]).to_dict()
    with pytest.raises(ModelValidationError, match="Fact.status"):
        Fact.from_dict({**good, "status": "BOGUS"})
    with pytest.raises(ModelValidationError, match="MemoStatement.kind"):
        MemoStatement.from_dict({"text": "x", "kind": "OPINION"})
    m = _memo().to_dict()
    with pytest.raises(ModelValidationError, match="Memo.recommendation"):
        Memo.from_dict({**m, "recommendation": "APPROVED"})
    with pytest.raises(ModelValidationError, match="Page"):
        Page.from_dict(["not", "a", "dict"])  # type: ignore[arg-type]


def test_missing_fact_may_cite_where_value_was_expected():
    expected_at = Citation("itr_01", 1, "Gross Total Income")
    f = Fact("F07", "itr_annual_income", None, "INR", [expected_at], FactStatus.MISSING)
    assert f.citations == (expected_at,)
    assert _roundtrip(f) == f


def test_real_json_roundtrip_with_unicode_rupee():
    doc = Document("bank_01", "bank_statement", [Page(1, "SALARY CREDIT ₹1,25,000.00 — Pune")])
    fact = Fact(
        "F01",
        "net_monthly_income",
        Decimal("125000.00"),
        "INR",
        [Citation("bank_01", 1, "₹1,25,000.00")],
    )
    for obj in (doc, fact):
        text = json.dumps(obj.to_dict(), ensure_ascii=False)
        assert "₹" in text
        back = type(obj).from_dict(json.loads(text))
        assert back == obj
        # ASCII-escaped form must round-trip too
        assert type(obj).from_dict(json.loads(json.dumps(obj.to_dict()))) == obj


def test_constructors_raise_model_validation_error_for_bad_enum_strings():
    with pytest.raises(ModelValidationError, match="Fact.status"):
        Fact("F01", "income", Decimal("1"), "INR", [_cit()], "BOGUS")
    with pytest.raises(ModelValidationError, match="MemoStatement.kind"):
        MemoStatement("x", [], "OPINION")
    with pytest.raises(ModelValidationError, match="Memo.recommendation"):
        _memo(recommendation="APPROVED")
