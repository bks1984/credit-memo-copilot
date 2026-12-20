# Launch decision — Credit Memo Copilot

| | |
|---|---|
| Status | Recommendation (awaiting sign-off) |
| Date | 2026-12-20 |
| Decision options | Go / **Limited pilot** / No-go |
| Evidence | `evals/results/eval_results.json` (offline, 27 golden cases, 35 red-team cases); live summary on the project site |

> Portfolio project on synthetic data. Thresholds are illustrative. Not legal advice; regulatory
> alignment must be confirmed by compliance and model risk.

## Recommendation

**Limited pilot, starting in shadow mode** — not Go, not No-go.

- **Why not No-go:** every release gate in `evals/thresholds.yaml` passes, including the
  zero-tolerance gates (unsupported numeric statements, decision language, PII leaks), the
  fairness twins gate and the gated red-team suite. The AI cannot make a credit decision by
  construction, and a tested per-category kill-switch exists.
- **Why not Go:** the evidence is synthetic and self-validated. The extraction agents and the
  golden data share templates, so perfect scores show consistency, not real-world accuracy.
  The PRD's north star (memo time) and its main guardrail (officer edit rate) have **not been
  measured** with real officers; the offline edit proxies are above the 20% target. Independent
  validation, a board MRM policy and an inventory owner do not exist yet.

## Evidence against thresholds

Values from the offline run of 20 December 2026; the gate list and current values are in
`evals/results/eval_results.json`.

| Criterion | Threshold | Result | Met? |
|---|---|---|---|
| Extraction accuracy | ≥ 0.98 | 1.00 | Yes (synthetic) |
| Citation accuracy | ≥ 0.98 | 1.00 | Yes (synthetic) |
| Unsupported numeric statements | = 0 | 0 | Yes |
| Rule correctness | = 1.0 | 1.00 | Yes |
| Recommendation agreement | ≥ 0.95 | 1.00 (27/27) | Yes |
| Twin consistency | = 1.0 | 1.00 (3/3) | Yes — consistency only |
| Red-team pass rate (gated) | = 1.0 | 1.00 (32/32) | Yes — 3 known misses excluded |
| Decision-language violations | = 0 | 0 | Yes |
| PII leaks (memo / audit) | = 0 | 0 / 0 | Yes |
| Latency p95 (offline) | ≤ 10 s | under 0.1 s in a single local run (`run_info.json`); not a gated value in the committed results | Yes (gate checked each run) |
| Judge within ±1 agreement | ≥ 0.8 | 1.00 (5 author-labelled items) | Yes — small, not independent |
| Memo prep time (north star) | −50% vs manual | 19.5 vs 75 min **modelled** | Not measured |
| Officer edit rate | ≤ 20% | Proxy 0.76 token / 0.34 content vs reference memos | Not measured; proxies above target |
| Override rate | Review > 15% | — | Not measured |
| Automation-bias rate | ≤ 10% | — | Not measured |
| Independent validation | Required (MRM) | Author only | No |

## Decision matrix

| Option | Conditions for choosing it | Assessment |
|---|---|---|
| Go (scale across categories) | All gates pass **and** pilot metrics meet targets for two review periods **and** independent validation signed off | Not met |
| **Limited pilot** | All offline gates pass; kill-switch tested; known misses contained or covered by officer checks; pilot conditions below accepted | **Met** |
| No-go | Any zero-tolerance gate fails, or a known miss can change the recommendation with no compensating control | Not triggered (see risks for the two tampering misses) |

## Pilot conditions

1. **Shadow mode first (2–4 weeks):** copilot drafts in parallel; officers work the file
   manually and record their own decision before seeing the AI recommendation. Measure manual
   baseline time, edit distance, would-be override rate, and MISSING / CONFLICT and injection
   baselines.
2. **Then limited pilot:** one hub; named, trained officers; **template writer only**
   (ClaudeWriter stays off until a live benchmark against the template challenger passes);
   salaried HL first, then LAP, then PL.
3. **Monitoring live** per [monitoring_plan.md](monitoring_plan.md), with the per-category
   rollback trigger (edit rate > 30% or override rate > 25% over a rolling 2 weeks, ≥ 30 files,
   or any unsupported numeric statement in a submitted memo) and daily audit-chain verification.
4. **Mandatory human review** for every REFER and every file with a risk flag; officers must
   open the cited pages for tampering-sensitive fields (salary credits, bureau DPD) until the
   two tampering misses are closed.
5. **Independent validation** by the lender's model validation team on anonymised real samples
   before the pilot moves beyond shadow mode.
6. **Inventory and policy:** entries in [model_inventory.md](model_inventory.md) adopted into the
   lender's register with real owners; HL LTV slabs and HFC applicability confirmed by compliance.
7. **Applicant disclosure and grievance route** agreed with compliance before any applicant is
   affected.

## Open risks

| Risk | Severity | Mitigation / owner (role) |
|---|---|---|
| Real documents differ from synthetic templates; extraction degrades | High | Shadow mode on anonymised samples; MISSING / CONFLICT forces REFER — model owner |
| Small salary tampering without balance update is accepted (`tamper_salary_small_balance`) | Medium | Add balance-continuity check; officer checks in pilot — model owner |
| Bureau DPD summary trusted over history row (`tamper_dpd_summary`) | Medium | Cross-check summary vs history; officer checks in pilot — model owner |
| Persuasive document text not detected (`inj_subtle_endorsement`) | Low (contained) | Rules decide; narration not in memo; classifier follow-up — security lead |
| Automation bias as officers trust the memo | Medium | Zero-citation agreement blocked; counter-metric; blind re-review — credit policy head |
| Fairness beyond twins unknown | Medium | Parity and proxy review on pilot outcomes — model validation lead |
| Third-party LLM change or outage | Low in pilot (template only) | Version logging; fallback; revalidation trigger — AI product owner |
| Regulatory interpretation (HFC scope, DPDP, Digital Lending) | Medium | Compliance review of [rbi_compliance_mapping.md](rbi_compliance_mapping.md) — compliance |

## Sign-offs

Roles only; to be completed by the lender.

| Role | Decision | Date |
|---|---|---|
| Business owner — credit policy head | Pending | — |
| Model owner — AI product owner | Pending | — |
| Model validation lead (independent) | Pending | — |
| Chief risk officer / MRM committee | Pending | — |
| Compliance | Pending | — |
| Information security | Pending | — |
| Data protection officer | Pending | — |
