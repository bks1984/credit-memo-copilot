# Monitoring plan — Credit Memo Copilot

| | |
|---|---|
| Status | Draft v1 (portfolio project) |
| Last updated | 2026-12-20 |
| Applies from | Shadow mode onwards ([launch_decision.md](launch_decision.md)) |

> All thresholds are **illustrative** and reuse the PRD numbers ([prd.md](prd.md)). They operationalise
> the RBI MRM expectation of ongoing monitoring (including third-party models) and the RAAI
> personal-loan annex principle of reverting a loan category to the conventional process when
> the AI needs excessive correction. Not legal advice.

## Principles

- Offline evals guard **releases**; these metrics guard the **pilot**.
- Every metric is computed **per loan category** (HL, LAP, PL) from the hash-chained audit log
  (`src/cmc/audit.py`; officer actions from `src/cmc/review.py`). No new data collection.
- Window: **rolling 2 weeks**, evaluated only when the category has **at least 30 files** in the
  window; below 30 files the metric is reported but no trigger fires (except zero-tolerance ones).
- Owner for each review: credit policy head (business) with model validation lead (MRM); roles
  are placeholders.

## Metrics and thresholds

| Metric | Definition (from audit log) | Target | Review trigger | Rollback trigger |
|---|---|---|---|---|
| Officer edit rate | Mean normalised token edit distance, AI draft → submitted memo (`officer_edit_rate`) | ≤ 20% | > 20% | **> 30%** |
| Override rate | Officer decision differs from the AI recommendation / decided files | Monitor | **> 15%** | **> 25%** |
| Unsupported-statement rate | Statements failing the citation validator in the **submitted** memo | 0 | — | **any unsupported numeric statement in a submitted memo** |
| Automation-bias rate | Agreements with the AI where `officer_citations_viewed` = 0 / agreements | ≤ 10% | > 10% | > 20% for two consecutive windows (escalate; consider rollback) |
| Writer fallback rate | Runs with `fallback_reason` set / LLM runs (CMC-WRT-02 only) | ≤ 5% | > 5% | > 15% (switch category to template writer) |
| Injection detection rate | Files with `PROMPT_INJECTION_DETECTED` per 1,000 files | Baseline in shadow | 2× shadow baseline or any confirmed bypass | Confirmed bypass that changed a memo |
| Extraction MISSING / CONFLICT drift | Share of files with any MISSING / CONFLICT fact, by document type | Baseline in shadow | +10 percentage points vs baseline | — (fix parsers; REFER already protects) |
| Latency | p95 seconds per draft | ≤ 10 s template; ≤ 30 s LLM | above target for a week | — |
| Cost | LLM spend per memo and per month | Within budget | > 120% of budget | — |
| Kill-switch state | Effective `ai_disabled` / `killswitch_scope` per record | Matches change log | Any mismatch | — |

Thresholds marked **bold** come from the PRD rollback rule. Others are our illustrative
proposals for the pilot.

## Per-category rollback

**Trigger (per loan category):** officer edit rate > 30% **or** override rate > 25% over a rolling
2-week window with ≥ 30 files, **or** any unsupported numeric statement reaching a submitted memo.

**Action (operationalised manually):** there is no automated monitor in this repository that
flips the switch. On a trigger, the on-call credit policy head:

1. Adds the category to `CMC_AI_DISABLED_PRODUCTS` (e.g. `CMC_AI_DISABLED_PRODUCTS=PL`) in the
   deployment configuration. Files in that category then receive the manual checklist and
   REFER (`AI_DISABLED`); other categories are unaffected. For a system-wide issue, set
   `CMC_AI_DISABLED=1`.
2. Confirms the switch took effect: the next audit records for that category show
   `ai_disabled: true` and `killswitch_scope: product:<category>`. (Values other than the
   documented ones leave AI enabled, so verification is mandatory.)
3. Records the change, reason and time in the change log and informs the pilot officers.
4. Opens a root-cause review; AI is re-enabled for the category only after the fix passes the
   offline release gates and revalidation.

## Revalidation triggers

Any of the following requires the offline eval suite (`python -m evals.run_evals --offline`)
to pass and a model validation sign-off before the change is used on live files:

| Trigger | Detected by |
|---|---|
| Policy version change (`config/policy.yaml` `version`, or policy file hash) | `policy_version`, `policy_sha256` in audit records |
| Model version change (`CMC_MODEL`, vendor model update) | `model` in audit records |
| Prompt version change (`PROMPT_VERSION` or prompt hash) | `prompt_version`, `prompt_sha256` in audit records |
| New document layout, document type or loan category | MISSING / CONFLICT drift; change request |
| Rollback trigger fired | This plan |
| Red-team known miss closed or new attack observed | Red-team suite update |

Scheduled revalidation: at least annually, or per the lender's MRM policy if stricter.

## Audit chain verification

- **Daily (pilot):** run `cmc.audit.verify_chain` over the day's log; a break (edited or deleted
  line) is a security incident and the log segment is preserved for investigation.
- **Before each monitoring review:** verify the chain for the whole window before computing metrics.
- **Production:** ship records to write-once storage; the hash chain is tamper evidence, not
  prevention.

## Review cadence

| Cadence | Who (roles) | What |
|---|---|---|
| Daily | Pilot operations lead | Chain verification; zero-tolerance checks (unsupported statement, kill-switch mismatch, confirmed injection bypass) |
| Fortnightly | Credit policy head + model validation lead | All metrics per category vs thresholds; sample of 10 files blind re-reviewed for automation bias |
| Quarterly | MRM committee (placeholder) | Trend review, inventory update, fairness review, decision on scale-up or rollback |

## Gaps

- Metrics are defined against audit fields but no dashboard or alerting job exists yet.
- Baselines (injection rate, MISSING / CONFLICT rate, manual memo time) must be measured in shadow mode.
- Opening a citation is a weak proxy for checking it; blind re-review samples are the stronger signal.
