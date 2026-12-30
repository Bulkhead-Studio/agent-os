# Agent OS — Repo Instructions (`AGENTS.md`)

This repository is an **agent-first collection of skills and best practices**, not a global control plane to install into `~/.agents`. Code/scripts and the Markdown skills in `skills/` and `playbooks/` are the source of truth. `CLAUDE.md` loads this file via `@AGENTS.md`.

## Commands

```sh
python3 scripts/check-repo.py                                  # frontmatter, links, zero v1 control-plane coupling, privacy
./skills/repo-knowledge-stack/scripts/check-private.sh --self-test
```

## Working Rules

- **Methodology (BPINP):** Follow BPINP (Best Part Is No Part) — keep skills and guidance clean, minimal, and grounded in SOTA research and real project lessons rather than generic prompt padding.
- **Git:** Work directly on `main` with linear commits (no feature branches, worktrees, or PRs); run the fast gate before pushing.
- **No global control plane:** Do not reintroduce global `sync.sh` installers, global shell hooks, or cross-repo contract runners here. Skills are written to be cherry-picked into a repository's `.agents/skills/` or loaded on demand.
- **Strict OSS boundary:** Keep all files 100% free of personal hostnames, private LAN IPs, personal fleet topology, or secrets (`192.0.2.x` / `*.example` only).
- **One home per skill:** Every `skills/<name>/SKILL.md` and `playbooks/<name>/SKILL.md` must carry valid YAML `name`/`description` frontmatter and be indexed in `README.md`.
- **Decisions:** Record consequential scope changes and rejected options in [DECISIONS.md](DECISIONS.md).
