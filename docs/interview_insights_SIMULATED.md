# Interview Insights (SIMULATED)

> **SIMULATED — NOT REAL RESEARCH.**
> These interviews are SIMULATED for a portfolio project. The participants, quotes and numbers below are fictional, synthesized from public knowledge of Indian retail lending workflows. They show how real discovery would be captured and what would be tested — they must not be cited as evidence.

## Participants

| ID | Synthesized persona | Context |
|---|---|---|
| P1 | Credit officer, salaried home loans | Regional processing hub, private bank |
| P2 | Credit officer, self-employed HL / LAP | Mid-size HFC branch |
| P3 | Credit manager, personal loans | NBFC, high-volume digital channel |
| P4 | Head of retail credit policy | Mid-size bank |
| P5 | Model risk validator | Second-line MRM team, NBFC upper layer |
| P6 | Credit processing (CPA) executive | Back-office file preparation |

## Key insights

1. **Data gathering dominates.** P1, P2 and P6 described most of the file time going into reading bank statements line by line and re-keying figures into a calculator sheet.
2. **Income reconciliation is the hardest judgement.** For self-employed files (P2), ITR income and bank credits rarely match; officers want the gap surfaced, not resolved by a tool.
3. **Trust comes from the source page.** In their last file, every officer re-opened the source page before trusting a pre-filled figure from any tool or colleague.
4. **Calculators drift from policy.** P4 described policy updates taking weeks to reach every branch sheet, causing inconsistent FOIR and LTV treatment.
5. **Accountability is personal.** Officers sign the memo; they reject any tool that "decides" or writes conclusions they did not form.
6. **Validators need evidence, not demos.** P5 wanted a golden dataset, reproducible evals, versioned prompts and a kill-switch before any pilot.

## Key quotes (fictional)

> "I don't need it to think for me. I need it to stop me typing the same salary credit twelve times." — P1 (fictional)

> "If the ITR says one thing and the bank says another, show me both pages. Don't average them." — P2 (fictional)

> "When the queue is long, people tick 'agree'. That's what worries me." — P4 (fictional)

> "Show me the test set and the failure cases first. The demo tells me nothing." — P5 (fictional)

> "Half my returns are because one EMI from the bureau report was missed in FOIR." — P6 (fictional)

## Patterns

- **Verification over generation:** value comes from pre-filled, cited figures; narrative is secondary.
- **Deterministic numbers:** nobody wanted an LLM computing FOIR or LTV.
- **Flags over verdicts:** deviations, bounces, DPD and mismatches should be surfaced as flags for the officer.
- **Governance as an adoption gate:** model risk sign-off, not user enthusiasm, decides whether a pilot starts.

## Surprises

- The **counter-risk** (automation bias under queue pressure) was raised by the policy owner, not the validator — it became a product counter-metric.
- Personal-loan teams (P3) cared more about **consistency** across officers than speed.
- The CPA executive (P6) was the strongest advocate — the back office feels the rework pain most.

## What would invalidate this

- Real time-and-motion data shows memo preparation is under ~20% of file time — the speed case collapses.
- Officers in a pilot approve without opening citations at a high rate — the design does not prevent automation bias.
- Policy rules are too lender-specific to encode in a shared versioned engine.
- Model risk teams will not validate any LLM component even with the LLM limited to narrative.
- Source documents in practice are mostly poor scans, making page-level citation unreliable.
