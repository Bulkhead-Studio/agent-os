<p align="center">
  <img src="assets/agent-os-banner.svg" width="820" alt="Agent OS — Curated skills & repo-first best practices for coding agents" />
</p>

<p align="center">
  <a href="skills/"><img src="https://img.shields.io/badge/Skills-Cherry--Pick_Per_Repo-efe9df?style=flat-square&labelColor=101116" alt="Cherry-pick skills per repo" /></a>
  <a href="playbooks/"><img src="https://img.shields.io/badge/Playbooks-On--Demand-efe9df?style=flat-square&labelColor=101116" alt="On-demand playbooks" /></a>
  <a href="scripts/check-repo.py"><img src="https://img.shields.io/badge/Checks-Self--Tested-3f9972?style=flat-square&labelColor=101116" alt="Self-tested repo checks" /></a>
  <a href="DECISIONS.md"><img src="https://img.shields.io/badge/Decisions-DECISIONS.md-efe9df?style=flat-square&labelColor=101116" alt="Architectural decisions" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3f9972?style=flat-square&labelColor=101116" alt="MIT License" /></a>
</p>

---

**A battle-tested collection of coding-agent skills and engineering practices—written primarily for AI coding agents to read, adapt, and cherry-pick into individual repositories.**

> **Core wisdom (read this first):** **Do not install a global Agent OS.** Keep your coding harnesses vanilla, keep global config near zero, and let every repository be self-contained (`git clone` = working setup on every machine). The skills in this repository are distilled consequences of real projects—they belong inside the specific repository that needs them (`.agents/skills/`), or loaded on demand, not synced globally into every unrelated workspace.

## Paste into your coding agent (recommended)

Send this repo to Claude Code, Codex, Antigravity, Cursor, Pi, or any coding agent:

```text
Inspect https://github.com/Bulkhead-Studio/agent-os (read-only first). Do NOT install a global control plane or create ~/.agents.

1. Read README.md and DECISIONS.md to understand the repo-first philosophy (vanilla harnesses, zero global sync scripts, terse per-repo AGENTS.md + CLAUDE.md, deterministic repo checks/evals, BPINP + SOTA research before building, and cherry-picked per-repo skills).
2. Inspect my active repository (or current setup and recent git/session friction) and tell me honestly:
   - What global bloat, duplicated docs, or fragile hooks I should delete instead of maintaining.
   - What terse non-discoverable rules belong in this repo's AGENTS.md (<= 40 lines) + CLAUDE.md (`@AGENTS.md`).
   - Which native linter/compiler flags, GitHub push-protection settings, or domain `check-invariants.py` / eval checks would catch my real recurring bugs deterministically.
   - Which 1–3 skills or playbooks from this repo (if any) are actually worth adapting into this repo's `.agents/skills/` (or invoking on demand).
3. Wait for my go-ahead before editing files.
```

## How this workflow actually works (the principles)

These practices come from running multi-machine, multi-harness setups (Claude Code, Codex, Antigravity, Pi) across real Rust, Swift/iOS, TypeScript/WebGPU, Python, and hardware projects—and deleting everything that had negative ROI:

1. **No global setup by default:** Multi-machine sync scripts, global command-guard hooks, and copied 4,000-line generic gate scripts create constant harness-upgrade churn and drift across laptops/workstations. Vanilla harnesses reading plain repository files work identically on every machine with zero sync tooling. Only in rare cases (a personal non-code workspace, or a tiny machine-local native file like `~/.claude/CLAUDE.md` / `~/.codex/AGENTS.md`) does global context earn its keep.
2. **BPINP + research SOTA before inventing the wheel:** *Best Part Is No Part.* Keep architectures and diffs minimal, delete dead paths cleanly, and research SOTA tools, papers, and native ecosystem features outside the repo before writing bespoke scaffolding.
3. **Terse per-repo `AGENTS.md` + one-line `CLAUDE.md`:** Keep `AGENTS.md` short (`<= 40` lines): only non-discoverable build/test/deploy commands, hard domain landmines, and methodology. Keep a committed one-line `CLAUDE.md` containing `@AGENTS.md`—even though newer Claude Code reads `AGENTS.md` natively, adding a `CLAUDE.local.md` causes Claude Code to stop reading `AGENTS.md` unless `CLAUDE.md` imports it.
4. **Skills belong in repo context (`.agents/skills/`):** Codex, Antigravity, and Pi discover `<repo>/.agents/skills/<name>/SKILL.md` natively. Commit one relative symlink so Claude Code sees the exact same skills via plain `git pull`:
   ```sh
   mkdir -p .claude && ln -s ../.agents/skills .claude/skills
   ```
   A repo with `0` skills is completely fine when tests and invariants suffice.
5. **Deterministic evals & native linters over prose:** Never repeat a correction in prose if a higher layer can enforce it: architecture/types → native compiler & linter flags (Rust `[lints.rust] dead_code = "deny"`, TypeScript `noUnusedLocals` / `noUnusedParameters`, Python `ruff`, Swift compiler warnings) → fast pre-push hooks → domain `check-invariants.py` with negative-control `--self-test` → real end-to-end eval suites. Enable GitHub Secret Scanning & Push Protection on public repos instead of maintaining custom global git-hook templates.
6. **Code = truth, Markdown = navigation:** Put volatile details, constants, and `INVARIANT:`/`WHY:` tags in code and tests. Keep settled architectural choices + rejected alternatives in one append-only root `DECISIONS.md`. Track tasks in GitHub Issues, not `TODO.md` or sprawling `docs/` trees.
7. **Strict OSS vs. private boundary:** Keep personal hostnames, LAN IPs, multi-machine routing, and personal context strictly out of OSS repositories (use RFC 5737 `192.0.2.x` / `*.example` placeholders).

## Starting a New Project (Day-0 Bootstrap)

When asked to start or bootstrap a new repository using this standard, set up the following on commit #1—no global install, no copied generic gate scripts:

1. **Root files (minimal & self-contained):**
   - `README.md` — opens with the Bulkhead Studio header, followed by a concise pitch, how to run/verify, and links to code/decisions:
     - **Hero banner SVG:** centered `<p align="center"><img src="assets/<repo>-banner.svg" width="820" ... /></p>` — `1280×320` dark+light-theme-safe card (`rx="18"`, `#171b24` → `#08090d` radial surface, `#252a35` 1px stroke, `#f2ede4` display wordmark + `#8b877f` whisper subtitle on left, geometric mark + subtle accent aura on right; see [`assets/agent-os-banner.svg`](assets/agent-os-banner.svg)).
     - **Native project SVG icon (for T3 Code):** commit `assets/icon.svg` (or `assets/<repo>-icon.svg`) — a `512×512` rounded tile (`rx="114"`, `fill="#0e1118"`, `stroke="#2b3240" stroke-width="8"`) with a bold geometric mark readable at 24–32 px using Bulkhead tokens `#f2ede4` / `#3f9972` / one repo accent (see [`assets/agent-os-icon.svg`](assets/agent-os-icon.svg)). When registering the repo in T3 Code, set `faviconPath` to that SVG and leave `projectIcon` unset/`null` — never set a Lucide, emoji, or monogram `projectIcon` (T3 renders `projectIcon` over `faviconPath`, and mobile falls back to a plain monogram when a Lucide icon isn't supported).
     - **Badge strip:** centered `<p align="center">` `img.shields.io` flat-square badges (`style=flat-square&labelColor=101116`, Bulkhead tokens `#efe9df` / `#3f9972` / one repo accent) linking to CI/checks, `DECISIONS.md`, `SECURITY.md`, and `LICENSE`.
   - `AGENTS.md` (`<= 40` lines) — only non-discoverable build/test/verify commands, hard domain invariants/landmines, and this methodology line:
     > Follow BPINP (Best Part Is No Part) — keep changes clean and minimal, and research SOTA / existing solutions outside the repo before reinventing the wheel.
   - `CLAUDE.md` — exact one-line pointer: `@AGENTS.md`
   - `DECISIONS.md` — record stack/architecture choice #1 (Rebuild vs. Reuse + SOTA comparison + rejected options).
   - `SECURITY.md` + `LICENSE` (for public/OSS repos) — choose the most permissive license allowed by dependencies and design: **default to MIT**, favor permissive dependencies to keep it viable, and only step up (e.g., Apache-2.0 / GPL) when a dependency or explicit design requires it.
2. **Native dead-code & lint enforcement (choose the repo's ecosystem):**
   - **Rust (`Cargo.toml`):** `[lints.rust]` → `dead_code = "deny"`, `unused_imports = "deny"`, `unused_variables = "deny"`.
   - **TypeScript (`tsconfig.json`):** `"strict": true`, `"noUnusedLocals": true`, `"noUnusedParameters": true`.
   - **Python (`pyproject.toml`):** `ruff` with `F401,F841,F811` (plus `pytest` / `uv`).
   - **Swift / Apple:** Swift 6 strict concurrency + compiler warnings clean; keep signing PII in gitignored `Config/LocalSigning.xcconfig` included last in `Config/Base.xcconfig`.
3. **Domain invariants & privacy:**
   - Add a focused `scripts/check-invariants.py` (with `--self-test` negative controls proving each rule catches a synthetic violation) as soon as the repo has real structural or safety invariants to protect.
   - For **public repos**, ensure GitHub Secret Scanning & Push Protection are enabled (org-wide or per-repo), and optionally copy standalone [`skills/repo-knowledge-stack/scripts/check-private.sh`](skills/repo-knowledge-stack/scripts/check-private.sh) for local leak/PII checks.
4. **Solo Git workflow & Shift-Left local gate:**
   - **Direct linear `main` by default (no PR theater or merge commits):** Default solo repos to local work directly on `main` (`merge.ff = only`, `fetch.prune = true`, GitHub `delete_branch_on_merge = true`; in T3 Code: `defaultThreadEnvMode: "local"`, `autoPull: true`, `faviconPath: "<repo>/assets/icon.svg"`, and `projectIcon: null`). Reserve **ephemeral worktrees** strictly for true concurrent multi-agent waves/delegates, where one coordinator cherry-picks verified commits linearly onto `main`, runs gates, pushes, and immediately removes the worktrees.
   - **Fast Shift-Left local gate (`.githooks/pre-push`):** Track a `<10s` `.githooks/pre-push` (fast invariants / `check-private` / typecheck—never multi-minute suites), wired via `core.hooksPath = .githooks` (and `package.json` `prepare` in JS/TS repos) instead of slow PR CI gates, paired with one concise `Git:` line in `AGENTS.md` (strict direct-on-`main` vs. direct + ephemeral concurrent worktrees).
5. **Skills (only when earned):**
   - Start with `0` repo skills unless a genuinely multi-step workflow already exists. When adding any skill under `.agents/skills/<name>/SKILL.md`, commit `.claude/skills -> ../.agents/skills`.
6. **OSS hygiene check:** Confirm zero personal hostnames, LAN IPs, private tool routing, or personal context entered the repo before the first push.

## Curated skills & playbooks (cherry-pick, don't hoard)

Every file below grew out of real project friction. **Do not install all of them globally.** Read what fits a problem you actually have, adapt it into the relevant repo's `.agents/skills/`, or point your agent at a playbook on demand.

### Engineering craft & verification (`skills/`)

| Skill | When to cherry-pick or invoke |
|---|---|
| [`eval-driven-qa`](skills/eval-driven-qa/SKILL.md) | Designing deterministic evals, Red-Green-Refactor TDD, negative-control `--self-test` suites, hillclimb loops, and fresh-proof verification gates |
| [`never-repeat`](skills/never-repeat/SKILL.md) | Turning a repeated mistake into a permanent check (Architecture → Types/Lint → Test → Prose last) and proving the check fails on a real violation |
| [`adversarial-review`](skills/adversarial-review/SKILL.md) | Proof-only diff interrogation, two-stage review (spec then quality) with `R<=2` cap, deep PR call-path audits, anti-sycophancy review reception, and anti-slop prose cleanup |
| [`deep-frame`](skills/deep-frame/SKILL.md) | Sharpening ambiguous/ambitious prompts, design-tree grilling, vertical tracer-bullet slicing, and API shaping before writing code |
| [`codebase-deepen`](skills/codebase-deepen/SKILL.md) | Refactoring shallow modules and git hotspots into deep modules (Ousterhout vocabulary, deletion test, domain seams) |
| [`repo-knowledge-stack`](skills/repo-knowledge-stack/SKILL.md) | Migrating bloated `docs/` trees to Code-as-Truth (5-bucket placement, thin `AGENTS.md`, `DECISIONS.md`, optional standalone [`check-private.sh`](skills/repo-knowledge-stack/scripts/check-private.sh)) |
| [`security-hardening-review`](skills/security-hardening-review/SKILL.md) | 5-layer defense-in-depth checklist for local services, web apps, MCP servers, plugins, and CLIs |
| [`after-action-review`](skills/after-action-review/SKILL.md) | Post-milestone capture triage (skip by default, or route durable facts to `DECISIONS.md`, `references/`, checks, or issues—never standalone AAR files) |
| [`fast-backup`](skills/fast-backup/SKILL.md) | Logical commit-and-push discipline, briefing-style PRs, skeptical CI/review babysitting, and post-ship changelog sync |
| [`multi-agent-orchestration`](skills/multi-agent-orchestration/SKILL.md) | Parallel worktree lanes, narrow single-initiative threads, `R<=2` review cap, 3-min stuck-delegate failover, arena bakeoffs, and safe worktree cleanup |
| [`orchestrate`](skills/orchestrate/SKILL.md) | Consolidating multi-session branches and live field feedback onto one clean `main` |
| [`overnight-orchestration`](skills/overnight-orchestration/SKILL.md) | Unattended multi-session supervision with `0 dB` night safety and [`watch-host.py`](skills/overnight-orchestration/watch-host.py) resource checks |
| [`hype-or-ripe`](skills/hype-or-ripe/SKILL.md) | Auditing dev hype against primary repos/code (`Ripe` / `Partial` / `Watch` / `Hype`) + least-privilege X Bookmarks triage ([`x-bookmarks.py`](skills/hype-or-ripe/scripts/x-bookmarks.py)) |

### Domain & platform playbooks (`playbooks/`)

| Playbook | When to use |
|---|---|
| [`ios-native-craft`](playbooks/ios-native-craft/SKILL.md) | Native Swift 6 / SwiftUI iOS & watchOS apps, Liquid Glass, Widgets, Watch, Apple Health kernel, `xcodegen`, and Wi-Fi `devicectl` deploys |
| [`cli-design`](playbooks/cli-design/SKILL.md) | Human-first, agent-friendly CLI UX (`--json`, exit codes, TTY hygiene, `clig.dev` rubric) |
| [`apple-shortcuts`](playbooks/apple-shortcuts/SKILL.md) | Composing, signing, and validating Apple `.shortcut` binary plists |
| [`browser-ops`](playbooks/browser-ops/SKILL.md) | Chrome profiles, Safari bookmark migration, favicons, and managed browser policies |
| [`context-brief`](playbooks/context-brief/SKILL.md) | Read-only `/how`, `/teach`, `/why`, `/recall`, and `/ketchup` codebase/session catch-ups |
| [`agent-text-ablation`](playbooks/agent-text-ablation/SKILL.md) | Pressure-testing and ablating agent instructions/skills via blinded 3-arm evals |
| [`gemini-billing-recovery`](playbooks/gemini-billing-recovery/SKILL.md) | Diagnosing and recovering Gemini API / AI Studio HTTP 402 & Cloud billing issues |
| [`rules-of-power`](playbooks/rules-of-power/SKILL.md) | Strategic 48-Laws framing lens for external communications and negotiations (non-coding) |

## Upgrading from v1

Previously installed Agent OS v1 (`sync.sh`, `bin/aos`, global hooks in `~/.agents`)?

- **To stay on v1:** `git -C ~/.agents checkout v1-control-plane` (frozen tag preserving the full legacy control plane).
- **To migrate cleanly to zero-global vanilla:** **Unhook every harness BEFORE deleting `~/.agents`**—if `~/.claude/settings.json`, `~/.codex/hooks.json`, or `~/.gemini/config/hooks.json` still reference a deleted `guard-command.py`, shell tool calls will fail with exit code 2:
  1. Remove the `hooks` entry from `~/.claude/settings.json` and remove `~/.claude/CLAUDE.md` + `~/.agents`-pointed symlinks in `~/.claude/skills/`.
  2. Remove `~/.codex/{AGENTS.md,hooks.json,rules/default.rules}` and `~/.gemini/{GEMINI.md,config/{AGENTS.md,hooks.json}}` + `~/.agents`-pointed skill symlinks (plus `~/.t3/userdata/providers/antigravity/*/{GEMINI.md,config/{AGENTS.md,hooks.json}}` if using T3 Code).
  3. Run `git config --global --unset init.templatedir` and remove legacy `.git/hooks/{pre-commit,pre-push}` pointing at `.agents/scripts/` in existing clones.
  4. Delete `~/.agents`.
