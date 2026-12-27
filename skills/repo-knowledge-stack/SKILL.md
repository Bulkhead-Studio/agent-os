---
name: repo-knowledge-stack
description: >-
  Convert projects to Agent OS, bootstrap global/project agent docs, migrate
  legacy docs to Code-as-Truth, and enforce 5-bucket Markdown placement,
  contracts, decisions/god-file ratchets, and zero-drift knowledge compilation.
  Trigger when adopting Agent OS, setting up or auditing AGENTS.md,
  CLAUDE.md, DECISIONS.md, nested READMEs, forks, or doc/privacy/dead-code gates.
---

# Repo Knowledge Stack & Legacy Doc Migration

Related playbook: [Agent-Text Ablation](../../playbooks/agent-text-ablation/SKILL.md) (move enforceable prose into checks and ablate surviving text).

## Core Thesis: Markdown = Direction & Navigation · Code = Source of Truth
Duplicating volatile constants, counts, ports, or wire schemas in Markdown causes doc rot and inflates agent cost (>20%) without improving accuracy. This is **not** a "zero Markdown" ban: concise component `README.md`s help humans browse on GitHub and locally—the rule is **one authoritative owner per fact** across 5 buckets:

1. **Implementation details** (constants, DP maps, schemas, entity IDs, flags) -> **Code + doc-comments + doc-tests**. Open top-level entry modules with 3–8 line ownership/invariant headers, tag non-obvious constraints with protected `INVARIANT:`/`WHY:` comments (never stripped without proving the constraint is gone), and place `<=5L` linear ASCII (`A -> B -> C`) or linted ```` ```mermaid ```` blocks right on the owning state/module (avoid hand-drawn multi-box ASCII art).
2. **Decisions & rejected alternatives** -> Single append-only root **`DECISIONS.md`** (terse 1–3 line rows; never duplicate `## Rejected`/`## Decisions` tables in nested `README.md`s or `AGENTS.md`). Archive older superseded entries to `DECISIONS-ARCHIVE.md` before crossing `decisions_max_bytes` (`20480 B`).
3. **Repeatable workflows & diagnostics** -> **`.agents/skills/<name>/SKILL.md`** (earned by recurring multi-step ops; `0` repo skills is valid when invariants + tests suffice). Never put project skills in bare root `skills/` (invisible to AGY/Codex discovery).
4. **External empirical facts** (unfitted hardware pins/DPs, monitor DDC quirks, ISP behavior, dated incidents that code cannot express) -> Code-adjacent structured tables/comments first; if cross-device or too large for code, **`.agents/skills/<domain>/references/<subject>.md`** containing **dated raw observations only** (separate observations from speculative conclusions).
5. **Human front-doors, external contracts & fixtures** -> Thin root docs + thin component **`README.md` (`<= 60L`)** pointing to code, `DECISIONS.md`, and owning skills, plus explicit contract/fixture dirs (`qa/stories/`, `fixtures/`, `examples/`, `third_party/` licenses). Track tasks/roadmaps strictly in GitHub Issues (no `TODO.md`, `PRD.md`, `PROGRESS.md`, `docs/`, `Docs/`, `specs/`, or `notes/`).

## Graduated 3-Tier Ladder & `.agents/contract.toml`
- **Tier 1 (Scripts / utilities):** `README.md` + `AGENTS.md` (`<= 80L`) + `CLAUDE.md` (`@AGENTS.md`) + stamped `check-docs.sh` & `check-private.sh`.
- **Tier 2 (Apps / services / infra):** Thin root core (`README.md` with hero banner + badges + `Start here` table, `AGENTS.md <= 40L`, `CLAUDE.md`, `DECISIONS.md <= 20480 B`, `SECURITY.md`) + `.agents/contract.toml` (`decisions_max_bytes = 20480`, `god_file_max_lines = 2000`) + stamped `check-docs.sh` & `check-private.sh` + `check-invariants.py` (`--json`, `--scope`, `--self-test`). Record stack/tooling choice (Rebuild vs. Reuse + SOTA comparison) as `DECISIONS.md` #1—never marry a repo to a fixed framework menu.
- **Tier 3 (Flagship / public OSS):** Add deterministic zero-drift knowledge compiler (`knowledge.json`, `llms.txt`, AST dep graph Mermaid/SVG) + commit-SHA-pinned read-only Docs MCP + grounding tests.
- **Active `DECISIONS.md` Size Cap (`[docs] decisions_max_bytes = 20480`):** Opt-in byte cap on root `DECISIONS.md`; archive older superseded entries to `DECISIONS-ARCHIVE.md` when exceeded.
- **God-File Diff Ratchet (`[gates] god_file_max_lines = 2000`):** Opt-in diff check (`check-docs.sh` + `aos doctor`) inspecting `git diff` (staged + unstaged, or `HEAD~1..HEAD` when clean); fails on net-positive additions (`added > deleted`) to tracked source files (`.rs`, `.swift`, `.py`, `.ts`, `.tsx`, `.js`, `.mjs`, `.go`, `.zig`) over `2,000` lines, directing extraction via [Codebase Deepen](../codebase-deepen/SKILL.md) while allowing net-negative refactors.
- **Dead-Code Gate (`[dead_code] enabled = true` + `check-dead-code.sh`):** Zero-dep standalone gate (enabled on `aos new` and `agent-os`; advisory in `aos doctor` on legacy repos until opted in) catching broken tracked symlinks, dead artifacts (`*_raw.png`, `*.bak`, `*.orig`, `*.old`), Python AST unused imports/locals/private defs, Rust blanket/unjustified `allow(dead_code)` + orphan `.rs` + unused `[dependencies]`, TS `noUnusedLocals`/`noUnusedParameters` + orphan files, test-only zombie files, Swift `project.yml` unused frameworks, and unreferenced `scripts/`/`tools/`. Configure explicit exemptions (`allow_paths`, `allow_unused_deps`, `allow_test_only`) in `[dead_code]` and distribute via `aos gates sync`.

## Project Visual Identity: README Hero Banner, Badges & Icons
- **Shared structural fingerprint:** Every Tier 2/3 `README.md` opens with a centered local hero banner (`1280 × 320`, 4:1 ratio, `rx="18"` card with a subtle `1px` edge stroke for both GitHub Dark & Light themes, embedded at `width="820"`), a centered badge strip, a crisp 1–2 sentence bold pitch, and a concise `## Start here` navigation table—zero bloated prose walls.
- **Minimalist visual language, differ on project taste & theme:** Keep banners quiet, sculptural, and sparse—pure wordmark + at most a 2–4 word whisper tagline (or emblem-only), generous negative space, and zero dashboard eyebrows, grids, or decorative clutter. Preserve the `1280 × 320` / `width="820"` fingerprint across repos while tailoring palette, accent tint, and artwork to each project's soul.
- **Real linked badges (`>= 2`):** Use `img.shields.io` (`style=flat-square` with harmonized `labelColor`) or offline local `assets/badge-*.svg` pills (`height="24"`). Every badge must link to a real repo file, valid `#anchor`, or `https://` release/policy URL (stack, gates/policy, security, license)—zero fake claims or unlinked decorations.
- **Deterministic gate & visual QA:** Enforced by `[docs] require_readme_banner` and `require_readme_badges` in `.agents/contract.toml` (`true` by default on `~/.agents/bin/aos new` Tier 2/3; opt-in on existing repos). Render and inspect every banner visually on both light and dark backgrounds before shipping.
- **Optional T3 Code icon check:** When local T3 Code `statev2.sqlite` is present, `aos doctor` (`t3-project-icon`) and `sync.sh --check` verify registered repos bind a native square SVG/PNG `faviconPath` (`projectIcon: null`) instead of emoji icons (dormant otherwise).

## Migrating Legacy Repositories
When adopting the Code-as-Truth standard on an existing repository with shadow `docs/`/`specs/`/`notes/` trees or bloated instructions:
1. **Baseline & consumer inventory:** Run `~/.agents/bin/aos doctor <repo> --json` (and `git ls-files '*.md'`) to inventory every tracked Markdown file, doc asset, and symlink. Identify maintained, published, generated, and machine-consumed files (e.g., package manifests, external doc links, `third_party/` licenses, `qa/stories/` fixtures) before moving anything. Preserve unrelated dirty edits.
2. **Zero-data-loss bucket mapping:** Route each section to **one** canonical bucket above—move code details into code/tests/module headers, consolidate decisions into `DECISIONS.md`, extract repeatable procedures into `.agents/skills/<name>/SKILL.md`, keep dated external observations in code or `.agents/skills/<domain>/references/<subject>.md` (stripping stale narrative conclusions), thin component `README.md`s (`<= 60L`), add Tier 2/3 README banner + badges, and move actionable tasks to GitHub Issues (retiring `TODO.md`, `PRD.md`, `PROGRESS.md`, `FOLLOWUPS.md`, and shadow dirs).
3. **Adopt, resolve triage, rebase links & verify consumers:**
   - Run `~/.agents/bin/aos adopt <repo> --tier 2 --json` to install git hooks, non-destructively scaffold missing root contract docs, `.agents/contract.toml`, `check-invariants.py`, and hash-stamped gates, and inspect its `triage` + `next_steps` output.
   - Resolve every `triage` item: merge any existing non-pointer `CLAUDE.md` and legacy AI instruction files (`.cursorrules`, `.cursor/rules`, `.github/copilot-instructions.md`, `.windsurfrules`, `.clinerules`) into `AGENTS.md` (keeping `<= 40L`) or `.agents/skills/`, replace `CLAUDE.md` with `@AGENTS.md`, retire `TODO.md`/`PRD.md`/`PROGRESS.md`/`FOLLOWUPS.md`/`NOTES.md` to GitHub Issues/`DECISIONS.md`, move bare `skills/` to `.agents/skills/`, and add missing 3–8L module doc-headers.
   - Rebase inbound and outbound relative links for every moved file; grep tracked scripts, manifests, packaging configs, and CI for old paths.
   - Verify what discovery, build, and install consumers see before and after (e.g., confirm reference Markdown under `.agents/skills/*/references/` is not picked up as a runtime profile or skill manifest).
   - Run repo tests, `~/.agents/bin/aos doctor <repo> --run-invariants`, and `git diff --check`; report retained exceptions and checks honestly.

## Personal-vs-OSS Boundary & Standalone Gates
- **Keep in `~/.agents/local/` or private ops repos:** personal autonomy, model routing, work-org blocks, LAN topology (`[private] allow_rules` in `.agents/contract.toml` for private ops only; secret/key/signing rules are non-exemptable).
- **Keep in public OSS repos:** standalone gates distributed via `~/.agents/bin/aos gates sync` (stamped with `# aos-gate-sha:` so CI needs zero `~/.agents/` dependency while `~/.agents/bin/aos doctor` catches drift) and placeholder examples (`192.0.2.x`, `*.example`, `${ENV_VAR}`).

## Live-Synced Forks (`mode = "fork"`)
- **Regime split:** Permanent hard forks adopt standard standalone mode. Live-synced forks that keep pulling upstream set `[repo] mode = "fork"` and `upstream_ref = "upstream/main"` in `.agents/contract.toml`—zero boilerplate generators; the agent adapts to the upstream repo's shape.
- **Delta-ratcheted gates:** `check-docs.sh`, `check-private.sh`, and `~/.agents/bin/aos doctor` scope strictly to `merge-base(upstream_ref, HEAD)..HEAD` plus staged/untracked files, so upstream's legacy `Docs/`, fixtures, and `Makefile` stay untouched (zero merge conflicts) while every fork addition is strictly enforced.
- **Zero-collision multi-harness overlay:** If upstream already ships `AGENTS.md`/`CLAUDE.md`/`README.md`, leave them untouched; add fork guidance in `.agents/rules/*.md` (AGY), `.claude/rules/*.md` (Claude Code), and `AGENTS.override.md` (Codex), with fork decisions in `.agents/DECISIONS.md` and workflows in `.agents/skills/`.
- **Git & CI hygiene:** Disable inherited GitHub Actions in repo Settings (avoid editing `.github/workflows/`), block accidental upstream pushes (`git remote set-url --push upstream no_push`), and turn on `git config rerere.enabled true`.
- **Upgrades & upstream sync:** Isolate fork features behind narrow seams (new adapter modules + behavioral fork tests wired via `[gates].invariants_cmd` or `.agents/check-invariants.py`); pull upstream in a disposable `git worktree` (rebase small patchsets, merge long-lived feature forks) and run tests + `~/.agents/bin/aos doctor` before advancing `main`.

## Commands (`aos` + Portable Gates)
```sh
~/.agents/bin/aos new ~/Code/my-app --tier 2 --visibility private   # Day-0 repo passing all gates on commit #1
~/.agents/bin/aos adopt ~/Code/legacy-repo --tier 2 --json          # wire contract, hooks, missing docs & triage
~/.agents/bin/aos gates sync --all                                  # sync canonical check-docs.sh, check-private.sh & check-dead-code.sh
~/.agents/bin/aos doctor --all [--run-invariants] [--json]          # fleet-wide audit + Markdown inventory

# Standalone inside any repo:
./scripts/check-docs.sh [--json] [--self-test]
./scripts/check-private.sh [--json] [--self-test]
./scripts/check-dead-code.sh [--json] [--self-test]
./scripts/check-invariants.py [--json] [--scope <id>] [--self-test]
```
