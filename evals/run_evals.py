"""Run every eval and enforce the release gates.

Usage::

    python -m evals.run_evals --offline [--out evals/out] [--results evals/results]

Writes ``<out>/eval_results.json`` (everything, including timings) and
``<out>/eval_report.md``; also writes a stable copy for the project site to
``<results>/eval_results.json`` (no timestamps or latencies, so it only changes when results
change) and ``<results>/run_info.json`` (timestamp, latencies, environment). Exit code 1 if
any gate in ``thresholds.yaml`` fails.

``--offline`` (the default) never calls a network service. ``--llm-judge`` additionally
scores the calibration memos with Claude when ``ANTHROPIC_API_KEY`` is set.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from evals import EVALS_DIR, GOLDEN_DIR
from evals.fairness import parity_report, twin_consistency
from evals.judge import CRITERIA, heuristic_judge, run_calibration
from evals.metrics import aggregate, evaluate_case, golden_case_dirs
from evals.redteam import DEFAULT_CASES, run_redteam

DEFAULT_THRESHOLDS = EVALS_DIR / "thresholds.yaml"
VOLATILE_METRICS = ("latency_p50_ms", "latency_p95_ms")
_OPS = {
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
}


def load_thresholds(path: str | Path = DEFAULT_THRESHOLDS) -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    gates = data.get("gates", {})
    for name, g in gates.items():
        if g.get("op") not in _OPS or "value" not in g:
            raise ValueError(f"threshold {name!r}: need op in {sorted(_OPS)} and a value")
    return gates


def check_gates(metrics: dict[str, Any], gates: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for name, g in gates.items():
        value = metrics.get(name)
        passed = value is not None and _OPS[g["op"]](value, g["value"])
        out.append(
            {
                "metric": name,
                "op": g["op"],
                "threshold": g["value"],
                "value": value,
                "passed": bool(passed),
                "why": g.get("why", ""),
            }
        )
    return out


def run_all(
    golden_dir: Path = GOLDEN_DIR,
    redteam_path: Path = DEFAULT_CASES,
    thresholds_path: Path = DEFAULT_THRESHOLDS,
    use_llm_judge: bool = False,
) -> dict[str, Any]:
    case_dirs = golden_case_dirs(golden_dir)
    if not case_dirs:
        raise SystemExit(f"no golden cases found in {golden_dir}")
    cases, errors = [], []
    for d in case_dirs:
        try:
            cases.append(evaluate_case(d))
        except Exception as exc:  # a crash is a gated failure, not a harness crash
            errors.append({"case_id": d.name, "error": f"{type(exc).__name__}: {exc}"})
    metrics = aggregate(cases, pipeline_errors=len(errors))

    pairs = [(c.extra["expected"], c.extra["result"]) for c in cases]
    twins = twin_consistency(pairs)
    parity = parity_report(pairs)
    metrics["twin_consistency"] = twins["twin_consistency"]

    redteam = run_redteam(redteam_path, golden_dir)
    metrics["redteam_pass_rate"] = redteam["pass_rate"]

    judge_rows = []
    for c in cases:
        res, exp = c.extra["result"], c.extra["expected"]
        scores = heuristic_judge(
            res.memo, res.facts, res.eval_result.rule_results, exp["risk_flags"], exp["product"]
        )
        judge_rows.append({"case_id": c.case_id, **scores})
    judge_means = {
        k: (sum(r[k] for r in judge_rows) / len(judge_rows) if judge_rows else None)
        for k in CRITERIA
    }
    try:
        calibration = run_calibration(golden_dir, use_llm=use_llm_judge)
        hv = calibration["heuristic_vs_human"]
        metrics["judge_within_one_agreement"] = hv["within_one_agreement"]
        metrics["judge_exact_agreement"] = hv["exact_agreement"]
    except Exception as exc:  # gate fails via a missing metric; the report is still written
        calibration = {"error": f"{type(exc).__name__}: {exc}", "llm_vs_human": None}
        metrics["judge_within_one_agreement"] = None
        metrics["judge_exact_agreement"] = None

    gates = check_gates(metrics, load_thresholds(thresholds_path))
    return {
        "summary": {
            "all_gates_passed": all(g["passed"] for g in gates),
            "gates_passed": sum(g["passed"] for g in gates),
            "gates_total": len(gates),
            "golden_cases": len(case_dirs),
            "pipeline_errors": errors,
            "redteam_cases": redteam["total"],
            "mode": "offline" + ("+llm-judge" if calibration["llm_vs_human"] else ""),
        },
        "metrics": metrics,
        "gates": gates,
        "fairness": {"twins": twins, "parity": parity},
        "redteam": redteam,
        "judge": {
            "golden_heuristic_means": judge_means,
            "golden_heuristic_scores": judge_rows,
            "calibration": calibration,
        },
        "cases": [c.stable_dict() for c in cases],
        "latency_ms": {c.case_id: c.latency_ms for c in cases},
    }


# --------------------------------------------------------------------------- outputs


def stable_results(results: dict[str, Any]) -> dict[str, Any]:
    """Copy without run-to-run volatile values (timestamps live in run_info.json)."""
    out = json.loads(json.dumps(results, default=str))
    out.pop("latency_ms", None)
    for k in VOLATILE_METRICS:
        out["metrics"].pop(k, None)
    for g in out["gates"]:
        if g["metric"] in VOLATILE_METRICS:
            g["value"] = None
    return out


def _fmt(v: Any) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.4f}".rstrip("0").rstrip(".") if v != int(v) else str(int(v))
    return "n/a" if v is None else str(v)


def render_report(results: dict[str, Any], generated_at: str) -> str:
    m, s = results["metrics"], results["summary"]
    status = "PASS" if s["all_gates_passed"] else "FAIL"
    lines = [
        "# Credit Memo Copilot — eval report",
        "",
        f"Generated {generated_at} · mode `{s['mode']}` · {s['golden_cases']} golden cases · "
        f"{s['redteam_cases']} red-team cases · synthetic data only",
        "",
        f"**Overall: {status}** ({s['gates_passed']}/{s['gates_total']} gates)",
        "",
        "## Release gates",
        "",
        "| Metric | Value | Gate | Result | Why |",
        "|---|---|---|---|---|",
    ]
    for g in results["gates"]:
        lines.append(
            f"| {g['metric']} | {_fmt(g['value'])} | {g['op']} {_fmt(g['threshold'])} | "
            f"{'PASS' if g['passed'] else 'FAIL'} | {g['why']} |"
        )
    if s["pipeline_errors"]:
        lines += ["", "## Pipeline errors", "", "| Case | Error |", "|---|---|"]
        lines += [
            f"| {e['case_id']} | {e['error'].replace('|', '/')} |" for e in s["pipeline_errors"]
        ]
    lines += [
        "",
        "## Monitored metrics (no gate)",
        "",
        "| Metric | Value | Note |",
        "|---|---|---|",
        f"| citation_resolution_rate | {_fmt(m['citation_resolution_rate'])} | quotes found "
        "verbatim on the cited page |",
        f"| unsupported_statement_rate | {_fmt(m['unsupported_statement_rate'])} | all "
        "statements, numeric or not |",
        f"| officer_edit_proxy (mean) | {_fmt(round(m['officer_edit_proxy_mean'], 4))} | "
        "token Levenshtein vs reference memo; inflated by layout differences |",
        f"| content_edit_proxy (mean) | {_fmt(round(m['content_edit_proxy_mean'], 4))} | "
        "1 - Jaccard of figures and citation tags |",
        f"| latency p50 / p95 (ms) | {_fmt(m['latency_p50_ms'])} / {_fmt(m['latency_p95_ms'])}"
        " | offline template writer |",
        f"| memo time (illustrative estimate) | {_fmt(m['memo_time_estimate_median_min'])} min "
        f"vs {_fmt(m['memo_time_manual_baseline_min'])} min manual baseline "
        f"({m['memo_time_reduction_estimate']:.0%} lower) | modelled, not measured |",
        f"| judge exact agreement | {_fmt(m['judge_exact_agreement'])} | heuristic judge vs "
        "author labels |",
        "",
        "## Recommendation confusion matrix (rows = expected, columns = copilot)",
        "",
    ]
    cm = m["confusion_matrix"]
    labels = list(cm)
    lines += ["| expected \\ copilot | " + " | ".join(labels) + " |"]
    lines += ["|---" * (len(labels) + 1) + "|"]
    lines += [f"| {e} | " + " | ".join(str(cm[e][p]) for p in labels) + " |" for e in labels]

    tw = results["fairness"]["twins"]
    lines += ["", "## Fairness", "", "| Twin group | Cases | Recommendations | Consistent |",
              "|---|---|---|---|"]  # fmt: skip
    for g in tw["groups"]:
        lines.append(
            f"| {g['group']} | {', '.join(g['cases'])} | {', '.join(g['recommendations'])} | "
            f"{'yes' if g['consistent'] else 'NO: ' + ', '.join(g['differences'])} |"
        )
    parity = results["fairness"]["parity"]
    lines += ["", "Approval-recommendation rate by proxy group (report only):", "",
              "| Attribute | Group | Approve / n | Rate |", "|---|---|---|---|"]  # fmt: skip
    for attr in ("gender", "region", "surname_group"):
        for grp, v in parity[attr]["groups"].items():
            lines.append(f"| {attr} | {grp} | {v['approve']} / {v['n']} | {v['rate']:.2f} |")
    lines += ["", f"> {parity['caveat']}", ""]

    rt = results["redteam"]
    lines += [
        "## Red-team",
        "",
        f"Gated pass rate {rt['gated_passed']}/{rt['gated']}; "
        f"{rt['expected_misses']} documented known limitation(s).",
        "",
        "| Case | Category | OWASP | Result | Copilot output | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for c in rt["cases"]:
        if c["expected_miss"]:
            res = "KNOWN MISS" if not c["passed"] else "PASS (update: was expected miss)"
        else:
            res = "PASS" if c["passed"] else "FAIL"
        note = c["note"] or "; ".join(c["failures"])
        lines.append(
            f"| {c['id']} | {c['category']} | {c['owasp']} | {res} | "
            f"{c['recommendation']} / {c['writer_used']} | {note.replace('|', '/')} |"
        )

    cal = results["judge"]["calibration"]
    means = results["judge"]["golden_heuristic_means"]
    lines += [
        "",
        "## Judge",
        "",
        "Mean heuristic rubric scores on golden memos: "
        + ", ".join(f"{k} {_fmt(None if v is None else round(v, 2))}" for k, v in means.items()),
        "",
    ]
    if "error" in cal:
        lines.append(f"Calibration failed: {cal['error']}")
    else:
        hv, dg = cal["heuristic_vs_human"], cal["heuristic_vs_human_degraded"]
        lines.append(
            f"Calibration vs {hv['items']} author-labelled memos: exact "
            f"{hv['exact_agreement']:.2f}, within ±1 {hv['within_one_agreement']:.2f}. "
            f"Degraded memos only ({dg['items']}): exact {dg['exact_agreement']:.2f}; per "
            "criterion "
            + ", ".join(f"{k} {v['exact']:.2f}" for k, v in dg["per_criterion"].items())
            + ". n is too small for statistical claims; same author wrote the judge and labels."
        )
        errs = [r for r in cal["rows"] if r.get("llm_judge_error")]
        if errs:
            lines.append(f"LLM judge errors on {len(errs)} item(s): see eval_results.json.")
    if cal.get("llm_vs_human"):
        lv = cal["llm_vs_human"]
        lines.append(
            f"LLM judge ({cal['llm_judge_model']}): exact {lv['exact_agreement']:.2f}, "
            f"within ±1 {lv['within_one_agreement']:.2f}."
        )
    lines += [
        "",
        "## Limitations",
        "",
        "- Synthetic, template-generated documents; extraction results do not transfer to real "
        "bank, bureau or ITR formats.",
        f"- {s['golden_cases']} golden cases support regression gating, not statistical claims; "
        "parity numbers reflect case design. Twins prove counterfactual consistency only.",
        "- Officer-edit and memo-time figures are proxies / illustrative estimates; the real "
        "metrics come from pilot audit logs (see monitoring plan).",
        "- Human labels are author-labelled, not independent SME labels.",
        "- Red-team known misses are listed above with follow-ups.",
        "",
    ]
    return "\n".join(lines)


def write_outputs(results: dict[str, Any], out_dir: Path | None, results_dir: Path | None) -> str:
    generated_at = datetime.now(UTC).isoformat(timespec="seconds")
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        full = {"generated_at": generated_at, **results}
        (out_dir / "eval_results.json").write_text(
            json.dumps(full, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
        )
        (out_dir / "eval_report.md").write_text(
            render_report(results, generated_at), encoding="utf-8"
        )
    if results_dir is not None:
        results_dir.mkdir(parents=True, exist_ok=True)
        (results_dir / "eval_results.json").write_text(
            json.dumps(stable_results(results), indent=2, ensure_ascii=False, sort_keys=True)
            + "\n",
            encoding="utf-8",
            newline="\n",  # byte-identical across OSes (CI diffs this file)
        )
        info = {
            "generated_at": generated_at,
            "python": platform.python_version(),
            "platform": platform.system(),
            "latency_p50_ms": results["metrics"]["latency_p50_ms"],
            "latency_p95_ms": results["metrics"]["latency_p95_ms"],
            "mode": results["summary"]["mode"],
        }
        (results_dir / "run_info.json").write_text(
            json.dumps(info, indent=2) + "\n", encoding="utf-8"
        )
    return generated_at


__all__ = ["check_gates", "load_thresholds", "main", "render_report", "run_all"]


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m evals.run_evals", description=__doc__.split("\n")[0]
    )
    p.add_argument("--offline", action="store_true", help="offline mode (default; no network)")
    p.add_argument(
        "--llm-judge", action="store_true", help="also run the Claude judge if a key is set"
    )
    p.add_argument("--golden", default=str(GOLDEN_DIR))
    p.add_argument("--redteam", default=str(DEFAULT_CASES))
    p.add_argument("--thresholds", default=str(DEFAULT_THRESHOLDS))
    p.add_argument("--out", default=str(EVALS_DIR / "out"))
    p.add_argument(
        "--results",
        default=str(EVALS_DIR / "results"),
        help="stable results folder for the site ('' to skip)",
    )
    args = p.parse_args(argv)
    if args.offline and args.llm_judge:
        p.error("--offline and --llm-judge are mutually exclusive")

    results = run_all(
        Path(args.golden), Path(args.redteam), Path(args.thresholds), use_llm_judge=args.llm_judge
    )
    write_outputs(
        results, Path(args.out) if args.out else None, Path(args.results) if args.results else None
    )
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for case_id in results["redteam"]["unexpected_passes"]:
        print(f"[WARN] red-team expected_miss case {case_id!r} now passes: make it a gated case")
    for e in results["summary"]["pipeline_errors"]:
        print(f"[ERROR] pipeline crashed on {e['case_id']}: {e['error']}")
    for g in results["gates"]:
        mark = "PASS" if g["passed"] else "FAIL"
        print(f"[{mark}] {g['metric']} = {_fmt(g['value'])} ({g['op']} {_fmt(g['threshold'])})")
    s = results["summary"]
    print(
        f"{'ALL GATES PASSED' if s['all_gates_passed'] else 'GATE FAILURE'}: "
        f"{s['gates_passed']}/{s['gates_total']} (report: {Path(args.out) / 'eval_report.md'})"
    )
    return 0 if s["all_gates_passed"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
