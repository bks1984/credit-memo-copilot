# Model inventory — Credit Memo Copilot

| | |
|---|---|
| Status | Draft v1 (portfolio project) |
| Last updated | 2026-12-20 |
| Data | Synthetic only ("Fictional Bank Ltd") |

> The RBI MRM guidance (3 Dec 2026) expects that **no model is used unless it is in the
> inventory**. These entries show what a lender's inventory record for each component would
> contain. Owners are placeholder **roles**, not people. Risk tiers are our proposal and must be
> set by the lender's MRM policy. Not legal advice.

## Summary

| ID | Component | Kind | Proposed risk tier | Validation status | Kill-switch |
|---|---|---|---|---|---|
| CMC-RUL-01 | Rules engine + credit policy `2026.12-illustrative` | Deterministic calculator | High | Developer-tested; independent validation pending | Not switchable (it *is* the conventional calculation); policy change needs re-approval |
| CMC-EXT-01 | Extraction agents | Deterministic parsers | Medium | Developer-tested on synthetic data | `CMC_AI_DISABLED`: officer verifies extracted facts from the checklist; no AI narrative |
| CMC-GRD-01 | Prompt-injection detector | Deterministic deny-list | Medium | Developer-tested; 1 known miss | Cannot be disabled independently (safety control) |
| CMC-WRT-01 | TemplateWriter | Deterministic template | Low | Developer-tested | Global / per-category kill-switch replaces it with the manual checklist |
| CMC-WRT-02 | ClaudeWriter | Third-party LLM | High | Offline tests with fake client only; live benchmark pending | `CMC_AI_DISABLED`, `CMC_AI_DISABLED_PRODUCTS`, or select the template writer |
| CMC-EVL-01 | ClaudeJudge | Third-party LLM (evaluation only) | Low | Calibration harness exists; **not yet calibrated** against a live model (offline tests use a fake client) | Not in production path; off unless invoked |
| CMC-EVL-02 | Heuristic judge | Deterministic rubric (evaluation only) | Low | Within ±1 of author labels on 5 of 5 items (author-labelled, not independent) | Not in production path |

## Tiering rationale

Proposed tiers use three questions: does the component influence a credit outcome, can its
error reach the officer undetected, and is it opaque (third-party / learned)?

- **High** — influences the recommendation or what the officer reads as fact, and errors could
  pass unnoticed: the rules engine (sets the recommendation) and ClaudeWriter (opaque,
  third-party, writes the text the officer reads).
- **Medium** — feeds the high-tier components but every output is cited to a page the officer
  can check: extraction agents and the injection detector.
- **Low** — deterministic text formatting or offline evaluation only.

## Entries

### CMC-RUL-01 — Rules engine and credit policy

| Field | Value |
|---|---|
| Purpose | Compute EMI, FOIR, LTV, eligible amount, deviations and the recommendation |
| Code / config | `src/cmc/rules/engine.py`; `config/policy.yaml` (`version: 2026.12-illustrative`) |
| Inputs | Cited facts (income, EMIs, bureau score, DPD, bounces, property values, loan terms); risk flags |
| Outputs | Rule results with input fact ids, rule id and policy version; recommendation and reasons |
| Owner (role) | Credit policy head (business owner); credit risk analytics lead (model owner) |
| Risk tier | High — sets the recommendation shown to the officer |
| Validation status | 100% rule correctness on 27 golden cases; property-based and boundary tests (`tests/test_rules.py`, `tests/test_rules_props.py`). Independent validation pending. |
| Monitoring | Override rate by loan category and by reason; policy version in every audit record ([monitoring_plan.md](monitoring_plan.md)) |
| Last review | 2026-12-20 (author) |
| Kill-switch / fallback | Deterministic; not switched off. Any policy change requires a new version and revalidation. |

### CMC-EXT-01 — Extraction agents

| Field | Value |
|---|---|
| Purpose | Parse document pages into typed facts with citations (doc id, page, verbatim quote) |
| Code | `src/cmc/agents/` (application, bank statement, ITR, bureau, property, identity) |
| Owner (role) | Credit operations product owner |
| Risk tier | Medium — every fact is cited and checkable; MISSING / CONFLICT force REFER |
| Validation status | Extraction and citation accuracy 1.00 on synthetic golden set; known miss: no bank running-balance check, bureau DPD summary trusted |
| Monitoring | MISSING / CONFLICT rate drift by document type; officer edits on fact lines |
| Last review | 2026-12-20 (author) |
| Kill-switch / fallback | `CMC_AI_DISABLED=1` (or the per-category switch) gives the manual checklist: the officer verifies the extracted facts from the checklist against the source pages; no AI narrative and no AI recommendation |

### CMC-GRD-01 — Prompt-injection detector

| Field | Value |
|---|---|
| Purpose | Detect instruction-like text in documents; quarantine it from any LLM; raise `PROMPT_INJECTION_DETECTED` (REFER) |
| Code | `src/cmc/guardrails/injection.py` |
| Owner (role) | Information security lead (with model owner) |
| Risk tier | Medium — a miss is contained by rules-engine recommendation and data-only document handling |
| Validation status | 9 of 10 injection red-team cases detected; persuasive text without instruction words is a documented miss |
| Monitoring | Injection detection rate per 1,000 files; false-positive review sample |
| Last review | 2026-12-20 (author) |
| Kill-switch / fallback | Not independently switchable (safety control). Detected lines are quarantined, never followed. |

### CMC-WRT-01 — TemplateWriter (challenger / fallback)

| Field | Value |
|---|---|
| Purpose | Deterministic memo narrative from facts and rule outputs; default writer; challenger for CMC-WRT-02 |
| Code | `src/cmc/writer/template_writer.py` |
| Owner (role) | Credit operations product owner |
| Risk tier | Low |
| Validation status | 0 unsupported statements and 0 decision-language violations on golden set |
| Monitoring | Officer edit rate (baseline for comparing CMC-WRT-02) |
| Last review | 2026-12-20 (author) |
| Kill-switch / fallback | Kill-switch replaces it with the manual checklist |

### CMC-WRT-02 — ClaudeWriter (third-party LLM)

| Field | Value |
|---|---|
| Purpose | Optional narrative statements only, citing fact ids; no arithmetic; no recommendation |
| Code | `src/cmc/writer/claude_writer.py`; prompt `src/cmc/writer/prompts.py` (`memo-narrative-v2`) |
| Vendor / model | Anthropic; `claude-sonnet-5-5` by default (`CMC_MODEL`); key from `ANTHROPIC_API_KEY` env only |
| Data sent | Redacted facts with ids; applicant name and DOB withheld; quarantined text never sent as instructions |
| Owner (role) | AI product owner (model owner); vendor management (third-party risk) |
| Risk tier | High — opaque third-party model writing text the officer reads |
| Validation status | Offline tests with a fake client (unsupported number, decision language, refusal, truncation, rogue output all fall back). Live benchmark vs TemplateWriter (edit rate, unsupported rate, judge scores) pending. |
| Challenger | CMC-WRT-01 TemplateWriter |
| Monitoring | Fallback rate and reasons; unsupported-statement rate before fallback; edit rate vs template; latency and cost per memo; model and prompt version drift |
| Last review | 2026-12-20 (author) |
| Kill-switch / fallback | `CMC_AI_DISABLED`, `CMC_AI_DISABLED_PRODUCTS`, or run with the template writer; any validation failure falls back to template automatically |

### CMC-EVL-01 — ClaudeJudge (evaluation only)

| Field | Value |
|---|---|
| Purpose | Optional LLM-as-judge scoring of memos (grounding, completeness, risk coverage, clarity) |
| Code | `evals/judge.py`; default `claude-opus-5-5` (`CMC_JUDGE_MODEL`) |
| Owner (role) | Model validation lead |
| Risk tier | Low — offline evaluation, no effect on files |
| Validation status | Not yet calibrated against a live model: no `llm_vs_human` agreement is recorded in `eval_results.json`. Structured output and redaction are tested offline with a fake client (`tests/test_evals.py::test_claude_judge_uses_structured_output_and_redacts`). Must reach the `judge_within_one_agreement` threshold on the human-labelled set before its scores are used. |
| Monitoring | Agreement with a human-labelled sample at each revalidation |
| Last review | 2026-12-20 (author) |
| Kill-switch / fallback | Not used in production; heuristic judge (CMC-EVL-02) is the default |

### CMC-EVL-02 — Heuristic judge (evaluation only)

| Field | Value |
|---|---|
| Purpose | Deterministic offline rubric scoring memos on grounding, completeness, risk coverage and clarity; the default judge in CI |
| Code | `evals/judge.py` (`heuristic_judge`); labels in `evals/human_labels.yaml` |
| Owner (role) | Model validation lead |
| Risk tier | Low — offline evaluation, no effect on files |
| Validation status | Within ±1 of author labels on 5 of 5 items, exact agreement 0.75 (`judge_within_one_agreement` gate); labels are author-written, not independent |
| Monitoring | Re-calibrate against an independent human-labelled sample at each revalidation |
| Last review | 2026-12-20 (author) |
| Kill-switch / fallback | Not in production path |

## Not in the inventory (and therefore not allowed)

Any other model, model version or prompt. A change to `CMC_MODEL`, `PROMPT_VERSION` or the
policy version needs a new or updated entry and revalidation before use. Technical enforcement
(an allow-list check at start-up) is a follow-up; today it is a documented control.
