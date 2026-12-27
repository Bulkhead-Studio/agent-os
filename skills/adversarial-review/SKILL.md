---
name: adversarial-review
description: Independent evidence-based review, two-stage subagent review (spec compliance then code quality) with R<=2 P0/P1 loop cap, deep GitHub PR call-path audits, anti-sycophancy review reception, comment-sicko cleanup, and anti-slop prose pass. Use before merging PRs, reviewing issues/diffs, or responding to code review feedback.
---

# Adversarial Review, Deep GitHub Audit & Review Reception

Stress-test diffs and handle review feedback with zero nitpick noise and zero performative agreement: findings survive only when live code proves them, call paths are read end-to-end, workaround comments trace to root causes, and AI prose tells get stripped.

## 1. Two-Stage Subagent Review & `R<=2` Convergence Cap
When reviewing an agent-implemented task or ticket, run two distinct checks in order—never blend them into one fuzzy pass:
1. **Spec compliance first:** Verify every explicit requirement, edge case, and constraint in the brief/spec is met (and nothing unauthorized was added) against live diff/output. Reject missing requirements before polishing style.
2. **Code quality second:** Only after spec compliance passes, audit maintainability, module depth, error paths, tests, and blast radius.
- **Hard review-loop cap (`R<=2` on P0/P1, `0` on P2/nits):** Cap fix-and-re-review cycles at **`<=2` rounds** strictly for **P0/P1 defects** (functional regressions, crashes/UB/leaks, concurrency bugs, broken builds/deploys, wrong shipped docs, or security violations). Spend **0 review rounds on P2/nits** (fix obvious trivialities directly or file an issue).
- **Mandatory Stop-and-Deepen or Oracle-Fix after R2:** If Round 2 still finds P0/P1 defects, **stop patching**. Either restructure the leaky seam/hotspot into a deep module ([Codebase Deepen](../codebase-deepen/SKILL.md)) or repair the missing validation oracle ([Eval-Driven QA](../eval-driven-qa/SKILL.md)) before starting a fresh verification pass.

## 2. Proof-Only Adversarial Interrogation (`/interrogate`)
Read-only by default (report findings; do not silently edit code unless asked).
1. **Frame:** Default scope is branch diff from merge base through working tree. Restate intent from user message, commits, and PR description; ask if unclear.
2. **Independent review & 3-min failover:** Prefer distinct vendors. On quota exhaustion or if any delegated reviewer sits stuck in `starting` / zero progress for `>3 min`, immediately cancel and fail over to the [isolated subagent fallback](../multi-agent-orchestration/SKILL.md#quota-fallback) without blocking on the user. Give 2–3 reviewers separate worktrees or snapshots with the same diff and this contract:
   > *Break this change. Prove every finding with a run against real code—a failing test, repro script, or command output showing wrong behavior (for a design/plan, probe the live tree or prototype). Keep repros in your own worktree. Report title, exact command, observed output, and required output. Drop anything you did not run (style, naming, or hypothetical future risks). No findings is valid.*
3. **Verify & deduplicate:** Re-run each reported command yourself. Keep only findings proving an intent violation; merge shared root causes. Output **Intent**, **Verified Findings** (command, observed vs required output, catching models), and **Dropped** (count + reason per adversary).
- **Low-RAM cloud review option:** On constrained hosts for pushed GitHub branches/PRs, run `claude ultrareview <pr-or-base> --timeout 15 --json --no-post --trust-workspace` (see [Cloud Offload](../../playbooks/cloud-offload/SKILL.md)).

## 3. Deep GitHub Issue & PR Review Contract (`github-deep-review`)
Use `gh` (`gh issue view`, `gh pr view`, `gh pr diff --patch`)—read past the first touched file along the real call path (`entrypoint → validation → dispatch → owner module → persistence/runtime` + adjacent tests and upstream dependency source/types). Explicitly answer:
- Ref/surface and exact bug/behavior under review.
- Root cause (`file:line` + why), or explicitly state `"not proven"` and what evidence is missing.
- For regressions: bounded commit/PR provenance (say `unknown` instead of guessing).
- Whether the proposed patch is the **best fix** after reading adjacent code, or whether a broader refactor improves correctness/clarity.
- What executable proof exists vs. what remains risky or unverified.

## 4. Anti-Sycophancy Review Reception (`receiving-code-review`)
When receiving human or bot review feedback, evaluate technical soundness—never perform social comfort:
- **Forbidden openers:** Never say *"You're absolutely right!"*, *"Great point!"*, or *"Let me implement that now"* before checking code.
- **6-step loop:** `1. READ` completely → `2. UNDERSTAND` (stop and ask if any item is unclear) → `3. VERIFY` claims against live codebase → `4. EVALUATE` whether technically sound for *this* repo → `5. RESPOND` with concise technical ack or reasoned pushback → `6. IMPLEMENT` one item at a time, testing each.

## 5. Comment-Sicko Audit (`/no-comments`)
Audit touched files or branch diff against `main`:
- **Delete on sight:** Obvious narration, section banners, commented-out code corpses, and workaround sermons.
- **Strict keep-list:** Legal/license headers; proven external vendor/platform/protocol gotchas we cannot reshape; public API contract docstrings; issue/RFC constraint links code cannot express; lint suppressions only when the rule is style-only or faulty.
- **Hunt suppressions & `MUST KILL` targets:** Run `check-dead-code.sh` (or `~/.agents/skills/repo-knowledge-stack/scripts/check-dead-code.sh`) first to surface unused imports/files/deps, orphan scripts, test-only zombies, and unjustified `#[allow(dead_code)]`. Trace every `IMPORTANT`, `do not remove`, `@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `# noqa`, and `#[allow(...)]` against live code/git history (`playbooks/context-brief` `/why`). If it silences a real correctness/safety check or hides a surprise in *our own* code, delete the alibi and mark the symbol **`MUST KILL`** for root-cause refactor (or encode claimed constraints via [Never Repeat](../never-repeat/SKILL.md)).

## 6. Anti-Slop Prose Cleanup (`/unslop`)
Apply to PR descriptions, docs, commit messages, and replies:
- Cut chatbot openers/closers, filler, and generic conclusions; lead with concrete actors, mechanisms, and numbers.
- Ban AI vocabulary tells (`delve`, `crucial`, `pivotal`, `landscape`, `showcase`, `testament`, `underscore`, `enhance`, `foster`, `vibrant`, `utilize`, `leverage`) and abstract metaphors (`substrate`, `wedge`, `vector`, `nexus`, `flywheel`, `north star`, `paradigm`, `scaffolding`).
- No *"not just X, but Y"*, forced threes, trailing `-ing` filler clauses, decorative emojis, or em-dash / mid-sentence colon crutches. Use active voice, one name per concept, and delete sentences that could sit unchanged in another project's docs.
