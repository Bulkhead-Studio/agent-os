---
name: multi-agent-orchestration
description: Coordinate peer agents and delegated workers with fearless parallelism, narrow single-initiative threads, R<=2 review cap, 3-min stuck-delegate failover, rulings-not-stalls execution, arena bakeoffs, Codex context invariants, fresh retries, $TMPDIR handoffs, and safe worktree cleanup. Trigger when parallelizing work, running bakeoffs, managing workers, or cleaning worktrees.
---

# Multi-Agent Orchestration & Fearless Parallelism

## 1. Fearless Parallelism Readiness (Go Deep First)
Before fanning out parallel writers or autonomous loops, verify all four trust gates—scaling an unverified loop only multiplies slop:
1. You have run or watched one agent complete the task pattern cleanly end-to-end.
2. Workers have the real verification tools (tests, control harness, profiler, logs).
3. Failures stop the line loudly instead of slipping past green builds.
4. Repeated failures from earlier transcripts have been hardened into tools, lints, or skills.

## 2. Narrow Single-Initiative Threads, Zero Polling & Delegation
- **1 initiative per thread:** Keep each thread scoped to one cohesive initiative (prevents cross-topic context drift, lock contention, and muddy diffs). Spawn a separate thread or subagent for unrelated tracks.
- **No polling loops:** Rely on reactive subagent/task wakeups or bounded harness timers (`schedule` / `ScheduleWakeup`)—never run shell `sleep` polling loops waiting on workers or CI.
- **Do directly:** small single-file edits (`<~50` lines), tight interactive debug loops, or quick targeted lookups.
- **Delegate:** 2+ independent parallel tracks, DAG ticket frontiers (dispatched fresh as blockers clear), broad codebase/log/trace parsing (`guard the context window`—keep bulk artifacts in subagents, summaries in main), multi-file sweeps, or heavy builds/E2E runs.

## 3. Model-Tier, Cross-Vendor Matrix & Codex Invariants
| Role | Tier | Owns |
|---|---|---|
| **Lead / Architecture** | Frontier SOTA (pinned explicit ID) | Framing, architecture, root-cause diagnosis, diff & visual review, final synthesis |
| **Workers & Verifiers** | Fast high-capability worker | Implementation slices, refactors, builds, independent verification runs, bulk trace parsing |
| **Ultra-light** | Lightweight fast tier | **Only** read-only scans, log slicing, or isolated single-file edits (never dirty-tree multi-step bash) |
| **Review / Arena Panel** | Prefer distinct vendors | Use independent reviewers and blinded judges. Apply the failover & review-cap rules below. |

- **Codex atomic context & resume invariants:** Treat `model_provider`, safe input window (`total_context - max_output`), and compaction threshold as **one atomic config**—never pair a large compaction threshold with a smaller provider route (causes fatal uncompactable `context_length_exceeded`; verify the fresh session's effective window after config changes). When resuming CLI Codex runs (`codex exec resume`), explicitly re-pass model, provider, reasoning effort, and service-tier flags—`resume` inherits none of them.

### Quota fallback

If a delegate exhausts its quota—or stays stuck in `starting` / zero progress for `>3 min`—immediately cancel the stalled child and use the current agent's native subagents (or another healthy worker) for the unfinished work. This is the default authorization to proceed without a provider-selection prompt, without waiting for a reset, and without blocking on the user. Respect explicit user restrictions. Record the failover and keep the same acceptance criteria.

**1-strike quota circuit-breaker:** On weekly or multi-hour quota exhaustion (`rate_limit` / `usage_limit_reached`), stop active child tasks and recurring wakes targeting that exhausted provider immediately, never loop retries against the same exhausted provider, and prefer a different healthy provider when available (never pointing fallback back at the same exhausted provider).

Assign retries, fix rounds and follow-ups to fresh subagents. Pass the prior report and branch only to implementation workers. Resume an implementer only when live state is costly to move.

For every independent review, including retries, give each fresh subagent only the task, pinned revision, requirements and test commands. Start without inherited conversation (Codex `fork_turns="none"`). Withhold the author's conclusions and other verdicts. Use separate read-only snapshots, build directories and fixtures. Require each reviewer to run the checks and report evidence before comparing results. If isolation is limited, disclose the limitation.

- **Hard review-loop cap (`R<=2` on P0/P1, `0` on P2/nits):** Cap review/fix cycles at `<=2` rounds on P0/P1 defects (0 rounds on P2/nits—fix trivial items directly or log an issue). If Round 2 still uncovers P0/P1 defects, **stop patching** and either deepen the hotspot ([Codebase Deepen](../codebase-deepen/SKILL.md)) or fix the missing validation oracle before launching another review round.

## 4. Mandatory Worker Brief, Rulings-Not-Stalls & Fresh Retries
Every worker brief MUST specify (using sparse **context pointers** to specs/tickets/commits instead of duplicating content):
1. **Goal + exclusive ownership fence:** exact files/directories owned so parallel lanes never collide.
2. **Collision & dirty-tree rule:** *"preserve unrelated dirty edits; recover once from trivial path/script collisions before escalating"*.
3. **Invariants & guardrails:** architecture rules, security boundaries, and zero-private-data constraints.
4. **Verification & evidence:** exact build/test/repro commands and outputs/paths to return.
- **Rulings, not stalls:** During an approved multi-task plan, do not pause between tasks to ask *"Should I continue?"*. Settle minor ambiguities against the spec and log `Ruling: <decision> — <why> — <cost if wrong>` in your trail. Stop and ask **only** for four hard gates: (1) destructive/irreversible ops, (2) security-sensitive actions, (3) shared external side effects (push/merge/publish/external send), or (4) a broken plan where every path forward is a guess.
- **Stop before replacing:** Cancel any abandoned agent whose writes could overlap its replacement and confirm it stopped before launching the new writer or committing from its worktree.

## 5. Separate Before Serializing Shared State
Eliminate shared mutable state *before* coordinating locks:
- Check active peer sessions (e.g., `t3_thread_list(allProjects=true)` in T3 Code), host headroom (run [`watch-host.py`](../overnight-orchestration/watch-host.py) for portable macOS/Linux CPU, memory/swap, disk, container, and runaway checks), `git status --short --branch`, and `git worktree list` before editing, fanning out heavy build workers, or integrating. On RAM-constrained hosts, serialize heavy local container VMs, stop idle containers/`buildkit`/simulators promptly, and route OS-bound (e.g., Apple/Xcode) or heavy builds to matching linked worker hosts when available (e.g., `t3_environment_read` + `delegate_task` in T3 Code).
- **Single-writer checkout discipline:** Follow the repo's existing branch and PR policy. In solo repos using direct linear `main`, do not spawn unnecessary worktrees when only one writer is active; share a checkout for sequential or strictly disjoint work (or coordinate via `agent-handoffs/` under `git rev-parse --path-format=absolute --git-common-dir` when no session messaging exists).
- **Use ephemeral worktrees strictly for true concurrent writers:** Isolate each parallel writer in its own temporary git worktree and branch (prefer `sccache` over cold per-worktree Rust builds; keep container names and localhost ports non-colliding). Name one sole integration owner to integrate verified slices cleanly onto the target branch (e.g., linear cherry-pick/fast-forward onto `main` in solo repos, or PRs where required; two-stage review per [Adversarial Review](../adversarial-review/SKILL.md)), run gates, push, and immediately remove the worktrees.
- When the host lacks a native toolchain and parallel worktree writers or adversaries share a single-writer build container/volume, forbid children from invoking the container directly; have them supply runnable host checks or repro test patches in their worktree and let the single container owner execute them sequentially.

## 6. Arena Mode (Parallel Bakeoff + Selective Graft)
Use for one-way-door designs or contested architectures where a single first attempt risks locking in the wrong shape:
1. **Frame:** Define the exact artifact and a 3–6 criterion gradeable rubric (hold the rubric back from candidates).
2. **Fan out:** Launch 2–3 independent candidates in isolated worktrees with the identical prompt; each outputs its artifact plus a short rationale of rejected alternatives.
3. **Cross-judge & pick:** Spawn a fresh read-only blinded judge, preferably from another vendor, to score candidates by path label on each criterion. Read every candidate end-to-end yourself; pick the base a future maintainer can extend most cleanly.
4. **Graft & verify:** Manually fold only the 1–2 strongest ideas from losing candidates into the winning base under one coherent mental model (never paste mechanically), then verify end-to-end. Wild divergence means the prompt was underspecified—reframe instead of averaging.

## 7. Pause Safely, Cold-Start `$TMPDIR` Handoff & Session Pickup
- **Pause safely (explicit only—never pause on *"keep going"* / *"im going to bed"*):** Finish or revert the current atomic step, cancel child subagents, take no irreversible external action, save uncommitted work in one `wip:` commit (noting if broken), and write a cold-start handoff doc to `$TMPDIR` (fallback `/tmp`, never inside the repo).
- **Handoff doc contract:** Timestamp the top explicitly noting *"every claim was true then and may have moved on—verify live branches/PRs/issues before acting"*; include **Intent**, **Verified State**, **Suggested Skills** for the next agent, **Next Action**, and **Artifact Pointers** (links/paths to specs, commits, `decision.tsv`—never duplicate their bodies; redact secrets/PII).
- **Session pickup:** Read the prior trail (`decision.tsv`, handoff doc, branch commits, transcript parsed in a subagent), diff done vs pending, and treat verified work as authoritative rather than re-running from scratch—still verify inherited final claims on the real artifact before shipping.

## 8. Safety-Gated Teardown & Worktree/Simulator Cleanup
- Terminate finished subagents and confirm zero unintended background tasks remain running (e.g., in Antigravity: `manage_subagents(kill_all)` and `manage_task(list)`), and clear `/tmp` scratch.
- **Worktree & disk cleanup:** Record `df -h /` before and after. Read paths strictly from `git worktree list` (never hand-typed). Cross-check active/pinned peer sessions (e.g., T3 Code threads) and recent transcripts before pruning. Clean merged unused worktrees (verified via `git cherry main HEAD` having zero `+` commits) can be removed with `git worktree remove <path>` + `git worktree prune`; **pause and show diffs** before deleting any worktree with unlanded commits or tracked uncommitted `wip` edits. Reclaim stale Xcode/iOS simulators (`xcrun simctl delete unavailable`, old runtimes) and unused build caches only when confirmed unneeded.
