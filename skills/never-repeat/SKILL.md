---
name: never-repeat
description: >-
  Turn repeated agent mistakes or PR weeds into permanent deterministic checks
  using the Inverse Pyramid (architecture, types, lints naming the fix,
  behavioral tests, prose last), prove each check fails on a real violation,
  and delete replaced prose. Use when a mistake happens twice, when asked to
  "/correct" or garden a repo, or whenever enforcing a rule permanently.
---

# Never Repeat a Correction (Codebase Gardening)

When an agent repeats a mistake in a repository, change the repository so the next agent cannot make it. Assume every future contributor is an agent that sees only the files it opened, copies the nearest example, and takes the shortest path that compiles—shape the codebase so a change that looks right locally is right globally.

## 1. Identify Mistake Classes
- Inspect recent commits, reverts, PR review threads, agent instruction files, and workaround comments.
- Group recurring errors into concrete mistake classes. **A class qualifies once it happens twice** (or immediately if the user flags a recurring weed).

## 2. Fix at the Highest Deterministic Layer That Holds
Always choose the highest tier in this Inverse Pyramid—never stop at a lower tier when a higher one works:
1. **Architecture & Data Shape:** Give each piece of state one owner and each task one supported way. Hide internal modules so illegal cross-layer imports fail to compile. Replace hand-synced lists with a single source of truth. Delete legacy patterns and dead code examples an agent would blindly copy.
2. **Types, Lints & CI Boundaries:** Make illegal states unrepresentable in the type system (branded primitives, boundary parsers). If bad code still compiles, add a lint or CI check whose **error message names the exact replacement file, type, or API**. If legacy violations are widespread, ratchet the check to fail only on newly introduced occurrences.
3. **Behavioral Tests:** Add or fix a test that asserts observable behavior—delete or repair tests that keep passing when behavior breaks or fail on harmless internal refactors.
4. **Prose Rules (Last Resort):** Write `AGENTS.md` or skill text *only* for irreducible human judgment calls. Nothing fails automatically when an agent skips prose.

## 3. Implement, Prove & Delete Replaced Prose
- Land the fix for each class in its own clean, small commit.
- **Prove the check can fail:** Demonstrate each new lint, type constraint, or test failing loudly on a real past mistake (or minimal synthetic violation), then passing once cleaned up. Ensure the identical command runs locally and in CI.
- **Exception hygiene:** Any inline suppression/exception must live on the offending line with a concrete reason, an expiry date, and explicit human approval.
- **Rule-to-enforcer hygiene:** Pair surviving project rules with what enforces them. If a rule already existed in Markdown without an enforcer and failed again, promote it up the pyramid in the same change. **Delete replaced prose completely** once the check enforces it—never leave duplicate prose beside a lint.

## 4. Output Contract
Report per mistake class:
- Evidence of repetition (commits/PRs/files).
- Layer chosen (Architecture / Type / Lint / Test / Prose) and why any higher layer did not fit.
- Exact failure-proof output showing the new check caught the violation, plus any prose deleted.
