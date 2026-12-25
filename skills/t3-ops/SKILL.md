---
name: t3-ops
description: >-
  Operate, pair, link, offload, and troubleshoot a multi-host T3 Code fleet
  (direct LAN + Tailscale Serve HTTPS, auto load balancing, Linux worker
  provisioning, Tailscale ACL boundaries, service hygiene, and native SVG
  project icons). Use when adding T3 workers or routes, offloading work,
  pairing/linking environments, setting project icons, or maintaining T3 hubs.
---

# T3 Code Fleet Operations

## 1. Fleet Topology & Roles (Zero SSH Tunnels)

Keep machine-specific hostnames, Tailscale URLs, and SSH aliases in your private overlay (`~/.agents/local/AGENTS.local.md`) or `~/.ssh/config`. Resolve current LAN IPs live (`ssh -G <alias> | awk '/^hostname / {print $2}'` or `ip -4 addr`) — never hardcode LAN IPs in tracked docs.

| Role | Typical Host Profile | T3 Endpoint Pattern | Notes |
|---|---|---|---|
| **Primary workstation** | macOS or Linux dev box (`<primary-host>`) | `https://<primary-host>.<tailnet>.ts.net/` | Primary IDE/Xcode/iOS build host and local T3 Desktop/daemon (`:443 -> 127.0.0.1:3773`). |
| **Linux offload worker** | Headless Linux box (`<worker-host>`) | `https://<worker-host>.<tailnet>.ts.net/` | `t3code.service` + `Linger=yes`, telemetry off, T3 Connect off, LAN-only firewall `3773/tcp`, systemd memory slice cap. |
| **Always-on hub** *(optional)* | Low-power headless server (`<hub-host>`) | `https://<hub-host>.<tailnet>.ts.net:9443/` | Redundant browser T3 hub + lightweight schedules; keep `Manual only` in load balancing when RAM-constrained. |

## 2. Transport, Browser & Auth Invariants

- **Zero SSH tunnels:** Retire legacy SSH port-forward services (`127.0.0.1:1377x`). Use direct LAN (`http://<lan-ip>:3773`) for local LAN UI routes and Tailscale Serve HTTPS for remote browsers, mobile clients, and server-to-server links.
- **`t3 environment link` rejects plain LAN HTTP:** Server-to-server peer links refuse unencrypted `http://<lan-ip>:3773` (`would send the link's credentials unencrypted`). Always link peers with their Tailscale Serve `https://` URL (or Tailscale WireGuard IP).
- **Browser hub mixed-content & DPoP rule:** An `https://` browser hub cannot connect to `http://<lan-ip>:3773` (blocked as mixed content; WebCrypto `crypto.subtle` for DPoP requires `https://` or loopback). Pair remote peers inside browser hubs using their Tailscale HTTPS URLs. Direct LAN `http://<lan-ip>:3773` works in native Desktop (`Electron`) and standalone LAN tabs.
- **Private ingress, publish-only T3 Connect:** Keep inbound T3 access strictly on LAN/Tailscale; never turn on inbound public T3 Connect relay exposure (`t3 up --lan --no-connect --yes`). Leave T3 Connect publish-only for mobile push notifications and Live Activities.

## 3. Tailscale ACL & Tagging Guardrails

- **Keep headless service tags (e.g., `tag:mcp`) strictly on servers — never on personal/owner devices:** Tagging isolates headless servers outside `autogroup:member` so a compromised service cannot reach personal devices or Tailscale SSH (`autogroup:member -> autogroup:self`), and isolates servers from each other when the tailnet policy has no wildcard `tag:mcp -> tag:mcp` grant.
- **Explicit peer grants for T3 links:** Tagging a worker hides it from other tagged hosts until explicitly granted in Tailscale Access Controls. Grant narrow IP-to-IP rules per pair (e.g., primary → worker `tcp:22,443,3773`, worker → primary `tcp:443`) and isolate unrelated hubs.
- **Untagging recovery:** Tailscale Admin Console blocks removing the last tag in the web UI. Run locally over LAN (not Tailscale-only SSH) and approve the printed login URL:
  ```bash
  tailscale up --force-reauth --advertise-tags=""
  ```

## 4. Pairing, Linking & Service Hygiene

- **Secret discipline:** Never print pairing codes, tokens, or `pairUrl`s in chat, logs, or remote shell `argv`. For scripted peer linking, mint a short-lived token (`t3 auth pairing create --ttl 2m --json` — token field is `credential`), pipe `<https-url> <credential>` via `stdin` to `t3 environment link --from - --access full-access`, and verify zero leftover tokens (`t3 auth pairing list` / `revoke`).
- **Adding a route vs new machine (UI):** Native Desktop requires human click confirmation on its in-app prompt even via `t3code://pair?pairingUrl=...`. Run `t3 pair` (LAN) or `t3 pair --tailscale` (HTTPS) on the target machine, or use **Settings -> Connections -> Add a route** to attach both LAN and Tailscale HTTPS routes to the same machine entry.
- **Updating peer-link URLs:** `t3 environment link <primary-url> [--url <alt>] --access full-access` upserts in place only if `<primary-url>` is already in the link's stored URLs; to replace all URLs cleanly, `t3 environment unlink <env-id>` first, then re-link.
- **Project icons (`faviconPath` first, `projectIcon: null`):** Always bind repository projects to their native square SVG/PNG (`favicon.svg`, `assets/*-icon.svg`, `brand/*`, or `~/.t3/project-icons/<slug>-brand.svg`) via `t3_project_update(projectId=..., faviconPath="<abs-path>", projectIcon=null)`. Never leave `projectIcon` set alongside `faviconPath` — T3 renders `projectIcon` and silently ignores `faviconPath`. Reserve `projectIcon` (emoji/lucide) strictly for non-repo/scratch folders (`No project`, etc.). Enforced automatically by `aos doctor` / `sync.sh --check` (`t3-project-icon`).
- **Zero-disruption rule:** Never restart `t3code.service` while threads are `running`, `starting`, or `queued` (check `t3_thread_list` first).

## 5. Offloading, Load Balancing & Worker Provisioning

### Native Offload Modes
1. **Automatic Load Balancing (new threads in shared projects):** Enable **Settings -> Connections -> Load balancing -> Automatically balance load**. Per-host weights: `Prefer` (100), `Normal` (50), `Less often` (25), `Manual only` (0; keep low-RAM hubs on `Manual only`). Right before sending, T3 samples live resources (≤ 15 s), skips hosts at `≥ 95% CPU` or `≤ 5% free RAM`, prefers `alwaysOn` hosts, and scores candidates by `weight × cpuCount × (1 − cpuUtilization) × (availableMemory / totalMemory)`. Applies only to **new threads** whose Git repo is registered on both hosts (matching `repositoryIdentity.canonicalKey`) with matching authenticated providers; drafts with local attachments stay local.
2. **Mid-flight thread transfer:** `t3_thread_handoff` moves an active thread plus code and uncommitted edits to another linked host with a `continuationPrompt`.
3. **Agent-driven load routing:** Call `t3_environment_read(environmentId)` on linked hosts to compare live `machine` CPU/RAM/disk pressure, then offload via `delegate_task(target: { environmentId, ... })` (auto-matches the repo by canonical Git identity when registered on the target).

### Host Headroom & Cross-Session Offload Discipline (`<= 24 GB` Hosts)
- **Preflight before heavy local work:** Check `uptime`, `sysctl vm.swapusage`, `memory_pressure -Q`, `container ls`, `df -h /`, and `t3_thread_list(allProjects=true)` before starting heavy Rust/Xcode builds, Apple `container` VMs, or iOS Simulators. Enforced deterministically by `~/.agents/hooks/guard-command.py` (blocks heavy builds under high load / macOS memory+swap pressure / low Linux `MemAvailable`, and serializes Apple container VMs to max 1 workload container on `<=24 GB` Macs). Configure preferred `offload_hosts` in `~/.agents/local/guard.json`.
- **Serialize across ALL repos & tear down promptly:** Coordinate across active peer threads (`t3_thread_send`) — not just within your own repo. Cap local Apple `container` VMs at `<=4` CPUs and `<=4–6 GB` RAM (`CARGO_BUILD_JOBS=1`–`2`). Run `container stop <id>`, `container builder stop` (reclaims idle `buildkit`), and `xcrun simctl shutdown` immediately once idle.
- **Routing by host fit:**
  - **Linux offload workers:** Default target (`delegate_task` / `t3_thread_handoff`) for Linux-compatible repos, Rust/Node/Python builds/tests, and read-only audits/research whenever the primary host is pressured or running concurrent sessions.
  - **Low-RAM hubs:** Keep `Manual only` for lightweight config/read-only tasks — never heavy Rust or container compiles.
  - **Keep on primary macOS host:** Xcode/Swift/iOS Simulator, signed Wi-Fi `devicectl` deploys, and macOS-only cloud drive folders.

### Provisioning a Linux Offload Worker
1. **Install & harden service:** `curl -fsSL https://t3.codes/install.sh | sh`; write `~/.config/environment.d/90-t3code-privacy.conf` (`T3CODE_TELEMETRY_ENABLED=false`) plus `~/.config/systemd/user/t3code.service.d/{no-telemetry,path}.conf` (put `~/.cargo/bin:~/.local/bin` in `PATH`); verify `loginctl show-user "$USER" -p Linger` is `yes`; run `t3 up --lan --no-connect --yes` and `t3 environment name <host>`.
2. **Expose & firewall:** Run `tailscale serve --bg http://127.0.0.1:3773`, allow LAN-only `3773/tcp` (`sudo ufw allow from <lan-subnet> to any port 3773 proto tcp`), add explicit Tailscale ACL grants (`tcp:443` bidirectional + `tcp:22,3773` from primary), and add an SSH alias in `~/.ssh/config`.
3. **Link bidirectionally:** Run Section 4's stdin pairing flow both ways (`primary -> worker` and `worker -> primary`) with `--access full-access`, then verify `t3 auth pairing list` is empty on both hosts.
4. **Providers & isolated Antigravity OAuth:** Install CLIs (`openai-codex`, `antigravity-cli`, `github-cli`, plus repo toolchains like `npm`/`rustup`), set `providerInstances.{codex,antigravity}.enabled = true` in `~/.t3/userdata/settings.json`, restart `t3code.service`, sign in to Codex (`codex login --device-auth`), and **sign in to Antigravity inside T3 UI** (**Settings -> Providers -> `<worker>` -> Antigravity -> Sign in**) — T3 isolates its Antigravity OAuth token under `~/.t3/userdata/providers/antigravity/.../antigravity-acp/` and does not read `agy` CLI's `~/.gemini/antigravity-cli/antigravity-oauth-token`.
5. **Filter shared projects by host fit:** Configure `git user.name`/`user.email` and `BROWSER=true gh auth login -h github.com -p https -w && gh auth setup-git`. Clone (`t3_project_clone`) and register (`t3_project_create`) under `~/Code/<repo>` **only** active Linux-compatible repos — never register macOS/Xcode/iOS apps or stale/GPU-only repos on a small Linux worker or auto load balancing will misroute incompatible builds.
6. **End-to-end verification:** Confirm matching `repositoryIdentity.canonicalKey` (`t3_project_list`), full model catalogs (`orchestrator_capabilities`), live load telemetry (`t3_environment_read`), repo build/test gates on the worker, and a live remote `delegate_task` smoke test for **every** enabled provider.

## 6. Verification Checklist

```bash
# Run on primary host (and via ssh on each linked worker):
tailscale status && tailscale serve status
t3 status && t3 environment list && t3 auth session list && t3 auth pairing list
# Confirm zero legacy SSH tunnels:
ps aux | grep 'ssh -NT' | grep -v grep
# Confirm HTTPS endpoints across your fleet:
for u in \
  https://<primary-host>.<tailnet>.ts.net/ \
  https://<worker-host>.<tailnet>.ts.net/; do
  printf '%s -> %s\n' "$u" "$(curl -s -o /dev/null -w '%{http_code}' --max-time 4 "$u")"
done
```
