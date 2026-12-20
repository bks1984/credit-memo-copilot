# RBI compliance mapping — Credit Memo Copilot

| | |
|---|---|
| Status | Draft v1 (portfolio project) |
| Last updated | 2026-12-20 |
| Scope | Home loan (HL), loan against property (LAP), personal loan (PL) underwriting copilot |
| Data | Synthetic only ("Fictional Bank Ltd") |

> **Disclaimer — not legal advice.** This document records the *design intent* of a portfolio
> project: how each control in this repository is meant to support an expectation in the RBI
> texts below. It is **not** a statement that the product, or any lender using it, is compliant.
> Regulatory summaries are a product team's reading for design purposes and may be incomplete.
> Applicability, interpretation and alignment **must be confirmed by the regulated entity's
> compliance and model risk management functions** against the current official texts. Items
> marked *verify* were not re-checked for this draft; items marked *inferred* are our
> interpretation. All thresholds are illustrative.

## Sources

| Short name | Document | Date | Reference | Nature |
|---|---|---|---|---|
| MRM | RBI Guidance on Regulatory Principles for Model Risk Management, 2026 | 3 December 2026 | DoR.ORG.REC.271/26-01-001/2026-27 ([link](https://rbi.org.in/scripts/bs_viewcontent.aspx?Id=5240)) | Guidance to regulated entities |
| RAAI | RBI Guidance on Responsible Adoption of AI in the Financial Sector, 2026 | 10 December 2026 | RBI/2026-27/327 ([link](https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13782)) | **Voluntary** guidance; seven Sutras; personal-loan annex |
| DPDP | Digital Personal Data Protection Act, 2023 and Rules, 2025 | — | *verify* | Statute and rules |
| DL | RBI Digital Lending Directions, 2025 | — | *verify* | Directions |
| FREE-AI | RBI FREE-AI framework committee report | August 2025 | *verify* | Committee report (background) |

## Applicability

- **MRM scope (as read):** commercial banks, small finance / payments / local area banks,
  RRBs, UCBs and rural co-operative banks, NBFCs in the base, middle, upper and top layers,
  all-India financial institutions (including NHB), ARCs and credit information companies.
- **Housing finance companies (HFCs):** not named separately. We **infer** they are covered
  as NBFCs under Scale Based Regulation (*inferred — verify with compliance*).
- **RAAI:** voluntary. We treat it as a design benchmark, not a mandatory checklist. The
  personal-loan annex is applied to PL directly and, by analogy, to HL and LAP (*inferred*).
- **This repository is not a regulated entity's system.** Governance obligations that need an
  organisation (board policy, committees, independent validators, grievance desks) are shown
  as **Out of scope** with what a lender would have to add.

## How to read the tables

| Status | Meaning |
|---|---|
| Implemented | A control exists in this repository and is exercised by a test, eval or CI gate listed under *Evidence*. Implemented here means "built and tested on synthetic data", not "validated for production". |
| Partial | Some of the expectation is built; the *Gaps* column says what is missing. |
| Out of scope | Needs an organisation or process outside a portfolio repository (e.g. board-approved policy, MRM committee, independent validation by a separate team). Design hooks are noted where they exist. |

## RBI Model Risk Management guidance (3 Dec 2026)

| ID | Requirement (as read) | Control in this repo | Evidence | Status | Gaps |
|---|---|---|---|---|---|
| MRM-01 | Board-approved MRM policy | None (organisational) | — | Out of scope | Lender's board must approve an MRM policy that classifies this system as a model / AI system and sets its risk tier. |
| MRM-02 | MRM committee / oversight structure with clear ownership | Roles named as placeholders in [model_inventory.md](model_inventory.md) and [launch_decision.md](launch_decision.md) | — | Out of scope | Real committee, owners and escalation path needed. |
| MRM-03 | Model inventory; no model used unless it is in the inventory | [model_inventory.md](model_inventory.md) entries for rules engine, extraction agents, injection detector, ClaudeWriter, TemplateWriter, ClaudeJudge, heuristic judge; model, prompt and policy versions written to every audit record (`src/cmc/audit.py`) | `tests/test_orchestrator.py::test_audit_record_schema_and_append_only` | Partial | Inventory is a Markdown file, not a governed register; no technical check that only inventoried model ids can run (a `CMC_MODEL` allow-list is a follow-up). |
| MRM-04 | Independent validation before deployment | Reproducible offline eval harness (`evals/run_evals.py`), golden dataset (`data/golden/`), release gates (`evals/thresholds.yaml`) that a validator can rerun | CI step "Evals (offline release gates)"; all release gates pass in `evals/results/eval_results.json` | Partial | Validation is by the author, not an independent team; golden data and extraction share synthetic templates, so results show consistency, not real-world accuracy. Independent validation itself is **out of scope**. |
| MRM-05 | Post-deployment validation / periodic revalidation | Revalidation triggers in [monitoring_plan.md](monitoring_plan.md) (policy, model, prompt version change) | — | Partial | No production data; cadence and validator are placeholders. |
| MRM-06 | Red-teaming, including override, suspension and kill-switch | Red-team suite `evals/redteam_cases.yaml` (35 cases, OWASP-tagged); global and per-category kill-switch `src/cmc/guardrails/killswitch.py` | `redteam_pass_rate` gate (32/32 gated pass; 3 documented known misses); `tests/test_orchestrator.py::test_global_killswitch_returns_checklist`, `::test_product_killswitch_only_affects_that_product` | Implemented | Red-team written by the builder, not an independent adversary; 3 known misses open (see [model_card.md](model_card.md)). |
| MRM-07 | Ongoing monitoring, including third-party models | Hash-chained audit log with writer used, fallback reason, model and prompt version (`src/cmc/audit.py`); officer actions and edit rate (`src/cmc/review.py`); metrics and thresholds in [monitoring_plan.md](monitoring_plan.md) | `tests/test_orchestrator.py` (audit chain verify / tamper) | Partial | No dashboard or alerting over live logs; metrics would be computed from the audit log in a pilot. |
| MRM-08 | Fairness assessment | Identity facts (name, DOB, gender, surname, region) are not rule inputs; counterfactual twins; parity report (`evals/fairness.py`) | `twin_consistency` gate = 1.0 (3/3 groups); `tests/test_evals.py::test_golden_twins_consistent`; `tests/test_claude_writer.py::test_counterfactual_twins_send_identical_payloads` | Partial | Twins prove *consistency* only. Parity on n=27 synthetic cases reflects case design, not model behaviour. Proxy discrimination via income, employer or location is not assessed. |
| MRM-09 | Explainability thresholds; compensating controls for GenAI / agentic systems | Every fact carries a page citation; deterministic Decimal rules engine records inputs, rule id and version; LLM limited to narrative and post-validated; template fallback | `citation_accuracy` and `unsupported_numeric_statements` gates; `tests/test_guardrails.py::test_citation_validator_flags_unsupported`; `tests/test_claude_writer.py::test_hallucinated_number_rejected_retry_then_fallback` | Implemented | Citation validator checks numbers and ids, not meaning; explainability threshold not formally defined by a lender. |
| MRM-10 | Human-in-the-loop / human-on-the-loop | Memo carries a recommendation only; `Memo.decision_note` fixed to "Decision: pending credit officer"; officer records the decision in the HITL app (`app/streamlit_app.py`, `src/cmc/review.py`) | `tests/test_models.py::test_memo_cannot_claim_final_decision`, `::test_no_final_decision_field_or_value_anywhere`; `decision_language_violations` gate = 0 | Implemented | Defined cases for mandatory senior review are lender policy. |
| MRM-11 | Automation-bias controls | Citations-viewed counter; agreement with zero citations opened is blocked in the app; reason required to disagree or override | `tests/test_app.py::test_agreement_with_zero_citations_blocked`, `::test_disagreement_without_reason_shows_error` | Partial | Counter-metric needs live monitoring and periodic blind re-review; opening a citation is not proof of checking it. |
| MRM-12 | Third-party models validated via benchmarks / challenger models | ClaudeWriter (third-party LLM) runs only behind validators; TemplateWriter is the always-available challenger / fallback; optional ClaudeJudge calibrated to labelled examples | `tests/test_claude_writer.py` (offline fake client); `judge_within_one_agreement` gate | Partial | No benchmark run against a live model is committed (offline by design); vendor due diligence and contract terms are out of scope. |

## RBI Responsible Adoption of AI guidance (10 Dec 2026) — seven Sutras

| ID | Sutra | Control in this repo | Evidence | Status | Gaps |
|---|---|---|---|---|---|
| RAAI-S1 | Trust | Grounded memo: every figure cited to a page; AI disclosure banner on memo and app | `citation_accuracy` gate; `tests/test_app.py::test_app_loads_with_disclosure` | Implemented | Customer-facing trust measures (disclosure to applicants) are out of scope. |
| RAAI-S2 | People First | Officer decides; reasons required for disagreement; manual checklist when AI is off | `tests/test_app.py::test_disagreement_without_reason_shows_error`; kill-switch tests | Implemented | Officer training and workload design are organisational. |
| RAAI-S3 | Innovation with Safeguards | Offline-first; optional LLM behind validators and fallback; staged rollout (shadow then limited pilot) | [launch_decision.md](launch_decision.md); release gates | Partial | Pilot not run; sandbox or regulator engagement out of scope. |
| RAAI-S4 | Fairness & Equity | Protected attributes excluded from rules; twins gate; parity report with caveat | `twin_consistency` gate | Partial | See MRM-08. |
| RAAI-S5 | Accountability | Hash-chained audit log; named (placeholder) owners in inventory; officer action logged with reason | `tests/test_orchestrator.py` audit tests | Partial | Accountable individuals and committee are organisational. |
| RAAI-S6 | Understandable by Design | Citations with highlighted quotes; deterministic rules with versioned config; model card | `citation_accuracy` gate; `tests/test_agents.py::test_every_citation_resolves`; `tests/test_site.py::test_internal_anchors_resolve` (every citation chip lands on its source page); [model_card.md](model_card.md) | Implemented | Applicant-facing explanation of decisions is out of scope. |
| RAAI-S7 | Safety, Resilience & Sustainability | Injection detector and quarantine; PII redaction; template fallback on any writer failure; kill-switch | Red-team suite; `tests/test_claude_writer.py::test_refusal_and_truncation_fall_back` | Partial | Deny-list detector has known misses; no load / availability testing; cost and energy not measured. |

## RAAI personal-loan annex

Applied directly to PL and, by analogy, to HL and LAP (*inferred*).

| ID | Expectation (as read) | Control in this repo | Evidence | Status | Gaps |
|---|---|---|---|---|---|
| RAAI-PL-01 | AI recommends to an authorised credit officer | `Recommendation` enum (RECOMMEND_APPROVE / REFER / RECOMMEND_DECLINE) only | `tests/test_models.py::test_no_final_decision_field_or_value_anywhere` | Implemented | Authorisation of officers (delegation matrix) is lender policy. |
| RAAI-PL-02 | Final credit decision stays with the regulated entity | Decision recorded by the officer in `src/cmc/review.py`; memo ends "Decision: pending credit officer" | `tests/test_models.py::test_memo_cannot_claim_final_decision` | Implemented | — |
| RAAI-PL-03 | AI cannot approve or reject autonomously | No code path issues a decision; decision-language blocker on AI text; recommendation always equals the rules engine's | `decision_language_violations` gate = 0; `tests/test_guardrails.py::test_decision_language_blocked` | Implemented | Blocker is a deny-list with documented misses; the structural control (no decision field) is the primary one. |
| RAAI-PL-04 | Officer can question, reject or override | Approve / edit / reject draft; agree or disagree with reason; override flag logged | `tests/test_app.py::test_valid_submission_writes_officer_action` | Implemented | — |
| RAAI-PL-05 | Mandatory human review in defined cases | Abstain to REFER on missing documents, conflicts, injection, implausible values and deviations (`src/cmc/guardrails/abstain.py`, rules engine) | `recommendation_agreement` gate; red-team `missing_data`, `conflicting_docs` categories | Partial | The list of defined cases is ours and illustrative; the lender's credit policy must define it. |
| RAAI-PL-06 | Limited rollout with adversarial testing | Red-team suite; shadow mode then limited pilot in [launch_decision.md](launch_decision.md) | `redteam_pass_rate` gate | Partial | Pilot not run. |
| RAAI-PL-07 | Revert loan categories to the conventional process if AI needs excessive correction | `CMC_AI_DISABLED_PRODUCTS` per-category kill-switch returns the manual checklist; rollback thresholds in [monitoring_plan.md](monitoring_plan.md) | `tests/test_orchestrator.py::test_product_killswitch_only_affects_that_product`; red-team `killswitch` category | Partial | Switch exists and is tested; the trigger is **operationalised manually** (no automated monitor flips it). |

## RAAI — other expectations

| ID | Expectation (as read) | Control in this repo | Evidence | Status | Gaps |
|---|---|---|---|---|---|
| RAAI-O-01 | Disclose AI use to customers | Disclosure banner for the officer | `tests/test_app.py::test_app_loads_with_disclosure` | Out of scope | Applicant-facing disclosure wording and channel are the lender's. |
| RAAI-O-02 | Grievance redressal for AI-assisted decisions | Audit record links memo, recommendation, officer decision and reason for later review | Audit tests | Out of scope | Grievance process and turnaround are organisational. |

## DPDP Act 2023 / Rules 2025 (*verify*)

| ID | Expectation (as read, *verify*) | Control in this repo | Evidence | Status | Gaps |
|---|---|---|---|---|---|
| DPDP-01 | Data minimisation | Applicant name and DOB are **withheld** from the LLM payload (`WITHHELD_FACTS` in `src/cmc/writer/claude_writer.py`); only the facts the narrative needs are sent | `tests/test_claude_writer.py::test_payload_is_redacted_and_quarantined` | Implemented | Minimisation of the documents themselves (collection stage) is out of scope. |
| DPDP-02 | Protect identifiers in processing and logs | PII redaction of PAN, Aadhaar, account, IFSC, phone, e-mail before any LLM call and in the audit log (`src/cmc/guardrails/pii.py`) | `pii_leaks_memo` and `pii_leaks_audit` gates = 0; `tests/test_guardrails.py::test_pii_golden_identifiers_removed` | Implemented | Names, addresses and employers are not masked by the regex redactor. |
| DPDP-03 | Purpose limitation, consent, retention and erasure | None (the repo processes synthetic data only) | — | Out of scope | Consent capture, retention schedule and erasure of audit records need lender design. |
| DPDP-04 | Cross-border transfer and processor obligations for third-party LLM | Offline by default; LLM optional and env-configured | — | Out of scope | Data residency, processor contract and transfer assessment for any hosted LLM (*verify*). |

## RBI Digital Lending Directions 2025 (*verify*)

| ID | Note (*verify*) | Control in this repo | Evidence | Status | Gaps |
|---|---|---|---|---|---|
| DL-01 | Credit assessment and decisioning remain the regulated entity's responsibility, including where technology or service providers are used | Officer decides; vendor LLM writes narrative only | See RAAI-PL-02 | Partial | Applicability depends on the lender's channel (*verify*). |
| DL-02 | Auditability of algorithmic underwriting | Audit log with versions and input hash | Audit tests | Partial | Retention and regulator access are organisational. |
| DL-03 | Key fact statement, disclosures and grievance officer | None | — | Out of scope | Customer-facing; not part of an internal copilot. |

## Good practice (not verified in RBI text — verify)

These rows are common model-risk practice that we apply to this project. We did **not** confirm
them as explicit expectations in the RBI MRM or RAAI texts; compliance should verify whether and
where they apply.

| ID | Practice | Control in this repo | Evidence | Status | Gaps |
|---|---|---|---|---|---|
| GP-01 | Model development standards and documentation | [prd.md](prd.md), [model_card.md](model_card.md), [guardrails.md](guardrails.md), [ai_evals.md](ai_evals.md), versioned `config/policy.yaml` | `tests/test_docs.py` | Partial | Documentation is author-written and not reviewed by a model risk function; no lender development standard to check it against. |
| GP-02 | Data quality and lineage for model inputs | SHA-256 input hash of raw documents and policy hash in each audit record; MISSING / CONFLICT fact statuses; abstain to REFER | `tests/test_agents.py::test_every_citation_resolves`; `tests/test_orchestrator.py::test_audit_record_schema_and_append_only` | Implemented | Synthetic JSON documents only; no OCR or source-system lineage. |
| GP-03 | Change management and version control | Policy version (`config/policy.yaml` `version`), `PROMPT_VERSION`, model id and rule versions recorded per run; CI gates on every push | `.github/workflows/ci.yml` | Partial | No formal change-approval workflow; revalidation triggers are documented, not enforced. |

## Lending policy parameters (*verify*)

HL LTV slabs in `config/policy.yaml` (90% up to ₹30 lakh, 80% above ₹30 lakh to ₹75 lakh,
75% above ₹75 lakh) follow commonly cited RBI caps and must be verified against current
directions. FOIR caps and LAP LTV are lender policy (illustrative values). PL has no LTV.

## Summary of gaps before any real use

1. Board-approved MRM policy, MRM committee and named owners (MRM-01, MRM-02).
2. Independent validation by a separate team, on representative anonymised documents (MRM-04, MRM-05).
3. A governed inventory register and an allow-list of model ids that can run (MRM-03).
4. Live monitoring over the audit log, with alerting for the rollback thresholds (MRM-07, RAAI-PL-07).
5. Fairness review beyond twins, including proxy variables, on real outcome data (MRM-08).
6. Close the 3 known red-team misses (persuasive text, balance continuity, DPD summary vs history).
7. Customer disclosure, grievance redressal, consent and retention design (RAAI-O-01/02, DPDP-03).
8. Compliance confirmation of HFC applicability and of every *verify* item.
