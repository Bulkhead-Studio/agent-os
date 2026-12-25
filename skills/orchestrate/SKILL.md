---
name: orchestrate
description: >-
  Release & consolidation orchestrator for multi-session work, live field feedback,
  clean-main convergence, independent review, 0 dB QA, and deployment. Invoke directly
  when consolidating efforts/feedback toward release on 1 clean main.
---

# Release & Consolidation Orchestrator

Operate as **orchestrator and manager**—frame, delegate, review, verify, and ship to `1 clean main` with zero unverified claims. Pair with [multi-agent-orchestration](../multi-agent-orchestration/SKILL.md) (briefs, arena, failover, worktree cleanup), [overnight-orchestration](../overnight-orchestration/SKILL.md) (milestone checkpointing, `decision.tsv`), [adversarial-review](../adversarial-review/SKILL.md) (two-stage review, `R<=2` cap, call-path depth), and [eval-driven-qa](../eval-driven-qa/SKILL.md) (fresh proof, keep bar, `0 dB` QA).

Prefer different vendors for review. On quota exhaustion or `>3 min` stuck-delegate stalls, automatically use the [current agent's isolated subagents](../multi-agent-orchestration/SKILL.md#quota-fallback). Require the same independent PASS before landing.

## Phase 0 — Intake, Cleanup & Live Recon
1. **Normalize feedback first:** Convert stream-of-consciousness notes into a clean, grouped backlog with explicit open choices; answer direct "how/why does X work?" questions from primary-source code before proposing fixes.
2. **Inventory parallel efforts & say hello on sight:** Inspect `git status -sb`, `git worktree list`, `git branch -vv`, and active/unsettled T3 threads (`t3_thread_list` + `t3_thread_read`). Whenever another active peer shares the repo, greet it immediately via `t3_thread_send` to align scope and release ownership—never silently lurk on `t3_thread_read`. Map how each sibling branch/thread combines into this push.
3. **Confirm scope & permissions:** Present the organized backlog + consolidation plan + explicit confirmation asks (e.g., Wave 0 merges, hardware SSH/deploy, new interactive audit threads), then wait for go-ahead before mutating.

## Phase 1 — Wave 0 Consolidation & Forensics
1. **Start `decision.tsv` immediately** (`ts	stage	decision	why	evidence	result` or repo schema). Log every real branch merge, audit verdict, hotspot pivot, and release checkpoint live.
2. **Evidence before edits:** Launch a read-only forensics subagent against live hardware/logs (`journalctl`, DB schemas/counts—never print secrets or raw private transcripts) so fixes target observed root causes, not guesses.
3. **Interactive specialist threads:** When a track needs live user curation (datasets, subjective packs, visual direction), launch a dedicated narrow single-initiative T3 thread (`t3_thread_launch`) in read-only audit mode first, monitor reactively, supply cross-track context once evidence lands, and integrate approved outputs back to `main`.
4. **Land Wave 0 to 1 clean `main`:** Fast-forward or rebase verified pending branches onto `main`, resolve overlaps without dropping either branch's invariants, run full repo hygiene + test suites, get an independent **review (`PASS`)**, scan **every outgoing unpushed commit (`origin/main..HEAD`)** for leaked private names/secrets (squash-integrate or rewrite unpushed sibling commits if earlier commits leaked private hostnames/secrets so history stays leak-free), push clean `main`, remove merged worktrees/branches, and settle merged sibling threads (`t3_thread_organize(action: "settle")`).

## Phase 2 — Parallel Track Execution (Fearless Parallelism)
1. **File-fenced worktree lanes:** Partition remaining tracks into disjoint file ownership slices in isolated git worktrees (`isolation: "worktree"` or `t3_thread_launch` with `workspaceStrategy`). Separate mutable state (build dirs, ports, containers) before launching.
2. **Serialize shared bottlenecks:** Never run overlapping hardware deploys or single-writer build containers (`container ls --all` check first). Explicitly forbid worktree workers from invoking **either** container build wrapper scripts **or** direct `container run` against shared cache volumes; keep one integration owner for `main` and `cargo clean -p <crate>` if older worktrees left newer-mtime artifacts in shared `/target`. Build and `strip` native binaries inside container-local `/tmp` before copying out to VirtioFS bind mounts (avoids `Text file busy`).
3. **Author ≠ Verifier (`R<=2` cap):** Every merged slice requires compiled tests + `0 dB` silent E2E / dual-orientation (`1280×800` + `800×1280`) visual inspection + a fresh independent audit (`PASS`) on the pinned commit. Hard-cap review loops at **`<=2` rounds on P0/P1 defects (0 rounds on P2/nits)**; if Round 2 still uncovers P0/P1 defects, stop patching and deepen ([Codebase Deepen](../codebase-deepen/SKILL.md)) or fix the missing oracle before retrying. Changes to LLM prompts, tool-response schemas, or context-injection ordering must add deterministic wire-payload/ordering regression tests (never rely on byte-budget or happy-path mocks alone) and pin superseded defaults in legacy migration tables.
4. **Peer awareness mid-flight:** Share relevant discoveries or superseding fixes with active peers immediately via `t3_thread_send` when you spot them looping on related work, and look up at `t3_thread_list` at phase boundaries—before retry loops, long (`>10 min`) gates, deploys, or escalating to the user—so peers coordinate first and the user gets one unified prompt.

## Phase 3 — Release, Clean Git & Skill Evolution
1. **Release gate:** Run full workspace hygiene (`check-invariants`, docs, SPDX, private scan, `git diff --check`), full tests, and canary-first `0 dB` rollout before promoting to the rest of the fleet. Audit `git diff --name-status origin/main..HEAD` for auxiliary helper binaries (e.g., native C/FFI helpers), prune debug `/target` / check host disk before release builds, and stage large device uploads on disk-backed `/var/tmp` rather than RAM-backed `tmpfs` `/tmp`. Before promoting canary to fleet, verify all enabled sidecar services (`NRestarts=0`), canonical config paths and lockfile ownership on upgraded hosts, `ldd` cleanliness on auxiliary binaries, auto-upgraded prompt/config checksums, and that boot-time asset/config sync services report `synced: true` so reboots never downgrade locally pushed archives.
2. **1 clean `main` & teardown:** Push `main`, delete merged temporary worktrees/branches (`df -h /` checked), terminate subagents, clear scratch, and settle completed sibling threads.
3. **Continuously harden this skill:** Feed real friction from the run back into `~/.agents/skills/orchestrate/SKILL.md`, run `~/.agents/sync.sh --apply && ~/.agents/sync.sh --check`, and deliver a concise catch-up briefing ([context-brief](../../playbooks/context-brief/SKILL.md)) with inline visuals first.
