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

**One set of rules, skills, safety guards, and repository gates for Codex, Antigravity (AGY/T3), and Claude Code.** The repo lives at `~/.agents`; every harness links to it, and personal overrides stay gitignored in `~/.agents/local/`.

## Quickstart

```sh
git clone https://github.com/Bulkhead-Studio/agent-os.git ~/.agents
~/.agents/sync.sh --apply    # link every installed harness, install git hooks, and verify
```

Requires `git` and Python 3.11+. On a host that already has a `~/.agents`, move it aside first.

Codex ignores new hooks until you trust them: run `codex`, open `/hooks`, trust the shared command guard, then verify with `~/.agents/sync.sh --check`.

## What `sync.sh` links

When `~/.agents/local/AGENTS.local.md` exists, `sync.sh --apply` generates `~/.agents/.generated/AGENTS.effective.md` (combining `AGENTS.md` + `local/AGENTS.local.md`) and points every harness to it; otherwise harnesses link directly to `~/.agents/AGENTS.md`.

| Harness / Layer | Target Path | Linked Source (`sync.sh --apply`) |
|---|---|---|
| **Codex CLI** | `~/.codex/AGENTS.md` | `~/.agents/AGENTS.md` (or `.generated/AGENTS.effective.md`) |
| **Codex CLI** | `~/.codex/hooks.json` · `~/.codex/rules/default.rules` | `~/.agents/hooks/codex-hooks.json` · `hooks/codex-default.rules` |
| **Codex CLI** | `~/.agents/skills/<local-name>` *(native skill dir)* | `~/.agents/local/skills/<local-name>` (auto-recorded in `.git/info/exclude`) |
| **Antigravity (AGY)** | `~/.gemini/config/AGENTS.md` · `~/.gemini/GEMINI.md` | `~/.agents/AGENTS.md` (or `.generated/AGENTS.effective.md`) |
| **Antigravity (AGY)** | `~/.gemini/config/skills/<name>` *(one-by-one)* | `~/.agents/skills/<name>` and `~/.agents/local/skills/<name>` |
| **Antigravity (AGY)** | `~/.gemini/config/hooks.json` | `~/.agents/hooks/agy-hooks.json` |
| **T3 Code AGY profiles** | `<profile>/GEMINI.md`, `config/{AGENTS.md,skills,hooks.json}` | Symlinked to `~/.gemini/*` (respects `config/skills.json`; clean text-gen profiles skip hooks) |
| **Claude Code** | `~/.claude/CLAUDE.md` | `~/.agents/AGENTS.md` (or `.generated/AGENTS.effective.md`) |
| **Claude Code** | `~/.claude/skills/<name>` *(one-by-one)* | `~/.agents/skills/<name>` and `~/.agents/local/skills/<name>` |
| **Claude Code** | `~/.claude/settings.json` *(merged, non-destructive)* | Merged from `~/.agents/hooks/claude-settings.json` via `scripts/wire-claude.py` |
| **Git hooks** | `git config --global init.templateDir` + `~/.agents/.git/hooks/` | `~/.agents/scripts/git-template` (`pre-commit` secret/PII + `pre-push`) |

## Repository map

| Path | Role |
|---|---|
| [`AGENTS.md`](AGENTS.md) | Shared always-loaded global rules (`<= 4,096 B`) |
| [`skills/`](skills/) | 14 core skills always indexed across harnesses (`<= 1,800` est. tokens) |
| [`playbooks/`](playbooks/) | 7 lower-frequency on-demand playbooks (out of the always-loaded skill index) |
| [`hooks/`](hooks/) | Deterministic PreToolUse command/resource guard (`guard-command.py`) & Stop syntax hook |
| [`sync.sh`](sync.sh) | Single installer (`--apply`) and verifier (`--check`, `--repo-only`, `--home-only`) |
| [`bin/aos`](bin/aos) | Repo contract tools: `doctor`, `gates sync`, `new`, `adopt` |
| [`local.example/`](local.example/) | Starter templates for gitignored personal overlays (`AGENTS.local.md`, `guard.json`, `skills/`) |
| [`DECISIONS.md`](DECISIONS.md) | Architectural rationale and rejected options (`<= 20,480 B`) |

### On-demand playbooks (`playbooks/`)

Load directly by file path when needed instead of paying always-loaded index tokens every turn:

- [`playbooks/agent-text-ablation/SKILL.md`](playbooks/agent-text-ablation/SKILL.md) — audit, TDD-test, and ablate agent docs/skills
- [`playbooks/apple-shortcuts/SKILL.md`](playbooks/apple-shortcuts/SKILL.md) — compose, sign, and validate `.shortcut` binary plists
- [`playbooks/browser-ops/SKILL.md`](playbooks/browser-ops/SKILL.md) — Chrome profiles, Safari bookmark migration, favicons, managed policies
- [`playbooks/cli-design/SKILL.md`](playbooks/cli-design/SKILL.md) — human-first, agent-friendly CLI UX (`clig.dev` rubric)
- [`playbooks/context-brief/SKILL.md`](playbooks/context-brief/SKILL.md) — read-only `/how`, `/teach`, `/why`, `/recall`, `/ketchup` catch-ups
- [`playbooks/gemini-billing-recovery/SKILL.md`](playbooks/gemini-billing-recovery/SKILL.md) — recover Gemini API / AI Studio HTTP 402 & Cloud Prepay issues
- [`playbooks/rules-of-power/SKILL.md`](playbooks/rules-of-power/SKILL.md) — 48 Laws strategic lens for external/social/negotiation comms

## Private overrides (`local/`) without drift

Keep `~/.agents` 100% public and clean (`git status` stays empty) by placing personal rules, host topology, org blocks, and private skills inside gitignored `~/.agents/local/`:

- **Gitignored paths in `.gitignore`:** `/local`, `/.generated/`, `/.local-skill-links`, `/reports/`.
- **Personal rules:** Copy [`local.example/AGENTS.local.md.example`](local.example/AGENTS.local.md.example) to `~/.agents/local/AGENTS.local.md`, edit, and run `~/.agents/sync.sh --apply`.
- **Guard & PII overrides:** Copy [`local.example/guard.local.json.example`](local.example/guard.local.json.example) to `~/.agents/local/guard.json` (`blocked_gh_orgs`, `blocked_path_patterns`, `container_heavy_scripts`, `local_heavy_scripts`, `offload_hosts`) and optionally [`local.example/pii.local.json.example`](local.example/pii.local.json.example) to `~/.agents/local/pii.json` for regional/private PII rules without editing tracked hooks or scripts.
- **Private skills:** Put skills under `~/.agents/local/skills/<name>/SKILL.md` (see [`local.example/skills/README.md`](local.example/skills/README.md)) and run `~/.agents/sync.sh --apply`. `sync.sh` links them into AGY, Claude, and Codex (`~/.agents/skills/<name>` excluded in `.git/info/exclude`) and prunes dead links automatically.
- **Sync `local/` via a private ops repo:** Symlink `~/.agents/local` directly to a directory in your existing private ops checkout:
  ```sh
  ln -s ~/Code/my-private-ops/agent-os-local ~/.agents/local
  ~/.agents/sync.sh --apply
  ```

## Maintain & update across machines

- **Change a shared rule:** edit `~/.agents/AGENTS.md` (run `~/.agents/sync.sh --apply` if `local/AGENTS.local.md` is active so `.generated/AGENTS.effective.md` regenerates).
- **Add or remove a skill:** edit `skills/<name>/SKILL.md` (core) or `local/skills/<name>/SKILL.md` (private), then run `~/.agents/sync.sh --apply`.
- **Update another machine:**
  ```sh
  git -C ~/.agents pull --ff-only && ~/.agents/sync.sh --apply
  ```
- **App-installed skills:** If an external app symlinks a skill into `~/.agents/skills/<name>`, add `/skills/<name>` to `~/.agents/.git/info/exclude` (not tracked `.gitignore`) and run `~/.agents/sync.sh --apply`.
- **Migrate from an older private `agent-os` checkout:**
  1. Copy any personal rules, private skills, and org/host guard overrides into your private ops repo (or `~/.agents-local-backup/`).
  2. Move the old checkout aside (`mv ~/.agents ~/.agents-private-old`), clone `https://github.com/Bulkhead-Studio/agent-os.git ~/.agents`, and place or symlink your private overlay at `~/.agents/local`.
  3. Run `~/.agents/sync.sh --apply && ~/.agents/sync.sh --check` on every host, confirm all harnesses and local skills resolve cleanly, then archive the old private GitHub repository.
