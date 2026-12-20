# Documentation

Product and governance documents for Credit Memo Copilot, in the order a reviewer would read them.

> All data is synthetic. Thresholds are illustrative. Not legal advice.

## Discovery

| Document | What it covers | Status |
|---|---|---|
| [problem_statement.md](problem_statement.md) | Problem, affected users, evidence, why now (RBI Dec 2026), metrics | Done |
| [personas.md](personas.md) | Credit officer, credit head, model risk validator, applicant | Done |
| [mom_test_script.md](mom_test_script.md) | Discovery interview script (past behaviour only) | Done |
| [interview_insights_SIMULATED.md](interview_insights_SIMULATED.md) | Simulated interview synthesis — not real research | Done |
| [jtbd.md](jtbd.md) | Jobs to be done, job map, desired outcomes | Done |
| [opportunity_solution_tree.md](opportunity_solution_tree.md) | Outcome → opportunities → solutions → tests (Mermaid) | Done |

## Product

| Document | What it covers | Status |
|---|---|---|
| [prd.md](prd.md) | Requirements, AI design, metrics, guardrails, regulatory alignment, rollout | Done |
| [golden_dataset.md](golden_dataset.md) | Synthetic golden cases and edge-case coverage | Done |
| [ai_evals.md](ai_evals.md) | Eval metrics, red-team, fairness, LLM-as-judge, thresholds, latest results | Done |
| [guardrails.md](guardrails.md) | Injection, PII, citation, decision-language, abstain, kill-switch | Done |

## Governance

| Document | What it covers | Status |
|---|---|---|
| [rbi_compliance_mapping.md](rbi_compliance_mapping.md) | RBI MRM (3 Dec 2026) and RAAI (10 Dec 2026) mapping | Done |
| [model_card.md](model_card.md) | Model card for the copilot components | Done |
| [model_inventory.md](model_inventory.md) | Model inventory entries | Done |
| [monitoring_plan.md](monitoring_plan.md) | Ongoing monitoring and per-category rollback triggers | Done |
| [launch_decision.md](launch_decision.md) | Go / no-go decision record | Done |
