---
name: browser-ops
description: >-
  Manage Google Chrome profiles, bookmarks, Safari-to-Chrome migrations,
  offline SQLite favicon population, and managed privacy/password-manager
  policies on Linux and macOS. Use when auditing or editing Chrome settings,
  splitting or importing bookmarks, building icon-only bookmark bars,
  populating favicons without opening tabs, or hardening Chrome policies.
---

# Browser Operations (Chrome & Safari Migration)

## 1. Chrome Storage & Safety Boundaries

Audit before mutating. Never print saved credentials, cookies, tokens, or personal emails.

- **Background prewarm shutdown invariant (if you run one):** On Linux desktops where a browser prewarm systemd user service is configured (e.g., `--no-startup-window --keep-alive-for-test`), closing windows does **not** exit Chrome. Before any offline SQLite/JSON write:
  1. If you run a prewarm service, stop it first (`systemctl --user stop <browser-prewarm>.service`).
  2. Confirm no Chrome process remains running (`pgrep -x chrome` on Linux or `pgrep -x "Google Chrome"` on macOS returns empty; never use `pgrep -f` with a command string that matches your own shell; a leftover `SingletonLock` symlink is stale once its target PID is dead).
  3. Restart the prewarm service afterward (if applicable).
- **`AccountBookmarks` vs local `Bookmarks` (Chrome 134+ account storage):** Signed-in profiles store synced bookmarks in `AccountBookmarks` (carrying `sync_metadata`) paired with OSCrypt-encrypted `EncryptedAccountBookmarks2` (`v11` prefix). **Never edit `AccountBookmarks` raw on disk** — it desyncs from `EncryptedAccountBookmarks2` and Google Sync. Mutate signed-in bookmarks through Chrome (`chrome://bookmarks` or `chrome.bookmarks`); only unsigned/local profiles safely accept offline `Bookmarks` JSON edits.
- **HMAC-protected `Preferences`:** Chrome signs sensitive keys in `Preferences["protection"]["macs"]` + `Secure Preferences` (`homepage`, `session.*`, `default_search_provider_data`, `pinned_tabs`, `extensions.settings`, `profile.content_settings`, `account_values.*`). Use managed policies instead of raw JSON edits for enforced settings.
- **Profile account-type trap (`Local State`):** `profile.info_cache.<dir>.hosted_domain` holds the literal string `"NO_HOSTED_DOMAIN"` for consumer Gmail accounts — never check `bool(hosted_domain)`. Treat an account as workspace-hosted only when `hosted_domain not in ("", "NO_HOSTED_DOMAIN", None)`.
- **Backup before destructive steps:** Copy `AccountBookmarks`, `EncryptedAccountBookmarks2`, `BookmarkMergedSurfaceOrdering`, and `Favicons` (`chmod 600`), plus export a Netscape HTML backup before wiping bookmarks.
- **Live SQLite reads:** When inspecting `Favicons` or `Login Data` while Chrome is running, copy the DB together with any `-journal`, `-wal`, and `-shm` files into a temporary directory before opening.

## 2. Managed Policies (Example Hardening Policy)

Managed system policies apply across **all** existing and future Chrome profiles without fighting Google Sync:
- **Linux:** `/etc/opt/chrome/policies/managed/` (`root:root`, `0644`; Chromium: `/etc/chromium/policies/managed/`). **Never modify distro-managed policy files** in that directory—place user overrides in a dedicated file such as `/etc/opt/chrome/policies/managed/user-privacy.json`, installed via `sudo` (if prompting via a secret helper, deliver via file/stdin rather than argv, then `sudo -S -p '' install -m 644 -o root -g root <src> /etc/opt/chrome/policies/managed/user-privacy.json < "$file"`).
- **macOS:** Deploy via MDM/configuration profile or `/Library/Managed Preferences/com.google.Chrome.plist` (`plutil` / `defaults`).

- **Optional non-work-breaking hardening baseline:** Only set `PasswordManagerEnabled`, `AutofillCreditCardEnabled`, and `AutofillAddressEnabled` to `false` if you use an external password manager (e.g., 1Password, Bitwarden, KeePassXC); omit those three keys if you want Chrome's built-in password manager or autofill.

```json
{
  "PasswordManagerEnabled": false,
  "AutofillCreditCardEnabled": false,
  "AutofillAddressEnabled": false,
  "UrlKeyedAnonymizedDataCollectionEnabled": false,
  "NetworkPredictionOptions": 2,
  "SafeBrowsingProtectionLevel": 1,
  "SafeBrowsingExtendedReportingEnabled": false,
  "SpellCheckServiceEnabled": false,
  "AlternateErrorPagesEnabled": false,
  "PaymentMethodQueryEnabled": false,
  "ShoppingListEnabled": false,
  "UserFeedbackAllowed": false,
  "GenAiDefaultSettings": 2
}
```

- **Work/SSO/LAN guardrails (keep unset globally):**
  - Do **not** block all third-party cookies globally — breaks SharePoint/Okta/Workday/Confluence/Google Docs embedded SSO. Use **uBlock Origin Lite** (Optimal mode) for tracker/ad blocking instead.
  - Do **not** force public DNS-over-HTTPS (`DnsOverHttpsMode`) — breaks corporate split-DNS and local LAN hostnames.
  - Keep `SafeBrowsingProtectionLevel: 1` (local hash-prefix Standard protection; blocks Enhanced URL/file uploads without removing phishing defense).

## 3. Safari → Chrome Bookmark Migration & Icon-Only Bars

- **Safari export quirks (`File → Export → Bookmarks…`):**
  - Omits `PERSONAL_TOOLBAR_FOLDER="true"` on `Favorites` (causing Chrome to nest imports inside `Imported/Favorites`).
  - Often includes duplicate loose root URLs, empty folders (`Bookmarks Menu`, `untitled folder`), and stale-tab-title bugs (bookmarks saved with the previous tab's title).
  - Always audit loose root URLs against folder URLs, deduplicate service-equivalent URLs, fix stale/raw-URL titles, and wrap toolbar nodes in `<DT><H3 PERSONAL_TOOLBAR_FOLDER="true">Bookmarks bar</H3>`.
- **Profile separation rule:** Keep personal/portable links (AI accounts, personal projects, hardware/edge dev, finance, study) in the personal profile and employer-internal SSO links in a disposable work profile so employer transitions are a clean profile delete + recreate.
- **Chrome 159 HTML importer quirks (empirically verified):**
  - **Entity escaping:** Escape only `&`, `<`, `>` in `<A>`/`<H3>` text (and `"` in `HREF="..."`). **Never** emit `&#x27;` or `&quot;` in link text — Chrome's HTML importer leaves `&#x27;` unescaped verbatim in imported titles.
  - **Icon-only "Hide Title" bar:** Empty `<DT><A HREF="..."></A>` imports cleanly as `name: ""` (icon-only on the Bookmarks Bar). Keep **full names on folders** (all Chrome folders share one generic icon), **full titles inside folders** (dropdown readability + Omnibox search), and minimal disambiguator labels on top-bar pins that share an identical favicon or fallback icon.
  - **No `"Imported"` wrapper:** Empty `Bookmarks bar` first (`Ctrl+Shift+O` → `Bookmarks bar` → `Ctrl+A` → `Delete`), then `⋮ → Import bookmarks` so Chrome places `PERSONAL_TOOLBAR_FOLDER="true"` items directly onto `Bookmarks bar`.
- **Pre-handover verification:** Round-trip parse every generated HTML file to confirm balanced `<DL><p>`/`</DL><p>`, exactly one `PERSONAL_TOOLBAR_FOLDER="true"`, zero duplicate URLs, zero `&#x27;`/`&quot;` in link text, and 100% URL accounting against the source export.

## 4. Bulk Favicon Population (`Favicons` SQLite — Zero Tab Opening)

Modern Chrome Bookmark Manager HTML imports largely ignore `ICON="data:image/png;base64,..."`. Populate Chrome's unencrypted local `<Profile>/Favicons` SQLite database instead.

- **Order-of-operations invariant (CRITICAL):** Complete all bookmark deletions (`Ctrl+A → Delete`) and HTML imports **before** injecting `Favicons`. Deleting bookmarks in Chrome *after* injection causes `HistoryBackend` to prune `icon_mapping` rows for unvisited URLs, reverting the bar to grey globes.
- **Harvester source priority** (normalize every image with `magick` or `rsvg-convert` into both `16x16` and `32x32` 8-bit RGBA `PNG32` blobs; for multi-frame `.ico`, pick the widest frame via `magick identify -format '%p %w\n'`):
  1. **macOS Safari Favicon Cache (best for SSO & LAN icons):** Snapshot `~/Library/Safari/Favicon Cache/favicons.db` read-only (`sqlite3 -readonly ... ".backup ..."`) and rsync `favicons/`. **Critical mapping:** `icon_info.uuid` maps to filename **`MD5(uuid).upper()`** (uppercase hex, not stripped hyphens).
  2. **Existing Chrome `Favicons` DBs** (temp copy with journal files).
  3. **Direct LAN fetch** (inspect `<link rel="icon">` + `/favicon.{ico,png,svg}` over local network).
  4. **Public web fetch** (`google.com/s2/favicons?domain_url=...&sz=64` with **default grey-globe MD5 rejection** captured from an invalid domain including `HTTPError.read()`, fallback to DuckDuckGo `ip3` and direct `/favicon.ico`). For Google Workspace sub-apps (`docs.google.com/document`), fetch the dedicated app icon (`kix-favicon-2023q4.ico`) rather than host-matching Drive/Sheets.
- **SQLite write contract (`<Profile>/Favicons`, schema v9):**
  - Stop Chrome cleanly first; back up `Favicons`; match `page_url` byte-for-byte against live `AccountBookmarks` / `Bookmarks`.
  - Populate `favicons(url, icon_type=1)`, `favicon_bitmaps(icon_id, last_updated=<webkit_us>, image_data=<png>, width, height, last_requested=0)` for both `16` and `32`, and `icon_mapping(page_url, icon_id, page_url_type=0)` (`webkit_us = int((time.time() + 11644473600) * 1_000_000)`).
  - Run `PRAGMA integrity_check;` (`ok`) before and after commit, restart Chrome, and re-verify live coverage on a temp copy.

## 5. Verification Checklist

- **Policy:** Validate your policy file (e.g., on Linux, `python3 -m json.tool /etc/opt/chrome/policies/managed/user-privacy.json` succeeds with `0644 root:root`; on macOS, `plutil -lint "/Library/Managed Preferences/com.google.Chrome.plist"` if applicable) and confirm `chrome://policy` shows zero unrecognized/error entries.
- **Bookmarks:** Round-trip HTML parse proves zero lost URLs, zero duplicates, balanced `<DL><p>`, clean entities.
- **Favicons:** Post-restart read-only check confirms `PRAGMA integrity_check = ok`, no leftover large `-journal`, and `top-bar` + `all` mapped counts match expectations.
