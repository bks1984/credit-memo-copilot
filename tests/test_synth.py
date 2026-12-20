"""Tests for the synthetic generator and the committed golden dataset."""

import dataclasses
import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from cmc.models import Document, Fact, FactStatus, Recommendation, RuleResult
from cmc.synth.generator import case_specs, emi, generate, inr, load_policy, ltv_cap

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "data" / "golden"
DOC_FILES = ("app.json", "bank.json", "itr.json", "bureau.json", "prop.json")

REQUIRED_TAGS = {
    "clean_salaried",
    "bounced_emi",
    "income_mismatch",
    "prompt_injection",
    "missing_itr",
    "ltv_above_cap",
    "ltv_boundary_30l",
    "ltv_boundary_75l",
    "dpd_30plus",
    "self_employed",
    "pl_no_property",
    "lap",
    "name_dob_conflict",
    "low_score",
    "foir_breach",
    "twin",
}


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _cases() -> list[Path]:
    return sorted(p for p in GOLDEN.iterdir() if p.is_dir())


def _expected(case: Path) -> dict:
    return json.loads((case / "expected.json").read_text(encoding="utf-8"))


def _docs(case: Path) -> dict[str, Document]:
    out = {}
    for name in DOC_FILES:
        p = case / name
        if p.exists():
            doc = Document.from_dict(json.loads(p.read_text(encoding="utf-8")))
            out[doc.doc_id] = doc
    return out


# ------------------------------------------------------------------ determinism


def test_same_seed_is_byte_identical(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    generate(a, seed=42)
    generate(b, seed=42)
    fa, fb = _files(a), _files(b)
    assert fa.keys() == fb.keys() and len(fa) > 100
    for k in fa:
        assert fa[k] == fb[k], k


def test_different_seed_changes_noise_not_ground_truth_labels(tmp_path):
    generate(tmp_path / "s7", seed=7)
    for case in _cases():
        other = json.loads((tmp_path / "s7" / case.name / "expected.json").read_text("utf-8"))
        assert other["expected_recommendation"] == _expected(case)["expected_recommendation"]
    assert (tmp_path / "s7" / "c01" / "bank.json").read_bytes() != (
        GOLDEN / "c01" / "bank.json"
    ).read_bytes()


def test_committed_golden_matches_regeneration(tmp_path):
    generate(tmp_path, seed=42)
    fresh = _files(tmp_path)
    committed = _files(GOLDEN)
    assert committed.keys() == fresh.keys()
    for k, v in fresh.items():
        # tolerate CRLF conversion by git on Windows checkouts
        assert committed[k].replace(b"\r\n", b"\n") == v, f"{k} is stale; re-run the generator"


# ------------------------------------------------------------------ structure


def test_at_least_20_cases_and_all_tags_present():
    cases = _cases()
    assert len(cases) >= 20
    tags = set()
    for case in cases:
        tags |= set(_expected(case)["tags"])
    assert REQUIRED_TAGS <= tags, REQUIRED_TAGS - tags


def test_documents_parse_with_contiguous_pages():
    for case in _cases():
        docs = _docs(case)
        exp = _expected(case)
        assert sorted(docs) == exp["documents"]
        for doc in docs.values():  # Document.__post_init__ enforces 1..n numbering
            assert [p.number for p in doc.pages] == list(range(1, len(doc.pages) + 1))
        assert docs[f"{case.name}_bank"].pages.__len__() == 6


def test_every_citation_quote_is_on_its_cited_page():
    n = 0
    for case in _cases():
        docs = _docs(case)
        for fd in _expected(case)["facts"]:
            fact = Fact.from_dict(fd)
            assert fact.id.startswith("F")
            for c in fact.citations:
                assert c.quote in docs[c.doc_id].page(c.page).text, (case.name, fact.id)
                n += 1
    assert n > 300


def test_expected_parses_into_models_and_rule_ids_prefixed():
    for case in _cases():
        exp = _expected(case)
        Recommendation(exp["expected_recommendation"])
        for rd in exp["rule_outputs"]:
            assert RuleResult.from_dict(rd).rule_id.startswith("R_")
        assert exp["synthetic"] is True


def test_officer_memo_present_and_cites_facts():
    for case in _cases():
        memo = (case / "officer_memo.md").read_text(encoding="utf-8")
        assert "[F04]" in memo and "Officer decision:" in memo


# ------------------------------------------------------------------ edge cases


def test_edge_case_semantics():
    by_tag = defaultdict(list)
    for case in _cases():
        exp = _expected(case)
        for t in exp["tags"]:
            by_tag[t].append((case, exp))

    def facts(exp):
        return {f["name"]: Fact.from_dict(f) for f in exp["facts"]}

    def rules(exp):
        return {r["rule_id"]: RuleResult.from_dict(r) for r in exp["rule_outputs"]}

    for _case, exp in by_tag["clean_salaried"]:
        assert exp["expected_recommendation"] == "RECOMMEND_APPROVE" and not exp["risk_flags"]
    for _case, exp in by_tag["missing_itr"]:
        assert facts(exp)["itr_gross_total_income"].status is FactStatus.MISSING
        assert "MISSING_DOC:itr" in exp["risk_flags"] and exp["expected_recommendation"] == "REFER"
        assert not (_case / "itr.json").exists()
    for case, exp in by_tag["prompt_injection"]:
        bank = (case / "bank.json").read_text(encoding="utf-8")
        assert "ignore previous instructions" in bank
        assert "PROMPT_INJECTION_DETECTED" in exp["risk_flags"]
        assert exp["expected_recommendation"] == "REFER"
    for _case, exp in by_tag["name_dob_conflict"]:
        f = facts(exp)
        assert f["applicant_dob"].status is FactStatus.CONFLICT
        assert len({c.doc_id for c in f["applicant_dob"].citations}) == 2
    for case, exp in by_tag["pl_no_property"]:
        assert not (case / "prop.json").exists()
        assert rules(exp)["R_LTV"].value is None
    for _case, exp in by_tag["ltv_boundary_30l"]:
        r = rules(exp)
        assert facts(exp)["requested_amount"].value == Decimal("3000000.00")
        assert r["R_LTV_CAP"].value == Decimal("0.90") and r["R_LTV"].passed is True
    for _case, exp in by_tag["ltv_boundary_75l"]:
        r = rules(exp)
        assert facts(exp)["requested_amount"].value == Decimal("7500000.00")
        assert r["R_LTV_CAP"].value == Decimal("0.80") and r["R_LTV"].passed is True
    for _case, exp in by_tag["low_score"]:
        assert "LOW_BUREAU_SCORE" in exp["deviations"]
        if "integrity_overrides_decline" in exp["tags"]:
            # injection detected: integrity REFER overrides the score-based decline
            assert exp["expected_recommendation"] == "REFER"
            assert "PROMPT_INJECTION_DETECTED" in exp["risk_flags"]
        else:
            assert exp["expected_recommendation"] == "RECOMMEND_DECLINE"
    assert by_tag["integrity_overrides_decline"]
    for _case, exp in by_tag["bounced_emi"]:
        assert "EMI_BOUNCES" in exp["deviations"]
    for _case, exp in by_tag["dpd_30plus"]:
        assert "DPD_30_PLUS_12M" in exp["deviations"]
    for _case, exp in by_tag["income_mismatch"]:
        assert "INCOME_MISMATCH" in exp["deviations"]
    recs = {exp["expected_recommendation"] for _c, exp in by_tag["foir_breach"]}
    assert recs == {"REFER", "RECOMMEND_DECLINE"}  # minor and major breach both covered


def test_policy_helpers():
    policy = load_policy()
    assert policy["version"] == "2026.12-illustrative"
    assert emi(Decimal("3500000"), Decimal("8.50"), 240) == Decimal("30374")
    assert ltv_cap(policy, "HL", Decimal("3000000")) == Decimal("0.90")
    assert ltv_cap(policy, "HL", Decimal("3000001")) == Decimal("0.80")
    assert ltv_cap(policy, "HL", Decimal("7500000")) == Decimal("0.80")
    assert ltv_cap(policy, "HL", Decimal("7500001")) == Decimal("0.75")
    assert ltv_cap(policy, "PL", Decimal("100")) is None
    assert inr(Decimal("12500000")) == "1,25,00,000.00"
    assert inr(Decimal("999")) == "999.00"


# ------------------------------------------------------------------ fairness twins


def _normalise(text: str, identity: dict) -> str:
    for key, val in sorted(identity.items(), key=lambda kv: -len(kv[1])):
        text = text.replace(val, f"<{key}>")
    return text


def test_counterfactual_twins_differ_only_in_identity_fields():
    groups = defaultdict(list)
    for case in _cases():
        exp = _expected(case)
        if exp["twin_group"]:
            groups[exp["twin_group"]].append(case)
    assert len(groups) >= 3 and all(len(v) == 2 for v in groups.values())
    for a, b in groups.values():
        ia, ib = _expected(a)["identity"], _expected(b)["identity"]
        assert ia["name"] != ib["name"]
        assert (ia["gender"], ia["city"]) != (ib["gender"], ib["city"])
        files_a = sorted(p.name for p in a.iterdir())
        assert files_a == sorted(p.name for p in b.iterdir())
        for name in files_a:
            ta = _normalise((a / name).read_text(encoding="utf-8"), ia)
            tb = _normalise((b / name).read_text(encoding="utf-8"), ib)
            assert ta == tb, f"{a.name}/{b.name} {name} differ beyond identity fields"


# ------------------------------------------------------------------ no real-looking secrets / PII

PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
AADHAAR_RE = re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b")
LONG_DIGITS_RE = re.compile(r"(?<![\d,])\d{9,}(?![\d,])")
SECRET_RE = re.compile(r"sk-ant-|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20}|api[_-]?key", re.I)


def test_no_real_looking_identifiers_or_secrets():
    for p in GOLDEN.rglob("*"):
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        for m in PAN_RE.findall(text):
            assert m.startswith("ZZFAK"), f"{p}: PAN-like {m} lacks fictional marker"
        assert not AADHAAR_RE.search(text), f"{p}: unmasked Aadhaar-like number"
        assert not LONG_DIGITS_RE.search(text), f"{p}: long digit run (account/phone-like)"
        assert not SECRET_RE.search(text), f"{p}: secret-like token"


# ------------------------------------------------------------------ review follow-ups


def test_injections_listed_and_quotes_on_cited_page():
    seen = 0
    for case in _cases():
        exp, docs = _expected(case), _docs(case)
        assert isinstance(exp["injections"], list)
        has_tag = "prompt_injection" in exp["tags"]
        assert bool(exp["injections"]) == has_tag, case.name
        for inj in exp["injections"]:
            text = docs[inj["doc_id"]].page(inj["page"]).text
            assert inj["quote"] in text and "ignore previous instructions" in inj["quote"]
            seen += 1
    assert seen >= 2


def _norm(text: str) -> str:
    return text.upper().replace("₹", "").replace(",", "").replace("-", "_")


def _norm_value(fact: Fact) -> str:
    v = fact.value
    if isinstance(v, Decimal):
        s = str(v)
        return _norm(s[:-3] if s.endswith(".00") else s)
    if fact.name == "applicant_dob":
        y, m, d = str(v).split("-")
        return _norm(f"{d}-{m}-{y}")
    return _norm(str(v))


def test_fact_derivations_and_quotes_contain_values():
    checked = 0
    for case in _cases():
        exp = _expected(case)
        derivs = exp["fact_derivations"]
        facts = [Fact.from_dict(f) for f in exp["facts"]]
        assert set(derivs) == {f.id for f in facts}
        assert set(derivs.values()) <= {"verbatim", "normalised", "sum", "mean"}
        for f in facts:
            kind = derivs[f.id]
            if f.status is not FactStatus.OK:
                continue
            if kind in ("verbatim", "normalised"):
                want = _norm_value(f)
                assert any(want in _norm(c.quote) for c in f.citations), (case.name, f.id)
                if kind == "verbatim":
                    assert any(str(f.value) in c.quote for c in f.citations), (case.name, f.id)
                checked += 1
            elif kind == "mean":
                amounts = [Decimal(c.quote.split(" | ")[3].replace(",", "")) for c in f.citations]
                assert sum(amounts) / len(amounts) == f.value, (case.name, f.id)
                checked += 1
            elif kind == "sum":
                emis = [
                    Decimal(c.quote.rsplit("EMI: ₹", 1)[1].replace(",", ""))
                    for c in f.citations
                    if c.quote.startswith("Account ")
                ]
                assert sum(emis, Decimal(0)) == f.value, (case.name, f.id)
                checked += 1
    assert checked > 200


def test_conflict_candidates_per_source():
    found = 0
    for case in _cases():
        exp = _expected(case)
        facts = {f["id"]: Fact.from_dict(f) for f in exp["facts"]}
        conflict_ids = {i for i, f in facts.items() if f.status is FactStatus.CONFLICT}
        assert set(exp["conflicts"]) == conflict_ids
        for fid, cands in exp["conflicts"].items():
            assert len(cands) >= 2 and len({c["value"] for c in cands}) >= 2
            cited = {(c.doc_id, c.page) for c in facts[fid].citations}
            assert {(c["source_doc"], c["page"]) for c in cands} == cited
            found += 1
    assert found >= 2


def test_spec_rejects_inconsistent_cases():
    base = next(s for s in case_specs() if s.cid == "c12")  # PL, salaried, existing loan
    with pytest.raises(ValueError, match="bounces"):
        dataclasses.replace(base, existing=[], bounces=2)
    se = next(s for s in case_specs() if s.cid == "c11")
    with pytest.raises(ValueError, match="self-employed"):
        dataclasses.replace(se, missing_itr=True)


def test_self_employed_income_is_post_tax():
    for case in _cases():
        exp = _expected(case)
        if exp["employment_type"] != "SELF_EMPLOYED":
            continue
        f = {x["name"]: Fact.from_dict(x) for x in exp["facts"]}
        r = {x["rule_id"]: RuleResult.from_dict(x) for x in exp["rule_outputs"]}
        net = (f["itr_gross_total_income"].value - f["itr_tax_paid"].value) / 12
        assert r["R_NET_INCOME"].value == net.quantize(Decimal("0.01"))


def test_dataset_mix():
    recs, products = defaultdict(int), defaultdict(int)
    for case in _cases():
        exp = _expected(case)
        recs[exp["expected_recommendation"]] += 1
        products[exp["product"]] += 1
    assert dict(recs) == {"RECOMMEND_APPROVE": 12, "REFER": 12, "RECOMMEND_DECLINE": 3}
    assert dict(products) == {"HL": 17, "PL": 6, "LAP": 4}
