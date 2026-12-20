# Jobs To Be Done

## Core job

**Help me turn an applicant's documents into a defensible credit recommendation that I can sign, quickly and without errors I will be held accountable for.**

Job executor: underwriter / credit officer. Job beneficiaries: credit head, applicant, model risk team.

## Job stories

- **When** a new salaried home-loan file lands in my queue, **I want to** see income, existing EMIs and bounces already extracted with links to the source pages, **so I can** spend my time on judgement rather than data entry.
- **When** ITR income and bank-credited income disagree, **I want to** see both figures side by side with their pages and the gap highlighted, **so I can** decide which to rely on and record why.
- **When** I compute eligibility, **I want** FOIR, LTV and EMI calculated by the current approved policy version, **so I can** be confident the numbers match what audit will check.
- **When** a file breaches a policy threshold, **I want** the deviation flagged with the rule that triggered it, **so I can** route it to the right approver.
- **When** I disagree with the AI recommendation, **I want to** override it with a reason in one step, **so I can** stay in control and leave a clean audit trail.
- **When** I am validating the copilot (model risk), **I want to** rerun it on a golden dataset and red-team cases, **so I can** sign off with evidence.

## Functional, emotional and social jobs

| Type | Job |
|---|---|
| Functional | Extract and verify income, obligations, credit history and property value; compute FOIR, LTV, EMI and eligible amount; flag deviations; write the memo. |
| Emotional | Feel confident that every number is correct and traceable; avoid the anxiety of an audit finding with my name on it. |
| Social | Be seen by reviewers and the credit head as rigorous and fast; be seen by applicants as fair. |

## Job map

| Stage | What the officer does | Copilot support |
|---|---|---|
| Define | Understand the product, amount, tenure and applicable policy | Load case, policy version and loan category |
| Locate | Gather bank statements, ITR / Form 16, bureau report, valuation | Check document completeness; mark missing documents |
| Prepare | Extract income, EMIs, bounces, DPD, property value | Specialist agents extract facts with page citations |
| Confirm | Reconcile conflicts and verify against source | Conflicts flagged; one-click jump to cited page |
| Execute | Compute FOIR, LTV, eligibility; write memo; recommend | Deterministic rules engine; LLM writes cited narrative only |
| Monitor | Check deviations and risk flags before submitting | Risk-flag panel; injection and PII guardrails |
| Modify | Edit memo; override recommendation with reason | Edit / override captured with diffs in audit log |
| Conclude | Submit for sanction; officer decides | Memo ends "Decision: pending credit officer"; audit record sealed |

## Desired outcome statements

Format: *direction + metric + object + context*.

1. Minimise the time it takes to extract income and obligations from bank statements.
2. Minimise the likelihood that an EMI in the bureau report is omitted from FOIR.
3. Minimise the time it takes to verify a figure against its source page.
4. Minimise the likelihood that a memo contains a number with no source.
5. Minimise the likelihood that calculations use an outdated policy version.
6. Minimise the time it takes to identify an income mismatch between ITR and bank credits.
7. Minimise the likelihood that a policy deviation goes unflagged.
8. Minimise the effort needed to record an override reason.
9. Minimise the likelihood that applicant name, gender or region changes the recommendation.
10. Minimise the time it takes model risk to reproduce an output for validation.
