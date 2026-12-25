# Local Private Skills (`local/skills/`)

Place machine-local, personal, or private-ops skills under `~/.agents/local/skills/<name>/SKILL.md`, then run:

```sh
~/.agents/sync.sh --apply
```

## How `sync.sh` wires local skills

- **Antigravity & Claude Code:** Linked one-by-one from `~/.agents/local/skills/<name>` into `~/.gemini/config/skills/<name>` and `~/.claude/skills/<name>`.
- **Codex CLI:** Symlinked into `~/.agents/skills/<name>` (Codex reads `~/.agents/skills/` natively) and recorded in `.git/info/exclude` so `git status` in `~/.agents` stays clean without modifying tracked `.gitignore`.
- **Cleanup:** Deleting a skill from `local/skills/` and re-running `sync.sh --apply` prunes its dead symlinks and `.git/info/exclude` entry automatically.

## Linking from a private ops repository

To sync private rules, guard config, and skills across machines via your own private Git repo:

```sh
ln -s ~/Code/my-private-ops/agent-os-local ~/.agents/local
~/.agents/sync.sh --apply
```

Each local skill folder must use a unique name (never colliding with a tracked core skill in [`skills/`](../../skills/)). For guard overrides, copy [`guard.local.json.example`](../guard.local.json.example) to `~/.agents/local/guard.json`.
