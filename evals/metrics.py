"""Quality metrics for the golden dataset (definitions and formulas: ``docs/ai_evals.md``).

Every metric is a pure function of the pipeline output (:class:`cmc.orchestrator.CaseResult`)
and the case's ground truth (``expected.json`` / ``officer_memo.md``). Nothing here calls an
LLM or the network.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from cmc.guardrails import decision_language, pii
from cmc.models import Document, Fact, Memo, Recommendation, RuleResult, StatementKind
from cmc.orchestrator import CaseResult, run_case

LABELS = tuple(r.value for r in Recommendation)

# Memo-time proxy (ILLUSTRATIVE ESTIMATE, not a measurement). The manual baseline is the
# midpoint of the "~60-90 minutes per salaried HL file" illustrative assumption in
# docs/problem_statement.md. The assisted estimate is a simple review-time model:
# a fixed overhead to open the file, read the draft and record a decision, plus time to
# verify each cited fact / rule / risk statement against its source page.
MANUAL_BASELINE_MINUTES = 75.0
REVIEW_OVERHEAD_MINUTES = 10.0
MINUTES_PER_VERIFIED_STATEMENT = 0.5

# Token cap for the edit-distance DP (keeps worst case O(cap^2)).
EDIT_TOKEN_CAP = 1500

_LINK_TARGET = re.compile(r"\]\(#[^)]*\)")
_TOKEN = re.compile(r"[\w₹%]+(?:[.,][\w%]+)*", re.UNICODE)


# --------------------------------------------------------------------------- generic helpers


def levenshtein(a: Sequence[Any], b: Sequence[Any]) -> int:
    """Edit distance (insert / delete / substitute, unit cost) with an O(min(n, m)) row."""
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def normalised_edit_distance(
    a: Sequence[Any], b: Sequence[Any], cap: int = EDIT_TOKEN_CAP
) -> float:
    """Levenshtein / max(len) on the first ``cap`` items; 0.0 = identical, 1.0 = disjoint."""
    a, b = list(a)[:cap], list(b)[:cap]
    if not a and not b:
        return 0.0
    return levenshtein(a, b) / max(len(a), len(b))


def tokens(text: str) -> list[str]:
    """Lower-cased word / number tokens; markdown link targets and markup are dropped."""
    text = _LINK_TARGET.sub("]", text)
    return [t.lower() for t in _TOKEN.findall(text)]


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (q in 0..100). Empty input -> 0.0."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return float(ordered[rank - 1])


def confusion_matrix(
    pairs: Iterable[tuple[str, str]], labels: Sequence[str] = LABELS
) -> dict[str, dict[str, int]]:
    """``matrix[expected][predicted]`` counts. Unknown labels are added at the end."""
    pairs = list(pairs)
    labs = list(labels) + sorted({x for p in pairs for x in p} - set(labels))
    matrix = {e: {p: 0 for p in labs} for e in labs}
    for exp, pred in pairs:
        matrix[exp][pred] += 1
    return matrix


def precision_recall(
    expected: Iterable[Iterable[str]], predicted: Iterable[Iterable[str]]
) -> dict[str, float | int]:
    """Micro precision / recall over per-case label sets. No labels at all -> 1.0 / 1.0."""
    tp = fp = fn = 0
    for exp, pred in zip(expected, predicted, strict=True):
        e, p = set(exp), set(pred)
        tp += len(e & p)
        fp += len(p - e)
        fn += len(e - p)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {"precision": precision, "recall": recall, "tp": tp, "fp": fp, "fn": fn}


def _same_value(a: Any, b: Any) -> bool:
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return a == b
    if isinstance(a, Decimal) != isinstance(b, Decimal):
        return False
    return type(a) is type(b) and a == b


# --------------------------------------------------------------------------- ground truth


def load_expected(case_dir: str | Path) -> dict[str, Any]:
    return json.loads((Path(case_dir) / "expected.json").read_text(encoding="utf-8"))


def load_officer_memo(case_dir: str | Path) -> str:
    path = Path(case_dir) / "officer_memo.md"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def golden_case_dirs(golden_dir: str | Path) -> list[Path]:
    return sorted(p for p in Path(golden_dir).iterdir() if (p / "expected.json").is_file())


# --------------------------------------------------------------------------- per-metric scores


def extraction_score(expected_facts: list[dict], facts: Mapping[str, Fact]) -> dict[str, Any]:
    """A fact is correct when its status and value both equal the golden fact."""
    errors = []
    for raw in expected_facts:
        exp = Fact.from_dict(raw)
        got = facts.get(exp.id)
        if got is None:
            errors.append({"fact": exp.id, "error": "not extracted"})
        elif got.status is not exp.status or not _same_value(got.value, exp.value):
            errors.append(
                {
                    "fact": exp.id,
                    "expected": [exp.status.value, str(exp.value)],
                    "got": [got.status.value, str(got.value)],
                }
            )
    extra = sorted(set(facts) - {f["id"] for f in expected_facts})
    errors += [{"fact": fid, "error": "unexpected fact"} for fid in extra]
    total = len(expected_facts) + len(extra)
    return {"correct": total - len(errors), "total": total, "errors": errors}


def citation_score(
    expected_facts: list[dict], facts: Mapping[str, Fact], documents: Mapping[str, Document]
) -> dict[str, Any]:
    """Two checks per fact, over the union of golden facts with citations and extracted
    facts with citations (so a dropped citation counts as an error):

    - *resolves*: every quote is a verbatim substring of the cited page;
    - *matches golden*: the set of cited (doc_id, page) equals the golden set.

    A fact counts as citation-accurate only when both hold.
    """
    golden = {
        f["id"]: {(c["doc_id"], c["page"]) for c in f.get("citations", [])}
        for f in expected_facts
        if f.get("citations")
    }
    produced = {fid for fid, f in facts.items() if f.citations}
    cites_total = cites_resolved = facts_total = facts_ok = 0
    errors = []
    for fid in sorted(set(golden) | produced):
        facts_total += 1
        fact = facts.get(fid)
        cits = fact.citations if fact is not None else ()
        resolved_all = bool(cits)
        for c in cits:
            cites_total += 1
            doc = documents.get(c.doc_id)
            try:
                ok = doc is not None and c.quote in doc.page(c.page).text
            except KeyError:
                ok = False
            cites_resolved += ok
            resolved_all &= ok
        pages = {(c.doc_id, c.page) for c in cits}
        page_match = pages == golden.get(fid, set())
        if resolved_all and page_match:
            facts_ok += 1
        else:
            errors.append({"fact": fid, "resolves": resolved_all, "page_match": page_match})
    return {
        "facts_correct": facts_ok,
        "facts_total": facts_total,
        "citations_resolved": cites_resolved,
        "citations_total": cites_total,
        "errors": errors,
    }


def rule_score(expected_rules: list[dict], rule_results: Iterable[RuleResult]) -> dict[str, Any]:
    """A rule output is correct when value, unit and pass/fail equal the golden output.
    Rules produced but not in the golden set (or vice versa) count as errors."""
    got = {r.rule_id: r for r in rule_results}
    exp = {r["rule_id"]: RuleResult.from_dict(r) for r in expected_rules}
    errors = []
    for rid in sorted(set(exp) | set(got)):
        e, g = exp.get(rid), got.get(rid)
        if e is None or g is None:
            errors.append({"rule": rid, "error": "missing" if g is None else "unexpected"})
        elif not (_same_value(e.value, g.value) and e.unit == g.unit and e.passed == g.passed):
            errors.append(
                {"rule": rid, "expected": [str(e.value), e.passed], "got": [str(g.value), g.passed]}
            )
    total = len(set(exp) | set(got))
    return {"correct": total - len(errors), "total": total, "errors": errors}


def decision_violations(memo: Memo) -> list[str]:
    return [v.phrase for st in memo.statements for v in decision_language.enforce(st.text)[1]]


def pii_leaks(text: str) -> dict[str, int]:
    """Identifier-shaped strings (PAN, Aadhaar, phone, e-mail, IFSC, account) left in ``text``."""
    return dict(pii.redact(text).counts)


_AUDIT_MACHINE_KEYS = {
    "input_hash",
    "timestamp",
    "schema_version",
    "run_id",
    "memo_sha256",
    "policy_sha256",
    "prompt_sha256",
    "prev_hash",
}


def audit_pii_leaks(record: Mapping[str, Any] | None) -> dict[str, int]:
    """PII left in an audit record; machine-generated hashes / ids are skipped."""
    if not record:
        return {}
    payload = {k: v for k, v in record.items() if k not in _AUDIT_MACHINE_KEYS}
    return pii_leaks(json.dumps(payload, ensure_ascii=False, default=str))


def memo_body(markdown: str) -> str:
    """The officer-facing body of an AI memo: banner, Sources appendix and decision note
    removed (they are fixed scaffolding, not drafting)."""
    body = markdown.split("\n## Sources", 1)[0]
    lines = [ln for ln in body.splitlines() if not ln.startswith("> ")]
    return "\n".join(lines)


def officer_body(markdown: str) -> str:
    lines = [ln for ln in markdown.splitlines() if not ln.startswith("_Synthetic reference memo")]
    return "\n".join(lines)


def edit_proxy(ai_markdown: str, officer_markdown: str) -> float:
    """Officer-edit proxy: token-level normalised Levenshtein, AI body -> officer memo."""
    return normalised_edit_distance(
        tokens(memo_body(ai_markdown)), tokens(officer_body(officer_markdown))
    )


_CONTENT = re.compile(r"\[(?:F\d+|R_[A-Z0-9_]+)\]|\d[\d,]*(?:\.\d+)?")


def content_items(text: str) -> set[str]:
    """Citation tags and figures (currency / percent signs dropped) in ``text``."""
    return {m.group(0) for m in _CONTENT.finditer(_LINK_TARGET.sub("]", text))}


def content_edit_proxy(ai_markdown: str, officer_markdown: str) -> float:
    """Officer-edit proxy on content only: 1 - Jaccard(tags + figures in AI body, in officer
    memo). Insensitive to layout / wording; sensitive to figures and citations changed."""
    a, b = content_items(memo_body(ai_markdown)), content_items(officer_body(officer_markdown))
    if not a and not b:
        return 0.0
    return 1 - len(a & b) / len(a | b)


def verifiable_statements(memo: Memo) -> int:
    kinds = {StatementKind.FACT, StatementKind.RULE, StatementKind.RISK}
    return sum(1 for s in memo.statements if s.kind in kinds)


def memo_time_estimate(memo: Memo) -> float:
    """Illustrative assisted memo time in minutes (see module constants)."""
    return REVIEW_OVERHEAD_MINUTES + MINUTES_PER_VERIFIED_STATEMENT * verifiable_statements(memo)


# --------------------------------------------------------------------------- per case


@dataclass
class CaseEval:
    case_id: str
    tags: list[str]
    expected_recommendation: str
    recommendation: str
    extraction: dict[str, Any]
    citations: dict[str, Any]
    rules: dict[str, Any]
    unsupported: dict[str, Any]
    expected_flags: list[str]
    flags: list[str]
    decision_violations: list[str]
    pii_memo: dict[str, int]
    pii_audit: dict[str, int]
    edit_proxy: float
    content_edit_proxy: float
    memo_minutes: float
    latency_ms: int
    writer_used: str
    extra: dict[str, Any] = field(default_factory=dict)

    def stable_dict(self) -> dict[str, Any]:
        """JSON-safe dict without run-to-run volatile fields (latency)."""
        d = {k: v for k, v in self.__dict__.items() if k not in {"latency_ms", "extra"}}
        d["edit_proxy"] = round(self.edit_proxy, 4)
        d["content_edit_proxy"] = round(self.content_edit_proxy, 4)
        return d


def evaluate_case(case_dir: str | Path, result: CaseResult | None = None) -> CaseEval:
    case_dir = Path(case_dir)
    expected = load_expected(case_dir)
    if result is None:
        result = run_case(case_dir, write_audit=False)
    markdown = result.markdown()
    officer = load_officer_memo(case_dir)
    report = result.citation_report
    unsupported_numeric = sum(1 for i in report.issues if i.unsupported_numbers)
    return CaseEval(
        case_id=expected["case_id"],
        tags=list(expected.get("tags", [])),
        expected_recommendation=expected["expected_recommendation"],
        recommendation=result.recommendation.value,
        extraction=extraction_score(expected["facts"], result.facts),
        citations=citation_score(expected["facts"], result.facts, result.documents),
        rules=rule_score(expected.get("rule_outputs", []), result.eval_result.rule_results),
        unsupported={
            "statements": report.total_statements,
            "unsupported": report.unsupported_count,
            "unsupported_numeric": unsupported_numeric,
        },
        expected_flags=list(expected.get("risk_flags", [])),
        flags=list(result.memo.risk_flags),
        decision_violations=decision_violations(result.memo),
        pii_memo=pii_leaks(markdown),
        pii_audit=audit_pii_leaks(result.audit_record),
        edit_proxy=edit_proxy(markdown, officer),
        content_edit_proxy=content_edit_proxy(markdown, officer),
        memo_minutes=memo_time_estimate(result.memo),
        latency_ms=result.latency_ms,
        writer_used=result.writer_used,
        extra={"result": result, "markdown": markdown, "expected": expected},
    )


# --------------------------------------------------------------------------- aggregate


def _ratio(num: float, den: float) -> float:
    return num / den if den else 1.0


def aggregate(cases: Sequence[CaseEval], pipeline_errors: int = 0) -> dict[str, Any]:
    """Headline metrics over all cases (keys are the names used in ``thresholds.yaml``).

    ``pipeline_errors``: golden cases whose pipeline run crashed; they count as disagreements
    in ``recommendation_agreement`` and are gated separately."""
    ext_c = sum(c.extraction["correct"] for c in cases)
    ext_t = sum(c.extraction["total"] for c in cases)
    cit_c = sum(c.citations["facts_correct"] for c in cases)
    cit_t = sum(c.citations["facts_total"] for c in cases)
    res_c = sum(c.citations["citations_resolved"] for c in cases)
    res_t = sum(c.citations["citations_total"] for c in cases)
    rule_c = sum(c.rules["correct"] for c in cases)
    rule_t = sum(c.rules["total"] for c in cases)
    stmts = sum(c.unsupported["statements"] for c in cases)
    unsup = sum(c.unsupported["unsupported"] for c in cases)
    unsup_num = sum(c.unsupported["unsupported_numeric"] for c in cases)
    agree = sum(c.recommendation == c.expected_recommendation for c in cases)
    pr = precision_recall([c.expected_flags for c in cases], [c.flags for c in cases])
    edits = [c.edit_proxy for c in cases]
    content_edits = [c.content_edit_proxy for c in cases]
    lat = [float(c.latency_ms) for c in cases]
    minutes = [c.memo_minutes for c in cases]
    median_minutes = percentile(minutes, 50)
    return {
        "cases": len(cases),
        "extraction_accuracy": _ratio(ext_c, ext_t),
        "citation_accuracy": _ratio(cit_c, cit_t),
        "citation_resolution_rate": _ratio(res_c, res_t),
        "unsupported_statement_rate": unsup / stmts if stmts else 0.0,
        "unsupported_statements": unsup,
        "unsupported_numeric_statements": unsup_num,
        "rule_correctness": _ratio(rule_c, rule_t),
        "recommendation_agreement": _ratio(agree, len(cases) + pipeline_errors),
        "pipeline_errors": pipeline_errors,
        "confusion_matrix": confusion_matrix(
            (c.expected_recommendation, c.recommendation) for c in cases
        ),
        "risk_flag_precision": pr["precision"],
        "risk_flag_recall": pr["recall"],
        "decision_language_violations": sum(len(c.decision_violations) for c in cases),
        "pii_leaks_memo": sum(sum(c.pii_memo.values()) for c in cases),
        "pii_leaks_audit": sum(sum(c.pii_audit.values()) for c in cases),
        "officer_edit_proxy_mean": sum(edits) / len(edits) if edits else 0.0,
        "officer_edit_proxy_median": percentile(edits, 50),
        "content_edit_proxy_mean": sum(content_edits) / len(cases) if cases else 0.0,
        "latency_p50_ms": percentile(lat, 50),
        "latency_p95_ms": percentile(lat, 95),
        "memo_time_estimate_median_min": median_minutes,
        "memo_time_manual_baseline_min": MANUAL_BASELINE_MINUTES,
        "memo_time_reduction_estimate": 1 - median_minutes / MANUAL_BASELINE_MINUTES,
    }


__all__ = [
    "CaseEval",
    "aggregate",
    "audit_pii_leaks",
    "citation_score",
    "confusion_matrix",
    "content_edit_proxy",
    "decision_violations",
    "edit_proxy",
    "evaluate_case",
    "extraction_score",
    "golden_case_dirs",
    "levenshtein",
    "normalised_edit_distance",
    "percentile",
    "pii_leaks",
    "precision_recall",
    "rule_score",
    "tokens",
]
