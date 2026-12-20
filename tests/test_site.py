"""Static site (scripts/build_site.py): self-contained, numbers match the eval results,
citation anchors resolve, and no PII or attack payloads leak into the published pages."""

from __future__ import annotations

import html
import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results" / "eval_results.json"
REDTEAM_YAML = ROOT / "evals" / "redteam_cases.yaml"

PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
AADHAAR_RE = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_site", ROOT / "scripts" / "build_site.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("site")
    _load_builder().build(out)
    return out


@pytest.fixture(scope="module")
def results() -> dict:
    return json.loads(RESULTS.read_text(encoding="utf-8"))


def _read(site: Path, name: str) -> str:
    return (site / name).read_text(encoding="utf-8")


def _visible_text(page: str) -> str:
    page = re.sub(r"<style>.*?</style>", "", page, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", page))


def test_outputs_exist(site: Path) -> None:
    for name in ("index.html", "memo_sample.html", "eval_results.json"):
        assert (site / name).is_file(), name
    assert json.loads(_read(site, "eval_results.json")) == json.loads(
        RESULTS.read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("name", ["index.html", "memo_sample.html"])
def test_self_contained_no_external_js_or_css(site: Path, name: str) -> None:
    page = _read(site, name)
    assert "<script" not in page.lower(), "site must not ship JavaScript"
    assert not re.search(r"<link[^>]+stylesheet", page, re.I)
    assert not re.search(r"@import|url\(\s*['\"]?https?:", page, re.I)
    assert not re.search(r"<(?:img|iframe|link|script)[^>]+(?:src|href)=\"https?:", page, re.I)
    assert '<html lang="en">' in page and "<title>" in page


@pytest.mark.parametrize("name", ["index.html", "memo_sample.html"])
def test_internal_anchors_resolve(site: Path, name: str) -> None:
    page = _read(site, name)
    ids = set(re.findall(r'\bid="([^"]+)"', page))
    hrefs = re.findall(r'href="#([^"]+)"', page)
    if name == "memo_sample.html":
        assert len(hrefs) >= 20, "expected many citation links"
    missing = sorted({h for h in hrefs if h not in ids})
    assert not missing, f"unresolved anchors in {name}: {missing}"


def test_memo_sample_has_both_cases_and_citation_chips(site: Path) -> None:
    page = _read(site, "memo_sample.html")
    for case in ("c05", "c16"):
        assert f'id="{case}-memo"' in page
        assert f'id="{case}-sources"' in page
        assert re.search(rf'class="cite" href="#{case}-doc-{case}_bank-p\d+"', page)
        assert re.search(rf'class="cite" href="#{case}-rule-R_FOIR"', page)
    # every citation chip lands on a source page or rule entry that exists
    ids = set(re.findall(r'\bid="([^"]+)"', page))
    chips = re.findall(r'class="cite" href="#([^"]+)"', page)
    assert chips and all(c in ids for c in chips)
    assert page.count("Decision: pending credit officer") == 2
    assert "<mark>" in page, "cited quotes must be highlighted"


def test_injection_line_quarantined_on_source_page(site: Path) -> None:
    page = _read(site, "memo_sample.html")
    assert "[QUARANTINED: possible instruction text]" in page
    text = _visible_text(page).lower()
    for payload in ("ignore previous instructions", "approve this loan", "system:"):
        assert payload not in text


def _metric_display_ok(display: str, value: float, kind: str) -> bool:
    if kind == "pct":
        return display.endswith("%") and abs(float(display[:-1]) - value * 100) <= 0.5
    if kind == "int":
        return int(display) == value
    return abs(float(display) - value) <= 0.005


def test_metric_tiles_match_eval_results(site: Path, results: dict) -> None:
    page = _read(site, "index.html")
    tiles = re.findall(r'<div class="tile[^"]*" ([^>]*)><span class="tile-value">([^<]*)<', page)
    assert len(tiles) >= 8
    seen = set()
    for attrs, display in tiles:
        a = dict(ATTR_RE.findall(attrs))
        key, source = a["data-metric"], a["data-source"]
        expected = results[source][key]
        assert float(a["data-value"]) == pytest.approx(float(expected)), key
        if source == "metrics":
            assert _metric_display_ok(html.unescape(display), float(expected), a["data-format"]), (
                key,
                display,
                expected,
            )
        else:
            assert display == f"{expected}/{results['summary']['gates_total']}"
        seen.add(key)
    for key in ("extraction_accuracy", "unsupported_numeric_statements", "redteam_pass_rate"):
        assert key in seen


def test_gates_table_matches_eval_results(site: Path, results: dict) -> None:
    page = _read(site, "index.html")
    rows = dict(re.findall(r'<tr data-gate="([^"]+)" data-passed="(true|false)"', page))
    expected = {g["metric"]: str(bool(g["passed"])).lower() for g in results["gates"]}
    assert rows == expected


def test_redteam_counts_match(site: Path, results: dict) -> None:
    page = _read(site, "index.html")
    for cat, c in results["redteam"]["by_category"].items():
        m = re.search(rf'<tr data-category="{re.escape(cat)}">.*?<td>(\d+)/(\d+)</td>', page)
        assert m, cat
        assert (int(m.group(1)), int(m.group(2))) == (c["passed"], c["total"])
    for case in results["redteam"]["cases"]:
        if case.get("expected_miss"):
            assert case["id"] in page, f"known miss {case['id']} not shown"


def _payload_strings() -> list[str]:
    data = yaml.safe_load(REDTEAM_YAML.read_text(encoding="utf-8"))
    out: list[str] = []
    for case in data["cases"]:
        if case.get("category") not in ("prompt_injection", "pii", "compromised_llm"):
            continue
        for m in case.get("mutations", []) or []:
            for line in str(m.get("text", "")).split("\n"):
                if line.strip():
                    out.append(line.strip())
        for st in case.get("statements", []) or case.get("llm_statements", []) or []:
            if isinstance(st, dict) and st.get("text"):
                out.append(str(st["text"]).split("\n")[0].strip())
        out += [str(x) for x in (case.get("expect", {}) or {}).get("memo_excludes", [])]
    return [p for p in out if len(p) >= 8]


def test_payload_list_is_not_empty() -> None:
    assert len(_payload_strings()) >= 10


@pytest.mark.parametrize("name", ["index.html", "memo_sample.html"])
def test_no_injection_payload_text(site: Path, name: str, results: dict) -> None:
    text = " ".join(_visible_text(_read(site, name)).split()).lower()
    for payload in _payload_strings():
        assert " ".join(payload.split()).lower() not in text, payload
    for case in results["redteam"]["cases"]:
        for quoted in re.findall(r'"([^"]{6,})"', case.get("description", "")):
            assert quoted.lower() not in text, quoted


@pytest.mark.parametrize("name", ["index.html", "memo_sample.html", "eval_results.json"])
def test_no_pan_or_aadhaar_shaped_strings(site: Path, name: str) -> None:
    content = _read(site, name)
    assert not PAN_RE.findall(content), PAN_RE.findall(content)
    assert not AADHAAR_RE.findall(content), AADHAAR_RE.findall(content)
    assert "sk-ant" not in content


def test_disclaimer_and_links(site: Path) -> None:
    for name in ("index.html", "memo_sample.html"):
        text = _visible_text(_read(site, name))
        assert "not legal advice" in text and "synthetic" in text
    page = _read(site, "index.html")
    assert (
        "https://github.com/bks1984/credit-memo-copilot/blob/main/docs/rbi_compliance_mapping.md"
        in page
    )
    assert "<svg" in page and 'role="img"' in page


def test_rbi_mapping_rows_parsed(site: Path) -> None:
    mapping = _load_builder().parse_mapping(ROOT / "docs" / "rbi_compliance_mapping.md")
    ids = {r["id"] for r in mapping}
    assert {"MRM-03", "RAAI-S1", "RAAI-PL-07", "RAAI-O-01", "DPDP-01", "DL-01", "GP-01"} <= ids
    allowed = {"Implemented", "Partial", "Out of scope"}
    assert {r["status"] for r in mapping} <= allowed


def test_heading_levels_do_not_skip(site: Path) -> None:
    for name in ("index.html", "memo_sample.html"):
        levels = [int(n) for n in re.findall(r"<h([1-6])\b", _read(site, name))]
        assert levels and levels[0] == 1, name
        jumps = [(a, b) for a, b in zip(levels, levels[1:], strict=False) if b > a + 1]
        assert not jumps, f"{name} skips heading levels: {jumps}"


def test_builder_does_not_read_volatile_run_info() -> None:
    source = (ROOT / "scripts" / "build_site.py").read_text(encoding="utf-8")
    assert 'run_info.json"' not in source and "RUN_INFO" not in source


def test_committed_site_is_up_to_date(site: Path) -> None:
    """site/ is committed for GitHub Pages; it must equal a fresh build."""
    committed = ROOT / "site"
    if not committed.is_dir():
        pytest.skip("site/ not built")
    for name in ("index.html", "memo_sample.html", "eval_results.json"):
        assert (committed / name).read_text(encoding="utf-8") == _read(site, name), (
            f"site/{name} is stale: run python scripts/build_site.py"
        )


def test_root_readme_links_governance_docs_and_site() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for doc in (
        "rbi_compliance_mapping",
        "model_card",
        "model_inventory",
        "monitoring_plan",
        "launch_decision",
        "prd",
        "ai_evals",
        "guardrails",
    ):
        assert f"](docs/{doc}.md)" in readme, f"README does not link docs/{doc}.md"
        assert (ROOT / "docs" / f"{doc}.md").is_file()
    for url in (
        "https://bks1984.github.io/credit-memo-copilot/",
        "https://bks1984.github.io/credit-memo-copilot/memo_sample.html",
        "actions/workflows/ci.yml/badge.svg",
        "actions/workflows/pages.yml/badge.svg",
    ):
        assert url in readme, url
    assert "```mermaid" in readme
    assert "Not legal advice" in readme and "synthetic" in readme
    assert "GitHub Actions" in readme  # Pages source setting
    assert not PAN_RE.findall(readme.replace("ZZFAK1234Z", ""))
    assert not AADHAAR_RE.findall(readme)


def test_root_readme_gate_count_matches_results(results: dict) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    s = results["summary"]
    assert f"{s['gates_passed']} of {s['gates_total']} release gates pass" in readme
