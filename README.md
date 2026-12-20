# Credit Memo Copilot

**Cited credit memos for Indian retail lending: every figure links to its source page, deterministic rules compute FOIR and LTV, and the AI only recommends. The credit officer decides.**

[![CI](https://github.com/bks1984/credit-memo-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/bks1984/credit-memo-copilot/actions/workflows/ci.yml)
[![Pages](https://github.com/bks1984/credit-memo-copilot/actions/workflows/pages.yml/badge.svg)](https://github.com/bks1984/credit-memo-copilot/actions/workflows/pages.yml)

**Live dashboard:** https://bks1984.github.io/credit-memo-copilot/ · **Sample memos with clickable citations:** https://bks1984.github.io/credit-memo-copilot/memo_sample.html

> All data is synthetic and fictional ("Fictional Bank Ltd"). Thresholds and policy values are illustrative. Nothing here is legal, regulatory or credit advice.

## Problem → Solution

**Problem.** Underwriters for home loans (HL), loans against property (LAP) and personal loans (PL) spend most of a credit memo re-keying income, EMIs, bounces and DPD from bank statements, ITRs, bureau reports and valuations, then working out FOIR and LTV by hand. The work is slow and error-prone, and the reasoning is hard to audit. RBI's December 2026 guidance on model risk management and responsible AI expects any AI in this workflow to be inventoried, validated, monitored and kept under human control.

**Solution.** A copilot in which:
- specialist agents extract facts, each with a citation (document, page, quote);
- a versioned Decimal rules engine computes the numbers and the recommendation (Recommend approve / Refer / Recommend decline);
- a template writer (default) or Claude writes the narrative under citation, PII and decision-language guardrails;
- the officer checks the highlighted source pages and records the decision.

Every run is written to a hash-chained audit log.

| Metric | Role | Target (illustrative) |
|---|---|---|
| Memo prep time | North star | −50% vs manual |
| Unsupported numeric statements | Guardrail (release blocker) | 0 |
| Officer edit rate | Guardrail | ≤ 20% |
| Approvals with zero citations opened | Counter-metric (automation bias) | ≤ 10% |

## Architecture

```mermaid
flowchart LR
    D["Documents<br/>bank, ITR, bureau, property, application"] --> A["Extraction agents<br/>facts + page citations"]
    A --> G["Injection guard<br/>detect + quarantine"]
    G --> R["Rules engine (Decimal, versioned policy)<br/>EMI, FOIR, LTV, eligibility, recommendation"]
    R --> W["Memo writer<br/>template (default) or Claude"]
    W --> V["Guardrails<br/>citation check, PII redaction, decision-language block"]
    V --> O["Credit officer review<br/>verify citations, decide, give reasons"]
    O --> L["Audit log<br/>hash-chained, versions + officer actions"]
    K["Kill-switch<br/>global or per loan category"] -.->|"skip AI writer: manual checklist, REFER"| O
```

Numbers come only from the rules engine. If an LLM statement has an unsupported number, uses final-decision language or changes the recommendation, the template memo replaces it and the fallback is logged.

## PM artefacts

| Discovery | Product | Governance |
|---|---|---|
| [Problem statement](docs/problem_statement.md) | [PRD](docs/prd.md) | [RBI compliance mapping](docs/rbi_compliance_mapping.md) |
| [Personas](docs/personas.md) | [Golden dataset](docs/golden_dataset.md) | [Model card](docs/model_card.md) |
| [Mom Test interview script](docs/mom_test_script.md) | [AI evals](docs/ai_evals.md) | [Model inventory](docs/model_inventory.md) |
| [Interview insights (SIMULATED)](docs/interview_insights_SIMULATED.md) | [Guardrails](docs/guardrails.md) | [Monitoring plan](docs/monitoring_plan.md) |
| [Jobs to be done](docs/jtbd.md) | | [Launch decision](docs/launch_decision.md) |
| [Opportunity solution tree](docs/opportunity_solution_tree.md) | | |

The interview insights are **simulated** and are not real research. Full index: [docs/README.md](docs/README.md).

## AI evals: headline results

Offline run over 27 synthetic golden cases and 35 red-team cases (`evals/results/eval_results.json`). **All 16 of 16 release gates pass.** CI fails on any regression.

| Metric | Result | Gate |
|---|---|---|
| Extraction accuracy | 1.00 | ≥ 0.98 |
| Citation accuracy | 1.00 | ≥ 0.98 |
| Unsupported numeric statements | 0 | = 0 |
| Rule correctness | 1.00 | = 1.0 |
| Recommendation agreement | 1.00 (27/27) | ≥ 0.95 |
| Twin consistency (fairness) | 1.00 (3/3 groups) | = 1.0 |
| Red-team (gated) | 32/32 pass; 3 known misses documented | = 1.0 |
| Decision-language violations · PII leaks | 0 · 0 | = 0 |
| Officer-edit proxy (token / content) | 0.76 / 0.34 | not gated; above the 20% target |
| Memo time | 19.5 vs 75 min (−74%) | modelled estimate, not measured |

**How to read these numbers:**
- Perfect golden scores show the pipeline matches its own policy on synthetic templates. They are not evidence of accuracy on real documents, because the agents and the golden data share templates.
- Twins show consistency, not fairness.
- The edit proxies compare against compactly formatted reference memos.
- The three known misses are listed on the dashboard and in the [model card](docs/model_card.md): persuasive text with no instruction words, small salary tampering, and an edited DPD summary.

## Guardrails

| Guardrail | Behaviour |
|---|---|
| Prompt-injection detector | Unicode-normalised deny-list (English, Hinglish, Devanagari, homoglyphs, zero-width, base64). Flagged lines are quarantined from any LLM and the file goes to REFER. |
| PII redaction | PAN, Aadhaar, account, IFSC, phone and e-mail are masked before any LLM call and in logs. Name and DOB are never sent to the LLM. |
| Citation validator | Every number in the memo must match a cited fact or a rule output. Otherwise the statement is blocked and the template is used. |
| Decision-language blocker | AI text may not say "approved" or "sanctioned". The memo always ends "Decision: pending credit officer". |
| Abstain | Missing documents, conflicts, injection or implausible values lead to REFER. |
| Kill-switch | `CMC_AI_DISABLED=1` (global) or `CMC_AI_DISABLED_PRODUCTS=PL` (per category) gives a manual checklist and no AI recommendation. |

Details: [docs/guardrails.md](docs/guardrails.md).

## RBI alignment

The design maps to the **RBI Guidance on Regulatory Principles for Model Risk Management** (3 Dec 2026, DoR.ORG.REC.271/26-01-001/2026-27) and the voluntary **RBI Guidance on Responsible Adoption of AI** (10 Dec 2026, RBI/2026-27/327; seven Sutras; personal-loan annex). Each row lists the control in this repo, the evidence (a test or gate), a status (Implemented / Partial / Out of scope) and the gaps.

Some items need an organisation and are out of scope for a portfolio project: a board-approved MRM policy, an MRM committee, independent validation, and customer disclosure and grievance handling. HFC applicability is inferred. **Not legal advice.** This is design intent, not a compliance claim; a lender's compliance and model risk teams must confirm alignment. See the [RBI compliance mapping](docs/rbi_compliance_mapping.md).

## Launch decision

**Limited pilot, starting in shadow mode. Not a full launch.**
- All offline gates pass, and the AI cannot decide by construction.
- The evidence is synthetic and self-validated, so the pilot uses the template writer only.
- Per-category rollback is set at edit rate > 30% or override rate > 25% over a rolling two weeks with at least 30 files.
- Independent validation is required before the pilot moves beyond shadow mode.

See the [launch decision](docs/launch_decision.md) and the [monitoring plan](docs/monitoring_plan.md).

## Quickstart

Python 3.12+. Everything runs offline with no API key.

```bash
pip install -e ".[dev]"
python -m cmc.orchestrator data/golden/c01 --out memo.md   # offline template writer, no API key
python -m pytest -q
ruff check .
python -m evals.run_evals --offline                        # all release gates; report in evals/out/
python scripts/build_site.py                               # rebuild the static dashboard in site/

# Officer review app (human in the loop)
pip install -e ".[app]"
streamlit run app/streamlit_app.py
```

**What a run produces**
- The memo ends with "Decision: pending credit officer".
- Each run appends a PII-redacted record to `audit/audit_log.jsonl` (git-ignored). `CMC_AUDIT_PATH` overrides the path.

**Optional Claude narrative**
- Run `pip install -e ".[llm]"`.
- Set `ANTHROPIC_API_KEY` in your environment and optionally `CMC_MODEL` (default `claude-sonnet-5-5`). See `.env.example`; never commit `.env`.
- Add `--writer claude`. Any failure falls back to the template.

**Kill-switch:** `CMC_AI_DISABLED=1` disables AI everywhere; `CMC_AI_DISABLED_PRODUCTS=PL` disables it for one loan category.

**Review app**
- Shows the draft with clickable citation chips; each opens the source page with the quoted line marked. Also shows risk flags, rule computations and a decision form.
- The AI recommends; the officer records the decision (Sanction / Decline / Refer up / Request info).
- A reason is mandatory on disagreement, override or draft rejection.
- Each officer action is appended to the same audit log with the edit rate and citations opened, never the memo text.

## Repository structure

```
config/policy.yaml          illustrative credit policy (versioned; Decimal strings)
src/cmc/
  agents/                   extraction agents -> facts with citations
  rules/engine.py           deterministic EMI, FOIR, LTV, eligibility, recommendation
  guardrails/               injection, PII, citations, decision language, abstain, kill-switch
  writer/                   template writer, Claude writer, prompts, Markdown rendering
  orchestrator.py           end-to-end pipeline + CLI
  review.py, audit.py       officer actions, hash-chained audit log
  synth/generator.py        seeded synthetic golden-case generator
app/streamlit_app.py        human-in-the-loop review app
data/golden/                27 synthetic cases (documents, expected outputs, officer memo)
evals/                      metrics, red-team suite, fairness, judge, thresholds, results
scripts/build_site.py       static dashboard -> site/ (GitHub Pages)
docs/                       PM, product and governance documents
tests/                      unit, integration, docs and site tests
.github/workflows/          ci.yml (lint, tests, eval gates), pages.yml (deploy site)
```

**GitHub Pages setup:** in the repository settings, set Pages → Source to **GitHub Actions**. `pages.yml` deploys after CI succeeds on `main`, building from the commit CI tested.

## Limitations

- Parsers work only on the synthetic document templates: no OCR and no real statement or bureau formats.
- The injection detector is a deny-list. It misses persuasive text that contains no instruction words.
- There is no running-balance check for tampered bank statements, and the bureau DPD summary is not cross-checked against the payment history.
- The citation validator checks numbers and ids, not meaning.
- Redaction does not mask names or addresses.
- Fairness evidence is limited to counterfactual twins on 27 synthetic cases.
- The Claude writer and judge are tested offline with a fake client. No live-model benchmark is committed.
- There is no automated monitor: the per-category rollback is a manual runbook.

## Disclaimer

Portfolio project. All data is synthetic and fictional. Fake identifiers use obviously invalid markers (for example PAN `ZZFAK1234Z`). Thresholds and policy values are illustrative, and HL LTV slabs need verification. Regulatory mappings are design intent, not legal advice and not a claim of compliance. The AI recommends; the credit officer decides.

MIT licence. See [LICENSE](LICENSE).
