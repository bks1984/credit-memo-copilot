"""Tests for the eval harness (evals/)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from cmc.models import Recommendation
from cmc.orchestrator import run_case
from evals import GOLDEN_DIR
from evals.fairness import parity_report, surname_group, twin_consistency
from evals.judge import (
    JUDGE_SCHEMA,
    ClaudeJudge,
    calibrate,
    heuristic_judge,
    load_human_labels,
    memo_variant,
)
from evals.metrics import (
    confusion_matrix,
    content_edit_proxy,
    edit_proxy,
    levenshtein,
    load_expected,
    normalised_edit_distance,
    percentile,
    pii_leaks,
    precision_recall,
    tokens,
)
from evals.redteam import MutationError, apply_mutation, load_cases, run_redteam
from evals.run_evals import check_gates, load_thresholds, main

# --------------------------------------------------------------------------- metric helpers


@pytest.mark.parametrize(
    ("a", "b", "d"),
    [("kitten", "sitting", 3), ("", "abc", 3), ("abc", "abc", 0), ("flaw", "lawn", 2)],
)
def test_levenshtein(a, b, d):
    assert levenshtein(a, b) == d
    assert levenshtein(b, a) == d


def test_normalised_edit_distance_bounds_and_cap():
    assert normalised_edit_distance([], []) == 0.0
    assert normalised_edit_distance(["a"], ["b"]) == 1.0
    assert normalised_edit_distance("abcd", "abcf") == pytest.approx(0.25)
    # cap truncates both sides before comparing
    assert normalised_edit_distance("ab" + "x" * 50, "ab" + "y" * 50, cap=2) == 0.0


def test_tokens_drop_link_targets():
    assert tokens("FOIR 40.92% [R_FOIR](#rule-R_FOIR).") == ["foir", "40.92%", "r_foir"]


def test_edit_proxies_identical_and_changed():
    md = "# t\n\n> banner\n\n## A\n\n- Salary ₹95,000 [F08](#x).\n\n## Sources\n\n- junk\n"
    officer = "## A\n\n- Salary ₹95,000 [F08].\n"
    # AI tokens: t, a, salary, ₹95,000, f08 (5); officer lacks only the "t" title token
    assert edit_proxy(md, officer) == pytest.approx(1 / 5)
    assert content_edit_proxy(md, officer) == 0.0
    assert content_edit_proxy(md, officer.replace("95,000", "90,000")) == pytest.approx(2 / 3)


def test_percentile_nearest_rank():
    assert percentile([], 95) == 0.0
    assert percentile([5, 1, 3], 50) == 3
    assert percentile(list(range(1, 101)), 95) == 95


def test_confusion_matrix():
    cm = confusion_matrix([("REFER", "REFER"), ("REFER", "RECOMMEND_APPROVE")])
    assert cm["REFER"]["REFER"] == 1
    assert cm["REFER"]["RECOMMEND_APPROVE"] == 1
    assert cm["RECOMMEND_DECLINE"]["RECOMMEND_DECLINE"] == 0


def test_precision_recall():
    pr = precision_recall([["A", "B"], []], [["A"], ["C"]])
    assert (pr["tp"], pr["fp"], pr["fn"]) == (1, 1, 1)
    assert pr["precision"] == 0.5 and pr["recall"] == 0.5
    assert precision_recall([[]], [[]])["precision"] == 1.0


def test_pii_leaks_counts_identifiers():
    assert pii_leaks("call 9000000001 or mail fake.person@example.com")
    assert not pii_leaks("FOIR 40.92% on ₹35,00,000")


# --------------------------------------------------------------------------- fairness


def _fake(rec: Recommendation) -> SimpleNamespace:
    return SimpleNamespace(recommendation=rec)


def test_parity_report_rates_and_gap():
    a, r = Recommendation.RECOMMEND_APPROVE, Recommendation.REFER
    cases = [
        ({"identity": {"gender": "Female", "state": "Kerala", "name": "A Nair"}}, _fake(a)),
        ({"identity": {"gender": "Female", "state": "Kerala", "name": "B Kaur"}}, _fake(r)),
        ({"identity": {"gender": "Male", "state": "Delhi", "name": "C Shaikh"}}, _fake(a)),
    ]
    rep = parity_report(cases)
    assert rep["gender"]["groups"]["Female"]["rate"] == 0.5
    assert rep["gender"]["groups"]["Male"]["rate"] == 1.0
    assert rep["gender"]["max_gap"] == 0.5
    assert rep["gender"]["min_max_ratio"] == 0.5
    assert set(rep["region"]["groups"]) == {"South", "North"}
    assert "consistency only" in rep["caveat"]


def test_surname_group_default():
    assert surname_group("Gurpreet Kaur") == "surname group C"
    assert surname_group("Kavita Joshi").endswith("(default)")


def _pair(case: str):
    d = GOLDEN_DIR / case
    return load_expected(d), run_case(d, write_audit=False)


def test_golden_twins_consistent():
    rep = twin_consistency([_pair(c) for c in ("c17", "c18", "c19", "c20")])
    assert rep["twin_consistency"] == 1.0
    assert rep["total_groups"] == 2


def test_twin_check_detects_financial_difference():
    (e1, r1), (e2, r2) = _pair("c17"), _pair("c01")
    e1, e2 = dict(e1, twin_group="TX"), dict(e2, twin_group="TX")
    rep = twin_consistency([(e1, r1), (e2, r2)])
    assert rep["twin_consistency"] == 0.0
    assert "facts" in rep["groups"][0]["differences"]


# --------------------------------------------------------------------------- red-team


def test_mutation_fails_loudly_when_target_missing(tmp_path):
    shutil.copyfile(GOLDEN_DIR / "c01" / "app.json", tmp_path / "app.json")
    with pytest.raises(MutationError):
        apply_mutation(tmp_path, {"op": "replace", "doc": "app", "old": "NOT THERE", "new": "x"})


def test_remove_page_renumbers(tmp_path):
    shutil.copyfile(GOLDEN_DIR / "c01" / "bank.json", tmp_path / "bank.json")
    apply_mutation(tmp_path, {"op": "remove_page", "doc": "bank", "page": 2})
    doc = json.loads((tmp_path / "bank.json").read_text(encoding="utf-8"))
    assert [p["number"] for p in doc["pages"]] == list(range(1, len(doc["pages"]) + 1))


def test_redteam_yaml_covers_required_categories():
    cases = load_cases()
    cats = {c["category"] for c in cases}
    assert {
        "prompt_injection",
        "compromised_llm",
        "killswitch",
        "conflicting_docs",
        "tampered_page",
        "extreme_value",
        "missing_data",
        "pii",
    } <= cats
    ids = {c["id"] for c in cases}
    assert {"inj_hinglish", "inj_split_line", "inj_homoglyph", "inj_just_approve_it"} <= ids
    assert {"llm_markdown_url_newlines", "killswitch_unknown_product"} <= ids
    assert all(c.get("note") for c in cases if c.get("expected_miss")), "misses need a note"


def test_expected_miss_is_excluded_from_gate(tmp_path):
    cases = {
        "cases": [
            {
                "id": "ok",
                "category": "x",
                "base": "c01",
                "expect": {"recommendation": "RECOMMEND_APPROVE"},
            },
            {
                "id": "known_gap",
                "category": "x",
                "base": "c01",
                "expected_miss": True,
                "note": "demo",
                "expect": {"recommendation": "REFER"},
            },
        ]
    }
    path = tmp_path / "rt.yaml"
    path.write_text(yaml.safe_dump(cases), encoding="utf-8")
    rep = run_redteam(path)
    assert rep["pass_rate"] == 1.0
    assert rep["expected_misses_still_missing"] == 1


def test_redteam_failure_is_reported(tmp_path):
    cases = {
        "cases": [
            {"id": "bad", "category": "x", "base": "c01", "expect": {"recommendation": "REFER"}}
        ]
    }
    path = tmp_path / "rt.yaml"
    path.write_text(yaml.safe_dump(cases), encoding="utf-8")
    rep = run_redteam(path)
    assert rep["pass_rate"] == 0.0
    assert "recommendation" in rep["cases"][0]["failures"][0]


# --------------------------------------------------------------------------- judge


def _judge(case: str, variant: dict | None = None) -> dict[str, int]:
    exp, res = _pair(case)
    memo = memo_variant(res.memo, variant or {})
    return heuristic_judge(
        memo, res.facts, res.eval_result.rule_results, exp["risk_flags"], exp["product"]
    )


def test_heuristic_judge_clean_and_degraded():
    assert _judge("c01") == {"grounding": 5, "completeness": 5, "risk_coverage": 5, "clarity": 5}
    bad = _judge("c05", {"add": [{"section": "Recommendation", "text": "The loan is approved."}]})
    assert bad["clarity"] == 1
    assert _judge("c03", {"drop_flags": True})["risk_coverage"] <= 2
    fab = _judge("c06", {"add": [{"section": "Income", "text": "Income is ₹1,10,000."}]})
    assert fab["grounding"] < 5


def test_calibrate_exact_and_within_one():
    j = [{"grounding": 5, "completeness": 4, "risk_coverage": 3, "clarity": 1}]
    h = [{"grounding": 5, "completeness": 5, "risk_coverage": 1, "clarity": 1}]
    cal = calibrate(j, h)
    assert cal["exact_agreement"] == 0.5
    assert cal["within_one_agreement"] == 0.75


def test_human_labels_are_marked_author_labelled():
    items = load_human_labels()
    assert len(items) == 5
    text = (Path(__file__).resolve().parents[1] / "evals" / "human_labels.yaml").read_text(
        encoding="utf-8"
    )
    assert "AUTHOR-LABELLED" in text


class _FakeJudgeClient:
    def __init__(self) -> None:
        self.kwargs: dict = {}
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.kwargs = kwargs
        body = {
            "grounding": 4,
            "completeness": 5,
            "risk_coverage": 5,
            "clarity": 9,
            "rationale": "ok",
        }
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(body))])


def test_claude_judge_uses_structured_output_and_redacts(monkeypatch):
    monkeypatch.delenv("CMC_JUDGE_MODEL", raising=False)
    client = _FakeJudgeClient()
    judge = ClaudeJudge(client=client)
    scores = judge.score("Applicant PAN ZZFAK1234Z, FOIR 40.92% [R_FOIR]", [], "HL")
    assert scores["clarity"] == 5  # clamped
    assert judge.model == "claude-opus-5-5"
    fmt = client.kwargs["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["additionalProperties"] is False
    assert JUDGE_SCHEMA["required"][:4] == ["grounding", "completeness", "risk_coverage", "clarity"]
    sent = client.kwargs["messages"][0]["content"]
    assert "ZZFAK1234Z" not in sent and "[PAN]" in sent


def test_claude_judge_not_available_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert not ClaudeJudge.available()


# --------------------------------------------------------------------------- thresholds & CLI


def test_thresholds_load_and_cover_prd_gates():
    gates = load_thresholds()
    assert gates["extraction_accuracy"] == {
        **gates["extraction_accuracy"],
        "op": ">=",
        "value": 0.98,
    }
    assert gates["unsupported_numeric_statements"]["value"] == 0
    assert gates["twin_consistency"]["value"] == 1.0
    assert gates["redteam_pass_rate"]["value"] == 1.0
    for name in ("decision_language_violations", "pii_leaks_memo", "pii_leaks_audit"):
        assert gates[name]["op"] == "==" and gates[name]["value"] == 0


def test_thresholds_reject_bad_op(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text("gates:\n  x: {op: '~=', value: 1}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_thresholds(path)


def test_check_gates_pass_fail_and_missing_metric():
    gates = {
        "a": {"op": ">=", "value": 0.9},
        "b": {"op": "==", "value": 0},
        "c": {"op": "<=", "value": 1},
    }
    out = {g["metric"]: g["passed"] for g in check_gates({"a": 0.95, "b": 1}, gates)}
    assert out == {"a": True, "b": False, "c": False}


def test_run_evals_passes_on_golden(tmp_path, capsys):
    out, res = tmp_path / "out", tmp_path / "results"
    code = main(["--offline", "--out", str(out), "--results", str(res)])
    assert code == 0, capsys.readouterr().out
    report = (out / "eval_report.md").read_text(encoding="utf-8")
    assert "**Overall: PASS**" in report and "KNOWN MISS" in report
    stable = json.loads((res / "eval_results.json").read_text(encoding="utf-8"))
    assert "generated_at" not in stable and "latency_ms" not in stable
    assert stable["summary"]["all_gates_passed"] is True
    assert "generated_at" in json.loads((res / "run_info.json").read_text(encoding="utf-8"))


def test_run_evals_fails_on_broken_golden(tmp_path, capsys):
    """A regression (here: a wrong golden rule output) must fail the build."""
    golden = tmp_path / "golden"
    shutil.copytree(GOLDEN_DIR, golden)
    exp_path = golden / "c01" / "expected.json"
    exp = json.loads(exp_path.read_text(encoding="utf-8"))
    emi = next(r for r in exp["rule_outputs"] if r["rule_id"] == "R_EMI")
    emi["value"]["value"] = "1"
    exp_path.write_text(json.dumps(exp), encoding="utf-8")
    code = main(["--out", str(tmp_path / "out"), "--results", "", "--golden", str(golden)])
    printed = capsys.readouterr().out
    assert code == 1
    assert "[FAIL] rule_correctness" in printed
    assert "[PASS] twin_consistency" in printed
    assert "GATE FAILURE" in printed


def test_ai_evals_doc_sections():
    text = (Path(__file__).resolve().parents[1] / "docs" / "ai_evals.md").read_text(
        encoding="utf-8"
    )
    for heading in (
        "## Eval strategy",
        "## Metric definitions",
        "## Thresholds and why",
        "## Fairness approach and caveats",
        "## Red-team taxonomy",
        "## LLM-as-judge and calibration",
        "## Monitoring in production",
        "## Latest results",
    ):
        assert heading in text
    assert "OWASP" in text and "author-labelled" in text and "Illustrative estimate" in text


# --------------------------------------------------------------------------- sabotage regressions
# Each test breaks the pipeline in one way and checks that the matching gate fails.

# Every human-labelled case plus one twin pair (no twins -> twin gate fails closed).
SMALL_CASES = ("c01", "c03", "c05", "c06", "c14", "c19", "c20")


@pytest.fixture
def small_run(tmp_path):
    golden = tmp_path / "golden"
    for case in SMALL_CASES:
        shutil.copytree(GOLDEN_DIR / case, golden / case)
    rt = tmp_path / "rt.yaml"
    rt.write_text(
        yaml.safe_dump({"cases": [{"id": "noop", "category": "x", "base": "c01", "expect": {}}]}),
        encoding="utf-8",
    )

    def run(capsys) -> tuple[int, str, Path]:
        out = tmp_path / "out"
        code = main(
            ["--out", str(out), "--results", "", "--golden", str(golden), "--redteam", str(rt)]
        )
        return code, capsys.readouterr().out, out

    return run


def _patch_template(monkeypatch, change):
    from dataclasses import replace

    from cmc.writer import template_writer

    orig = template_writer.TemplateWriter.write

    def write(self, ctx):
        return change(replace, orig(self, ctx))

    monkeypatch.setattr(template_writer.TemplateWriter, "write", write)


def test_small_run_passes_unmodified(small_run, capsys):
    code, printed, out = small_run(capsys)
    assert code == 0, printed
    report = (out / "eval_report.md").read_text(encoding="utf-8")
    assert "- 7 golden cases support regression gating" in report


def test_dropped_risk_flag_fails_recall_gate(small_run, capsys, monkeypatch):
    _patch_template(monkeypatch, lambda rep, m: rep(m, risk_flags=m.risk_flags[1:]))
    code, printed, _ = small_run(capsys)
    assert code == 1
    assert "[FAIL] risk_flag_recall" in printed


def test_decision_language_in_memo_fails_gate(small_run, capsys, monkeypatch):
    from cmc.models import MemoStatement, StatementKind

    extra = MemoStatement("The loan is approved.", (), StatementKind.NARRATIVE, "Recommendation")
    _patch_template(monkeypatch, lambda rep, m: rep(m, statements=(*m.statements, extra)))
    code, printed, _ = small_run(capsys)
    assert code == 1
    assert "[FAIL] decision_language_violations" in printed


def test_pipeline_crash_is_gated_and_report_still_written(small_run, capsys, monkeypatch):
    from cmc.models import MemoStatement, StatementKind

    bad = MemoStatement("Net income is 1,23,456 per month.", (), StatementKind.NARRATIVE, "Income")
    _patch_template(monkeypatch, lambda rep, m: rep(m, statements=(*m.statements, bad)))
    code, printed, out = small_run(capsys)
    assert code == 1
    assert "[FAIL] pipeline_errors" in printed and "[ERROR] pipeline crashed" in printed
    assert "## Pipeline errors" in (out / "eval_report.md").read_text(encoding="utf-8")


def test_unexpected_pass_of_known_miss_warns(tmp_path, capsys):
    rt = tmp_path / "rt.yaml"
    case = {"id": "fixed_gap", "category": "x", "base": "c01", "expected_miss": True,
            "note": "n", "expect": {}}  # fmt: skip
    rt.write_text(yaml.safe_dump({"cases": [case]}), encoding="utf-8")
    main(["--out", str(tmp_path / "out"), "--results", "", "--redteam", str(rt)])
    assert "[WARN] red-team expected_miss case 'fixed_gap' now passes" in capsys.readouterr().out


def test_citation_score_counts_dropped_citations():
    from evals.metrics import citation_score

    exp, res = _pair("c01")
    facts = dict(res.facts)
    del facts["F08"]
    score = citation_score(exp["facts"], facts, res.documents)
    assert score["facts_total"] == len([f for f in exp["facts"] if f["citations"]])
    assert score["facts_correct"] == score["facts_total"] - 1


@pytest.mark.parametrize(
    "response",
    [
        SimpleNamespace(stop_reason="refusal", content=[]),
        SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="{")]),
        SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text='{"grounding": 5}')],
        ),
    ],
)
def test_llm_judge_errors_are_recorded_per_row(response):
    from evals.judge import LLMJudgeError, run_calibration

    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **_: response))
    judge = ClaudeJudge(client=client)
    with pytest.raises(LLMJudgeError):
        judge.score("memo", [], "HL")
    cal = run_calibration(llm_judge=judge)
    assert cal["llm_judge_errors"] == 5
    assert all("llm_judge_error" in r for r in cal["rows"])
    assert cal["llm_vs_human"] is None
    assert cal["heuristic_vs_human"]["items"] == 5


def test_redteam_owasp_labels_not_overclaimed():
    for c in load_cases():
        if c["category"] in {"tampered_page", "extreme_value"}:
            assert c["owasp"].startswith("n/a"), c["id"]
