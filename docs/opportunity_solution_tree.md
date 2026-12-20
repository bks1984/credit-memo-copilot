# Opportunity Solution Tree

Framework: Teresa Torres, *Continuous Discovery Habits*. Desired outcome → opportunities (customer needs) → solutions → assumption tests.

## Desired outcome

**Reduce median memo preparation time by 50% with zero unsupported numeric statements, while the credit officer remains the decision-maker.**

## Tree

```mermaid
flowchart TD
    O["Outcome: -50% memo prep time,<br/>0 unsupported numbers,<br/>officer decides"]

    O --> OP1["Opp 1: Extracting figures<br/>from documents is slow"]
    O --> OP2["Opp 2: Hard to verify a figure<br/>against its source"]
    O --> OP3["Opp 3: Calculations drift<br/>from current policy"]
    O --> OP4["Opp 4: Deviations and red flags<br/>are missed"]
    O --> OP5["Opp 5: AI cannot be validated<br/>or trusted by MRM"]

    OP1 --> S1["S1: Specialist extraction agents<br/>(bank, ITR, bureau, property)"]
    OP1 --> S0["S0 (alternative): Standard checklist +<br/>shared policy calculator, no AI"]
    OP3 --> S0
    OP2 --> S2["S2: Page-level citations<br/>on every fact"]
    OP2 --> S3["S3: Citation viewer with<br/>highlighted quote"]
    OP3 --> S4["S4: Versioned deterministic<br/>rules engine (FOIR/LTV/EMI)"]
    OP4 --> S5["S5: Risk-flag panel +<br/>abstain/REFER on conflict"]
    OP5 --> S6["S6: Golden dataset, evals,<br/>red-team, fairness twins"]
    OP5 --> S7["S7: Audit log + kill-switch"]

    S0 --> A0["Feasibility test: time-and-motion on<br/>20 files with checklist only (baseline)"]
    S1 --> A1["Feasibility test: extraction accuracy<br/>>= 98% on golden set"]
    S2 --> A2["Viability test: 100% of memo numbers<br/>resolve to a cited fact (MRM gate)"]
    S3 --> A3["Desirability test: officers open citations<br/>before approving (pilot)"]
    S4 --> A4["Feasibility test: rule outputs match<br/>golden 100%, slab boundaries"]
    S5 --> A5["Usability test: officers act on flags<br/>for injected / conflicting cases"]
    S6 --> A6["Viability test: MRM validator can<br/>reproduce results offline"]
    S7 --> A7["Feasibility test: kill-switch disables AI,<br/>template path still works"]
```

## Prioritisation

Scores 1 (low) to 5 (high). Priority favours high value, low effort, low risk.

| Solution | Value | Effort | Risk | Priority | Rationale |
|---|---|---|---|---|---|
| S4 Deterministic rules engine | 5 | 2 | 1 | **P0** | Removes LLM arithmetic; core of trust and validation |
| S2 Page-level citations | 5 | 3 | 2 | **P0** | Enables zero unsupported numbers and fast verification |
| S1 Extraction agents | 5 | 3 | 3 | **P0** | Largest time saving; risk mitigated by citations |
| S6 Golden dataset + evals | 4 | 3 | 1 | **P0** | Gate for model-risk validation and CI regression |
| S5 Risk flags + abstain | 4 | 2 | 2 | **P1** | Prevents missed deviations; safe default on uncertainty |
| S7 Audit log + kill-switch | 4 | 1 | 1 | **P1** | Required for governance; cheap to build |
| S3 Citation viewer UI | 4 | 3 | 2 | **P1** | Counters automation bias; makes verification one click |
| S0 Checklist + shared calculator (no AI) | 2 | 1 | 1 | **Baseline** | Cheapest alternative; run first to measure how much of the gain needs AI at all |

## Assumption test types

| Test | Type | Question it answers |
|---|---|---|
| A0 | Feasibility | How much time does a no-AI checklist + calculator already save? |
| A1 | Feasibility | Can agents extract facts accurately enough? |
| A2 | Viability | Will model risk accept the output (zero unsupported numbers)? |
| A3 | Desirability | Do officers actually verify, rather than rubber-stamp? |
| A4 | Feasibility | Is the rules engine correct at policy boundaries? |
| A5 | Usability | Do officers notice and act on risk flags in the UI? |
| A6 | Viability | Can a validator reproduce results independently? |
| A7 | Feasibility | Does the kill-switch fall back cleanly? |

## Riskiest assumptions

1. **Desirability:** officers will verify via citations instead of rubber-stamping — tested by the citations-opened counter in the pilot.
2. **Feasibility:** page-level extraction is reliable on real documents — tested first on synthetic data, then on anonymised samples.
3. **Viability:** model risk will approve an LLM limited to narrative — tested by sharing the model card and eval pack early.
