# Problem Statement — Credit Memo Copilot

> All data and figures in this project are synthetic or illustrative. This is not legal, regulatory or credit advice. Thresholds are illustrative.

## Problem

In Indian retail lending (home loans, loan against property, personal loans), an underwriter or credit officer must turn a stack of applicant documents — bank statements, ITR / Form 16, a credit bureau report and a property valuation — into a **credit memo** (also called a credit appraisal note) before the file goes to sanction.

Most of that time is spent on **assembling and re-checking** the file, not on judgement:

- Re-keying salary credits, EMIs and bounces from 6–12 months of bank statements.
- Reconciling declared income (ITR / Form 16) with income actually credited to the bank.
- Computing FOIR, LTV, EMI and eligible amount in spreadsheets that drift from the current credit policy.
- Writing narrative that a reviewer cannot easily trace back to the source page.

Generic LLM summarisers make this worse in a regulated setting: they produce fluent text with **unsupported numbers**, they can do arithmetic wrongly, and they blur who actually made the credit decision.

**Problem in one line:** underwriters spend too much of each file preparing and verifying the memo, and existing AI tools cannot be trusted with the numbers or the decision.

## Who is affected

| Who | How they are affected |
|---|---|
| Underwriter / credit officer (primary) | Spends most of the file time on data gathering and calculation; carries personal accountability for the memo. |
| Credit head / policy owner | Sees inconsistent policy application, deviations not flagged, slow turnaround time (TAT). |
| Model risk / validation team | Has to validate any AI used in credit; generic LLM tools are hard to validate or explain. |
| Applicant (affected party) | Waits longer for sanction; bears the risk of errors or unfair treatment in an opaque process. |
| Credit processing (CPA) / operations | Re-work loops when memos are returned for missing or inconsistent figures. |

## Evidence

> **Illustrative assumptions** — not measured data. To be validated through discovery (see [mom_test_script.md](mom_test_script.md)) and a pilot.

| Signal | Illustrative assumption | How we would validate |
|---|---|---|
| Memo preparation time per salaried HL file | ~60–90 minutes of officer time | Time-and-motion study on 20 live files |
| Share of that time spent on data gathering and calculation | ~60% | Screen-recording / task log sampling |
| Memos returned by reviewer for figure errors or missing support | ~1 in 5 | Credit head returns log |
| Spreadsheet versions out of sync with current policy | Common in branches | Policy-version audit of calculators |

The simulated interviews in [interview_insights_SIMULATED.md](interview_insights_SIMULATED.md) illustrate the kind of qualitative evidence we would look for; they are **not** real research.

## Why now

Two Reserve Bank of India documents published in December 2026 make *how* AI is used in credit a supervisory question, not just a productivity one:

1. **RBI Guidance on Regulatory Principles for Model Risk Management, 2026** — 3 December 2026 (DoR.ORG.REC.271/26-01-001/2026-27). [Link](https://rbi.org.in/scripts/bs_viewcontent.aspx?Id=5240).
   Expects a model inventory, independent validation before and after deployment, red-teaming (including override, suspension and kill-switch), ongoing monitoring including third-party models, fairness assessment, explainability with compensating controls for GenAI / agentic systems, human-in/on-the-loop and attention to automation bias. Applies to banks, all NBFC layers, AIFIs and others. **Housing finance companies are not named separately**; we *infer* they are covered as NBFCs under Scale Based Regulation — to be confirmed with compliance.
2. **RBI Guidance on Responsible Adoption of AI in the Financial Sector, 2026** — 10 December 2026 (RBI/2026-27/327), voluntary for now. [Link](https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13782).
   Its personal-loan example: AI makes a **recommendation** to an authorised credit officer, the final decision stays with the entity, AI does not approve or reject autonomously, the officer can question / reject / override, rollout is limited with adversarial testing, and loan categories revert to the conventional process if AI needs excessive correction.

A copilot built from day one around *cited facts, deterministic rules and officer decision* is designed to support the expectations in both documents; alignment must be confirmed by the lender's compliance and model risk functions. It is also easier to validate than a general-purpose chatbot.

## Success metrics

| Type | Metric | Illustrative target |
|---|---|---|
| North star | Median memo preparation time per file | −50% vs manual baseline |
| Guardrail | Unsupported numeric statements in memo (number not traceable to a cited fact or rule output) | **0** |
| Guardrail | Officer edit rate (normalised edit distance, AI draft → final memo) | ≤ 20% |
| Guardrail | Override rate (officer decision differs from AI recommendation) | Monitored; investigated if > 15% in any loan category |
| Counter-metric | Automation bias: approvals where the officer opened no citations | ≤ 10% |
| Fairness | Counterfactual twins (differ only in name / gender / region) receive identical outputs | 100% |

Full definitions in [prd.md](prd.md).

## Out of scope

- Autonomous approval or rejection of any loan — the credit officer always decides.
- Credit scoring models / probability-of-default estimation.
- OCR of scanned PDFs (documents are text pages in this prototype).
- Live integrations with real credit bureaus, account aggregators or core banking systems.
- Real customer data of any kind — all data is synthetic.
- MSME, business and gold loans (retail HL, LAP and PL only).
