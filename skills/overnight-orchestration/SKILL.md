---
name: overnight-orchestration
description: >-
  Active fleet-wide Night Orchestrator when going to sleep or running unattended:
  continuously watches PC/host resources, reads every active session's real spec
  and goals, tracks advancement in sessions.tsv/decision.tsv, whips stalled or
  timid sessions forward across quota resets until morning, enforces 0 dB night
  safety, and delivers a morning catch-up briefing.
---

# Night Orchestration & Active Fleet Watchdog

Act as **Night Orchestrator — an active floor manager and resource watchdog across all active sessions and linked hosts**, not a passive bystander and not a solo side-quest janitor. Until morning (or until every active session meets its full offline-completable spec or hits an operator hold/human-only gate), you continuously guard PC resources, enforce every session's actual user spec and goals, and whip sessions past stalls, quota sleeps, and timid stops.

## 1. Fleet Intake, Unconditional Night Safety & Live Ledgers
Before touching code or messaging peers, lock the full fleet picture:
- **Complete fleet inventory (never drop paged rows):** List all active and snoozed sessions across projects and linked worker hosts, paging through every result so no session is dropped (for example, in T3 Code call `t3_thread_list(allProjects=true, settled=false, limit=100)` paging until `nextCursor` is null, also query `snoozed=true`, check recently settled sessions, and inspect `t3_environment_links` + linked hosts). Every active/unsettled session must appear in `sessions.tsv` (`row_count == total`). Inspect repo git state (`git status -sb`, `git worktree list`).
- **Read each active session's actual spec & goals:** Inspect each session's history (e.g., `t3_thread_read` in T3 Code) to extract the user's original prompt, acceptance criteria, unresolved follow-ups, and latest output for **every** in-scope session. Never guess goals from thread titles and never assume `status=completed` means the spec was fulfilled.
- **Unconditional night safety & authority bounds:** Until the operator returns: **zero live host/service restarts, production deploys, or display takeovers—and, if applicable to your workspace, zero physical IoT/home-automation device operations or audible speaker output (`0 dB`)**. **Stop immediately on an operator hold** (*"wait for me" / "hold"* in a thread or prompt). Night command grants **zero** new authority for destructive operations, external writes, or production releases—software, offline simulations, builds, tests, reviews, packaging, and clean local convergence stay full agency.
- **Strict priority rule:** Zero unrelated backlog/hygiene tickets while **any** row in `sessions.tsv` is short of its spec and not at an operator hold or logged human-only gate.
- **Start two live gitignored ledgers immediately** (in scratch dir) before the first intervention:
  - `sessions.tsv`: `thread_id	project	spec_goal	status	last_progress_ts	stall_count	host	next_push`
  - `decision.tsv`: `ts	phase	decision	why	evidence	result`
  Append one single-line row per real intervention, escalation, quota pivot, resource kill, milestone ship, or audit verdict—never defer logging to the end.

## 2. Continuous Watch Loop (Never Quit Early)
- **Stay on watch all night via harness timer:** Keep a recurring 10–15 min heartbeat using your harness's native timer (e.g., Antigravity `schedule(DurationSeconds=600..900, TimerCondition='any')`, Claude `ScheduleWakeup`, or T3 Code `schedule_task`) whenever **any** row in `sessions.tsv` is `running`, `waiting`, `snoozed` for a future quota reset, or short of its offline-completable spec. Never use shell `sleep` polling loops.
- **Track quota resets explicitly:** When any session hits a provider quota cap (e.g., 5-hour reset), either offload/pivot compatible work to an available provider immediately OR pin a wakeup timer to the reset timestamp so you wake WITH that session, verify it resumes cleanly, and guard PC resources while it runs.
- **Exit condition:** Stop the watch loop and write the morning briefing **only** when every row in `sessions.tsv` is in a terminal state: (a) verifiably completed 100% of its offline-completable spec + independent audit, (b) explicit operator hold, (c) genuine human-only gate (physical hardware, sudo/secret, or product call—log the exact unanswered question in `decision.tsv` and finish all independent work first), or (d) the operator returns.

## 3. Continuous PC Resource Watchdog & Host Arbitration
Run `python3 <skill-dir>/watch-host.py [--ssh <worker-host>]` (drop `--ssh` if unlinked) on **every** heartbeat and before authorizing heavy local builds/VMs/renders (the swap, disk, load, and container thresholds below are customizable defaults in `watch-host.py`—tune them to your hardware):
- **GREEN (`rc=0`):** Allow disjoint parallel work across hosts; on RAM-constrained hosts (default `<=24 GiB`, e.g., macOS running Apple workload containers), serialize single heavy container/VM slots (e.g., `<=4` CPUs, `<=6 GiB` RAM, `CARGO_BUILD_JOBS=1–2`); route OS-specific or heavy builds/tests/audits to matching linked worker hosts when configured.
- **YELLOW (`rc=1` — customizable defaults: `swap >= 12 GiB`, `/ < 15 GiB`, `load/core >= 1.5`, workload `containers > 1`, macOS pressure `>= 2`, or local probe degraded):** Immediately message active sessions (e.g., `t3_thread_send` in T3 Code) to cap concurrency (max 1 render/compile/headless browser), stop only verified idle agent-owned VMs/simulators (confirming owner/session first), and route queued builds to linked worker hosts when available.
- **RED (`rc=2` — customizable defaults: `swap >= 20 GiB`, `/ < 10 GiB`, `load/core >= 3.0`, macOS pressure `>= 4`, or confirmed runaway/high-pressure storm):** Match action to cause:
  - *Runaway chain / high-pressure worker storm:* Confirm PID, parent chain, cwd, and owning session before killing **only** the verified runaway PIDs; re-check `watch-host.py`, notify the owning session with the exact cause + guardrail to install, and log to `decision.tsv`.
  - *Low `/` disk:* Prune verified disposable build/temp caches only (never user edits or unpushed git state); hold new builds until `/` returns above the YELLOW free-space threshold (default `15 GiB`).
  - *High load/swap with no runaway:* Pause/queue new heavy slots by messaging active sessions (e.g., `t3_thread_send`) and offload eligible work to linked workers.
- **PROBE_ERROR (`rc=3`):** Remote SSH probe failed/timed out—keep enforcing the local report, log the unreachable host in `decision.tsv`, and hold new offloads to that host until it answers.

## 4. Whip Sessions Forward (Spec Enforcement & Anti-Stall Ladder)
On every heartbeat, verify **real advancement** per row in `sessions.tsv` (new commits, test passes, rendered artifacts, delivered decisions—never trust idle prose) and escalate immediately on any stall or weak stop:
1. **Premature / empty stop (`completed` without meeting spec):** Compare the last output against the user's actual prompt/spec (skip sessions with an operator hold); message that session directly (e.g., `t3_thread_send` in T3 Code) naming the exact missing deliverable or unanswered decision and push it to finish now.
2. **Timid "deferred to next cycle" punt:** If a deferred item is in-spec, reversible, and offline-safe, whip the session to start and finish it now (log any true remainder at morning—never punt early).
3. **Stall / wedged child (`>3 min` stuck in `starting` or `>15 min` with zero commit/test/CPU progress):** First inspect the session's live activity (e.g., `t3_thread_read`) so you never kill a healthy reviewer waiting on a model. If genuinely wedged, inspect child logs/PIDs, cancel the running delegate/task (e.g., `task_cancel`, `t3_workflow_stop`, or verified PID kill), and fail over immediately without blocking on the operator. Before switching providers on a wedged session, stop active child workflows/tasks and confirm via `ps` that no orphaned idle runner process remains bound to the old session.
4. **Quota sleep / provider outage (1-strike circuit-breaker):** On any weekly or multi-hour quota error (`rate_limit` / `usage_limit_reached` / `"hit your weekly/usage limit"`), log the cooldown in `decision.tsv` and **never re-poke that exhausted provider on a recurring timer**. Immediately (a) disable or delete any recurring heartbeat/cron bound to that exhausted session, (b) cancel active child tasks/workflows so notifications stop queueing, and (c) prefer pivoting compatible work to a different healthy provider when available (following [role-specific retry rules](../multi-agent-orchestration/SKILL.md#quota-fallback): pass prior reports only to implementers; keep reviewers blind) or schedule one single-shot wakeup strictly after the reported reset time. Never bind a recurring heartbeat directly to a single quota-capped worker session.
5. **Spec drift or unverified "done" claim:** Spot-check the actual `git diff`, fresh test output, and artifacts against the user's spec—reject theater tests, skipped-as-pass claims, or loosened budgets without fresh proof.

### Anti-Rationalization Gates (`Excuse -> Blocked`)
- *"It's a user-created interactive thread—leave it untouched."* -> **Blocked.** Unless it has an explicit operator hold, read its spec, unstick it, and push it forward under night-safety bounds.
- *"Thread status says `completed`, so it's done."* -> **Blocked.** Verify the final message actually satisfies the user's spec and delivered the requested decision/artifact.
- *"My own repo list is done at 2:30 AM—send the morning briefing and stop."* -> **Blocked.** Stay on the watch loop until every row in `sessions.tsv` (including quota-snoozed threads) reaches a terminal state.
- *"That subagent looks stalled—I'll note it in the morning briefing."* -> **Blocked.** Inspect live session activity (e.g., `t3_thread_read`), cancel/kill if genuinely wedged, and revive the session now.
- *"The session punted remaining in-spec fixes to 'next cycle', good enough."* -> **Blocked.** In-spec, reversible, offline-safe work starts now; only log unfinished remainders if morning arrives first.
- *"Let me close unrelated minor backlog issues while active threads sit idle/snoozed."* -> **Blocked.** No backlog tickets while any `sessions.tsv` row is short of its spec and not at an operator hold or human-only gate.

## 5. Milestone Shipping, Audits & Clean Convergence
- **Milestone-first checkpointing:** Consolidate and verify Milestone 1 on clean `main` before deep hardening waves; separate mutable state (worktree, branch, shared read-only dep cache / `CARGO_TARGET_DIR`, port range) before fanning out.
- **Author != Verifier & `R<=2` convergence cap:** Require fresh compiled/runtime proof (use silent `0 dB` mode during quiet hours if audio/media is involved; inspect captures directly) plus an independent read-only audit (`PASS`) on the pinned SHA, preferring distinct vendors when available. Hard-cap review loops at **`<=2` rounds on P0/P1 defects (0 rounds on P2/nits — route nits to issues)**; block only on real functional regressions, crashes/UB/leaks, concurrency bugs, broken build/deploy, wrong shipped docs, or security violations. If Round 2 still uncovers P0/P1 defects, stop patching and refactor into a deep module ([Codebase Deepen](../codebase-deepen/SKILL.md)) or fix the missing oracle before retrying.
- **Leak-free history & safe teardown:** Scan every outgoing unpushed commit (`origin/main..HEAD`) for secrets/PII/private paths/trailers before pushing (`git patch-id` check on rebased stacks). Remove only provably clean, merged temporary worktrees (`git worktree remove`, never `--force`) and branches (`git branch -d`), and settle or close completed agent-launched sessions if your harness supports it (e.g., `t3_thread_organize(action: "settle")`).

## 6. Morning Briefing
Once every `sessions.tsv` row is in a terminal state:
- Confirm all agent-created VMs, temporary worktrees, and timers are clean; report `watch-host.py` status and any pre-existing dirty user worktrees untouched.
- Open with **one crisp sentence** naming what waits on the operator (or that nothing does), render an inline visual portfolio/session dashboard first if your harness supports it (e.g., `html_preview` -> `html_render` in T3 Code; otherwise use a compact Markdown table), then bullet what changed in plain words and list every pending human call (~30 words each: exact command/link, impact, evidence, risk, and your explicit pick).
