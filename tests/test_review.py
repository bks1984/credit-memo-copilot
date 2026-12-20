import json

import pytest

from cmc import audit, review
from cmc.models import Recommendation
from cmc.review import Decision, MemoAction, OfficerAction, ReviewValidationError

DRAFT = (
    "# Credit memo\n\nIncome ₹95,000 [F08].\nFOIR 40.92% [R_FOIR].\n\n"
    "Decision: pending credit officer\n"
)
APPROVE = Recommendation.RECOMMEND_APPROVE


def act(**kw):
    base = dict(run_id="run-1", case_id="c01", decision=Decision.SANCTION, agrees_with_ai=True)
    base.update(kw)
    return OfficerAction(**base)


# --------------------------------------------------------------------------- edit rate


def test_levenshtein_basic():
    assert review.levenshtein([], []) == 0
    assert review.levenshtein(list("abc"), []) == 3
    assert review.levenshtein([], list("ab")) == 2
    assert review.levenshtein(list("kitten"), list("sitting")) == 3
    assert review.levenshtein(["a", "b", "c"], ["a", "x", "c"]) == 1


def test_edit_rate_bounds_and_values():
    assert review.edit_rate(DRAFT, DRAFT) == 0.0
    assert review.edit_rate("", "") == 0.0
    assert review.edit_rate("a b c d", "a b c e") == 0.25
    assert review.edit_rate("a b", "") == 1.0
    assert review.edit_rate("a b c d", "x y") == 1.0
    # whitespace-only changes are not edits (token level)
    assert review.edit_rate("a  b\nc", "a b c") == 0.0


def test_levenshtein_long_local_edit_is_fast():
    a = [f"t{i}" for i in range(5000)]
    b = list(a)
    b[2500] = "changed"
    assert review.levenshtein(a, b) == 1


# --------------------------------------------------------------------------- validation


def test_agreement_without_reason_ok():
    out = review.assess(act(), DRAFT, APPROVE)
    assert out.memo_action is MemoAction.APPROVE_MEMO
    assert out.override is False
    assert out.edit_rate == 0.0
    assert out.zero_citation_agreement is True


def test_disagreement_requires_reason():
    with pytest.raises(ReviewValidationError, match="reason"):
        review.assess(act(agrees_with_ai=False, reason="   "), DRAFT, APPROVE)


def test_override_requires_reason_and_cannot_be_marked_agree():
    with pytest.raises(ReviewValidationError, match="disagreement"):
        review.assess(act(decision=Decision.DECLINE, agrees_with_ai=True), DRAFT, APPROVE)
    with pytest.raises(ReviewValidationError, match="reason"):
        review.assess(act(decision=Decision.DECLINE, agrees_with_ai=False), DRAFT, APPROVE)
    out = review.assess(
        act(decision=Decision.DECLINE, agrees_with_ai=False, reason="employer under stress"),
        DRAFT,
        APPROVE,
    )
    assert out.override is True


def test_reject_draft_requires_reason():
    with pytest.raises(ReviewValidationError, match="reject"):
        review.assess(act(reject_draft=True), DRAFT, APPROVE)
    out = review.assess(act(reject_draft=True, reason="narrative misleading"), DRAFT, APPROVE)
    assert out.memo_action is MemoAction.REJECT


@pytest.mark.parametrize(
    "rec,decision,override",
    [
        (Recommendation.REFER, Decision.REFER_UP, False),
        (Recommendation.REFER, Decision.REQUEST_INFO, False),
        (Recommendation.REFER, Decision.SANCTION, True),
        (Recommendation.RECOMMEND_DECLINE, Decision.DECLINE, False),
        (Recommendation.RECOMMEND_DECLINE, Decision.SANCTION, True),
        (APPROVE, Decision.REFER_UP, True),
    ],
)
def test_override_mapping(rec, decision, override):
    assert review.is_override(decision, rec) is override


def test_no_ai_recommendation_killswitch():
    out = review.assess(act(decision=Decision.DECLINE, agrees_with_ai=False), DRAFT, None)
    assert out.override is None
    assert out.zero_citation_agreement is False


def test_edit_detected():
    edited = DRAFT.replace("Income", "Net income")
    out = review.assess(act(edited_memo=edited, citations_viewed=2), DRAFT, APPROVE)
    assert out.memo_action is MemoAction.EDIT
    assert 0 < out.edit_rate < 1
    assert out.zero_citation_agreement is False


@pytest.mark.parametrize(
    "kw",
    [
        {"run_id": ""},
        {"case_id": "  "},
        {"decision": "APPROVE"},
        {"agrees_with_ai": "yes"},
        {"citations_viewed": -1},
        {"citations_viewed": True},
        {"time_on_case_s": float("nan")},
        {"time_on_case_s": -1},
        {"edited_memo": 5},
    ],
)
def test_action_field_validation(kw):
    with pytest.raises(ReviewValidationError):
        act(**kw)


def test_decision_string_coerced():
    assert act(decision="DECLINE", agrees_with_ai=False, reason="x").decision is Decision.DECLINE


def test_no_final_decision_by_ai():
    # Decisions are officer-only values, disjoint from the AI recommendation enum.
    assert not {d.value for d in Decision} & {r.value for r in Recommendation}


# --------------------------------------------------------------------------- audit logging


def test_log_officer_action_writes_linked_redacted_record(tmp_path):
    path = tmp_path / "audit.jsonl"
    edited = DRAFT + "\nOfficer note: applicant phone 9876543210 verified.\n"
    rec = review.log_officer_action(
        act(
            decision=Decision.DECLINE,
            agrees_with_ai=False,
            reason="Called 9876543210 and PAN ABCDE1234F mismatch",
            edited_memo=edited,
            citations_viewed=3,
            time_on_case_s=42.26,
        ),
        DRAFT,
        APPROVE,
        path,
    )
    rows = audit.read_records(path)
    assert len(rows) == 1 and rows[0] == rec
    assert rec["record_type"] == "officer_action"
    assert rec["run_id"] == "run-1"
    assert rec["officer_decision"] == "DECLINE"
    assert rec["officer_override"] is True
    assert rec["officer_action"] == "EDIT"
    assert rec["officer_citations_viewed"] == 3
    assert rec["officer_time_on_case_s"] == 42.3
    assert rec["recommendation"] == "RECOMMEND_APPROVE"
    assert 0 < rec["officer_edit_rate"] < 1
    assert rec["officer_edit_diff"]["token_edit_distance"] > 0
    assert len(rec["officer_memo_sha256"]) == 64 and len(rec["ai_draft_sha256"]) == 64
    raw = path.read_text(encoding="utf-8")
    assert "9876543210" not in raw and "ABCDE1234F" not in raw  # reason redacted
    assert "Officer note" not in raw  # memo text never stored
    assert audit.verify_chain(path) == (True, None)
    assert set(audit.REQUIRED_KEYS) <= set(rec)


def test_log_officer_action_chains_after_run_record(tmp_path):
    path = tmp_path / "audit.jsonl"
    audit.append_record(audit.build_record(run_id="run-1", case_id="c01"), path)
    review.log_officer_action(act(citations_viewed=1), DRAFT, APPROVE, path)
    assert audit.verify_chain(path) == (True, None)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[1])["prev_hash"] == audit.line_hash(lines[0].encode())


def test_invalid_action_not_logged(tmp_path):
    path = tmp_path / "audit.jsonl"
    with pytest.raises(ReviewValidationError):
        review.log_officer_action(act(agrees_with_ai=False), DRAFT, APPROVE, path)
    assert not path.exists()


def test_default_path_from_env(tmp_path, monkeypatch):
    path = tmp_path / "env_audit.jsonl"
    monkeypatch.setenv(audit.ENV_AUDIT_PATH, str(path))
    review.log_officer_action(act(citations_viewed=1), DRAFT, APPROVE)
    assert audit.read_records(path)[0]["record_type"] == "officer_action"


def test_killswitch_record_has_no_agreement_or_override(tmp_path):
    path = tmp_path / "audit.jsonl"
    rec = review.log_officer_action(
        act(decision=Decision.REFER_UP, agrees_with_ai=True), DRAFT, None, path
    )
    assert rec["officer_agrees_with_ai"] is None
    assert rec["officer_override"] is None
    assert rec["recommendation"] is None
    assert rec["officer_zero_citation_agreement"] is False


def test_reason_length_boundary():
    ok = "r" * review.MAX_REASON_CHARS
    review.assess(act(agrees_with_ai=False, reason=ok), DRAFT, APPROVE)
    with pytest.raises(ReviewValidationError, match="longer"):
        review.assess(act(agrees_with_ai=False, reason=ok + "r"), DRAFT, APPROVE)


def _run(path, run_id="run-1", case_id="c01", memo_sha="m" * 64):
    audit.append_record(
        audit.build_record(run_id=run_id, case_id=case_id, memo_sha256=memo_sha), path
    )


def test_verify_run_links_and_stores_memo_hash(tmp_path):
    path = tmp_path / "audit.jsonl"
    _run(path)
    rec = review.log_officer_action(act(citations_viewed=1), DRAFT, APPROVE, path, verify_run=True)
    assert rec["memo_sha256"] == "m" * 64
    assert rec["ai_draft_sha256"] != rec["memo_sha256"]


@pytest.mark.parametrize(
    "kw,match",
    [
        ({"run_id": "nope"}, "Unknown run_id"),
        ({"case_id": "c02"}, "different case"),
    ],
)
def test_verify_run_rejects_unknown_or_mismatched(tmp_path, kw, match):
    path = tmp_path / "audit.jsonl"
    _run(path)
    with pytest.raises(ReviewValidationError, match=match):
        review.log_officer_action(act(**kw), DRAFT, APPROVE, path, verify_run=True)
    assert len(audit.read_records(path)) == 1


def test_verify_run_rejects_memo_hash_mismatch_and_double_action(tmp_path):
    path = tmp_path / "audit.jsonl"
    _run(path)
    with pytest.raises(ReviewValidationError, match="does not match"):
        review.log_officer_action(
            act(), DRAFT, APPROVE, path, verify_run=True, run_memo_sha256="x" * 64
        )
    review.log_officer_action(act(), DRAFT, APPROVE, path, verify_run=True)
    with pytest.raises(ReviewValidationError, match="already been actioned"):
        review.log_officer_action(act(), DRAFT, APPROVE, path, verify_run=True)
    assert len(audit.read_records(path)) == 2


def test_verify_run_missing_log(tmp_path):
    with pytest.raises(ReviewValidationError, match="Unknown run_id"):
        review.check_run(act(), tmp_path / "absent.jsonl")
