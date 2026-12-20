# Personas

> Personas are synthesized for a portfolio project. They are hypotheses to validate, not findings.

## Underwriter / credit officer (primary)

**"Priya", Credit Officer, retail home loans, regional processing hub of a mid-size lender.**

- **Context:** Handles 6–10 files a day across salaried and self-employed HL and LAP. Holds delegated sanction authority up to a limit; larger files go to a credit committee.
- **Goals:** Clear the queue within TAT without errors that come back on audit; write memos a reviewer can sign off quickly.
- **Pains:** Re-keying bank statement data; reconciling ITR income with bank credits; spreadsheet calculators out of sync with policy; being blamed for figures she did not create.
- **Behaviours:** Trusts what she can verify on the source page; keeps her own checklist; skims long narratives.
- **What she needs from AI:** Pre-filled, *cited* figures; deviations flagged; never a decision made for her.
- **Risks to watch:** Automation bias under queue pressure — approving without opening citations.

## Credit head / policy owner

**"Rajesh", Head of Retail Credit Policy.**

- **Goals:** Consistent policy application across branches; lower TAT; fewer audit observations; clean deviation reporting.
- **Pains:** Policy changes take weeks to reach every calculator; deviations hidden in narrative; inconsistent memo quality.
- **Needs:** A single versioned rules engine (FOIR, LTV slabs, eligibility); per-category metrics on edit and override rates; a way to switch AI off for a loan category.
- **Success for him:** Faster sanction without a rise in early delinquency or audit findings.

## Model risk validator

**"Anita", Model Risk Management (second line).**

- **Goals:** Independently validate any model before and after deployment; keep the model inventory current; report to the board MRM committee.
- **Pains:** LLM tools that cannot be explained, benchmarked or reproduced; no audit trail of prompts or model versions; vendor models with no validation evidence.
- **Needs:** Golden dataset, reproducible evals, red-team results, fairness tests, model card, inventory entry, monitoring thresholds and a tested kill-switch.
- **Success for her:** She can sign the validation report with evidence, not trust.

## Applicant (affected party)

**Applicant A, salaried, first home loan** (deliberately unnamed: no name, gender, religion or region cues).

- **Goals:** Quick, fair decision; to know why if declined or sanctioned a lower amount.
- **Pains:** Opaque delays; repeated document requests; fear that a machine rejects him unfairly.
- **Needs:** A human decides; AI use disclosed; reasons are explainable; a grievance channel.
- **Design implication:** No protected or proxy attributes (name, gender, religion, region) may change outputs; the memo explains decisions in terms of policy rules and cited facts.
