from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from cmc import audit  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py"
TIMEOUT = 60
AGREE, DISAGREE = "Agree with AI recommendation", "Disagree with AI recommendation"


@pytest.fixture
def audit_path(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    monkeypatch.setenv(audit.ENV_AUDIT_PATH, str(path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CMC_AI_DISABLED", raising=False)
    monkeypatch.delenv("CMC_AI_DISABLED_PRODUCTS", raising=False)
    return path


def texts(at):
    return [t.value for t in at.text] + [m.value for m in at.markdown]


def new_app():
    return AppTest.from_file(str(APP), default_timeout=TIMEOUT).run()


def run_case(at, case="c01"):
    at.sidebar.selectbox(key="case").select(case)
    at.sidebar.button(key="run").click()
    at.run(timeout=TIMEOUT)
    assert not at.exception
    return at


def k(at, name):
    """Form widget key for the draft currently shown (widgets are keyed by run id)."""
    return f"{name}-{at.session_state['result'].audit_record['run_id']}"


def click_chip(at, label):
    next(b for b in at.button if b.label == label).click()
    at.run(timeout=TIMEOUT)


def submit(at):
    at.button(key="submit_decision").click()
    at.run(timeout=TIMEOUT)


def officer_records(path):
    return [r for r in audit.read_records(path) if r.get("record_type") == "officer_action"]


def test_app_loads_with_disclosure(audit_path):
    at = new_app()
    assert not at.exception
    assert any("the AI recommends; you decide" in w.value for w in at.warning)
    # Claude is not offered without an API key.
    assert at.sidebar.radio(key="writer").options == ["template"]
    assert "c01" in at.sidebar.selectbox(key="case").options


def test_run_c01_shows_memo_and_pending_decision(audit_path):
    at = run_case(new_app())
    shown = texts(at)
    assert "Decision: pending credit officer" in shown
    assert any("[F08]" in t for t in shown)
    assert at.metric[0].label == "AI recommendation"
    assert at.metric[0].value == "RECOMMEND_APPROVE"
    rows = audit.read_records(audit_path)
    assert len(rows) == 1 and rows[0]["case_id"] == "c01"
    # agree / disagree starts unset
    assert at.radio(key=k(at, "agree")).value is None


def test_citations_counted_once_per_sourced_fact(audit_path):
    at = run_case(new_app())
    assert at.session_state["citations_viewed"] == 0
    click_chip(at, "F08")
    assert at.session_state["citations_viewed"] == 1
    assert at.session_state["selected_ref"] == "F08"
    assert any(">>" in c.value for c in at.code)  # quoted line highlighted on the page
    assert any("Citations opened this case: 1" in c.value for c in at.caption)
    click_chip(at, "F08")  # repeat click: not a new citation
    assert at.session_state["citations_viewed"] == 1
    click_chip(at, "R_FOIR")  # rule chip: no source page, not a citation
    assert at.session_state["citations_viewed"] == 1
    assert at.session_state["chip_clicks"] == 3
    click_chip(at, "F01")
    assert at.session_state["citations_viewed"] == 2


def test_disagreement_without_reason_shows_error(audit_path):
    at = run_case(new_app())
    at.radio(key=k(at, "decision")).set_value("DECLINE")
    at.radio(key=k(at, "agree")).set_value(DISAGREE)
    at.text_area(key=k(at, "reason")).input("")
    submit(at)
    assert any("reason is required" in e.value.lower() for e in at.error)
    assert officer_records(audit_path) == []


def test_agree_unset_shows_error(audit_path):
    at = run_case(new_app())
    click_chip(at, "F08")
    at.radio(key=k(at, "decision")).set_value("SANCTION")
    submit(at)
    assert any("agree or disagree" in e.value for e in at.error)
    assert officer_records(audit_path) == []


def test_agreement_with_zero_citations_blocked(audit_path):
    at = run_case(new_app())
    at.radio(key=k(at, "decision")).set_value("SANCTION")
    at.radio(key=k(at, "agree")).set_value(AGREE)
    submit(at)
    assert any("Automation-bias" in e.value for e in at.error)
    assert officer_records(audit_path) == []


def test_zero_citation_agreement_with_confirmation_is_flagged(audit_path):
    at = run_case(new_app())
    at.radio(key=k(at, "decision")).set_value("SANCTION")
    at.radio(key=k(at, "agree")).set_value(AGREE)
    at.checkbox(key=k(at, "confirm_zero")).check()
    submit(at)
    assert not at.error
    (rec,) = officer_records(audit_path)
    assert rec["officer_zero_citation_agreement"] is True
    assert rec["officer_agrees_with_ai"] is True
    assert rec["officer_override"] is False
    assert rec["officer_citations_viewed"] == 0


def test_valid_submission_writes_officer_action(audit_path):
    at = run_case(new_app())
    click_chip(at, "F08")
    at.radio(key=k(at, "decision")).set_value("REFER_UP")
    at.radio(key=k(at, "agree")).set_value(DISAGREE)
    at.text_area(key=k(at, "reason")).input("Employer verification pending")
    submit(at)
    assert not at.exception
    assert not at.error
    rows = audit.read_records(audit_path)
    assert len(rows) == 2
    run, officer = rows
    assert officer["record_type"] == "officer_action"
    assert officer["run_id"] == run["run_id"]
    assert officer["memo_sha256"] == run["memo_sha256"]
    assert officer["officer_decision"] == "REFER_UP"
    assert officer["officer_override"] is True
    assert officer["officer_citations_viewed"] == 1
    assert officer["officer_action"] == "APPROVE_MEMO"
    assert officer["officer_edit_rate"] == 0.0
    assert any("Recorded: REFER_UP" in s.value for s in at.success)
    assert audit.verify_chain(audit_path) == (True, None)

    at.sidebar.button(key="verify").click()
    at.run(timeout=TIMEOUT)
    assert any("Audit chain intact" in s.value for s in at.sidebar.success)


def test_edit_flow_records_edit_rate(audit_path):
    at = run_case(new_app())
    click_chip(at, "F08")
    md = at.session_state["result"].markdown()
    at.radio(key=k(at, "decision")).set_value("SANCTION")
    at.radio(key=k(at, "agree")).set_value(AGREE)
    at.text_area(key=k(at, "edited")).input(md + "\nOfficer note: salary slips seen.\n")
    submit(at)
    assert not at.error
    (rec,) = officer_records(audit_path)
    assert rec["officer_action"] == "EDIT"
    assert 0 < rec["officer_edit_rate"] < 0.1
    assert "salary slips" not in audit_path.read_text(encoding="utf-8")


def test_reject_flow_requires_reason(audit_path):
    at = run_case(new_app())
    click_chip(at, "F08")
    at.radio(key=k(at, "decision")).set_value("SANCTION")
    at.radio(key=k(at, "agree")).set_value(AGREE)
    at.checkbox(key=k(at, "reject_draft")).check()
    submit(at)
    assert any("reject" in e.value.lower() for e in at.error)
    assert officer_records(audit_path) == []
    at.text_area(key=k(at, "reason")).input("Narrative too thin on employer")
    submit(at)
    assert not at.error
    (rec,) = officer_records(audit_path)
    assert rec["officer_action"] == "REJECT"
    assert rec["officer_override"] is False


def test_form_state_does_not_leak_across_cases(audit_path):
    at = run_case(new_app(), "c01")
    at.radio(key=k(at, "decision")).set_value("DECLINE")
    at.radio(key=k(at, "agree")).set_value(DISAGREE)
    at.checkbox(key=k(at, "confirm_zero")).check()
    at.text_area(key=k(at, "reason")).input("")
    at.text_area(key=k(at, "edited")).input("totally different memo")
    submit(at)
    assert at.error  # failed submit (no reason)
    click_chip(at, "F08")

    old_keys = [k(at, n) for n in ("decision", "agree", "reason", "edited", "confirm_zero")]
    run_case(at, "c02")
    assert at.session_state["result"].memo.case_id == "c02"
    assert at.session_state["citations_viewed"] == 0
    assert at.radio(key=k(at, "decision")).value is None
    assert at.radio(key=k(at, "agree")).value is None
    assert at.checkbox(key=k(at, "confirm_zero")).value is False
    assert at.text_area(key=k(at, "reason")).value == ""
    md2 = at.session_state["result"].markdown()
    assert at.text_area(key=k(at, "edited")).value == md2
    assert old_keys and all(key not in at.session_state for key in old_keys)

    click_chip(at, "F08")
    rec_c02 = at.session_state["result"].recommendation.value
    decision = {"RECOMMEND_APPROVE": "SANCTION", "RECOMMEND_DECLINE": "DECLINE"}.get(
        rec_c02, "REFER_UP"
    )
    at.radio(key=k(at, "decision")).set_value(decision)
    at.radio(key=k(at, "agree")).set_value(AGREE)
    submit(at)
    assert not at.error
    (rec,) = officer_records(audit_path)
    assert rec["case_id"] == "c02"
    assert rec["officer_action"] == "APPROVE_MEMO"
    assert rec["officer_edit_rate"] == 0.0


def test_killswitch_case(audit_path, monkeypatch):
    monkeypatch.setenv("CMC_AI_DISABLED", "1")
    at = run_case(new_app())
    assert at.metric[0].label == "Rules-engine outcome (AI disabled)"
    assert at.metric[0].value == "REFER"
    assert at.radio(key=k(at, "agree")).disabled
    assert any("ON (global)" in t.value for t in at.sidebar.text)
    at.radio(key=k(at, "decision")).set_value("REQUEST_INFO")
    submit(at)
    assert not at.error
    (rec,) = officer_records(audit_path)
    assert rec["recommendation"] is None
    assert rec["officer_override"] is None
    assert rec["officer_agrees_with_ai"] is None
    assert rec["officer_zero_citation_agreement"] is False
