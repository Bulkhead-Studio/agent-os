---
name: agent-text-ablation
description: "Audit, author, pressure-test, and ablate agent-facing instructions (AGENTS.md, skills, docs): enforce rules in code/lints, optimize context pointers and skill token budgets, TDD-test skills against rationalizations, and prune prose via blinded 3-arm evals. Use when writing/slimming skills or auditing prompt ROI."
---

# Agent-Text Ablation, Skill Engineering & Prompt-Budget Hygiene

Complements [Repo Knowledge Stack](../../skills/repo-knowledge-stack/SKILL.md) (structure & legacy migration) and [Never Repeat](../../skills/never-repeat/SKILL.md) (single-mistake enforcement): replace enforceable prose with code/lints/tests, engineer skills so agents cannot rationalize around them, cap always-loaded token tax, and prune surviving text empirically.

## 1. Authoring Agent Docs & Context Pointers (`writing-for-agents`)
Every word added spends either **Context Load** (always-loaded `AGENTS.md` + skill descriptions burning tokens/attention every turn) or **Cognitive Load** (human index of what exists):
- **Context pointer discipline:** Front-load the leading trigger word, keep **one trigger per genuinely distinct branch** (collapse synonyms), and cut identity already carried in the body. If a required skill fails to fire, sharpen its pointer wording first before inlining.
- **Information hierarchy & progressive disclosure:** Separate (1) **In-file steps** (ordered actions), (2) **In-file reference** (flat peer rules needed across branches), and (3) **Disclosed reference** (branch-only detail pushed to sibling files behind pointers so top-level steps stay high-signal).
- **Two empirical wording laws (`writing-skills`):**
  - **No nuance clauses:** *"Don't X unless it matters"* reopens negotiation and turns consistent rules noisy—express real exceptions as explicit conditionals on observable predicates.
  - **Exemption clauses don't scope:** *"This limit doesn't apply to code blocks"* still suppresses code blocks—restructure the rule so it cannot reach the exempt region.

## 2. TDD for Skills & Anti-Rationalization Testing (`writing-skills`)
Treat discipline skills like production code (`RED → GREEN → REFACTOR`):
- **RED (baseline first):** Run realistic pressure scenarios (combining time pressure, sunk cost, or authority) in a fresh subagent **without** the skill. Document verbatim every excuse/rationalization the agent invents—if the control doesn't fail, don't write the skill.
- **GREEN & REFACTOR:** Write minimal prose closing those exact observed loopholes (adding explicit *"Excuse → Blocked"* anti-rationalization lines when discipline breaks).
- **Micro-test wording variance:** Run `>= 5` fresh single-shot reps per variant with realistic surrounding system context and read flagged outputs manually (regex counts miss template echoes). High variance across 5 reps means the wording isn't binding—tighten form before adding words.

## 3. Inventory, Skill Prompt-Budget Audit & Executable Enforcement (`skill-cleaner`)
- Enumerate every tracked Markdown, rule, and skill file (`git ls-files`) with exact byte and line counts.
- **Skill prompt-budget audit:** Measure the exact model-visible skill index cost (`ceil(utf8_bytes / 4)` tokens vs harness budget, e.g., Codex's 2% context cap), flag overlong descriptions, detect duplicate skill names/bodies across roots/plugins, and identify unused skills from actual transcript reads before deleting or merging. Run `python3 ~/.agents/scripts/check-invariants.py --scope skill-budget` where available.
- Classify every claim into (1) **Restates code/types** → delete, (2) **Mechanically enforceable** → convert to linter/type/test with `--self-test` negative controls and delete prose (`ENFORCED_BASE`), or (3) **Irreducible judgment call** → candidate for ablation. Preserve load-bearing pillars (`README.md`, thin `AGENTS.md`, `DECISIONS.md`, legal notices) and inspect all code/CI consumers first. Avoid regex blind spots in linters (strip comments and scoped test blocks properly).

## 4. Pre-Registered Blinded Ablation Eval
Lock a machine-readable protocol JSON **before** running replicates:
- **Tasks:** 1–2 representative real repo tasks scored on a 100-pt rubric (**automated hidden probe stress tests** + **blinded independent judge**). Add a negative-control task when edits risk over-triggering or bloating unrelated work.
- **Strict blinding hygiene:** Never include `eval`, `test`, `judge`, `experiment`, `rubric`, `score`, `compare`, `benchmark`, `candidate`, or `arena` in any directory, branch, file, or prompt a candidate sees. Write organic user requests with zero chain-eliciting cues; never tell candidates other arms exist.
- **Conditions (3 clean commits differing *only* in agent-facing text):** **A** (full current instructions/skills), **B** (pruned domain-only), **C** (minimal root only: `0` skills, `0` extra docs).
- **Prune rule:** Drop **B** (prefer **C**) unless `median_pooled(B) - median_pooled(C) >= 2.0` AND **B** beats **C** on `>= 1` task without regressing `> 1.0` median point on the other. Repeat for **A** vs Step-1 winner **W**. Prune any non-required root doc or in-scope skill opened `0` times across replicates (do not delete out-of-scope on-demand skills solely because eval tasks didn't touch their domain). Convert failures appearing in `>= 2` replicates into automated lints/tests, never prose.
- **Isolation:** Run `3` fresh isolated worktree replicates per condition per task on the same worker model (pilot baseline once to check ceiling/floor). Prevent cross-worktree leaks (remove or hide sibling task-named worktrees between runs; serialize single-writer build caches).

## 5. Leak Audit, Blinded Grading & Action
- **Full transcript audit:** Inspect 100% of each replicate's trace for actual file opens, verification behavior, and outside leaks (sibling worktrees, `git show`/`git apply` of other arms). Re-run contaminated replicates and report **intention-to-treat** totals over all assigned runs before any per-protocol slice.
- **Blinded judging & order-swap control:** Strip SHAs, branches, paths, model names and arm labels. Verify zero leaks before judging. Prefer a judge from another vendor. On quota exhaustion, use the [isolated fallback](../../skills/multi-agent-orchestration/SKILL.md#quota-fallback) and record the change in the results. Swap A/B order across two pairwise passes, count flips as ties and check verbosity bias.
- **Apply honestly:** Delete everything failing the pre-registered prune rule, update doc/link checks, convert `>= 2` recurring failures into permanent checks, tear down temporary worktrees/branches, and present an inline visual scorecard.
