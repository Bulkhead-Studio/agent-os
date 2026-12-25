---
name: apple-shortcuts
description: Compose, sign, and validate Apple Shortcuts (.shortcut binary plists) programmatically on macOS for iOS/macOS automations. Covers WorkflowKit plist traps (AppIntent ShowWhenRun, inverted Boolean Ifs, Format Date blank output, JSON response checks, no try/catch on URLs), HealthKit lock-screen limits, and secret hygiene. Use when generating, editing, or debugging .shortcut files or iPhone webhook/export automations.
---

# Composing & Validating Apple Shortcuts

Build `.shortcut` files as binary plists (`plistlib.FMT_BINARY`), lint with `plutil`, sign with `/usr/bin/shortcuts sign`, and verify the **live received payload** before shipping. Never assume a signed `.shortcut` works without inspecting what iOS actually sends.

## 1. Architecture & Platform Boundaries
- **Thin phone, smart server:** Keep iOS Shortcuts minimal (trigger + raw data fetch + HTTP POST). Keep deduplication, state watermarks, routing, and review logic on the receiving server/LLM.
- **Personal Automations stay local:** Signed `.shortcut` files transfer actions (via iCloud Drive / AirDrop), never Personal Automation triggers (Workout Ends, Time of Day, App Opened). The user wires the trigger once in iPhone **Shortcuts → Automation**.
- **HealthKit lock-screen boundary:** iOS encrypts HealthKit with `NSFileProtectionComplete` (~10s after screen lock). Shortcuts/AppIntent HealthKit reads (`Find Workout`, etc.) only work when the phone is unlocked; cloud-API webhooks that skip HealthKit work while locked.
- **No inline `try/catch` on network calls:** `is.workflow.actions.downloadurl` (`Get Contents of URL`) aborts the entire shortcut on DNS/TCP failure. Never chain a primary URL directly into a fallback URL — gate on network state **first** (e.g., VPN status → local subnet IP check → failure Notification).

## 2. Build, Sign & Secret Hygiene
```bash
# 1. Write binary plist in 0700 scratch dir, then lint
plutil -lint /tmp/shortcut-build/unsigned.shortcut
# 2. Sign for cross-device import (--mode anyone avoids Apple ID contact mismatch)
shortcuts sign --mode anyone \
  --input /tmp/shortcut-build/unsigned.shortcut \
  --output "<private-icloud-import-path>/MyShortcut.shortcut"
```
- **Never commit tokens or `.shortcut` files carrying webhook URLs into Git.** Clean up `/tmp` scratch immediately after signing, and delete the signed `.shortcut` from iCloud Drive once imported into Apple Shortcuts.

## 3. Empirically Verified WorkflowKit Plist Traps

| Area | Trap that fails silently | Verified pattern |
|---|---|---|
| **AppIntents (`ProvidesDialog`)** | Omitting `ShowWhenRun` pops a blocking modal (`Done` button) that halts background automations; macOS bundle IDs break on iOS. | Set `"ShowWhenRun": False` inside `WFWorkflowActionParameters`. Use the **iOS** `BundleIdentifier` (e.g., `io.tailscale.ipn.ios`, not macOS `*.macsys`) + exact `TeamIdentifier` in `AppIntentDescriptor`. |
| **Boolean `If` (`conditional`)** | Passing integer `WFNumberValue: 1` against a Boolean `AppEntity` property is ignored and silently renders **`is No`** (inverting both branches). | Branch on `WFCondition: 4` (`is No` → fallback; `Otherwise` → truthy) or visually verify the rendered `If` pill on iOS before relying on it. |
| **JSON response checks** | `does not contain` (`WFCondition: 999`) directly on raw `Contents of URL` (file/JSON type) drops the literal string blank. | Extract a required key with `is.workflow.actions.getvalueforkey` (`WFDictionaryKey`) and check with unary **`WFCondition: 101`** (`does not have any value`) — zero literal arguments, cannot render blank. |
| **Date formatting (`Format Date`)** | `is.workflow.actions.format.date` rejects raw `WFTextTokenAttachment` on `WFDate` (or wrong `WFInput` key) and silently emits empty string. | Drop `Format Date`. Attach the date property **directly** inside `Text` (`WFTextTokenString` / `attachmentsByRange`) with `WFDateFormatVariableAggrandizement` (`WFDateFormatStyle: "ISO 8601"`, `WFISO8601IncludeTime: True`). |
| **Inline `\ufffc` attachments** | Off-by-one `attachmentsByRange` keys (`"{pos, 1}"`) drop or shift variables. | Assert in code that `text[pos] == "\ufffc"` for every `"{pos, 1}"` key before dumping the plist. |
| **List variables in JSON POST** | Passing an unjoined `Repeat` / `Append to Variable` list into `WFJSONValues` serializes poorly. | Flatten first with `is.workflow.actions.text.combine` (`WFTextSeparator: "New Lines"`), then attach `Combined Text` inside `WFJSONValues` as a `WFTextTokenString`. |
| **Third-party `AppEntity` properties** | `WFLinkEntityContentPropertyUserInfoEnumMetadata` holds opaque `NSKeyedArchiver` bplists that break if hand-invented. | Clone the exact `Aggrandizements` dict from a known-working exported `.plist`/`.shortcut` (changing only `PropertyName` / `PropertyIdentifier` when siblings share the entity). |

## 4. Validation Gate (Before Shipping)
1. **Static:** `plutil -lint` exits `0`, every `attachmentsByRange` offset matches `\ufffc`, and `shortcuts sign --mode anyone` exits `0`.
2. **Routing paths:** Test every branch live on iPhone (e.g., VPN on, VPN off + Home LAN, offline → Notification) and confirm first-run **"Always Allow"** prompts are accepted.
3. **Payload audit:** Inspect the **actual received HTTP body** on the server (timestamps non-empty and ISO-valid, JSON parses cleanly, downstream ingest/filter passes). Never treat HTTP `200`/`202` alone as proof that fields populated.
