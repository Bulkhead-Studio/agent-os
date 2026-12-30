---
name: gemini-billing-recovery
description: >-
  Diagnose and recover Gemini API / Google AI Studio HTTP 402 or depleted credit
  errors on Cloud Prepay and Google Cloud billing/credits. Use when Gemini API
  calls return 402, quota/billing exhaustion, or stale key errors.
---

# Gemini API / AI Studio Billing Recovery

- **Consumer vs. Cloud billing:** Consumer subscription credits (for example, Google AI Ultra consumer credits) do not fund the Gemini API. API calls draw from a linked Google Cloud billing account (or, if you use Google Developer Program benefits at `me.developers.google.com/benefits`, its monthly GCP credits).
- **Cloud Prepay rule:** If you use AI Studio Cloud Prepay, it requires a positive cash balance (`> 0`, `~$5` min) before drawing promotional or Developer Program GCP credits. Consider keeping **Auto-reload OFF** if you want spend to stop cleanly at `$0`.
- **Key scoping:** Scope each app's API keys to its own dedicated GCP project.
- **Recovery steps on `402` / depletion:**
  1. Confirm the GCP project is linked to the active billing account (and, if you use Google Developer Program credits, that `Always use this billing account` on `me.developers.google.com/benefits` targets that billing account).
  2. If using Cloud Prepay and the cash balance is `≤ 0`, top up the minimum Prepay deposit.
  3. Inspect your app's credential store and env files (read-only, without printing secret values) for stale or mis-scoped keys.
