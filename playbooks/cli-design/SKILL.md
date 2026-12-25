---
name: cli-design
description: "Human-first, script- and agent-friendly CLI UX specification (clig.dev rubric): command trees, stdout/stderr separation, --json/--plain output, TTY and --no-input discipline, dry-run/force safety, exit codes, config precedence, and zero-secret flags. Use when designing, building, or auditing any CLI tool."
---

# CLI Design Rubric (Human-First, Agent-Friendly)

Design CLI interfaces that are effortless for humans in a terminal and deterministic for scripts and coding agents (`clig.dev` conventions).

## 1. Fast Clarify (Proceed with Defaults If Unspecified)
Lock only the minimum choices before coding:
- Command name + one-sentence purpose; primary audience (humans, scripts/agents, or both).
- Inputs (positional args vs stdin; files vs URLs) and state-mutating vs read-only subcommands.
- Output modes (human text, `--json`, `--plain`) and interactivity (`--no-input` / `--yes`).
- Config precedence and platform/runtime target (single binary vs runtime).

## 2. Non-Negotiable CLI Conventions
- **Help & version:** `-h` / `--help` always prints usage + examples and ignores other args; `--version` prints cleanly to `stdout`.
- **Stream separation:** Primary machine/user data goes strictly to `stdout`; progress, warnings, prompts, and errors go strictly to `stderr`.
- **Machine-readable output:** Provide `--json` for structured consumers (stable schema, no stray logs on `stdout`) and consider `--plain` for clean line-oriented piping (`awk`/`xargs`).
- **TTY & non-interactive safety:** Prompt *only* when `stdin` is a TTY; support `--no-input` to fail fast instead of hanging in CI or agent shells.
- **Destructive ops:** Require interactive confirmation on a TTY, and explicit `--force` (or `--confirm=<target>`) in non-interactive mode; offer `--dry-run` whenever side effects are non-trivial.
- **No secrets in flags:** Never pass API keys, tokens, or passwords via CLI flags (visible in `ps`/shell history)—accept stdin, `0600` files, env vars, or Keychain/secret-manager helpers.
- **Color & signals:** Respect `NO_COLOR`, `TERM=dumb`, non-TTY `stdout`, and `--no-color`. Handle `Ctrl-C` (`SIGINT`) cleanly: exit fast with bounded cleanup and crash-only/idempotent state.
- **Config precedence (strict order):** CLI flags > environment variables > repo-local config > user config (`$XDG_CONFIG_HOME` / `~/.config/<tool>`) > system defaults.
- **Actionable errors & exit codes:** Emit concise error + remediation on `stderr` with distinct non-zero exit codes (`1` runtime failure, `2` invalid usage/arguments).

## 3. Spec Deliverable (Before Implementation)
For non-trivial CLIs, sketch a compact contract covering:
1. Command tree + `USAGE` synopsis and subcommand idempotency/state-change table.
2. Args/flags table (type, default, required/optional, short/long).
3. `stdout`/`stderr` + `--json` schema + exit-code map.
4. Safety (`--dry-run`, `--force`, `--no-input`), config precedence, shell completions, and 5–8 concrete copy-paste examples (including piped/stdin flows).
