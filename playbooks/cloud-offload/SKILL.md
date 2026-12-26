---
name: cloud-offload
description: >-
  Offload heavy Linux builds, test suites, parallel refactors, and blinded PR
  or branch code reviews to vendor-managed cloud sandboxes (Claude Code
  ultrareview/cloud, Codex Cloud, Antigravity Remote Agents) using a
  fail-closed per-repo allowlist in ~/.agents/local/guard.json. Use when local
  RAM/CPU is constrained or fanning out self-contained GitHub repo work.
---

# Vendor-Cloud Offload Playbook

Offload heavy, self-contained GitHub repo work to vendor-managed cloud sandboxes when your local machine is RAM/CPU-constrained or when running parallel review/refactor waves. Works across Claude Code, Codex CLI, and Antigravity without requiring a secondary local worker host.

## 1. Fail-Closed Allowlist (`~/.agents/local/guard.json`)

Keep personal repo names, vendor choices, and cloud environment IDs strictly in gitignored `~/.agents/local/guard.json` (never in tracked project `AGENTS.md` files). `hooks/guard-command.py` reads `cloud_offload` fail-closed: unconfigured repos and wildcard keys (`*`, `?`) never trigger a cloud offload hint.

```json
{
  "cloud_offload": {
    "example-linux-repo": {
      "command": "codex exec --cloud --env <ENV_ID> --json \"<task>\"",
      "scope": "Linux builds/tests and PR reviews (keep local-only/private work local)"
    }
  }
}
```

## 2. Eligibility Gate (Offload vs. Keep Local)

- **Offload:**
  - Blinded branch/PR code reviews (`claude ultrareview --json`, zero pre-setup required).
  - Heavy Linux builds, test suites, multi-file refactors, or parallel bakeoffs on pushed GitHub branches (roughly >=5 min of local compute or high RAM/swap cost).
- **Keep local (hard boundaries):**
  - Private/sensitive repos omitted from your `cloud_offload` allowlist.
  - Dirty working trees, tight <50-line edit loops, local `.env`/secrets, LAN/homelab/SSH hardware tasks, and macOS/Xcode/iOS Simulator or local GPU capture suites.

## 3. Cached Per-Project Environments

Configure each allowlisted repo's cloud environment once so runs boot warm instead of reinstalling toolchains:

- **Codex Cloud:** Create a saved per-repo environment and pass `--env <ENV_ID>`; Codex retains saved VM state for up to ~7 days with background refreshes.
- **Claude Code Cloud:** Configure an Ubuntu 24.04 cloud environment setup script (5-min budget; supports `docker pull` and `with-network-secrets`). Successful setup snapshots disk for ~7 days; start live daemons in a repo `SessionStart` hook.
- **Antigravity Remote Agents:** Configure a Remote Project (`--project <PROJECT_ID>`) using repo `.agents/environment.json` plus a lean `/home/antigravity/env-setup.sh`.

## 4. Verified CLI Recipes (Headless vs. Interactive-TTY)

Verify auth once locally before dispatching. Never pass raw tokens or secrets in prompt text or command `argv`.

### Headless / Background-Safe Recipes (Non-TTY)
- **Cloud multi-agent branch/PR review (Claude Code):**
  ```sh
  claude ultrareview <pr-number-or-base-branch> --timeout 15 --json --no-post --trust-workspace
  ```
  Put the PR number or base branch before `--trust-workspace` (takes no value); always pass a bounded `--timeout` (default is 45m) and use only on trusted repos.
- **Codex Cloud headless task:**
  ```sh
  codex exec --cloud --env <ENV_ID> --effort high --json -o "$TMPDIR/codex-cloud-last.md" "<task>"
  ```
- **Follow-up on an existing Claude Code Cloud session:**
  ```sh
  claude --cloud <session_id-or-claude-ai-code-url> -p "<follow-up>"
  ```
  Non-interactive `--cloud` only sends a prompt to an *existing* `session_...`/`cse_...` ID or `claude.ai/code` URL; it cannot start a new session without a TTY.

### Interactive-TTY Cloud Sessions (Human Terminal Only)
Do not dispatch these inside headless background shells:
- **Start a new Claude Code Cloud session or pull one back locally:**
  ```sh
  claude --cloud "<task>"          # interactive terminal required to start a new session
  claude --teleport <session-id>   # pull cloud session back locally
  ```
- **Antigravity Remote Agent session:**
  ```sh
  agy --remote-agent --project <PROJECT_ID> -i "<task>"
  ```
  `agy` rejects combining `--remote-agent` with `--print`/`-p`; start interactive Remote Agent sessions in a TTY or via the Antigravity app/web UI.

## 5. Push-WIP-Branch Offload Loop

1. Confirm the repo is in your `~/.agents/local/guard.json` `cloud_offload` allowlist and the target subsystem is Linux/headless.
2. Push a throwaway branch (`git push -u origin HEAD:wip/cloud-<slug>`) so the cloud sandbox sees exact commits without touching `main`.
3. For agent-driven automation, launch a **headless** recipe (`codex exec --cloud` or `claude ultrareview`) as a background command with a bounded timeout and wait reactively (no shell `sleep` polling loops).
4. **Quota fail-fast:** On `rate_limit`, `usage_limit_reached`, or credit-exhaustion errors, stop immediately with zero same-vendor retries—pivot to another healthy vendor or fall back locally instead of letting a cron/timer spin.
5. Fetch the resulting branch, patch, or JSON findings; run final integration checks locally on the real consumer surface.
6. Delete throwaway `wip/cloud-*` remote branches once merged or discarded.
