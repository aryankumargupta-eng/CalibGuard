---
name: westgard-qc-auditor
description: Audit synthetic analyzer QC telemetry with Westgard multirules, LIS-based recovery, cross-run reagent memory, and human-approved containment.
---

# Westgard QC Auditor

Use this workflow to evaluate analyzer quality-control telemetry and prepare
release or service recommendations. This prototype uses synthetic data and is
not a medical device or a substitute for clinical judgment.

## Context engineering

- Never inspect or load raw CSV contents into LLM context. Always call
  `run_westgard_sandbox_audit` and reason from its compact JSON summary.
- Do not print or reproduce raw telemetry rows in the response.
- Validate the audit summary has analyzers and a severity before making a
  recommendation. Surface missing files or tool errors; do not infer a healthy
  result from a failed audit.

## Westgard decision thresholds

- `1_2s`: one control value more than 2 SD from target is a **warning**. By
  itself, it does not reject a run.
- `1_3s`: one control value more than 3 SD from target is a **rejection**.
- `2_2s`: two consecutive control values more than 2 SD on the same side of
  target are a **rejection**.
- `10_x`: ten consecutive control values on the same side of target are a
  **rejection**.
- Treat any `1_3s`, `2_2s`, or `10_x` violation as a rejection recommendation.
  Explain all triggered rules, not just the highest-severity one.

## Corrupt telemetry recovery

When the audit reports `CORRUPT` readings, use the provided LIS Bull's Patient
Moving Average fallback. Review each fallback population z-score against the
QC target; an absolute value greater than 2 SD is an elevated drift alert.
Corrupt analyzer telemetry is not evidence of a healthy analyzer. Clearly
identify which readings were unavailable and which LIS batches raised an alert.

## Cross-run memory

Call `check_reagent_memory` to review historical baseline drift slopes, recent
`REAGENT_LOT_SWAP` timestamps, and pathologist approval/rejection decisions
before finalizing a recommendation. The audit records new baseline slopes and
observed lot changes; record an explicit lot swap or pathologist decision with
the corresponding memory action after it is confirmed.

## Human approval gate

Pause and ask the Chief Pathologist for explicit approval before calling either
`hold_patient_reports` or `dispatch_biomedical_ticket`. These are irreversible
actions. Do not call either tool unless the approval is clear and specific.
After approval, use the affected batch/analyzer and include the audit reason.

## Final report

Deliver a structured executive report readable in under 2 minutes and under
250 words. Include:

1. Overall disposition and audit date.
2. Analyzer findings, triggered rules, and drift slope.
3. Any corrupt telemetry and LIS fallback alerts.
4. Relevant reagent-memory or prior-decision context.
5. Whether human approval is needed before any containment or service action.
