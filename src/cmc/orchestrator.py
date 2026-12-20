"""End-to-end pipeline for one loan file.

load + extract -> injection.detect -> quarantine (copy for any LLM) -> build_flags ->
rules engine -> kill-switch? (manual checklist, no AI) : writer -> guardrail validation ->
audit.

Invariants enforced here:

- the memo's recommendation always equals the rules engine's (never the LLM's);
- a memo that fails the citation check or contains final-decision language is replaced by
  the deterministic template (recorded as a fallback);
- with the kill-switch on (globally or for the product) no AI writer is called: the officer
  gets the manual checklist and the recommendation is ``REFER`` with reason ``AI_DISABLED``.

CLI: ``python -m cmc.orchestrator data/golden/c01 [--writer template|claude] [--out memo.md]``
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from cmc import audit
from cmc.agents import extract_case
from cmc.guardrails import abstain, citations, decision_language, injection, killswitch
from cmc.guardrails.citations import CitationReport
from cmc.guardrails.injection import InjectionFinding
from cmc.models import (
    Document,
    Fact,
    FactStatus,
    Memo,
    MemoStatement,
    Recommendation,
    StatementKind,
)
from cmc.rules.engine import DEFAULT_POLICY_PATH, EvalResult, Policy, evaluate
from cmc.writer.base import (
    MemoWriter,
    WriteOutcome,
    WriterContext,
    fact_text,
    render_markdown,
    write_outcome,
)
from cmc.writer.prompts import NARRATIVE_SCHEMA, PROMPT_VERSION, SYSTEM_PROMPT, USER_TEMPLATE
from cmc.writer.template_writer import FACT_LABELS, TemplateWriter

AI_DISABLED = "AI_DISABLED"
MANUAL_WRITER = "manual_checklist"
S_MANUAL = "Manual checklist"
S_MANUAL_NOTE = "Kill-switch"
# Policy constants allowed in memo text without a citation. Kept empty: windows and
# thresholds are written in words. Anything added here is logged in the audit record.
EXTRA_ALLOWED: tuple = ()


@dataclass(frozen=True)
class CaseResult:
    memo: Memo
    facts: dict[str, Fact]
    eval_result: EvalResult
    injection_findings: tuple[InjectionFinding, ...]
    citation_report: CitationReport
    writer_used: str
    fallback_reason: str | None
    ai_disabled: bool
    latency_ms: int
    documents: dict[str, Document] = field(default_factory=dict, repr=False)
    audit_record: dict | None = field(default=None, repr=False)
    audit_path: Path | None = None

    @property
    def recommendation(self) -> Recommendation:
        return self.memo.recommendation

    def markdown(self) -> str:
        return render_markdown(
            self.memo, self.facts, self.eval_result.rule_results, self.injection_findings
        )


def _killswitch_scope(product: str | None, env: Mapping[str, str] | None) -> str | None:
    """``"global"``, ``"product:<P>"``, ``"product:unknown"`` or None (AI enabled).

    Fails closed: if any per-product switch is set and the product cannot be read (F03
    MISSING / CONFLICT), the file is treated as disabled."""
    if killswitch.ai_disabled(None, env):
        return "global"
    if product and killswitch.ai_disabled(product, env):
        return f"product:{product}"
    if not product:
        environ = os.environ if env is None else env
        if environ.get(killswitch.ENV_PRODUCTS, "").strip(" ,"):
            return "product:unknown"
    return None


def manual_memo(case_id: str, facts: Mapping[str, Fact]) -> Memo:
    """Kill-switch memo: the manual checklist, no AI narrative, REFER (AI_DISABLED)."""
    stmts = [
        MemoStatement(
            "AI drafting is disabled by the kill-switch (AI_DISABLED). No AI recommendation "
            "has been produced; the file follows the conventional manual process.",
            (),
            StatementKind.RISK,
            S_MANUAL_NOTE,
        ),
        MemoStatement(
            "Status: REFER (AI_DISABLED) — manual underwriting required; this is not an AI "
            "recommendation.",
            (),
            StatementKind.RECOMMENDATION,
            S_MANUAL_NOTE,
        ),
    ]
    # Fact lines are rebuilt here (digit-safe formatting, source pages via citation links);
    # the officer checks are taken verbatim from the kill-switch checklist.
    for f in facts.values():
        label = FACT_LABELS.get(f.name, f.name)
        stmts.append(
            MemoStatement(
                f"Verify {label}: {fact_text(f)} [{f.id}]", (f.id,), StatementKind.FACT, S_MANUAL
            )
        )
    checks = killswitch.manual_checklist({}, None).split("Officer checks:", 1)[-1]
    for line in checks.splitlines():
        line = line.strip()
        if line.startswith("- [ ] "):
            stmts.append(
                MemoStatement(line[len("- [ ] ") :], (), StatementKind.NARRATIVE, S_MANUAL)
            )
    return Memo(case_id, tuple(stmts), Recommendation.REFER, (AI_DISABLED,), MANUAL_WRITER)


def _sha256(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


def _policy_sha256(policy: Policy | None) -> str:
    """Hash of the policy file in use (or of the in-memory Policy object when one is passed)."""
    if policy is None:
        return _sha256(Path(DEFAULT_POLICY_PATH).read_bytes())
    return _sha256(repr(policy))


def prompt_sha256() -> str:
    """Hash of the full prompt contract (system prompt, user template, output schema)."""
    return _sha256(
        SYSTEM_PROMPT
        + "\x00"
        + USER_TEMPLATE
        + "\x00"
        + json.dumps(NARRATIVE_SCHEMA, sort_keys=True)
    )


def _decision_violations(memo: Memo) -> list[str]:
    return [v.phrase for st in memo.statements for v in decision_language.enforce(st.text)[1]]


def run_case(
    case_dir: str | Path,
    writer: MemoWriter | None = None,
    audit_path: str | Path | None = None,
    *,
    policy: Policy | None = None,
    env: Mapping[str, str] | None = None,
    write_audit: bool = True,
) -> CaseResult:
    t0 = time.perf_counter()
    case_dir = Path(case_dir)
    ex = extract_case(case_dir)
    findings = tuple(injection.detect(ex.documents))
    quarantined = tuple(injection.quarantine(ex.documents, findings))
    conflicts = [f.name for f in ex.facts.values() if f.status is FactStatus.CONFLICT]
    flags = abstain.build_flags(findings, ex.missing_docs, conflicts)
    ev = evaluate(ex.facts, policy, flags)
    product_fact = ex.facts.get("F03")
    product = (
        str(product_fact.value)
        if product_fact is not None and product_fact.status is FactStatus.OK
        else None
    )
    scope = _killswitch_scope(product, env)
    disabled = scope is not None
    requested = getattr(writer, "name", "template") if writer is not None else "template"
    fallback: str | None = None
    attempts = 0
    model = prompt_version = None
    pii_counts: Mapping[str, int] = {}

    if disabled:
        memo = manual_memo(ex.case_id, ex.facts)
        writer_used = MANUAL_WRITER
    else:
        ctx = WriterContext(
            case_id=ex.case_id,
            product=product,
            facts=ex.facts,
            eval_result=ev,
            injection_findings=findings,
            missing_docs=tuple(ex.missing_docs),
            quarantined_documents=quarantined,
        )
        chosen = writer or TemplateWriter()
        try:
            outcome = write_outcome(chosen, ctx)
        except Exception as exc:  # a broken writer must never block the officer's memo
            if isinstance(chosen, TemplateWriter):
                raise
            outcome = WriteOutcome(
                TemplateWriter().write(ctx), "template", f"writer_exception:{type(exc).__name__}"
            )
        memo, writer_used, fallback = outcome.memo, outcome.writer_used, outcome.fallback_reason
        attempts, model = outcome.attempts, outcome.model
        prompt_version, pii_counts = outcome.prompt_version, outcome.pii_redactions
        # Guardrail validation of whatever the writer produced.
        problems = []
        if memo.recommendation is not ev.recommendation:
            problems.append("recommendation_mismatch")
        report = citations.validate(memo, ex.facts, ev.rule_results, extra_allowed=EXTRA_ALLOWED)
        if not report.ok:
            problems.append("unsupported_statements")
        if writer_used != "template" and _decision_violations(memo):
            problems.append("decision_language")
        if problems and writer_used != "template":
            memo = TemplateWriter().write(ctx)
            writer_used = "template"
            fallback = ";".join(filter(None, [fallback, *problems]))
        elif problems:
            raise RuntimeError(f"template memo failed guardrails for {ex.case_id}: {problems}")

    report = citations.validate(memo, ex.facts, ev.rule_results, extra_allowed=EXTRA_ALLOWED)
    latency_ms = int((time.perf_counter() - t0) * 1000)
    used_prompt = prompt_version or (PROMPT_VERSION if attempts else None)
    record = audit.build_record(
        run_id=str(uuid.uuid4()),
        case_id=ex.case_id,
        memo_sha256=_sha256(json.dumps(memo.to_dict(), sort_keys=True, ensure_ascii=False)),
        policy_sha256=_policy_sha256(policy),
        prompt_sha256=prompt_sha256() if used_prompt else None,
        input_hash=audit.input_hash(case_dir),
        policy_version=ev.policy_version,
        rule_versions=sorted({r.rule_version for r in ev.rule_results}),
        prompt_version=used_prompt,
        model=model if attempts or requested != "template" else None,
        writer_requested=requested,
        writer_used=writer_used,
        writer_attempts=attempts,
        fallback_reason=fallback,
        ai_disabled=disabled,
        killswitch_scope=scope,
        recommendation=memo.recommendation.value,
        engine_recommendation=ev.recommendation.value,
        recommendation_reasons=[AI_DISABLED] if disabled else list(ev.reasons),
        risk_flags=list(memo.risk_flags),
        deviations=list(ev.deviations),
        injection_findings=[
            {"doc_id": f.doc_id, "page": f.page, "pattern": f.pattern} for f in findings
        ],
        citation_report={
            "total_statements": report.total_statements,
            "unsupported_count": report.unsupported_count,
            "unsupported_rate": report.unsupported_rate,
        },
        extra_allowed=[str(v) for v in EXTRA_ALLOWED],
        pii_redactions=dict(pii_counts),
        latency_ms=latency_ms,
    )
    written = audit.append_record(record, audit_path) if write_audit else None
    return CaseResult(
        memo=memo,
        facts=dict(ex.facts),
        eval_result=ev,
        injection_findings=findings,
        citation_report=report,
        writer_used=writer_used,
        fallback_reason=fallback,
        ai_disabled=disabled,
        latency_ms=latency_ms,
        documents=dict(ex.documents),
        audit_record=record,
        audit_path=written,
    )


def _make_writer(kind: str) -> MemoWriter:
    if kind == "claude":
        from cmc.writer.claude_writer import ClaudeWriter

        return ClaudeWriter()
    return TemplateWriter()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m cmc.orchestrator",
        description="Draft a cited credit memo for one case folder (AI recommends; the "
        "credit officer decides).",
    )
    parser.add_argument("case_dir", help="case folder, e.g. data/golden/c01")
    parser.add_argument("--writer", choices=("template", "claude"), default="template")
    parser.add_argument("--out", help="write the Markdown memo here instead of stdout")
    parser.add_argument("--audit", help="audit JSONL path (default: audit/audit_log.jsonl)")
    args = parser.parse_args(argv)

    result = run_case(args.case_dir, _make_writer(args.writer), args.audit)
    md = result.markdown()
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(md)
    status = (
        f"case={result.memo.case_id} recommendation={result.recommendation.value} "
        f"writer={result.writer_used} fallback={result.fallback_reason} "
        f"ai_disabled={result.ai_disabled} unsupported={result.citation_report.unsupported_count}"
    )
    print(status, file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
