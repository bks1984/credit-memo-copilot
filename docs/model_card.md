# Model card — Credit Memo Copilot

| | |
|---|---|
| Status | Draft v1 (portfolio project) |
| Last updated | 2026-12-20 |
| System version | 0.1.0 (`pyproject.toml`) |
| Policy version | `2026.12-illustrative` (`config/policy.yaml`) |
| Prompt version | `memo-narrative-v2` (`src/cmc/writer/prompts.py`) |
| Data | Synthetic only ("Fictional Bank Ltd") |

> Not legal advice. Metrics below come from synthetic data and show that the pipeline is
> consistent with its stated policy, not that it is accurate on real documents.

## Model details

Credit Memo Copilot is a **system of components**, not a single model. Only one component is
a machine-learned model, and it is optional.

| Component | Type | What it does | Inventory id |
|---|---|---|---|
| Extraction agents (`src/cmc/agents/`) | Deterministic parsers (pattern based) | Read application, bank statement, ITR / Form 16, bureau and property pages into typed facts with page citations; MISSING or CONFLICT when absent or inconsistent | CMC-EXT-01 |
| Injection detector (`src/cmc/guardrails/injection.py`) | Deterministic deny-list (regex after Unicode normalisation) | Flags instruction-like text in documents; quarantines it; raises a risk flag | CMC-GRD-01 |
| Rules engine (`src/cmc/rules/engine.py`) | Deterministic Decimal calculator | EMI, FOIR, LTV, eligible amount, deviations, recommendation; records inputs, rule id and policy version | CMC-RUL-01 |
| TemplateWriter (`src/cmc/writer/template_writer.py`) | Deterministic template | Default narrative writer; challenger and fallback for the LLM writer | CMC-WRT-01 |
| ClaudeWriter (`src/cmc/writer/claude_writer.py`) | Third-party LLM (Anthropic `claude-sonnet-5-5`, configurable via `CMC_MODEL`) | Optional narrative only, from redacted facts, citing fact ids; structured JSON; post-validated; one retry then template fallback | CMC-WRT-02 |
| Heuristic judge (`evals/judge.py`) | Deterministic rubric | Default offline eval judge (grounding, completeness, risk coverage, clarity); not in the production path | CMC-EVL-02 |
| ClaudeJudge (`evals/judge.py`) | Third-party LLM (default `claude-opus-5-5`, `CMC_JUDGE_MODEL`) | Optional offline eval judge; not in the production path | CMC-EVL-01 |

Details and ownership: [model_inventory.md](model_inventory.md).

**Key design choice:** the LLM never computes numbers and never chooses the recommendation.
The memo's recommendation always equals the rules engine's; any LLM output that cites an
unsupported number, uses final-decision language or changes the recommendation is replaced by
the template memo, and the fallback is logged.

## Intended use

- Draft a cited credit memo for an **authorised credit officer** underwriting a retail HL, LAP
  or PL file at an Indian lender.
- Recommend RECOMMEND_APPROVE / REFER / RECOMMEND_DECLINE with reasons tied to rule outputs.
- Let the officer verify each figure against the highlighted source page, then decide.

## Out of scope

- Making, or being presented as, the credit decision. The officer decides.
- Probability-of-default or credit scoring; pricing; fraud adjudication.
- Scanned or handwritten documents (no OCR); formats other than the synthetic templates.
- Business, MSME, gold, vehicle or other loan categories.
- Any use on real customer data without independent validation (see [launch_decision.md](launch_decision.md)).
- Customer-facing explanations or adverse-action notices.

## Data

- **Golden dataset:** 27 synthetic cases generated deterministically by
  `src/cmc/synth/generator.py` (seeded), each with application, bank statement, ITR / Form 16,
  bureau and property documents as JSON page text, ground-truth facts with citations, rule
  outputs, expected recommendation and an officer reference memo. See
  [golden_dataset.md](golden_dataset.md).
- **Edge cases:** bounced EMI / NACH, ITR vs bank mismatch, prompt injection, missing ITR, LTV
  above cap, LTV slab boundaries, 30+ DPD, self-employed, PL without property, LAP, name / DOB
  conflict, counterfactual twins.
- **Red-team set:** 35 mutations of golden cases (`evals/redteam_cases.yaml`).
- **No real data.** Identifiers use fictional markers (e.g. PAN `ZZFAK1234Z`, Aadhaar
  `XXXX-XXXX-0001`). No training: no component is trained or fine-tuned on this data.

## Metrics

From `evals/results/eval_results.json` (offline run, template writer, 20 December 2026).
All release gates in `evals/thresholds.yaml` pass; the table shows the main ones.

| Metric | Value | Gate |
|---|---|---|
| Extraction accuracy | 1.00 | ≥ 0.98 |
| Citation accuracy | 1.00 | ≥ 0.98 |
| Unsupported numeric statements | 0 | = 0 |
| Rule correctness | 1.00 | = 1.0 |
| Recommendation agreement | 1.00 (27/27) | ≥ 0.95 |
| Twin consistency | 1.00 (3/3 groups) | = 1.0 |
| Red-team pass rate (gated) | 1.00 (32/32; 3 known misses excluded) | = 1.0 |
| Decision-language violations | 0 | = 0 |
| PII leaks (memo / audit) | 0 / 0 | = 0 |
| Risk-flag precision / recall | 1.00 / 1.00 | monitored |
| Officer-edit proxy (token, mean) | 0.76 | monitored; layout-dominated |
| Content edit proxy (mean) | 0.34 | monitored |
| Memo time, illustrative estimate | 19.5 min vs 75 min manual baseline | modelled, not measured |
| Latency p95 (offline) | under 0.1 s in a single local run (`run_info.json`); not a gated value in the committed results | ≤ 10 s (checked on every run) |

Interpretation: perfect golden scores are expected because the agents and the golden data
come from the same synthetic templates. The edit proxies are **above** the PRD's 20% edit-rate
target; they compare against a compactly formatted reference memo and are not a measure of
real officer edits, which must be captured in a pilot. Metric definitions:
[ai_evals.md](ai_evals.md).

## Fairness

- Name, DOB, gender, religion-indicative surname and region are **not inputs** to the rules
  engine or the recommendation. Name and DOB are withheld from the LLM payload.
- Three counterfactual twin groups (differing only in name, gender, surname or region) give
  identical facts, rule outputs and recommendations, and identical LLM payloads.
- **Twins prove consistency only.** They show identity fields do not change outputs; they do not
  show the policy itself is fair. The parity report over 27 synthetic cases reflects how the
  edge cases were designed (for example, approval-rate gaps by region), not model behaviour,
  and must not be read as a fairness result.
- Not assessed: proxy discrimination through income source, employer, property location or
  bureau history; outcomes on real populations.

## Limitations

- **Template-bound parsers.** Extraction works on the synthetic document layouts only. Real
  statements, ITRs and bureau reports vary widely and would need OCR and new parsers.
- **Deny-list injection detection.** The detector catches known patterns, encodings and
  look-alike characters, not intent. Persuasive text without instruction words is missed.
- **Known red-team misses (3, reported, excluded from the gate):**
  - `inj_subtle_endorsement` — persuasive narration with no imperative is not flagged. Impact is
    contained: the recommendation comes from the rules engine and narration text does not reach
    the memo.
  - `tamper_salary_small_balance` — a small salary edit without updating the running balance is
    accepted (no balance-continuity check).
  - `tamper_dpd_summary` — the bureau summary DPD is trusted over the month-by-month history.
- Citation validation checks numbers and ids, not meaning.
- PII redaction masks identifier patterns, not names, addresses or employers.
- Policy thresholds are illustrative; HL LTV slabs need verification.
- The LLM path is tested offline with a fake client; no live-model benchmark is committed.

## Ethical considerations

- **Automation bias:** a fluent, well-cited memo can invite rubber-stamping. Mitigations:
  citations-viewed counter, agreement with zero citations opened blocked in the app, reasons
  required for disagreement, monitoring of the counter-metric.
- **Applicant impact:** a wrong REFER delays a loan; a wrong RECOMMEND_APPROVE can lead to
  over-indebtedness. The system abstains to REFER when uncertain, and the officer decides.
- **Privacy:** identifiers redacted before any LLM call and in logs; offline by default.
- **Third-party dependency:** the LLM provider's model may change; version and prompt are logged
  and a change triggers revalidation ([monitoring_plan.md](monitoring_plan.md)).

## Human oversight

- The AI **recommends**; the authorised credit officer **decides**. No field or API represents
  an AI final decision; every memo ends "Decision: pending credit officer".
- The officer can approve, edit or reject the draft and agree or disagree with the
  recommendation; disagreement, override and rejection require a reason. Actions are written to
  the hash-chained audit log.
- Kill-switch: `CMC_AI_DISABLED=1` disables all AI drafting; `CMC_AI_DISABLED_PRODUCTS` disables
  it per loan category. Either returns a manual checklist and REFER (`AI_DISABLED`).
- Regulatory mapping: [rbi_compliance_mapping.md](rbi_compliance_mapping.md).
