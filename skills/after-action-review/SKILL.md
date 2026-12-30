---
name: after-action-review
description: >-
  Run a high-signal After-Action Review (AAR) after a milestone, deployment, or
  ops/hardware session: audit git/siblings, run No-Doc Code-as-Truth capture
  triage (skip writes or route durable facts to DECISIONS.md, skill references/,
  skills, Inverse-Pyramid checks, or issues—never standalone AAR files), mine
  transcripts, clean scratch/agents, and back up main.
---

# After-Action Review (AAR)

Run after shipping a milestone, deployment, sprint, or ops/hardware session. High signal only—zero filler.

## 1. Audit State, Sibling Sessions & Disk
- Inspect git across every touched repo: `git status -sb`, `git branch -a`, `git worktree list`, `git remote -v`, `git log --graph --oneline --all -n 25`.
- Check active sibling sessions (e.g., `t3_thread_list` + `t3_thread_read` in T3 Code, or active worktree/session lists in your harness) to confirm branch, worktree, and untracked directory ownership before modifying or deleting anything.
- Measure build and cache disk usage: `du -sh out/* target* .cache/* 2>/dev/null || true`.

## 2. No-Doc / Code-as-Truth Capture Triage (Default Gate)
Run this triage automatically on every AAR—never wait for the user to ask whether the session is worth documenting:
- **Skip-by-default gate:** Decide explicitly whether the session produced anything worth persisting. **Skip repo writes** for pure Q&A, ephemeral debugging, one-off ops noise, or transient state already inferable from code/git (report *"No repo writes"* in §5).
- **6-month durability filter:** Persist an item only if it holds in 6 months AND changes a future agent/human decision; drop one-off anecdotes and drifting SHAs/counts.
- **Canonical No-Doc routing** ([Repo Knowledge Stack](../repo-knowledge-stack/SKILL.md)): Route surviving items directly into existing canonical buckets—**never** create standalone session-summary, experiment, narrative AAR, `docs/aar-*.md`, or `docs/handoff.md` files:
  - **Settled/rejected choices** (architectural or out-of-Git host/infra changes: OS firewall rules, hardware placement, retired gear) → append to root `DECISIONS.md` with rejected options (*Status, Context, Decision, Consequences, Evidence*; `docs/adr/` only when a legacy repo mandates it).
  - **Non-inferable empirical facts** (hardware/network/inventory quirks code cannot express) → code-adjacent table/comment first, or update the owning skill's `.agents/skills/<domain>/references/<subject>.md` table in place (dated raw observations only).
  - **Repeatable multi-step procedures** → `.agents/skills/<name>/SKILL.md` inside the owning repository (only rarely in a personal non-code workspace).
  - **Recurring failures** → escalate via [Never Repeat](../never-repeat/SKILL.md) (Architecture → Types/Lint naming the fix → Behavioral test → Prose last), not `AGENTS.md` bloat. Keep repo `AGENTS.md` terse (`<= 40L`, non-inferable repo invariants/landmines only; zero private/personal context in OSS repos).
  - **Open follow-ups (zero unowned items)** → fix now, file a scoped GitHub Issue/Milestone (**verify repo/org scope—never cross personal, OSS, and work orgs**; zero private paths/IPs/hostnames), or explicitly hand off to an owning thread/session.
- **Transcript-slice mining (zero separate vault debt):** Periodically—or after a bumpy session—scan recent workspace-scoped transcripts in parallel slices via fast subagents (never cross workspace boundaries) for repeated corrections, missed checks, or untriggered skills. Elevate only patterns in `>= 2` slices into **Accepted** (problem, proposal, target), **Rejected** (reason), and **Backlog** (enforceable checks).

## 3. Clean Up Scratch & Tear Down Agents
- Prune superseded staging dirs, duplicate target caches, and stale multi-GB debug caches.
- **Never delete** verified device backups, rollback archives, or live runtime configs; keep actively reused warm caches (e.g., active Cargo registry + release target).
- **Subagent & background-task teardown:** Terminate finished subagents and confirm zero unintended background tasks remain running (e.g., in Antigravity: `manage_subagents(kill_all)` and `manage_task(list)`).

## 4. Clean Git, Gates & Private Backup
- Coordinate with sibling session owners before merging or removing their branches.
- **Sibling-safe commits:** When sharing `main` with active sibling threads or dirty sibling edits, stage/commit only this session's files/hunks (`git add <paths>` / `git add -p`)—never sweep, reset, or revert sibling working-tree edits.
- Merge unique valuable commits into `main`, remove stale worktrees, and delete merged local/remote feature branches.
- Run repo hygiene, privacy (`check-private.sh` where present), invariants, and test gates.
- Push clean `main` to the existing `origin` remote (preserve `upstream`; ask before creating a new repo). When replacing a pre-scrub repo via fresh-repo swap instead of force-pushing, migrate labels, milestones, sequential issues, Project links, **and collaborators/pending invitations** (revoke stale invites on the archived repo).

## 5. Deliver Final AAR (In-Chat / PR Only) & Self-Settle
- Deliver the AAR **in the final reply, PR body, or release notes**—never as a standalone Markdown file.
- Include:
  1. **Capture Triage verdict**: exact canonical buckets updated (`DECISIONS.md`, `references/`, skills, checks, issues) or explicit *"No repo writes"* reason.
  2. **Delivered & Evidence table**: concrete changes paired with exact test counts, measured latency/RAM, or visual/device proof (plus link to `decision.tsv` if an overnight run produced one).
  3. **As-Built Architecture**: 1 concise Mermaid diagram + key file/service map (skip if architecture/topology did not change).
  4. **What Worked Well** (3–5 bullets) & **What Didn't Work** (`failure -> root cause -> fix`).
  5. **Open Follow-ups**: each item mapped to its immediate fix, scoped issue URL, or owning thread.
  6. **Hygiene & Backup**: disk freed, verified remote backup URLs/commits, and `git status` state on `main`.
- **Self-settle (if supported by your harness):** If the AAR completed cleanly and no actionable follow-ups require the user's attention, settle or close this session at turn end (e.g., `t3_thread_organize(action: "settle")` in T3 Code).
