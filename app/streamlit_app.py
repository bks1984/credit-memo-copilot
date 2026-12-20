"""Credit officer review app (human in the loop). Run: ``streamlit run app/streamlit_app.py``.

The AI recommends; the credit officer decides. The officer opens citations, checks the rule
computations and risk flags, then records the decision; every action is appended to the
hash-chained audit log (``CMC_AUDIT_PATH`` or ``audit/audit_log.jsonl``).

Security: document text is shown only with ``st.code`` / ``st.text`` (never as Markdown or
HTML), and lines flagged as possible prompt injection are shown quarantined.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:  # allow running from a checkout without `pip install -e`
    sys.path.insert(0, str(ROOT / "src"))

from cmc import audit, review  # noqa: E402
from cmc.guardrails import injection, killswitch  # noqa: E402
from cmc.models import FactStatus  # noqa: E402
from cmc.orchestrator import CaseResult, run_case  # noqa: E402
from cmc.writer.base import fmt_value  # noqa: E402

CASES_DIR = ROOT / "data" / "golden"
DISCLOSURE = "AI-assisted draft — the AI recommends; you decide."
DECISION_LABELS = {
    "SANCTION": "Sanction",
    "DECLINE": "Decline",
    "REFER_UP": "Refer to higher authority",
    "REQUEST_INFO": "Request more information",
}
AGREE, DISAGREE = "Agree with AI recommendation", "Disagree with AI recommendation"


# --------------------------------------------------------------------------- helpers


def list_cases() -> list[str]:
    return sorted(p.name for p in CASES_DIR.iterdir() if (p / "app.json").is_file())


def writer_options() -> list[str]:
    return (
        ["template", "claude"] if os.environ.get("ANTHROPIC_API_KEY", "").strip() else ["template"]
    )


def make_writer(kind: str):
    if kind == "claude":
        from cmc.writer.claude_writer import ClaudeWriter

        return ClaudeWriter()
    from cmc.writer.template_writer import TemplateWriter

    return TemplateWriter()


def killswitch_status() -> str:
    if killswitch.ai_disabled(None):
        return "ON (global): AI drafting disabled for all products"
    products = os.environ.get(killswitch.ENV_PRODUCTS, "").strip(" ,")
    if products:
        return f"ON for products: {products}"
    return "OFF: AI drafting enabled"


FORM_FIELDS = ("decision", "agree", "reject_draft", "reason", "edited", "confirm_zero")


def form_key(name: str, run_id: str | None) -> str:
    """Form widgets are keyed by run id so nothing typed for one draft leaks into another."""
    return f"{name}-{run_id or 'none'}"


def reset_case_state() -> None:
    for key in list(st.session_state.keys()):
        if any(str(key).startswith(f"{name}-") for name in FORM_FIELDS):
            del st.session_state[key]
    for key in ("result", "selected_ref", "submitted", "started_at"):
        st.session_state.pop(key, None)
    st.session_state.opened_citations = set()
    st.session_state.citations_viewed = 0
    st.session_state.chip_clicks = 0


def open_citation(ref: str, has_source: bool) -> None:
    """Chip click. ``citations_viewed`` counts unique facts whose source page was opened;
    rule chips and repeat clicks only increase ``chip_clicks``."""
    st.session_state.selected_ref = ref
    st.session_state.chip_clicks = st.session_state.get("chip_clicks", 0) + 1
    if has_source:
        opened = st.session_state.setdefault("opened_citations", set())
        opened.add(ref)
        st.session_state.citations_viewed = len(opened)


def page_view(text: str, quote: str) -> tuple[str, int | None]:
    """Page text with a ``>>`` marker on the line(s) containing ``quote`` (plain text)."""
    target = " ".join(quote.split())
    out, hit = [], None
    for i, line in enumerate(text.split("\n"), start=1):
        mark = bool(target) and target in " ".join(line.split())
        if mark and hit is None:
            hit = i
        out.append(f"{'>>' if mark else '  '} {i:>3} | {line}")
    return "\n".join(out), hit


def rule_rows(result: CaseResult) -> list[dict[str, str]]:
    rules = {r.rule_id: r for r in result.eval_result.rule_results}
    rows = []
    for r in result.eval_result.rule_results:
        if r.rule_id.endswith("_CAP"):
            continue
        cap = rules.get(f"{r.rule_id}_CAP")
        rows.append(
            {
                "rule": r.rule_id,
                "name": r.name,
                "value": fmt_value(r.value, r.unit) if r.value is not None else "not computed",
                "cap": fmt_value(cap.value, cap.unit) if cap is not None else "",
                "result": {True: "pass", False: "FAIL", None: "n/a"}[r.passed],
                "note": r.note,
                "rule version": r.rule_version,
            }
        )
    return rows


# --------------------------------------------------------------------------- panes


def memo_pane(result: CaseResult) -> None:
    st.subheader("Draft memo")
    section = None
    for i, stmt in enumerate(result.memo.statements):
        if stmt.section != section:
            section = stmt.section
            st.markdown(f"**{section or 'Memo'}**")
        st.text(stmt.text)
        refs = list(dict.fromkeys(stmt.fact_ids))
        sourced = {r for r in refs if (f := result.facts.get(r)) is not None and f.citations}
        if refs:
            cols = st.columns(min(len(refs), 6))
            for j, ref in enumerate(refs):
                cols[j % len(cols)].button(
                    ref,
                    key=f"chip-{i}-{ref}",
                    on_click=open_citation,
                    args=(ref, ref in sourced),
                    help="Open the source of this figure",
                )
    st.text(result.memo.decision_note)
    with st.expander("Full Markdown memo"):
        st.code(result.markdown(), language="markdown")


def source_pane(result: CaseResult) -> None:
    st.subheader("Source")
    st.caption(f"Citations opened this case: {st.session_state.get('citations_viewed', 0)}")
    ref = st.session_state.get("selected_ref")
    if not ref:
        st.info("Click a figure's tag (e.g. F08) in the memo to see its source page.")
        return
    rules = {r.rule_id: r for r in result.eval_result.rule_results}
    if ref in rules:
        r = rules[ref]
        value = fmt_value(r.value, r.unit) if r.value is not None else "not computed"
        st.text(
            f"{ref} {r.name} = {value}\ninputs: {', '.join(r.input_fact_ids) or 'none'}\n"
            f"rules version {r.rule_version}"
        )
        return
    fact = result.facts.get(ref)
    if fact is None:
        st.warning(f"{ref}: not found among extracted facts.")
        return
    st.text(f"{ref} {fact.name}: status {fact.status.value}")
    if not fact.citations:
        st.warning("No source page: this fact is missing.")
        return
    docs = {d.doc_id: d for d in injection.quarantine(result.documents, result.injection_findings)}
    for c in fact.citations:
        st.caption(f"{c.doc_id}, page {c.page}")
        st.text("Quoted: " + c.quote)
        doc = docs.get(c.doc_id)
        page = next((p for p in doc.pages if p.number == c.page), None) if doc else None
        if page is None:
            st.error("Cited page not found in the documents.")
            continue
        text, hit = page_view(page.text, c.quote)
        if hit is None:
            st.warning("Quote not found verbatim on this page — verify manually.")
        st.code(text, language=None)


def risk_pane(result: CaseResult) -> None:
    st.subheader("Risk flags")
    ev = result.eval_result
    label = "Rules-engine outcome (AI disabled)" if result.ai_disabled else "AI recommendation"
    st.metric(label, result.recommendation.value)
    reasons = ["AI_DISABLED"] if result.ai_disabled else list(ev.reasons)
    st.markdown("**Reasons (rules engine)**")
    for reason in reasons:
        st.text(f"- {reason}")
    if result.ai_disabled:
        st.warning("Kill-switch: AI drafting disabled (AI_DISABLED). Manual checklist shown.")
    if ev.deviations:
        st.markdown("**Deviations**")
        for d in ev.deviations:
            st.text(f"- {d}")
    if result.memo.risk_flags:
        st.markdown("**Flags**")
        for f in result.memo.risk_flags:
            st.text(f"- {f}")
    abstained = [f for f in result.facts.values() if f.status is not FactStatus.OK]
    if abstained:
        st.markdown("**Missing / conflicting facts (abstained)**")
        for f in abstained:
            st.text(f"- {f.id} {f.name}: {f.status.value}")
    if result.injection_findings:
        st.markdown("**Quarantined lines (possible instructions, not followed)**")
        for f in result.injection_findings:
            st.text(f"- {f.doc_id} p.{f.page} ({f.pattern})")
    if result.fallback_reason:
        st.text(f"Writer fallback: {result.fallback_reason}")
    st.caption(f"Writer: {result.writer_used}")


def decision_form(result: CaseResult) -> None:
    st.subheader("Your decision")
    run = result.audit_record or {}
    run_id = run.get("run_id")
    if st.session_state.get("submitted"):
        rec = st.session_state.submitted
        st.success(
            f"Recorded: {rec['officer_decision']} (memo {rec['officer_action']}, edit rate "
            f"{rec['officer_edit_rate']:.2%}). Run id {rec['run_id']}."
        )
        return
    ai_rec = None if result.ai_disabled else result.recommendation
    md = result.markdown()
    viewed = st.session_state.get("citations_viewed", 0)
    if viewed == 0:
        st.warning("You have not opened any citations yet. Verify the key figures before agreeing.")
    if ai_rec is None:
        st.info("No AI recommendation (kill-switch): there is nothing to agree with or override.")

    def k(name: str) -> str:
        return form_key(name, run_id)

    with st.form(k("form")):
        decision = st.radio(
            "Credit decision",
            list(DECISION_LABELS),
            format_func=DECISION_LABELS.get,
            key=k("decision"),
            index=None,
        )
        agree = st.radio(
            "Do you agree with the AI recommendation?",
            [AGREE, DISAGREE],
            key=k("agree"),
            index=None,
            disabled=ai_rec is None,
        )
        reject = st.checkbox("Reject the draft memo", key=k("reject_draft"))
        reason = st.text_area(
            "Reason (required if you disagree, override or reject)", key=k("reason")
        )
        edited = st.text_area("Edit the memo (optional)", value=md, height=300, key=k("edited"))
        confirm = st.checkbox(
            "I agree without opening any citation and have verified the figures another way",
            key=k("confirm_zero"),
        )
        submitted = st.form_submit_button("Submit decision", key="submit_decision")
    if not submitted:
        return
    if decision is None:
        st.error("Choose a credit decision.")
        return
    if ai_rec is not None and agree is None:
        st.error("Say whether you agree or disagree with the AI recommendation.")
        return
    agrees = ai_rec is not None and agree == AGREE
    if agrees and st.session_state.get("citations_viewed", 0) == 0 and not confirm:
        st.error(
            "Automation-bias check: open at least one citation, or tick the confirmation, "
            "before agreeing with the AI."
        )
        return
    if not run_id:
        st.error("No audit run id for this draft; re-run the copilot.")
        return
    try:
        action = review.OfficerAction(
            run_id=run_id,
            case_id=result.memo.case_id,
            decision=review.Decision(decision),
            agrees_with_ai=agrees,
            reason=reason or "",
            reject_draft=bool(reject),
            edited_memo=None if edited == md else edited,
            citations_viewed=st.session_state.get("citations_viewed", 0),
            time_on_case_s=time.time() - st.session_state.get("started_at", time.time()),
        )
        record = review.log_officer_action(
            action,
            md,
            ai_rec,
            result.audit_path or audit.default_audit_path(),
            run_memo_sha256=run.get("memo_sha256"),
            verify_run=True,
        )
    except review.ReviewValidationError as exc:
        st.error(str(exc))
        return
    st.session_state.submitted = record
    st.rerun()


# --------------------------------------------------------------------------- page


def main() -> None:
    st.set_page_config(page_title="Credit Memo Copilot", layout="wide")
    st.session_state.setdefault("citations_viewed", 0)
    st.session_state.setdefault("opened_citations", set())
    st.session_state.setdefault("chip_clicks", 0)
    st.title("Credit Memo Copilot — officer review")
    st.warning(DISCLOSURE)

    with st.sidebar:
        st.header("Case")
        case_id = st.selectbox("Golden case (synthetic)", list_cases(), key="case")
        writer = st.radio(
            "Writer",
            writer_options(),
            key="writer",
            help="Claude is offered only when ANTHROPIC_API_KEY is set.",
        )
        if st.button("Run copilot", key="run", type="primary"):
            reset_case_state()
            with st.spinner("Drafting..."):
                st.session_state.result = run_case(
                    CASES_DIR / case_id, make_writer(writer), audit.default_audit_path()
                )
            st.session_state.started_at = time.time()
        st.divider()
        st.markdown("**Kill-switch**")
        st.text(killswitch_status())
        st.markdown("**Audit log**")
        path = audit.default_audit_path()
        st.caption(str(path))
        if st.button("Verify audit chain", key="verify"):
            if not path.is_file():
                st.info("No audit log yet.")
            else:
                ok, bad = audit.verify_chain(path)
                if ok:
                    st.success("Audit chain intact.")
                else:
                    st.error(f"Audit chain broken at line {bad}.")

    result: CaseResult | None = st.session_state.get("result")
    if result is None:
        st.info("Pick a case and click **Run copilot**.")
        return
    if result.memo.case_id != case_id:
        st.caption(f"Showing {result.memo.case_id}; click Run copilot to load {case_id}.")

    left, middle, right = st.columns([5, 4, 3])
    with left:
        memo_pane(result)
    with middle:
        source_pane(result)
    with right:
        risk_pane(result)
        st.markdown("**Rule computations**")
        st.table(rule_rows(result))
    st.divider()
    decision_form(result)


main()
