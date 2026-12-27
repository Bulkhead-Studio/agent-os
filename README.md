<p align="center">
  <img src="assets/agent-os-banner.svg" width="820" alt="Agent OS — One source of truth across Codex, Antigravity & Claude Code" />
</p>

<p align="center">
  <a href="sync.sh"><img src="https://img.shields.io/badge/Harnesses-Codex_%C2%B7_AGY_%C2%B7_Claude-efe9df?style=flat-square&labelColor=101116" alt="Codex, Antigravity, and Claude Code harnesses" /></a>
  <a href="scripts/check-invariants.py"><img src="https://img.shields.io/badge/Gates-Self--Tested-3f9972?style=flat-square&labelColor=101116" alt="Self-tested invariants" /></a>
  <a href="AGENTS.md"><img src="https://img.shields.io/badge/AGENTS.md-%E2%89%A4_4_KB-efe9df?style=flat-square&labelColor=101116" alt="AGENTS.md <= 4 KB" /></a>
  <a href="DECISIONS.md"><img src="https://img.shields.io/badge/Decisions-DECISIONS.md-efe9df?style=flat-square&labelColor=101116" alt="Architectural decisions" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3f9972?style=flat-square&labelColor=101116" alt="MIT License" /></a>
</p>

---

**One set of rules, skills, safety guards, and repository gates for Codex, Antigravity, Claude Code, and any coding agent.** Lives at `~/.agents`; personal overrides stay gitignored in `~/.agents/local/`.

## Paste into your coding agent (recommended)

Copy this into Claude Code, Codex, Antigravity, Cursor, or any coding agent to audit your setup and adopt Agent OS safely:

```text
Inspect https://github.com/Bulkhead-Studio/agent-os and help me adopt Agent OS safely. Do NOT modify files yet—follow these 3 phases:

1. Discover & diagnose (read-only): Inspect my installed coding harnesses, existing global rules/skills/hooks, and active repos. Also mine recent session logs/transcripts wherever my harness stores them (e.g. ~/.claude/projects, ~/.codex/sessions, editor/agent logs, or recent git log) to spot recurring friction, missing validation loops, bloated docs, or repeated corrections.
2. Propose & interview: Share a concise diagnosis + top wins from my past sessions, then ask me to confirm:
   - Which harnesses to wire and which existing personal rules/hosts/orgs/skills belong in gitignored ~/.agents/local/ (AGENTS.local.md, guard.json, pii.json, local/skills/).
   - Which repos to convert (`aos adopt`) or start fresh (`aos new`), plus tier, visibility, or live-synced `mode = "fork"`.
   - Which recurring mistakes from past sessions to turn into deterministic checks (`check-invariants.py`) instead of prose.
3. Execute & verify (only after I approve): Clone Agent OS to ~/.agents, preserve my personal config in ~/.agents/local/, run `~/.agents/sync.sh --apply` (if Codex reports an untrusted command guard, pause and ask me to trust it in `codex` -> `/hooks`, then verify with `~/.agents/sync.sh --check --home-only`), convert approved repos with `~/.agents/bin/aos adopt <path> --tier 2 --json` + `~/.agents/skills/repo-knowledge-stack/SKILL.md` (Code-as-Truth), and verify each with `~/.agents/bin/aos doctor <path> --run-invariants`.
```

## Manual quickstart

```sh
git clone https://github.com/Bulkhead-Studio/agent-os.git ~/.agents
~/.agents/sync.sh --apply    # wire installed harnesses, install git hooks, and verify
```

Requires `git` and Python 3.11+. Move any existing `~/.agents` aside first. In Codex, run `codex`, open `/hooks`, trust the command guard, then verify with `~/.agents/sync.sh --check`.

## Where agent-facing docs go (global vs. project)

| Scope | Path | Role & Budget |
|---|---|---|
| Global shared | [`AGENTS.md`](AGENTS.md) | Always-loaded shared rules (`<= 4 KB`) |
| Global personal | `~/.agents/local/AGENTS.local.md` | Gitignored personal rules merged by `sync.sh --apply` ([`local.example/`](local.example/)) |
| Global guards/PII | `~/.agents/local/guard.json` · `pii.json` | Gitignored org/host/PII overrides ([`local.example/`](local.example/)) |
| Global skills | [`skills/`](skills/) · `~/.agents/local/skills/` | Core skills (`<= 1,800` est. tok) + gitignored private skills |
| Project rules | `<repo>/AGENTS.md` · `<repo>/CLAUDE.md` | Project commands/rules (`<= 40L` T2/3, `<= 80L` T1); `CLAUDE.md` contains `@AGENTS.md` |
| Project memory | `<repo>/DECISIONS.md` · `.agents/contract.toml` | Append-only why + rejected (`<= 20 KB`) and repo gate contract |
| Project skills | `<repo>/.agents/skills/<name>/SKILL.md` | Repeatable project ops + `references/` raw facts (never bare root `skills/`) |
| Code & nav | 3–8L module doc-headers · nested `README.md` | Code-as-Truth (`INVARIANT:`/`WHY:` tags) + thin component nav (`<= 60L`) |
| Project gates | `<repo>/scripts/check-invariants.py` | Repo invariants (`--json`, `--scope`, `--self-test`) + stamped `check-docs.sh` / `check-private.sh` / `check-dead-code.sh` |

## Start or convert a project (`aos`)

```sh
~/.agents/bin/aos new ~/Code/my-app --tier 2 --visibility private   # Day-0 repo green on commit #1
~/.agents/bin/aos adopt ~/Code/legacy-repo --tier 2 --json          # non-destructive scaffold + triage JSON
~/.agents/bin/aos doctor ~/Code/legacy-repo --run-invariants        # audit contract, hooks, probes & invariants
~/.agents/bin/aos gates sync --all                                  # sync stamped check-docs.sh / check-private.sh / check-dead-code.sh
```

- Resolve `adopt` triage items via [`skills/repo-knowledge-stack/SKILL.md`](skills/repo-knowledge-stack/SKILL.md) (5-bucket placement; no shadow `docs/`/`specs/`/`notes/` or root `TODO.md`).
- Live-synced forks set `mode = "fork"` + `upstream_ref` in `.agents/contract.toml` for delta-only gates. Run `~/.agents/bin/aos --help` for full CLI flags.

## What `sync.sh` links

When `~/.agents/local/AGENTS.local.md` exists, `sync.sh --apply` builds `.generated/AGENTS.effective.md` (`AGENTS.md` + `local/AGENTS.local.md`) and points every harness to it; otherwise harnesses link directly to `~/.agents/AGENTS.md`.

| Harness / Layer | Target Path | Linked Source (`sync.sh --apply`) |
|---|---|---|
| **Codex CLI** | `~/.codex/{AGENTS.md,hooks.json,rules/default.rules}` | `AGENTS.md` (or effective), `hooks/codex-hooks.json`, `hooks/codex-default.rules` |
| **Codex CLI** | `~/.agents/skills/<local-name>` *(native dir)* | `~/.agents/local/skills/<local-name>` (auto-excluded in `.git/info/exclude`) |
| **Antigravity (AGY)** | `~/.gemini/{GEMINI.md,config/{AGENTS.md,skills/*,hooks.json}}` | Effective `AGENTS.md`, one-by-one core + local skills, `hooks/agy-hooks.json` |
| **T3 Code AGY** | `<profile>/{GEMINI.md,config/{AGENTS.md,skills,hooks.json}}` | Symlinked to `~/.gemini/*` (respects `skills.json`; clean text-gen profiles skip hooks) |
| **Claude Code** | `~/.claude/{CLAUDE.md,skills/*,settings.json}` | Effective `AGENTS.md`, one-by-one skills, merged `hooks/claude-settings.json` |
| **Git hooks** | `git config --global init.templateDir` + `~/.agents/.git/hooks/` | `~/.agents/scripts/git-template` (`pre-commit` secret/PII + `pre-push`) |

## Repository map

| Path | Role |
|---|---|
| [`AGENTS.md`](AGENTS.md) | Shared always-loaded global rules (`<= 4,096 B`) |
| [`skills/`](skills/) | Core engineering skills always indexed across harnesses (`<= 1,800` est. tokens) |
| [`playbooks/`](playbooks/) | On-demand domain & platform playbooks loaded by path (zero always-loaded index cost) |
| [`hooks/`](hooks/) | Deterministic PreToolUse command/resource guard (`guard-command.py`) & Stop syntax + dead-code hook |
| [`sync.sh`](sync.sh) | Single installer (`--apply`) and verifier (`--check`, `--repo-only`, `--home-only`) |
| [`bin/aos`](bin/aos) | Repo contract tools: `doctor`, `gates sync`, `new`, `adopt` |
| [`local.example/`](local.example/) | Templates for gitignored personal overlays (`AGENTS.local.md`, `guard.json`, `pii.json`, `skills/`) |
| [`DECISIONS.md`](DECISIONS.md) | Architectural rationale and rejected options (`<= 20,480 B`) |

### On-demand playbooks (`playbooks/`)

- [`playbooks/agent-text-ablation/SKILL.md`](playbooks/agent-text-ablation/SKILL.md) — audit, TDD-test, and ablate agent docs/skills
- [`playbooks/apple-shortcuts/SKILL.md`](playbooks/apple-shortcuts/SKILL.md) — compose, sign, and validate `.shortcut` binary plists
- [`playbooks/browser-ops/SKILL.md`](playbooks/browser-ops/SKILL.md) — Chrome profiles, Safari bookmark migration, favicons, managed policies
- [`playbooks/cli-design/SKILL.md`](playbooks/cli-design/SKILL.md) — human-first, agent-friendly CLI UX (`clig.dev` rubric)
- [`playbooks/cloud-offload/SKILL.md`](playbooks/cloud-offload/SKILL.md) — vendor-cloud offload (`claude ultrareview`, `codex exec --cloud`, `agy --remote-agent`) with fail-closed repo allowlists
- [`playbooks/context-brief/SKILL.md`](playbooks/context-brief/SKILL.md) — read-only `/how`, `/teach`, `/why`, `/recall`, `/ketchup` catch-ups
- [`playbooks/gemini-billing-recovery/SKILL.md`](playbooks/gemini-billing-recovery/SKILL.md) — recover Gemini API / AI Studio HTTP 402 & Cloud Prepay issues
- [`playbooks/ios-native-craft/SKILL.md`](playbooks/ios-native-craft/SKILL.md) — native Swift/SwiftUI iOS & watchOS apps, Liquid Glass, Widgets, Watch, xcodegen
- [`playbooks/rules-of-power/SKILL.md`](playbooks/rules-of-power/SKILL.md) — 48 Laws strategic lens for external/social/negotiation comms

## Private `local/` overlay & updates

Gitignored in `.gitignore`: `/local`, `/.generated/`, `/.local-skill-links`, `/reports/`. Copy templates from [`local.example/`](local.example/) (see [`local.example/skills/README.md`](local.example/skills/README.md)) or symlink a private ops checkout, then run `~/.agents/sync.sh --apply`:

```sh
ln -s ~/Code/my-private-ops/agent-os-local ~/.agents/local && ~/.agents/sync.sh --apply
git -C ~/.agents pull --ff-only && ~/.agents/sync.sh --apply   # update any host
```

App-installed skills symlinked into `~/.agents/skills/<name>`: add `/skills/<name>` to `~/.agents/.git/info/exclude` (never tracked `.gitignore`) and run `~/.agents/sync.sh --apply`.
