---
name: repo-knowledge-stack
description: >-
  Structure a self-contained repository for coding agents without global setup:
  migrate legacy docs to Code-as-Truth, enforce 5-bucket Markdown placement,
  keep AGENTS.md terse with a one-line CLAUDE.md pointer, and replace copied
  generic gate scripts with native linters, domain check-invariants.py, and
  optional check-private.sh.
---

# Repo Knowledge Stack & Legacy Doc Migration

Related playbook: [Agent-Text Ablation](../../playbooks/agent-text-ablation/SKILL.md) (move enforceable prose into checks and ablate surviving text).

## Core Thesis: Markdown = Direction & Navigation · Code = Source of Truth
Duplicating volatile constants, counts, ports, or wire schemas in Markdown causes doc rot and inflates agent cost (>20%) without improving accuracy. This is **not** a "zero Markdown" ban: concise component `README.md`s help humans browse on GitHub and locally—the rule is **one authoritative owner per fact** across 5 buckets:

1. **Implementation details** (constants, schemas, entity IDs, flags) -> **Code + doc-comments + doc-tests**. Open top-level entry modules with 3–8 line ownership/invariant headers, tag non-obvious constraints with protected `INVARIANT:`/`WHY:` comments (never stripped without proving the constraint is gone), and place `<=5L` linear ASCII (`A -> B -> C`) or linted ```` ```mermaid ```` blocks right on the owning state/module.
2. **Decisions & rejected alternatives** -> Single append-only root **`DECISIONS.md`** (terse 1–3 line rows; never duplicate `## Rejected`/`## Decisions` tables in nested `README.md`s or `AGENTS.md`). Archive older superseded entries to `DECISIONS-ARCHIVE.md` once it grows past ~20 KB.
3. **Repeatable workflows & diagnostics** -> **`.agents/skills/<name>/SKILL.md`** inside the repository that actually needs them (`0` repo skills is valid when tests and invariants suffice). Commit one relative symlink so Claude Code sees the same skills as Codex, Antigravity, and Pi via `git pull`:
   ```sh
   mkdir -p .claude && ln -s ../.agents/skills .claude/skills
   ```
4. **External empirical facts** (hardware pins, protocol quirks, dated incidents code cannot express) -> Code-adjacent structured tables/comments first; if cross-device or too large for code, **`.agents/skills/<domain>/references/<subject>.md`** containing **dated raw observations only** (separate observations from speculative conclusions).
5. **Human front-doors, external contracts & fixtures** -> Thin root docs (`README.md`, terse `AGENTS.md <= 40L`, one-line `CLAUDE.md` containing `@AGENTS.md`, `SECURITY.md`) + thin component **`README.md` (`<= 60L`)** pointing to code, `DECISIONS.md`, and owning skills, plus explicit contract/fixture dirs (`qa/stories/`, `fixtures/`, `examples/`, `third_party/` licenses). Track tasks/roadmaps strictly in GitHub Issues (no `TODO.md`, `PRD.md`, `PROGRESS.md`, `docs/`, `Docs/`, `specs/`, or `notes/`).

## Keep Repositories Self-Contained (No Global Control Plane)
- **Every repo works from `git clone`:** Never depend on a global `~/.agents` sync script or global shell hooks.
- **Keep one-line `CLAUDE.md` (`@AGENTS.md`):** Even though newer Claude Code reads `AGENTS.md` natively, adding a `CLAUDE.local.md` stops Claude Code from reading `AGENTS.md` unless `CLAUDE.md` imports it.
- **Prefer native ecosystem checks over copied generic shell scripts:**
  - **Dead code:** Rust `[lints.rust] dead_code = "deny"` / `unused_imports = "deny"`, TypeScript `noUnusedLocals` & `noUnusedParameters`, Python `ruff check --select F401,F841,F811`, Swift compiler warnings.
  - **Secrets & privacy:** Turn on GitHub Secret Scanning & Push Protection on public repos, and optionally vendor the standalone zero-dep [`scripts/check-private.sh`](scripts/check-private.sh) when a public repo needs local RFC 5737 / signing-PII / key checks.
  - **Domain invariants:** Put repo-specific structural rules in `scripts/check-invariants.py` with `--self-test` negative controls proving every check actually catches a synthetic defect.
  - **Branch policy & fast pre-push gate:** Follow the repo's existing branch/PR policy (for solo repos, an optional pattern is direct linear commits on `main` with `merge.ff = only`, `fetch.prune = true`, and `delete_branch_on_merge = true`, reserving ephemeral worktrees for concurrent multi-agent waves where one coordinator cherry-picks linearly onto `main`, runs gates, pushes, and deletes worktrees immediately). Guard pushes with a tracked `<10s` `.githooks/pre-push` (invariants/privacy/typecheck, wired via `core.hooksPath = .githooks` / `package.json` `prepare`) plus a 1-line `Git:` rule in `AGENTS.md`.

## Migrating Legacy Repositories
1. **Inventory first:** Run `git ls-files '*.md'` and inspect build/CI/test consumers before moving anything. Preserve unrelated dirty edits.
2. **Zero-data-loss bucket mapping:** Move code details into code/tests/module headers, consolidate decisions into `DECISIONS.md`, extract genuinely recurring procedures into `.agents/skills/<name>/SKILL.md`, keep dated external observations in code or `.agents/skills/<domain>/references/`, thin component `README.md`s (`<= 60L`), and move actionable tasks to GitHub Issues.
3. **Unify agent files & rebase links:** Merge legacy AI files (`.cursorrules`, `.github/copilot-instructions.md`, bloated `CLAUDE.md`) into terse `AGENTS.md` (`<= 40L`) + one-line `CLAUDE.md` (`@AGENTS.md`), rebase relative links, verify tests/invariants pass, and report honestly.

## Personal-vs-OSS Boundary & Live-Synced Forks
- **Strict OSS hygiene:** Public OSS repos must carry zero personal hostnames, private LAN IPs, private multi-machine routing, or household notes—use RFC 5737 (`192.0.2.x`), `*.example`, and `${ENV_VAR}` placeholders only.
- **Live-synced forks:** Leave upstream's `AGENTS.md`/`README.md`/legacy `docs/` untouched to avoid merge conflicts; isolate fork features behind narrow seams, disable inherited GitHub Actions in repo Settings, block accidental upstream pushes (`git remote set-url --push upstream no_push`), and enable `git config rerere.enabled true`.
