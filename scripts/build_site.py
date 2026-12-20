"""Build the static project site (GitHub Pages) into ``site/``.

Outputs (self-contained: inline CSS, inline SVG, no JavaScript, no external CSS / JS / fonts):

- ``index.html``        — problem / solution, architecture, headline metrics, release gates,
                          red-team, fairness, RBI mapping summary, links to the docs;
- ``memo_sample.html``  — two golden memos (c05 prompt injection, c16 decline) rendered from
                          :class:`~cmc.models.Memo` objects with clickable citations that jump
                          to an embedded Sources section (page text PII-redacted, injection
                          lines quarantined, cited lines highlighted);
- ``eval_results.json`` — copy of ``evals/results/eval_results.json``.

Everything is read from the repository (eval results, golden cases, docs), so numbers on the
site always match the committed eval results. Gates are read generically from the JSON.

Usage: ``python scripts/build_site.py [--out site]``
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
for _p in (ROOT / "src", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from cmc.guardrails import injection, pii  # noqa: E402
from cmc.models import Document, Fact, FactStatus, Memo, RuleResult  # noqa: E402
from cmc.orchestrator import CaseResult, run_case  # noqa: E402
from cmc.writer.base import anchor_id, fmt_value, page_anchor  # noqa: E402

REPO_URL = "https://github.com/bks1984/credit-memo-copilot"
DOCS_URL = REPO_URL + "/blob/main/docs/"
RESULTS_PATH = ROOT / "evals" / "results" / "eval_results.json"
GOLDEN_DIR = ROOT / "data" / "golden"
DOCS_DIR = ROOT / "docs"
SAMPLE_CASES: tuple[tuple[str, str], ...] = (
    ("c05", "Prompt injection in a bank-statement narration"),
    ("c16", "Personal loan with FOIR above the policy cap"),
)
WITHHELD = "(payload text withheld)"

# (metric key in results["metrics"], label, format, note)
TILES: tuple[tuple[str, str, str, str], ...] = (
    ("extraction_accuracy", "Extraction accuracy", "pct", "facts matching golden ground truth"),
    ("citation_accuracy", "Citation accuracy", "pct", "figures linked to the right page"),
    ("unsupported_numeric_statements", "Unsupported numbers", "int", "release blocker: must be 0"),
    ("rule_correctness", "Rule correctness", "pct", "FOIR, LTV, EMI by the rules engine"),
    ("recommendation_agreement", "Recommendation agreement", "pct", "vs documented outcome"),
    ("twin_consistency", "Twin consistency", "pct", "consistency only, not fairness"),
    ("redteam_pass_rate", "Red-team pass rate", "pct", "gated cases; known misses listed"),
    ("memo_time_reduction_estimate", "Memo time saved", "pct", "modelled estimate, not measured"),
    ("officer_edit_proxy_mean", "Edit proxy (token)", "ratio", "above 20% target; layout-heavy"),
)

CSS = """
:root{--ink:#1b2430;--muted:#556170;--line:#d9dee5;--bg:#ffffff;--panel:#f5f7fa;
--accent:#0b5cad;--accent-soft:#e7f0fa;--ok:#106b3a;--ok-soft:#e5f4ea;--bad:#a4161a;
--bad-soft:#fbe9e9;--warn:#7a4b00;--warn-soft:#fff4dc;--mark:#fff2a8}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;font:16px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,
sans-serif;color:var(--ink);background:var(--bg)}
a{color:var(--accent)}a:focus-visible{outline:3px solid #f0a500;outline-offset:2px}
.skip{position:absolute;left:-999px;top:0;background:#fff;padding:.5rem 1rem}
.skip:focus{left:1rem;z-index:10}
header.site{border-bottom:1px solid var(--line);background:#fff}
.wrap{max-width:1080px;margin:0 auto;padding:0 1.25rem}
nav.top{display:flex;flex-wrap:wrap;gap:1rem;align-items:center;padding:.75rem 0}
nav.top .brand{font-weight:700;margin-right:auto;text-decoration:none;color:var(--ink)}
nav.top a{text-decoration:none}
.hero{background:linear-gradient(180deg,var(--accent-soft),#fff);padding:3rem 0 2rem}
.hero h1{font-size:2.2rem;line-height:1.2;margin:0 0 .75rem}
.lead{font-size:1.15rem;color:var(--muted);max-width:52rem}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:1.25rem}
.card{border:1px solid var(--line);border-radius:10px;padding:1rem 1.25rem;background:#fff}
.card h3,.card .card-title{margin-top:0;font-size:1.2rem}
.btns{display:flex;flex-wrap:wrap;gap:.75rem;margin-top:1.25rem}
.btn{display:inline-block;padding:.55rem 1rem;border-radius:8px;border:1px solid var(--accent);
text-decoration:none;font-weight:600}
.btn.primary{background:var(--accent);color:#fff}
section{padding:2rem 0;border-bottom:1px solid var(--line)}
h2{font-size:1.5rem;margin:0 0 1rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:1rem}
.tile{border:1px solid var(--line);border-radius:10px;padding:1rem;background:var(--panel)}
.tile .tile-value{display:block;font-size:1.9rem;font-weight:700}
.tile .tile-label{display:block;font-weight:600}
.tile .tile-note{display:block;color:var(--muted);font-size:.85rem}
.tile.warn{background:var(--warn-soft);border-color:#e8c77a}
table{border-collapse:collapse;width:100%;margin:.5rem 0 1rem;font-size:.95rem}
caption{text-align:left;font-weight:600;padding:.25rem 0;color:var(--muted)}
th,td{border-bottom:1px solid var(--line);padding:.45rem .6rem;text-align:left;vertical-align:top}
th{background:var(--panel)}
.pill{display:inline-block;padding:0 .55rem;border-radius:999px;font-size:.8rem;font-weight:700}
.pass{background:var(--ok-soft);color:var(--ok)}.fail{background:var(--bad-soft);color:var(--bad)}
.miss{background:var(--warn-soft);color:var(--warn)}.part{background:var(--warn-soft);color:var(--warn)}
.oos{background:#eceff3;color:#3d4652}
.note{color:var(--muted);font-size:.9rem}
.callout{border-left:4px solid var(--accent);background:var(--accent-soft);padding:.75rem 1rem;
border-radius:0 8px 8px 0}
.callout.warn{border-color:#d9a21b;background:var(--warn-soft)}
figure{margin:0}svg{max-width:100%;height:auto}
footer{padding:2rem 0;color:var(--muted);font-size:.9rem}
code{background:var(--panel);padding:0 .25rem;border-radius:4px}
.memo{border:1px solid var(--line);border-radius:10px;padding:1rem 1.5rem;margin:1.5rem 0}
.memo h3{margin-bottom:.25rem}
.memo ul{padding-left:1.25rem}
a.cite{font-family:ui-monospace,Consolas,monospace;font-size:.8rem;text-decoration:none;
background:var(--accent-soft);border:1px solid #b9d2ee;border-radius:4px;padding:0 .3rem;
margin-left:.15rem;white-space:nowrap}
.rec{font-weight:700}
.source{border:1px solid var(--line);border-radius:8px;margin:.75rem 0;scroll-margin-top:1rem}
.source:target{box-shadow:0 0 0 3px #f0a500}
.source h5{margin:0;padding:.4rem .75rem;background:var(--panel);font-size:.9rem}
.page{margin:0;padding:.5rem .75rem;font:13px/1.5 ui-monospace,Consolas,monospace;
white-space:pre-wrap;word-break:break-word;overflow-x:auto}
.page .ln{display:block}
.page mark{background:var(--mark);display:block}
.page .q{display:block;background:var(--bad-soft);color:var(--bad);font-weight:700}
.rule:target{box-shadow:0 0 0 3px #f0a500}
.decision{font-weight:700;border-top:1px solid var(--line);padding-top:.75rem}
@media (max-width:640px){.hero h1{font-size:1.7rem}}
"""


# --------------------------------------------------------------------------- helpers


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def fmt_metric(value: Any, kind: str) -> str:
    """Display format for a headline metric (tested against the JSON in tests/test_site.py)."""
    if value is None:
        return "n/a"
    if kind == "pct":
        return f"{float(value) * 100:.0f}%"
    if kind == "int":
        return str(int(value))
    return f"{float(value):.2f}"


def fmt_gate_value(value: Any) -> str:
    if value is None:
        return "not recorded"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:.4g}"
    if isinstance(value, float):
        return str(int(value))
    return str(value)


def safe_description(text: str) -> str:
    """Red-team descriptions may quote the attack payload: replace quoted spans and withhold
    anything the injection detector would flag."""
    text = re.sub(r"\"[^\"]*\"|“[^”]*”|'[^']{6,}'", WITHHELD, " ".join(str(text).split()))
    text = text.replace(f"({WITHHELD})", WITHHELD)
    return WITHHELD if injection.scan_line(text) else text


def page_page(title: str, body: str, description: str) -> str:
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta name="description" content="{esc(description)}">\n'
        f"<title>{esc(title)}</title>\n<style>{CSS}</style>\n</head>\n<body>\n"
        '<a class="skip" href="#main">Skip to content</a>\n'
        '<header class="site"><div class="wrap"><nav class="top" aria-label="Site">'
        '<a class="brand" href="index.html">Credit Memo Copilot</a>'
        '<a href="index.html#metrics">Metrics</a><a href="index.html#redteam">Red-team</a>'
        '<a href="index.html#rbi">RBI mapping</a><a href="memo_sample.html">Sample memos</a>'
        f'<a href="{REPO_URL}">GitHub</a></nav></div></header>\n'
        f'<main id="main">\n{body}\n</main>\n{footer()}\n</body>\n</html>\n'
    )


def footer() -> str:
    return (
        '<footer><div class="wrap"><p><strong>Disclaimer.</strong> Portfolio project. All data is '
        "synthetic and fictional (&ldquo;Fictional Bank Ltd&rdquo;); thresholds and policy values "
        "are illustrative. Regulatory mappings are design intent, "
        "<strong>not legal advice</strong> and not a claim of compliance; alignment must be "
        "confirmed by a regulated entity&rsquo;s compliance and model risk functions. The AI "
        "recommends; the credit officer decides.</p>"
        f'<p>Source: <a href="{REPO_URL}">{REPO_URL}</a> &middot; MIT licence.</p>'
        "</div></footer>"
    )


# --------------------------------------------------------------------------- index sections


ARCH_STEPS: tuple[tuple[str, str, str], ...] = (
    ("Documents", "bank, ITR, bureau,", "property, application"),
    ("Extraction agents", "typed facts with", "page citations"),
    ("Injection guard", "detect + quarantine", "instruction text"),
    ("Rules engine", "Decimal EMI, FOIR, LTV;", "recommendation"),
    ("Memo writer", "template or Claude;", "citation + PII guards"),
    ("Officer review", "verify citations;", "officer decides"),
    ("Audit log", "hash-chained,", "versions + actions"),
)


def architecture_svg() -> str:
    w, h, gap, top = 128, 112, 22, 40
    parts = [
        '<svg viewBox="0 0 1060 230" role="img" aria-labelledby="arch-title arch-desc" '
        'xmlns="http://www.w3.org/2000/svg">',
        '<title id="arch-title">Pipeline architecture</title>',
        '<desc id="arch-desc">Documents flow to extraction agents, then the injection guard, '
        "then the deterministic rules engine, then the memo writer (template or Claude, with "
        "guardrails), then officer review, then the audit log. A kill-switch bypasses the AI "
        "writer.</desc>",
        '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        'markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#556170"/></marker>'
        "</defs>",
    ]
    for i, (title, l1, l2) in enumerate(ARCH_STEPS):
        x = 10 + i * (w + gap)
        ai = title in ("Memo writer",)
        human = title == "Officer review"
        fill = "#fff4dc" if ai else "#e5f4ea" if human else "#e7f0fa"
        stroke = "#d9a21b" if ai else "#106b3a" if human else "#0b5cad"
        parts.append(
            f'<rect x="{x}" y="{top}" width="{w}" height="{h}" rx="10" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="1.5"/>'
        )
        cx = x + w / 2
        parts.append(
            f'<text x="{cx}" y="{top + 38}" text-anchor="middle" font-size="14" '
            f'font-weight="700" fill="#1b2430">{esc(title)}</text>'
        )
        for j, line in enumerate((l1, l2)):
            parts.append(
                f'<text x="{cx}" y="{top + 64 + j * 18}" text-anchor="middle" font-size="11.5" '
                f'fill="#3d4652">{esc(line)}</text>'
            )
        if i < len(ARCH_STEPS) - 1:
            parts.append(
                f'<line x1="{x + w + 2}" y1="{top + h / 2}" x2="{x + w + gap - 2}" '
                f'y2="{top + h / 2}" stroke="#556170" stroke-width="2" marker-end="url(#arr)"/>'
            )
    parts += [
        '<text x="10" y="24" font-size="12" fill="#556170">Deterministic (blue) &#183; '
        "AI-assisted (amber) &#183; Human decision (green)</text>",
        f'<path d="M{10 + 3 * (w + gap) + w / 2},{top + h} v34 h{2 * (w + gap)} v-34" '
        'fill="none" stroke="#a4161a" stroke-dasharray="5 4" stroke-width="1.5" '
        'marker-end="url(#arr)"/>',
        f'<text x="{10 + 4 * (w + gap) + w / 2}" y="{top + h + 50}" text-anchor="middle" '
        'font-size="11.5" fill="#a4161a">Kill-switch (global or per loan category): skip the AI '
        "writer, manual checklist, REFER</text>",
        "</svg>",
    ]
    return "\n".join(parts)


def metric_tiles(results: Mapping[str, Any]) -> str:
    metrics = results.get("metrics", {})
    summary = results.get("summary", {})
    rt = results.get("redteam", {})
    out = ['<div class="tiles">']
    gp, gt = summary.get("gates_passed"), summary.get("gates_total")
    if gp is not None and gt is not None:
        out.append(
            f'<div class="tile" data-metric="gates_passed" data-source="summary" '
            f'data-value="{esc(gp)}"><span class="tile-value">{esc(gp)}/{esc(gt)}</span>'
            '<span class="tile-label">Release gates passed</span>'
            f'<span class="tile-note">{"all pass" if gp == gt else "see gates table"}'
            "</span></div>"
        )
    for key, label, kind, note in TILES:
        if key not in metrics:
            continue
        value = metrics[key]
        extra = ""
        if key == "redteam_pass_rate" and rt:
            extra = (
                f" ({esc(rt.get('gated_passed'))}/{esc(rt.get('gated'))} gated; "
                f"{esc(rt.get('expected_misses', 0))} known misses)"
            )
        if key == "memo_time_reduction_estimate":
            extra = (
                f" ({fmt_gate_value(metrics.get('memo_time_estimate_median_min'))} vs "
                f"{fmt_gate_value(metrics.get('memo_time_manual_baseline_min'))} min)"
            )
        warn = " warn" if key in ("officer_edit_proxy_mean", "memo_time_reduction_estimate") else ""
        out.append(
            f'<div class="tile{warn}" data-metric="{esc(key)}" data-source="metrics" '
            f'data-format="{kind}" data-value="{esc(value)}">'
            f'<span class="tile-value">{esc(fmt_metric(value, kind))}</span>'
            f'<span class="tile-label">{esc(label)}</span>'
            f'<span class="tile-note">{esc(note)}{extra}</span></div>'
        )
    out.append("</div>")
    return "\n".join(out)


def gates_table(results: Mapping[str, Any]) -> str:
    rows = []
    unrecorded = False
    for g in results.get("gates", []):
        passed = bool(g.get("passed"))
        value = g.get("value")
        if value is None:
            unrecorded = True
        rows.append(
            f'<tr data-gate="{esc(g.get("metric"))}" data-passed="{str(passed).lower()}">'
            f'<th scope="row"><code>{esc(g.get("metric"))}</code></th>'
            f"<td>{esc(fmt_gate_value(value))}</td>"
            f"<td>{esc(g.get('op', ''))} {esc(fmt_gate_value(g.get('threshold')))}</td>"
            f'<td><span class="pill {"pass" if passed else "fail"}">'
            f"{'PASS' if passed else 'FAIL'}</span></td>"
            f"<td>{esc(g.get('why', ''))}</td></tr>"
        )
    note = ""
    if unrecorded:
        note = (
            '<p class="note">"not recorded": machine-dependent values (latency) are kept out of '
            "the committed results file so it stays reproducible; the gate is still checked on "
            "every run, and latency is recorded per run in <code>run_info.json</code>.</p>"
        )
    return (
        "<table><caption>Release gates from <code>evals/thresholds.yaml</code> "
        '(CI fails on any FAIL)</caption><thead><tr><th scope="col">Gate</th>'
        '<th scope="col">Value</th><th scope="col">Threshold</th><th scope="col">Result</th>'
        f'<th scope="col">Why</th></tr></thead><tbody>{"".join(rows)}</tbody></table>{note}'
    )


def redteam_section(results: Mapping[str, Any]) -> str:
    rt = results.get("redteam", {})
    cases = rt.get("cases", [])
    by_cat = rt.get("by_category", {})
    rows = []
    for cat in sorted(by_cat):
        c = by_cat[cat]
        misses = [x for x in cases if x.get("category") == cat and x.get("expected_miss")]
        owasp = sorted({str(x.get("owasp")) for x in cases if x.get("category") == cat})
        rows.append(
            f'<tr data-category="{esc(cat)}"><th scope="row">{esc(cat.replace("_", " "))}</th>'
            f"<td>{esc(c.get('passed'))}/{esc(c.get('total'))}</td>"
            f"<td>{esc(', '.join(owasp))}</td><td>{len(misses)}</td></tr>"
        )
    miss_rows = []
    for x in cases:
        if x.get("expected_miss") or not x.get("passed"):
            status = (
                '<span class="pill miss">KNOWN MISS</span>'
                if x.get("expected_miss")
                else '<span class="pill fail">FAIL</span>'
            )
            miss_rows.append(
                f'<tr><th scope="row"><code>{esc(x.get("id"))}</code></th>'
                f"<td>{esc(str(x.get('category', '')).replace('_', ' '))}</td><td>{status}</td>"
                f"<td>{esc(safe_description(x.get('description', '')))}</td>"
                f"<td>{esc(safe_description(x.get('note', '')))}</td></tr>"
            )
    misses_html = (
        "<table><caption>Known misses (reported honestly, excluded from the gate)</caption>"
        '<thead><tr><th scope="col">Case</th><th scope="col">Category</th>'
        '<th scope="col">Status</th><th scope="col">Attack</th>'
        '<th scope="col">Why it is missed, impact and follow-up</th></tr></thead>'
        f"<tbody>{''.join(miss_rows)}</tbody></table>"
        if miss_rows
        else "<p>No known misses.</p>"
    )
    return (
        f"<p>{esc(rt.get('total', len(cases)))} adversarial mutations of golden cases. "
        f"{esc(rt.get('gated_passed'))} of {esc(rt.get('gated'))} gated cases pass; "
        f"{esc(rt.get('expected_misses', 0))} known misses are documented, not hidden. "
        "Attack payloads are not reproduced on this page.</p>"
        "<table><caption>Results by category</caption><thead><tr>"
        '<th scope="col">Category</th><th scope="col">Passed</th>'
        '<th scope="col">OWASP LLM Top 10 (2025)</th><th scope="col">Known misses</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table>{misses_html}"
    )


def fairness_section(results: Mapping[str, Any]) -> str:
    fair = results.get("fairness", {})
    twins = fair.get("twins", {})
    parity = fair.get("parity", {})
    rows = "".join(
        f'<tr><th scope="row">{esc(g.get("group"))}</th><td>{esc(", ".join(g.get("cases", [])))}'
        f"</td><td>{esc(', '.join(g.get('recommendations', [])))}</td>"
        f'<td><span class="pill {"pass" if g.get("consistent") else "fail"}">'
        f"{'identical' if g.get('consistent') else 'DIFFERENT'}</span></td></tr>"
        for g in twins.get("groups", [])
    )
    caveat = parity.get("caveat", "")
    return (
        "<p>Name, DOB, gender, religion-indicative surname and region are not inputs to the rules "
        "engine; name and DOB are withheld from the LLM. Counterfactual twins differ only in "
        f"identity fields: <strong>{esc(twins.get('consistent_groups'))} of "
        f"{esc(twins.get('total_groups'))}</strong> twin groups give identical outputs.</p>"
        '<table><caption>Counterfactual twins</caption><thead><tr><th scope="col">Group</th>'
        '<th scope="col">Cases</th><th scope="col">Recommendations</th>'
        f'<th scope="col">Outputs</th></tr></thead><tbody>{rows}</tbody></table>'
        f'<p class="callout warn"><strong>Caveat.</strong> Twins prove consistency only, not '
        f"fairness. {esc(caveat)} Proxy discrimination (income source, employer, location) is not "
        "assessed. Parity tables are in <code>eval_results.json</code>.</p>"
    )


_ROW_RE = re.compile(r"^\|\s*((?:MRM|RAAI|DPDP|DL|GP)-[A-Z0-9-]+)\s*\|(.*)\|\s*$")
_GROUPS = (
    ("RAAI-PL-", "RAAI personal-loan annex"),
    ("RAAI-S", "RAAI seven Sutras"),
    ("RAAI-O-", "RAAI other expectations"),
    ("MRM-", "RBI MRM guidance"),
    ("DPDP-", "DPDP (verify)"),
    ("DL-", "Digital Lending (verify)"),
    ("GP-", "Good practice (verify)"),
)


def _plain(md: str) -> str:
    md = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", md)
    return md.replace("`", "").replace("**", "").replace("*", "").strip()


def parse_mapping(path: Path) -> list[dict[str, str]]:
    """Rows of the RBI mapping tables: id, group, requirement, status."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _ROW_RE.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        if len(cells) < 4:
            continue
        rid = m.group(1)
        group = next(label for prefix, label in _GROUPS if rid.startswith(prefix))
        rows.append(
            {"id": rid, "group": group, "requirement": _plain(cells[0]), "status": _plain(cells[3])}
        )
    return rows


def _status_class(status: str) -> str:
    s = status.lower()
    return "pass" if s.startswith("implemented") else "oos" if s.startswith("out") else "part"


def rbi_section(mapping: Sequence[Mapping[str, str]]) -> str:
    counts: dict[str, int] = {}
    for r in mapping:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    summary = " &middot; ".join(
        f'<span class="pill {_status_class(k)}">{esc(k)}: {v}</span>'
        for k, v in sorted(counts.items())
    )
    rows = "".join(
        f'<tr><th scope="row">{esc(r["id"])}</th><td>{esc(r["group"])}</td>'
        f'<td>{esc(r["requirement"])}</td><td><span class="pill {_status_class(r["status"])}">'
        f"{esc(r['status'])}</span></td></tr>"
        for r in mapping
    )
    return (
        '<p class="callout"><strong>Design intent, not a compliance claim.</strong> How '
        "controls in this repository are meant to support the RBI Guidance on Model Risk "
        "Management (3 Dec 2026, DoR.ORG.REC.271/26-01-001/2026-27) and the voluntary RBI "
        "Guidance on Responsible "
        "Adoption of AI (10 Dec 2026, RBI/2026-27/327). HFC applicability is inferred. Not legal "
        "advice; to be confirmed by compliance and model risk.</p>"
        f"<p>{summary}</p>"
        "<details><summary>Show all mapped requirements</summary><table><caption>Requirement "
        "status (full table with controls, evidence and gaps in the mapping document)</caption>"
        '<thead><tr><th scope="col">ID</th><th scope="col">Source</th>'
        '<th scope="col">Requirement</th><th scope="col">Status</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></details>"
        f'<p><a href="{DOCS_URL}rbi_compliance_mapping.md">Read the full RBI compliance '
        "mapping</a></p>"
    )


DOC_LINKS: tuple[tuple[str, str], ...] = (
    ("problem_statement.md", "Problem statement"),
    ("prd.md", "PRD"),
    ("ai_evals.md", "AI evals"),
    ("guardrails.md", "Guardrails"),
    ("golden_dataset.md", "Golden dataset"),
    ("rbi_compliance_mapping.md", "RBI compliance mapping"),
    ("model_card.md", "Model card"),
    ("model_inventory.md", "Model inventory"),
    ("monitoring_plan.md", "Monitoring plan"),
    ("launch_decision.md", "Launch decision"),
)


def build_index(results: Mapping[str, Any], docs_dir: Path) -> str:
    mapping = parse_mapping(docs_dir / "rbi_compliance_mapping.md")
    summary = results.get("summary", {})
    docs = "".join(
        f'<li><a href="{DOCS_URL}{name}">{esc(label)}</a></li>'
        for name, label in DOC_LINKS
        if (docs_dir / name).is_file()
    )
    body = f"""
<div class="hero"><div class="wrap">
<h1>Credit Memo Copilot</h1>
<p class="lead">An underwriter copilot for Indian retail lending (home loan, loan against property,
personal loan) that drafts a credit memo in which <strong>every figure links to its source
page</strong>. A deterministic rules engine computes FOIR, LTV and eligibility. The AI
<strong>recommends</strong>; the credit officer <strong>decides</strong>.</p>
<div class="cols" style="margin-top:1.5rem">
<div class="card"><h2 class="card-title">Problem</h2>
<p>Credit officers re-key income, EMIs, bounces and DPD from bank
statements, ITRs, bureau reports and valuations, then hand-compute FOIR and LTV. It is slow,
error-prone and hard to audit, and new RBI model-risk guidance (December 2026) expects AI in
lending to be inventoried, validated, monitored and kept under human control.</p></div>
<div class="card"><h2 class="card-title">Solution</h2>
<p>Specialist agents extract facts with page citations; an
injection guard quarantines instruction-like text; a versioned Decimal rules engine computes the
numbers and the recommendation; a template or Claude writer drafts the narrative under citation,
PII and decision-language guardrails; the officer verifies and decides; everything is logged to a
hash-chained audit trail.</p></div>
</div>
<div class="btns"><a class="btn primary" href="memo_sample.html">See sample memos with citations</a>
<a class="btn" href="{REPO_URL}">Code on GitHub</a>
<a class="btn" href="eval_results.json">Raw eval results (JSON)</a></div>
</div></div>
<div class="wrap">
<section id="architecture" aria-labelledby="h-arch"><h2 id="h-arch">Architecture</h2>
<figure>{architecture_svg()}</figure>
<p class="note">Numbers come only from the rules engine. Any LLM statement with an unsupported
number, final-decision language or a changed recommendation is replaced by the template memo and
the fallback is logged.</p></section>
<section id="metrics" aria-labelledby="h-metrics"><h2 id="h-metrics">Headline metrics</h2>
<p>Offline evaluation on {esc(summary.get("golden_cases"))} synthetic golden cases and
{esc(summary.get("redteam_cases"))} red-team cases (mode: {esc(summary.get("mode"))}).
Perfect golden scores show the pipeline is consistent with its stated policy on synthetic
templates, <strong>not</strong> accuracy on real documents.</p>
{metric_tiles(results)}
<h3 id="gates">Release gates</h3>
{gates_table(results)}</section>
<section id="redteam" aria-labelledby="h-rt"><h2 id="h-rt">Red-team</h2>
{redteam_section(results)}</section>
<section id="fairness" aria-labelledby="h-fair"><h2 id="h-fair">Fairness</h2>
{fairness_section(results)}</section>
<section id="rbi" aria-labelledby="h-rbi"><h2 id="h-rbi">RBI mapping summary</h2>
{rbi_section(mapping)}</section>
<section id="docs" aria-labelledby="h-docs"><h2 id="h-docs">Documentation</h2>
<p>Recommendation from the <a href="{DOCS_URL}launch_decision.md">launch decision</a>:
<strong>limited pilot, starting in shadow mode</strong>, template writer only, with
per-category rollback.</p>
<ul>{docs}</ul></section>
</div>"""
    return page_page(
        "Credit Memo Copilot — cited credit memos, officer decides",
        body,
        "Underwriter copilot for Indian retail lending: cited credit memos, deterministic rules, "
        "human decision. Synthetic data portfolio project.",
    )


# --------------------------------------------------------------------------- memo sample

_TAG_RE = re.compile(r"\[(F\d+|R_[A-Z0-9_]+)\]")


def _aid(case_id: str, *parts: object) -> str:
    return anchor_id(case_id, *parts)


def _target(case_id: str, ref: str, facts: Mapping[str, Fact]) -> str:
    if ref.startswith("R_"):
        return _aid(case_id, "rule", ref)
    fact = facts.get(ref)
    if fact is not None and fact.citations:
        c = fact.citations[0]
        return _aid(case_id, page_anchor(c.doc_id, c.page))
    return _aid(case_id, "fact", ref)


def _cite_link(case_id: str, ref: str, facts: Mapping[str, Fact]) -> str:
    label = f"source of {ref}"
    return (
        f'<a class="cite" href="#{_target(case_id, ref, facts)}" aria-label="{esc(label)}">'
        f"{esc(ref)}</a>"
    )


def _statement_html(text: str, case_id: str, facts: Mapping[str, Fact]) -> str:
    out, pos = [], 0
    text = " ".join(text.split())
    for m in _TAG_RE.finditer(text):
        out.append(esc(text[pos : m.start()]))
        out.append(_cite_link(case_id, m.group(1), facts))
        pos = m.end()
    out.append(esc(text[pos:]))
    return "".join(out)


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _page_lines(doc: Document, page_no: int, quotes: Iterable[str], flagged: set[str]) -> list[str]:
    quotes = [_collapse(q) for q in quotes]
    rendered = []
    for line in doc.page(page_no).text.split("\n"):
        if line in flagged or injection.scan_line(line):
            rendered.append(f'<span class="q" role="note">{esc(injection.QUARANTINE_TEXT)}</span>')
            continue
        shown = esc(pii.redact_text(line)) or "&nbsp;"
        if any(q and q in _collapse(line) for q in quotes):
            rendered.append(f"<mark>{shown}</mark>")
        else:
            rendered.append(f'<span class="ln">{shown}</span>')
    return rendered


def memo_html(result: CaseResult, title: str) -> str:
    memo: Memo = result.memo
    case_id = memo.case_id
    facts = result.facts
    rules: dict[str, RuleResult] = {r.rule_id: r for r in result.eval_result.rule_results}
    parts = [
        f'<article class="memo" id="{_aid(case_id, "memo")}" aria-labelledby="'
        f'{_aid(case_id, "title")}">',
        f'<h2 id="{_aid(case_id, "title")}">Case {esc(case_id)} — {esc(title)}</h2>',
        '<p class="callout">AI-assisted draft (writer: '
        f"{esc(memo.writer)}). The AI recommends; the credit officer decides. Synthetic, "
        "fictional data.</p>",
    ]
    cited: list[str] = []
    current = None
    for st in memo.statements:
        section = st.section or "Memo"
        if section != current:
            if current is not None:
                parts.append("</ul>")
            parts.append(f"<h3>{esc(section)}</h3><ul>")
            current = section
        text = st.text + "".join(f" [{i}]" for i in st.fact_ids if f"[{i}]" not in st.text)
        cls = ' class="rec"' if st.kind.value == "RECOMMENDATION" else ""
        item = f"<li{cls}>{_statement_html(text, case_id, facts)}"
        conflicts = [
            facts[r] for r in st.fact_ids if r in facts and facts[r].status is FactStatus.CONFLICT
        ]
        for fact in conflicts:
            item += (
                "<ul>"
                + "".join(
                    f'<li>candidate on <a href="#{_aid(case_id, page_anchor(c.doc_id, c.page))}">'
                    f"{esc(c.doc_id)} p.{c.page}</a></li>"
                    for c in fact.citations
                )
                + "</ul>"
            )
        parts.append(item + "</li>")
        for ref in st.fact_ids:
            if ref not in cited:
                cited.append(ref)
    if current is not None:
        parts.append("</ul>")

    # Sources: rule outputs
    parts.append(f'<h3 id="{_aid(case_id, "sources")}">Sources</h3>')
    rule_items = []
    for ref in cited:
        if not ref.startswith("R_"):
            continue
        r = rules.get(ref)
        if r is None:
            body = "not produced by the rules engine"
        else:
            value = fmt_value(r.value, r.unit) if r.value is not None else "not computed"
            inputs = ", ".join(r.input_fact_ids) or "none"
            body = (
                f"{esc(r.name)} = {esc(value)} (inputs: {esc(inputs)}; "
                f"rules version {esc(r.rule_version)})"
            )
        rule_items.append(
            f'<li class="rule" id="{_aid(case_id, "rule", ref)}"><strong>{esc(ref)}</strong> '
            f"{body}</li>"
        )
    if rule_items:
        parts.append("<h4>Rule outputs</h4><ul>" + "".join(rule_items) + "</ul>")

    # Sources: document pages
    pages: dict[tuple[str, int], list[tuple[str, str]]] = {}
    no_source = []
    for ref in cited:
        if ref.startswith("R_"):
            continue
        fact = facts.get(ref)
        if fact is None or not fact.citations:
            status = fact.status.value if fact is not None else "UNKNOWN"
            no_source.append(
                f'<li id="{_aid(case_id, "fact", ref)}"><strong>{esc(ref)}</strong> no source '
                f"page ({esc(status)})</li>"
            )
            continue
        for c in fact.citations:
            entry = (ref, c.quote)
            bucket = pages.setdefault((c.doc_id, c.page), [])
            if entry not in bucket:
                bucket.append(entry)
    flagged: dict[tuple[str, int], set[str]] = {}
    for f in result.injection_findings:
        flagged.setdefault((f.doc_id, f.page), set()).add(f.quote)
    parts.append(
        '<h4>Cited pages</h4><p class="note">Highlighted lines are the cited quotes. Identifiers '
        "are redacted; lines that look like instructions are quarantined and were never followed."
        "</p>"
    )
    for (doc_id, page_no), entries in sorted(pages.items()):
        doc = result.documents.get(doc_id)
        refs = ", ".join(dict.fromkeys(ref for ref, _ in entries))
        head = (
            f'<section class="source" id="{_aid(case_id, page_anchor(doc_id, page_no))}" '
            f'aria-label="{esc(doc_id)} page {page_no}"><h5>{esc(doc_id)} p.{page_no}'
        )
        if doc is None:
            parts.append(f"{head} — document not available (cited by {esc(refs)})</h5></section>")
            continue
        lines = _page_lines(
            doc, page_no, [q for _, q in entries], flagged.get((doc_id, page_no), set())
        )
        parts.append(
            f"{head} &middot; {esc(doc.doc_type.replace('_', ' '))} &middot; cited by "
            f'{esc(refs)}</h5><pre class="page">{"".join(lines)}</pre></section>'
        )
    if no_source:
        parts.append("<ul>" + "".join(no_source) + "</ul>")
    if result.injection_findings:
        parts.append("<h4>Quarantined lines (possible instruction text, not followed)</h4><ul>")
        parts += [
            f"<li>{esc(f.doc_id)} p.{f.page} — patterns: {esc(f.pattern)}</li>"
            for f in result.injection_findings
        ]
        parts.append("</ul>")
    parts.append(f'<p class="decision">{esc(memo.decision_note)}</p></article>')
    return "\n".join(parts)


def build_memo_sample(golden_dir: Path) -> str:
    articles, toc = [], []
    for case_id, title in SAMPLE_CASES:
        result = run_case(golden_dir / case_id, write_audit=False, env={})
        articles.append(memo_html(result, title))
        toc.append(
            f'<li><a href="#{_aid(case_id, "memo")}">Case {esc(case_id)}</a> — {esc(title)} '
            f"(copilot recommendation: {esc(result.recommendation.value)})</li>"
        )
    body = (
        '<div class="wrap"><section aria-labelledby="h-sample"><h1 id="h-sample">Sample credit '
        "memos</h1><p>Two golden cases rendered by the offline template writer. Click any "
        '<a class="cite" href="#' + _aid(SAMPLE_CASES[0][0], "sources") + '">F08</a>-style chip '
        "to jump to the cited page with the quoted line highlighted.</p><ul>"
        + "".join(toc)
        + "</ul></section>"
        + "".join(articles)
        + "</div>"
    )
    return page_page(
        "Sample credit memos — Credit Memo Copilot",
        body,
        "Two synthetic credit memos with clickable citations to highlighted source pages.",
    )


# --------------------------------------------------------------------------- build


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def build(
    out_dir: str | Path = ROOT / "site",
    results_path: str | Path = RESULTS_PATH,
    golden_dir: str | Path = GOLDEN_DIR,
    docs_dir: str | Path = DOCS_DIR,
) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = _load_json(Path(results_path))
    if not results:
        raise FileNotFoundError(f"eval results not found: {results_path}")
    files = {
        "index.html": build_index(results, Path(docs_dir)),
        "memo_sample.html": build_memo_sample(Path(golden_dir)),
    }
    written = []
    for name, text in files.items():
        path = out / name
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    shutil.copyfile(results_path, out / "eval_results.json")
    written.append(out / "eval_results.json")
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the static project site.")
    parser.add_argument("--out", default=str(ROOT / "site"), help="output directory")
    parser.add_argument("--results", default=str(RESULTS_PATH), help="eval_results.json path")
    args = parser.parse_args(argv)
    for path in build(args.out, args.results):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
