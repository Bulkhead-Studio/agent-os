---
name: gemini-billing-recovery
description: >-
  Diagnose and recover Gemini API / Google AI Studio HTTP 402 or depleted credit
  errors on Cloud Prepay and Google Developer Program monthly GCP credits. Use
  when Gemini API calls return 402, quota/billing exhaustion, or stale key errors.
---

# Gemini API / AI Studio Billing Recovery

- **Credit source:** Google AI Ultra consumer AI credits (`25,000`/mo) never fund the Gemini API. Only Google Developer Program monthly GCP credits (`me.developers.google.com/benefits`, `$40`/`$100`/mo) fund API usage.
- **Cloud Prepay rule:** AI Studio Cloud Prepay requires a positive cash balance (`> 0`, `~$5` min) to draw GCP credits first. Keep **Auto-reload OFF** so spend stops cleanly at `$0`.
- **Key scoping:** Scope each app's API keys to its own dedicated GCP project.
- **Recovery steps on `402` / depletion:**
  1. Confirm `Always use this billing account` on `me.developers.google.com/benefits` targets the project's Cloud Prepay billing account.
  2. Top up the minimum Prepay deposit if the cash balance is `≤ 0`.
  3. Inspect both `ai-auth.json` and `secrets.env` (read-only, without printing secret values) for stale keys.
