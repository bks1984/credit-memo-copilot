"""Checks that the PM discovery docs exist, keep their structure and contain no real-looking PII."""

import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"

REQUIRED_HEADINGS: dict[str, list[str]] = {
    "README.md": ["Discovery", "Product", "Governance"],
    "problem_statement.md": [
        "Problem",
        "Who is affected",
        "Evidence",
        "Why now",
        "Success metrics",
        "Out of scope",
    ],
    "personas.md": [
        "Underwriter / credit officer (primary)",
        "Credit head / policy owner",
        "Model risk validator",
        "Applicant (affected party)",
    ],
    "mom_test_script.md": [
        "Rules",
        "Questions",
        "Follow-ups",
        "Signals of commitment",
        "Bad-data warning signs",
    ],
    "interview_insights_SIMULATED.md": [
        "Participants",
        "Key insights",
        "Key quotes (fictional)",
        "Patterns",
        "Surprises",
        "What would invalidate this",
    ],
    "jtbd.md": [
        "Core job",
        "Job stories",
        "Functional, emotional and social jobs",
        "Job map",
        "Desired outcome statements",
    ],
    "opportunity_solution_tree.md": [
        "Desired outcome",
        "Tree",
        "Prioritisation",
    ],
    "prd.md": [
        "Overview",
        "Goals and non-goals",
        "Users",
        "User stories",
        "Functional requirements",
        "Non-functional requirements",
        "AI design",
        "Success metrics",
        "Guardrails",
        "Evals summary",
        "Regulatory alignment",
        "Rollout",
        "Risks",
        "Open questions",
    ],
    "rbi_compliance_mapping.md": [
        "Sources",
        "Applicability",
        "RBI Model Risk Management guidance (3 Dec 2026)",
        "RBI Responsible Adoption of AI guidance (10 Dec 2026) — seven Sutras",
        "RAAI personal-loan annex",
        "DPDP Act 2023 / Rules 2025 (*verify*)",
        "Summary of gaps before any real use",
    ],
    "model_card.md": [
        "Model details",
        "Intended use",
        "Out of scope",
        "Data",
        "Metrics",
        "Fairness",
        "Limitations",
        "Ethical considerations",
        "Human oversight",
    ],
    "model_inventory.md": ["Summary", "Tiering rationale", "Entries"],
    "monitoring_plan.md": [
        "Metrics and thresholds",
        "Per-category rollback",
        "Revalidation triggers",
        "Audit chain verification",
    ],
    "launch_decision.md": [
        "Recommendation",
        "Evidence against thresholds",
        "Pilot conditions",
        "Open risks",
        "Sign-offs",
    ],
}

PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
AADHAAR_RE = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
API_KEY_MARKER = "sk-ant"
# Only explicit fictional markers are allowed. Masked Aadhaar like "XXXX-XXXX-0001" never
# matches AADHAAR_RE because the first two groups are not digits.
FAKE_PAN_PREFIX = "ZZFAK"
ALLOWED_FAKE_IDS = frozenset({"ZZFAK1234Z"})


def _read(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def _headings(text: str) -> set[str]:
    return {
        m.group(1).strip() for m in re.finditer(r"^#{1,6}\s+(.+?)\s*$", text, flags=re.MULTILINE)
    }


def _pii_findings(text: str) -> list[str]:
    """Return PAN- or Aadhaar-like strings that are not explicit fictional markers."""
    findings = [
        m.group(0)
        for m in PAN_RE.finditer(text)
        if m.group(0) not in ALLOWED_FAKE_IDS and not m.group(0).startswith(FAKE_PAN_PREFIX)
    ]
    findings += [m.group(0) for m in AADHAAR_RE.finditer(text)]
    return findings


def _all_docs() -> list[Path]:
    return sorted(DOCS.glob("*.md"))


@pytest.mark.parametrize("name", sorted(REQUIRED_HEADINGS))
def test_doc_exists(name: str) -> None:
    assert (DOCS / name).is_file(), f"missing docs/{name}"


@pytest.mark.parametrize("name", sorted(REQUIRED_HEADINGS))
def test_required_headings_present(name: str) -> None:
    found = _headings(_read(name))
    missing = [h for h in REQUIRED_HEADINGS[name] if h not in found]
    assert not missing, f"docs/{name} missing headings: {missing}"


def test_insights_marked_simulated() -> None:
    text = _read("interview_insights_SIMULATED.md")
    assert "SIMULATED" in text
    assert "NOT REAL RESEARCH" in text


def test_readme_links_all_existing_docs() -> None:
    readme = _read("README.md")
    for name in REQUIRED_HEADINGS:
        if name != "README.md":
            assert f"]({name})" in readme, f"README does not link {name}"


def test_readme_lists_coming_docs() -> None:
    readme = _read("README.md")
    for name in [
        "golden_dataset",
        "ai_evals",
        "guardrails",
        "rbi_compliance_mapping",
        "model_card",
        "model_inventory",
        "monitoring_plan",
        "launch_decision",
    ]:
        assert name in readme, f"README does not mention {name}"


def test_ost_has_mermaid_diagram() -> None:
    assert "```mermaid" in _read("opportunity_solution_tree.md")


def test_prd_metrics_and_regulatory_content() -> None:
    prd = _read("prd.md")
    for phrase in [
        "North star",
        "Unsupported numeric statements",
        "Officer edit rate",
        "Override rate",
        "Automation bias",
        "Kill-switch",
        "Rollback trigger",
        "https://rbi.org.in/scripts/bs_viewcontent.aspx?Id=5240",
        "https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13782",
        "Not legal advice",
    ]:
        assert phrase in prd, f"prd.md missing {phrase!r}"


def test_problem_statement_cites_rbi_documents() -> None:
    text = _read("problem_statement.md")
    assert "3 December 2026" in text and "10 December 2026" in text
    assert "rbi.org.in" in text
    assert "Illustrative assumptions" in text


def test_docs_folder_has_markdown() -> None:
    assert len(_all_docs()) >= len(REQUIRED_HEADINGS)


@pytest.mark.parametrize("path", _all_docs(), ids=lambda p: p.name)
def test_no_real_looking_pii_or_secrets(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    findings = _pii_findings(text)
    assert not findings, f"{path.name} contains real-looking PAN/Aadhaar: {findings}"
    assert API_KEY_MARKER not in text, f"{path.name} contains an API key marker"


@pytest.mark.parametrize(
    "text",
    [
        "Applicant PAN ABCDE1234F on file",
        "PAN:PQRST6789K",
        "Aadhaar 1234 5678 9012",
        "Aadhaar 123456789012",
    ],
)
def test_pii_check_flags_realistic_ids(text: str) -> None:
    assert _pii_findings(text), f"expected {text!r} to be flagged"


@pytest.mark.parametrize(
    "text",
    [
        "PAN ZZFAK1234Z (fictional)",
        "Aadhaar XXXX XXXX 0001",
        "Aadhaar XXXX-XXXX-0001",
        "Policy RBI/2026-27/327 and DoR.ORG.REC.271/26-01-001/2026-27",
        "XABCDE1234FX is not a standalone PAN",
    ],
)
def test_pii_check_allows_fictional_markers(text: str) -> None:
    assert not _pii_findings(text), f"did not expect {text!r} to be flagged"


@pytest.mark.parametrize("target", ["\u221250%", "\u2264 20%", "\u2264 10%", "100%"])
def test_key_targets_consistent_between_problem_and_prd(target: str) -> None:
    for name in ["problem_statement.md", "prd.md"]:
        assert target in _read(name), f"{name} missing target {target!r}"


def test_governance_docs_carry_disclaimers_and_no_overclaims() -> None:
    mapping = _read("rbi_compliance_mapping.md")
    assert "not legal advice" in mapping.lower()
    assert "inferred" in mapping and "verify" in mapping
    assert "DoR.ORG.REC.271/26-01-001/2026-27" in mapping and "RBI/2026-27/327" in mapping
    for name in ["rbi_compliance_mapping.md", "model_card.md", "launch_decision.md"]:
        text = _read(name).lower()
        for claim in ["fully compliant", "is compliant with", "rbi approved", "rbi-approved"]:
            assert claim not in text, f"{name} overclaims: {claim!r}"


def test_monitoring_plan_reuses_prd_thresholds() -> None:
    plan = _read("monitoring_plan.md")
    for phrase in ["≤ 20%", "> 30%", "> 15%", "> 25%", "30 files", "CMC_AI_DISABLED_PRODUCTS"]:
        assert phrase in plan, f"monitoring_plan.md missing {phrase!r}"


def test_readme_marks_governance_docs_done() -> None:
    readme = _read("README.md")
    assert "Coming" not in readme


def _mapping_rows() -> list[list[str]]:
    rows = []
    for line in _read("rbi_compliance_mapping.md").splitlines():
        if re.match(r"^\|\s*(?:MRM|RAAI|DPDP|DL|GP)-[A-Z0-9-]+\s*\|", line):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    return rows


def test_rbi_mapping_implemented_rows_have_test_or_gate_evidence() -> None:
    rows = _mapping_rows()
    assert len(rows) >= 30
    for cells in rows:
        assert len(cells) == 6, cells[0]
        rid, _req, _control, evidence, status, _gaps = cells
        assert status in {"Implemented", "Partial", "Out of scope"}, (rid, status)
        if status == "Implemented":
            assert "tests/" in evidence or "gate" in evidence, f"{rid}: no test/gate evidence"


def test_rbi_mapping_separates_unverified_good_practice() -> None:
    text = _read("rbi_compliance_mapping.md")
    assert "## Good practice (not verified in RBI text — verify)" in text
    assert "## RAAI — other expectations" in text
    assert "risk appetite" not in text
