#!/usr/bin/env bash
# Single source of truth for wiring and verifying ~/.agents across Codex, Antigravity (AGY/T3), and Claude Code.
# Supports optional gitignored ~/.agents/local/ private overlay (AGENTS.local.md, skills/*, guard.json).
# Portable across macOS and Linux; lossless (backs up any non-symlinked targets before replacing).
set -euo pipefail

AGENTS_DIR="$(cd "$(dirname "$0")" && pwd -P)"
AGENTS_HOME="$HOME/.agents"
MODE="check"
REPO_ONLY=0
HOME_ONLY=0
BACKUP_DIR=""

usage() {
    cat <<'EOF'
Usage: ~/.agents/sync.sh [--check | --apply] [--repo-only | --home-only] [-h|--help]

  --check      (default) Verify symlinks, local overlay parity, zero duplicates, docs/privacy/PII/secret gates,
               script/JSON syntax, guard self-tests, and Codex execpolicy without modifying anything.
  --apply      Idempotently wire symlinks for all detected drivers (Codex, AGY, T3 AGY, Claude)
               on macOS or Linux, materialize .generated/AGENTS.effective.md when local/AGENTS.local.md
               exists, sync local/skills/* (recording Codex links in .git/info/exclude), back up any
               replaced real files/dirs, then run --check.
  --repo-only  Run repository-local invariant checks & self-tests only (skip live $HOME symlink checks).
  --home-only  Check only the live $HOME links, hooks and settings (skip repository checks).
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --check) MODE="check"; shift ;;
        --apply) MODE="apply"; shift ;;
        --repo-only) REPO_ONLY=1; shift ;;
        --home-only) HOME_ONLY=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "sync.sh: unknown argument '$1' (try --help)" >&2; exit 2 ;;
    esac
done
if [ "$REPO_ONLY" -eq 1 ] && [ "$HOME_ONLY" -eq 1 ]; then
    echo "sync.sh: --repo-only and --home-only exclude each other" >&2
    exit 2
fi

backup_if_real() {
    local target="$1"
    if [ -e "$target" ] && [ ! -L "$target" ]; then
        if [ -z "$BACKUP_DIR" ]; then
            BACKUP_DIR="$HOME/.agents-backup-$(date +%Y%m%d-%H%M%S)"
            mkdir -p "$BACKUP_DIR"
            echo "sync.sh: backing up replaced files to $BACKUP_DIR"
        fi
        local rel="${target#"$HOME"/}"
        local dest="$BACKUP_DIR/$rel"
        mkdir -p "$(dirname "$dest")"
        mv "$target" "$dest"
    fi
}

link_clean() {
    local src="$1"
    local dst="$2"
    mkdir -p "$(dirname "$dst")"
    backup_if_real "$dst"
    ln -sfn "$src" "$dst"
}

discover_t3_agy_roots() {
    local roots=()
    if [ -d "$HOME/.t3/userdata/providers/antigravity" ]; then
        roots+=("$HOME/.t3/userdata/providers/antigravity")
    fi
    if [ -d "$HOME/Library/Application Support" ]; then
        local d
        for d in "$HOME/Library/Application Support"/*/userdata/providers/antigravity; do
            [ -d "$d" ] && roots+=("$d")
        done
    fi
    printf '%s\n' "${roots[@]+"${roots[@]}"}"
}

is_clean_t3_agy_profile() {
    local prof="$1"
    [ -e "$prof/.no-hooks" ] && return 0
    local settings_json
    settings_json="$(dirname "$(dirname "$(dirname "$prof")")")/settings.json"
    [ -f "$settings_json" ] || return 1
    python3 - "$prof" "$settings_json" <<'PY'
import hashlib, json, sys
from pathlib import Path

prof_name = Path(sys.argv[1]).name
try:
    data = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
except Exception:
    sys.exit(1)

for key in (
    "textGenerationModelSelection",
    "sourceControlWriterModelSelection",
    "speechPostProcessingModelSelection",
):
    sel = data.get(key)
    if isinstance(sel, dict):
        iid = sel.get("instanceId")
        if isinstance(iid, str) and iid and iid != "antigravity":
            if hashlib.sha256(iid.encode("utf-8")).hexdigest() == prof_name:
                sys.exit(0)
sys.exit(1)
PY
}

t3_agy_skills_json_valid() {
    local skills_json="$1/config/skills.json"
    [ -f "$skills_json" ] || return 1
    python3 - "$skills_json" "$HOME/.gemini/config/skills" <<'PY'
import json, sys
from pathlib import Path

skills_json = Path(sys.argv[1])
expected = Path(sys.argv[2]).resolve()
try:
    data = json.loads(skills_json.read_text(encoding="utf-8"))
except Exception:
    sys.exit(1)
entries = data.get("entries") if isinstance(data, dict) else None
if not isinstance(entries, list):
    sys.exit(1)
for entry in entries:
    if not isinstance(entry, dict) or entry.get("enabled") is False:
        continue
    raw = entry.get("path")
    if not isinstance(raw, str) or not raw.strip():
        continue
    try:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = skills_json.parent / p
        if p.resolve() == expected:
            sys.exit(0)
    except Exception:
        continue
sys.exit(1)
PY
}

# Materialize .generated/AGENTS.effective.md if local/AGENTS.local.md exists,
# and sync local/skills/* into ~/.agents/skills/* for Codex (recording them in .git/info/exclude).
prepare_local_overlay() {
    AGENTS_HOME="$AGENTS_HOME" AGENTS_DIR="$AGENTS_DIR" python3 - <<'PY'
from __future__ import annotations
import os, subprocess, sys
from pathlib import Path

agents_home = Path(os.environ["AGENTS_HOME"])
agents_dir = Path(os.environ["AGENTS_DIR"])

# 1. Generate or clean .generated/AGENTS.effective.md
base_agents = agents_home / "AGENTS.md"
local_agents = agents_home / "local" / "AGENTS.local.md"
effective_agents = agents_home / ".generated" / "AGENTS.effective.md"

if local_agents.is_file():
    effective_agents.parent.mkdir(parents=True, exist_ok=True)
    base_txt = base_agents.read_text(encoding="utf-8")
    local_txt = local_agents.read_text(encoding="utf-8")
    combined = base_txt.rstrip("\n") + "\n\n" + local_txt.lstrip("\n")
    if not combined.endswith("\n"):
        combined += "\n"
    if not effective_agents.is_file() or effective_agents.read_text(encoding="utf-8") != combined:
        tmp = effective_agents.with_name(f".{effective_agents.name}.{os.getpid()}.tmp")
        tmp.write_text(combined, encoding="utf-8")
        os.replace(tmp, effective_agents)
else:
    if effective_agents.exists() or effective_agents.is_symlink():
        effective_agents.unlink()

# 2. Sync local/skills/* -> ~/.agents/skills/<name> for Codex native discovery
skills_dir = agents_home / "skills"
local_skills_dir = agents_home / "local" / "skills"
manifest_path = agents_home / ".local-skill-links"
local_prefix = str(local_skills_dir) + "/"

def is_local_skill_symlink(entry: Path) -> bool:
    if not entry.is_symlink():
        return False
    target = os.readlink(entry)
    return target.startswith(local_prefix) or target.startswith("../local/skills/")

prev_managed: set[str] = set()
if manifest_path.is_file():
    prev_managed.update(
        ln.strip() for ln in manifest_path.read_text(encoding="utf-8").splitlines() if ln.strip()
    )
if skills_dir.is_dir():
    for entry in skills_dir.iterdir():
        if is_local_skill_symlink(entry):
            prev_managed.add(entry.name)

active_local: list[str] = []
if local_skills_dir.is_dir():
    for entry in sorted(local_skills_dir.iterdir(), key=lambda p: p.name):
        if (entry / "SKILL.md").is_file():
            active_local.append(entry.name)

# Refuse to shadow a real tracked core skill directory
for name in active_local:
    dst = skills_dir / name
    if dst.exists() and not dst.is_symlink():
        print(
            f"sync.sh: error: local/skills/{name} collides with tracked core skill skills/{name} -> rename the local skill",
            file=sys.stderr,
        )
        sys.exit(1)

# Clean dead/removed local skill links in ~/.agents/skills/
active_set = set(active_local)
for old_name in sorted(prev_managed - active_set):
    old_link = skills_dir / old_name
    local_src = local_skills_dir / old_name
    # Preserve dangling link only if local/skills/<name> itself is an existing symlink (e.g., unplugged volume).
    if is_local_skill_symlink(old_link) and not local_src.is_symlink():
        print(f"sync.sh: removing dead local skill link {old_link}", file=sys.stderr)
        old_link.unlink()

# Create/refresh symlinks for active local skills (relative so moving/linking ~/.agents never breaks Codex discovery)
for name in active_local:
    rel_target = f"../local/skills/{name}"
    dst = skills_dir / name
    if dst.is_symlink():
        if os.readlink(dst) == rel_target:
            continue
        dst.unlink()
    os.symlink(rel_target, str(dst))

# Keep track of any preserved unplugged local links too
kept_local = sorted(
    name for name in (active_set | prev_managed)
    if (skills_dir / name).is_symlink() and is_local_skill_symlink(skills_dir / name)
)

if kept_local:
    manifest_path.write_text("\n".join(kept_local) + "\n", encoding="utf-8")
elif manifest_path.exists():
    manifest_path.unlink()

# 3. Record Codex local skill symlinks in .git/info/exclude so `git status` stays 100% clean
git_res = subprocess.run(
    ["git", "-C", str(agents_dir), "rev-parse", "--path-format=absolute", "--git-common-dir"],
    capture_output=True,
    text=True,
    check=False,
)
if git_res.returncode == 0 and git_res.stdout.strip():
    exclude_path = Path(git_res.stdout.strip()) / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    start_marker = "# >>> agent-os local skills (managed by sync.sh) >>>"
    end_marker = "# <<< agent-os local skills <<<"
    existing_lines = exclude_path.read_text(encoding="utf-8").splitlines() if exclude_path.is_file() else []
    cleaned_lines: list[str] = []
    in_block = False
    for line in existing_lines:
        if line == start_marker:
            in_block = True
            continue
        if line == end_marker:
            in_block = False
            continue
        if not in_block:
            cleaned_lines.append(line)
    while cleaned_lines and not cleaned_lines[-1].strip():
        cleaned_lines.pop()
    if kept_local:
        if cleaned_lines:
            cleaned_lines.append("")
        cleaned_lines.append(start_marker)
        for name in kept_local:
            cleaned_lines.append(f"/skills/{name}")
        cleaned_lines.append(end_marker)
    new_text = ("\n".join(cleaned_lines) + "\n") if cleaned_lines else ""
    if not exclude_path.is_file() or exclude_path.read_text(encoding="utf-8") != new_text:
        exclude_path.write_text(new_text, encoding="utf-8")
PY
}

# WHY: Harnesses and apps keep their own skills in these directories, so link skills one by one
# from both core skills/ and optional local/skills/.
link_skills() {
    local dst="$1" entry name target
    # A whole-directory link (older layout) would make every write below land in that checkout.
    if [ -L "$dst" ]; then
        echo "sync.sh: replacing link $dst -> $(readlink "$dst")" >&2
        rm -f "$dst"
    fi
    mkdir -p "$dst"
    for entry in "$dst"/*; do
        [ -L "$entry" ] || continue
        name="$(basename "$entry")"
        if [ ! -e "$entry" ]; then
            target="$(readlink "$entry")"
            case "$target" in
                "$AGENTS_HOME/skills/"*)
                    # Keep links whose shared skill still exists as a symlink (e.g. on an unplugged disk).
                    if [ ! -L "$AGENTS_HOME/skills/$name" ]; then
                        echo "sync.sh: removing dead skill link $entry" >&2
                        rm -f "$entry"
                    fi
                    ;;
                "$AGENTS_HOME/local/skills/"*)
                    if [ ! -L "$AGENTS_HOME/local/skills/$name" ]; then
                        echo "sync.sh: removing dead local skill link $entry" >&2
                        rm -f "$entry"
                    fi
                    ;;
            esac
        fi
    done
    # 1. Link core skills (skip local-overlay symlinks in skills/, linked directly from local/skills/ below)
    for entry in "$AGENTS_HOME"/skills/*; do
        [ -e "$entry" ] || continue
        if [ -L "$entry" ]; then
            case "$(readlink "$entry")" in
                "$AGENTS_HOME/local/skills/"*|../local/skills/*) continue ;;
            esac
        fi
        name="$(basename "$entry")"
        if [ -f "$entry/SKILL.md" ] && [ ! "$entry" -ef "$dst/$name" ]; then
            link_clean "$entry" "$dst/$name"
        fi
    done
    # 2. Link local overlay skills from ~/.agents/local/skills/*
    if [ -d "$AGENTS_HOME/local/skills" ]; then
        for entry in "$AGENTS_HOME"/local/skills/*; do
            [ -e "$entry" ] || continue
            name="$(basename "$entry")"
            if [ -f "$entry/SKILL.md" ] && [ ! "$entry" -ef "$dst/$name" ]; then
                link_clean "$entry" "$dst/$name"
            fi
        done
    fi
}

apply_links() {
    prepare_local_overlay

    local effective_agents="$AGENTS_HOME/AGENTS.md"
    if [ -f "$AGENTS_HOME/local/AGENTS.local.md" ]; then
        effective_agents="$AGENTS_HOME/.generated/AGENTS.effective.md"
    fi

    local wired_summary=""

    # Codex CLI (reads ~/.agents/skills natively; local skills symlinked there & git-excluded above)
    if [ -d "$HOME/.codex" ]; then
        link_clean "$effective_agents" "$HOME/.codex/AGENTS.md"
        link_clean "$AGENTS_HOME/hooks/codex-hooks.json" "$HOME/.codex/hooks.json"
        link_clean "$AGENTS_HOME/hooks/codex-default.rules" "$HOME/.codex/rules/default.rules"
        wired_summary="${wired_summary:+${wired_summary}, }codex"
    fi

    # Antigravity (AGY) — also ensure ~/.gemini/config exists when T3 AGY profiles are present
    local t3_roots_raw
    t3_roots_raw="$(discover_t3_agy_roots)"
    if [ -d "$HOME/.gemini" ] || [ -n "$t3_roots_raw" ]; then
        mkdir -p "$HOME/.gemini/config"
        link_clean "$effective_agents" "$HOME/.gemini/config/AGENTS.md"
        link_clean "$HOME/.gemini/config/AGENTS.md" "$HOME/.gemini/GEMINI.md"
        link_skills "$HOME/.gemini/config/skills"
        link_clean "$AGENTS_HOME/hooks/agy-hooks.json" "$HOME/.gemini/config/hooks.json"
        wired_summary="${wired_summary:+${wired_summary}, }agy"
    fi

    # T3 Code Antigravity provider profiles (Linux ~/.t3 + macOS ~/Library/Application Support/*)
    local root prof t3_wired=0
    while IFS= read -r root; do
        [ -n "$root" ] || continue
        for prof in "$root"/*; do
            [ -d "$prof/config" ] || continue
            if is_clean_t3_agy_profile "$prof"; then
                if [ -L "$prof/config/hooks.json" ]; then
                    rm -f "$prof/config/hooks.json"
                fi
                continue
            fi
            link_clean "$HOME/.gemini/GEMINI.md" "$prof/GEMINI.md"
            link_clean "$HOME/.gemini/config/AGENTS.md" "$prof/config/AGENTS.md"
            if t3_agy_skills_json_valid "$prof"; then
                # T3 Code >=0.1.17 registers ~/.gemini/config/skills via config/skills.json and unlinks config/skills.
                if [ -L "$prof/config/skills" ] && [ "$prof/config/skills" -ef "$HOME/.gemini/config/skills" ]; then
                    rm -f "$prof/config/skills"
                fi
            else
                link_clean "$HOME/.gemini/config/skills" "$prof/config/skills"
            fi
            link_clean "$HOME/.gemini/config/hooks.json" "$prof/config/hooks.json"
            t3_wired=1
        done
    done <<< "$t3_roots_raw"
    if [ "$t3_wired" -eq 1 ]; then
        wired_summary="${wired_summary:+${wired_summary}, }t3-agy"
    fi

    # Claude Code (hooks live inside its own settings.json, so they are merged)
    if [ -d "$HOME/.claude" ]; then
        link_clean "$effective_agents" "$HOME/.claude/CLAUDE.md"
        link_skills "$HOME/.claude/skills"
        python3 "$AGENTS_DIR/scripts/wire-claude.py" --apply
        wired_summary="${wired_summary:+${wired_summary}, }claude"
    fi

    # Every new `git init`/`clone` gets the secret and PII hooks.
    if command -v git >/dev/null 2>&1; then
        git config --global init.templateDir "$AGENTS_HOME/scripts/git-template"
        # This checkout was cloned before the template was set.
        "$AGENTS_DIR/scripts/install-git-hooks.sh" "$AGENTS_DIR" >/dev/null
    fi

    if [ -n "$wired_summary" ]; then
        echo "sync.sh: wired harnesses: $wired_summary"
    else
        echo "sync.sh: no harness config dirs detected yet (~/.codex, ~/.gemini, ~/.claude) — re-run --apply after installing a harness"
    fi

    if [ -n "$BACKUP_DIR" ] && [ ! -f "$AGENTS_HOME/local/AGENTS.local.md" ]; then
        echo "sync.sh: migrate any personal rules from $BACKUP_DIR into ~/.agents/local/AGENTS.local.md and re-run ~/.agents/sync.sh --apply"
    fi
}

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "sync.sh: needs python3 3.11 or newer (tomllib)" >&2
    exit 1
fi

if [ "$MODE" = "apply" ]; then
    if [ "$REPO_ONLY" -eq 1 ]; then
        echo "sync.sh: --apply cannot be combined with --repo-only" >&2
        exit 2
    fi
    # INVARIANT: every link points at ~/.agents, so this checkout must be what ~/.agents resolves to.
    if [ ! "$AGENTS_HOME" -ef "$AGENTS_DIR" ]; then
        echo "sync.sh: $AGENTS_HOME is not this checkout; clone agent-os to ~/.agents (move any existing one aside first)" >&2
        exit 1
    fi
    apply_links
fi

# 1. Repository-local invariants: syntax, docs, privacy, PII, secrets, hook targets, execpolicy & self-tests
INVARIANT_ARGS=(--root "$AGENTS_DIR")
if [ "${AGENT_OS_SKIP_SELF_TEST:-0}" != "1" ]; then
    INVARIANT_ARGS+=(--self-test)
fi
if [ "$HOME_ONLY" -eq 0 ]; then
    python3 "$AGENTS_DIR/scripts/check-invariants.py" "${INVARIANT_ARGS[@]}"
fi

if [ "$REPO_ONLY" -eq 1 ]; then
    exit 0
fi

# 2. Live $HOME driver symlink, local overlay & zero-duplication audit
AGENTS_DIR="$AGENTS_DIR" AGENTS_HOME="$AGENTS_HOME" python3 - <<'PY'
from __future__ import annotations
import glob, hashlib, json, os, subprocess, sys
from pathlib import Path

home = Path.home()
agents = Path(os.environ["AGENTS_DIR"]).resolve()
agents_home = Path(os.environ["AGENTS_HOME"])
errors: list[str] = []

def check_resolves(link: Path, expected: Path) -> None:
    if not link.exists():
        errors.append(f"missing: {link} (run ~/.agents/sync.sh --apply)")
        return
    if link.resolve() != expected.resolve():
        errors.append(f"drift: {link} -> {link.resolve()} (expected {expected.resolve()})")

# Resolve expected AGENTS.md target (plain OSS vs local/AGENTS.local.md overlay)
local_agents = agents / "local" / "AGENTS.local.md"
effective_agents = agents / ".generated" / "AGENTS.effective.md"
if local_agents.is_file():
    expected_agents = effective_agents
    base_txt = (agents / "AGENTS.md").read_text(encoding="utf-8")
    local_txt = local_agents.read_text(encoding="utf-8")
    wanted_txt = base_txt.rstrip("\n") + "\n\n" + local_txt.lstrip("\n")
    if not wanted_txt.endswith("\n"):
        wanted_txt += "\n"
    if not effective_agents.is_file():
        errors.append(f"missing: {effective_agents} (run ~/.agents/sync.sh --apply)")
    elif effective_agents.read_text(encoding="utf-8") != wanted_txt:
        errors.append(f"stale: {effective_agents} out of date with AGENTS.md + local/AGENTS.local.md (run ~/.agents/sync.sh --apply)")
else:
    expected_agents = agents / "AGENTS.md"
    if effective_agents.exists() or effective_agents.is_symlink():
        errors.append(f"stale: {effective_agents} exists without local/AGENTS.local.md (run ~/.agents/sync.sh --apply)")

# Build expected skill map across core skills/ + optional local/skills/
skills_root = agents / "skills"
local_skills_root = agents / "local" / "skills"
local_home_prefix = str(agents_home / "local" / "skills") + "/"
local_real_prefix = str(local_skills_root) + "/"

def is_local_skill_link(entry: Path) -> bool:
    if not entry.is_symlink():
        return False
    raw = os.readlink(entry)
    return raw.startswith(local_home_prefix) or raw.startswith(local_real_prefix) or raw.startswith("../local/skills/")

expected_skills: dict[str, Path] = {}
if skills_root.is_dir():
    for entry in sorted(skills_root.iterdir(), key=lambda p: p.name):
        if is_local_skill_link(entry):
            if not entry.exists():
                local_src = local_skills_root / entry.name
                if not local_src.is_symlink():
                    errors.append(f"dead local skill link: {entry} (run ~/.agents/sync.sh --apply)")
            continue
        if (entry / "SKILL.md").is_file():
            expected_skills[entry.name] = entry.resolve()

git_common_res = subprocess.run(
    ["git", "-C", str(agents), "rev-parse", "--path-format=absolute", "--git-common-dir"],
    capture_output=True, text=True, check=False,
)
exclude_entries: set[str] = set()
if git_common_res.returncode == 0 and git_common_res.stdout.strip():
    excl_file = Path(git_common_res.stdout.strip()) / "info" / "exclude"
    if excl_file.is_file():
        exclude_entries = {ln.strip() for ln in excl_file.read_text(encoding="utf-8").splitlines() if ln.strip()}

if local_skills_root.is_dir():
    for entry in sorted(local_skills_root.iterdir(), key=lambda p: p.name):
        if not (entry / "SKILL.md").is_file():
            continue
        name = entry.name
        if name in expected_skills:
            errors.append(f"collision: local/skills/{name} collides with core skill skills/{name}")
            continue
        expected_skills[name] = entry.resolve()
        # Codex reads ~/.agents/skills/ natively -> verify symlink + .git/info/exclude entry
        codex_link = skills_root / name
        if not codex_link.exists():
            errors.append(f"missing Codex local skill link: {codex_link} -> {entry} (run ~/.agents/sync.sh --apply)")
        elif codex_link.resolve() != entry.resolve():
            errors.append(f"drift: {codex_link} -> {codex_link.resolve()} (expected {entry.resolve()})")
        if f"/skills/{name}" not in exclude_entries:
            errors.append(f"missing .git/info/exclude entry '/skills/{name}' (run ~/.agents/sync.sh --apply)")

def check_skills_dir(target: Path, skill_map: dict[str, Path]) -> None:
    if not target.exists():
        errors.append(f"missing: {target} (run ~/.agents/sync.sh --apply)")
        return
    if target.resolve() == skills_root.resolve():
        errors.append(f"drift: {target} links the whole skills directory (run ~/.agents/sync.sh --apply)")
        return
    if not target.is_dir():
        errors.append(f"drift: {target} is not a directory")
        return
    # Allow merged host-local skill dirs (e.g. app-installed skills) if every canonical Agent OS skill resolves cleanly
    for name, expected_target in sorted(skill_map.items()):
        entry = target / name
        if not entry.exists():
            errors.append(f"missing skill link: {entry} (expected -> {expected_target})")
        elif entry.resolve() != expected_target:
            errors.append(f"drift: {entry} -> {entry.resolve()} (expected {expected_target})")

def check_hooks_file(target: Path, expected_file: Path, required_substrings: tuple[str, ...]) -> None:
    if not target.exists():
        errors.append(f"missing: {target} (run ~/.agents/sync.sh --apply)")
        return
    if target.resolve() == expected_file.resolve():
        return
    # Allow merged host-local hooks (e.g. distro/editor hooks) if valid JSON and every required Agent OS hook command is present
    try:
        raw = target.read_text(encoding="utf-8")
        json.loads(raw)
    except Exception as exc:
        errors.append(f"invalid JSON in {target}: {exc}")
        return
    missing_cmds = [cmd for cmd in required_substrings if cmd not in raw]
    if missing_cmds:
        errors.append(f"drift: {target} missing required hook(s): {', '.join(missing_cmds)} (expected {expected_file.resolve()})")

# Check installed drivers
if (home / ".codex").is_dir():
    check_resolves(home / ".codex/AGENTS.md", expected_agents)
    check_hooks_file(
        home / ".codex/hooks.json",
        agents / "hooks/codex-hooks.json",
        ("guard-command.py --driver codex",),
    )
    check_resolves(home / ".codex/rules/default.rules", agents / "hooks/codex-default.rules")

gemini_skills = home / ".gemini/config/skills"
gemini_skills_checked = False
if (home / ".gemini").is_dir():
    check_resolves(home / ".gemini/config/AGENTS.md", expected_agents)
    check_resolves(home / ".gemini/GEMINI.md", expected_agents)
    check_skills_dir(gemini_skills, expected_skills)
    gemini_skills_checked = True
    check_hooks_file(
        home / ".gemini/config/hooks.json",
        agents / "hooks/agy-hooks.json",
        ("guard-command.py --driver agy", "stop-verify.py"),
    )
    if (home / ".gemini/config/skills.json").exists():
        errors.append("duplicate risk: ~/.gemini/config/skills.json exists alongside symlinked skills/")

def t3_skills_json_references(skills_json: Path, expected_dir: Path) -> bool:
    if not skills_json.is_file():
        return False
    try:
        data = json.loads(skills_json.read_text(encoding="utf-8"))
    except Exception:
        return False
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return False
    expected_resolved = expected_dir.resolve()
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("enabled") is False:
            continue
        raw = entry.get("path")
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            p = Path(raw).expanduser()
            if not p.is_absolute():
                p = skills_json.parent / p
            if p.resolve() == expected_resolved:
                return True
        except Exception:
            continue
    return False

def is_clean_t3_agy_profile(prof: Path) -> bool:
    if (prof / ".no-hooks").exists():
        return True
    settings_json = prof.parent.parent.parent / "settings.json"
    if not settings_json.is_file():
        return False
    try:
        data = json.loads(settings_json.read_text(encoding="utf-8"))
    except Exception:
        return False
    for key in (
        "textGenerationModelSelection",
        "sourceControlWriterModelSelection",
        "speechPostProcessingModelSelection",
    ):
        sel = data.get(key)
        if isinstance(sel, dict):
            iid = sel.get("instanceId")
            if isinstance(iid, str) and iid and iid != "antigravity":
                if hashlib.sha256(iid.encode("utf-8")).hexdigest() == prof.name:
                    return True
    return False

t3_roots = [home / ".t3/userdata/providers/antigravity"]
for p in glob.glob(str(home / "Library/Application Support/*/userdata/providers/antigravity")):
    t3_roots.append(Path(p))
for t3_agy in t3_roots:
    if not t3_agy.is_dir():
        continue
    for prof in sorted(t3_agy.iterdir()):
        if not (prof / "config").is_dir():
            continue
        if is_clean_t3_agy_profile(prof):
            hooks_cfg = prof / "config/hooks.json"
            if hooks_cfg.exists() or hooks_cfg.is_symlink():
                errors.append(
                    f"clean profile has hooks.json (blocks T3 text generation): {hooks_cfg} "
                    "(remove it or run ~/.agents/sync.sh --apply)"
                )
            mcp_cfg = prof / "config/mcp_config.json"
            if mcp_cfg.exists() or mcp_cfg.is_symlink():
                try:
                    raw = mcp_cfg.read_text(encoding="utf-8").strip()
                    if raw:
                        parsed = json.loads(raw)
                        servers = parsed.get("mcpServers", parsed) if isinstance(parsed, dict) else None
                        if not isinstance(servers, dict) or len(servers) > 0:
                            errors.append(
                                f"clean profile has non-empty mcp_config.json (blocks T3 text generation): {mcp_cfg}"
                            )
                except Exception as exc:
                    errors.append(f"clean profile has unreadable mcp_config.json: {mcp_cfg} ({exc})")
            continue
        check_resolves(prof / "GEMINI.md", expected_agents)
        check_resolves(prof / "config/AGENTS.md", expected_agents)
        prof_skills = prof / "config/skills"
        prof_skills_json = prof / "config/skills.json"
        if t3_skills_json_references(prof_skills_json, gemini_skills):
            if not gemini_skills_checked:
                check_skills_dir(gemini_skills, expected_skills)
                gemini_skills_checked = True
            try:
                if prof_skills.is_symlink() and prof_skills.resolve() == gemini_skills.resolve():
                    errors.append(
                        f"duplicate risk: {prof_skills} duplicates {prof_skills_json} "
                        "(run ~/.agents/sync.sh --apply)"
                    )
            except OSError:
                pass
        else:
            check_skills_dir(prof_skills, expected_skills)
        check_hooks_file(
            prof / "config/hooks.json",
            agents / "hooks/agy-hooks.json",
            ("guard-command.py --driver agy", "stop-verify.py"),
        )

if (home / ".claude").is_dir():
    check_resolves(home / ".claude/CLAUDE.md", expected_agents)
    check_skills_dir(home / ".claude/skills", expected_skills)
    wired = subprocess.run(
        [sys.executable, str(agents / "scripts/wire-claude.py"), "--check"],
        capture_output=True, text=True, check=False,
    )
    if wired.returncode != 0:
        errors.extend(wired.stderr.strip().splitlines() or ["wire-claude.py --check failed"])

check_resolves(home / ".agents", agents)

# T3 Code project icon standard (active only when local T3 statev2.sqlite exists)
sys.path.insert(0, str(agents))
from aoslib.probes import check_all_t3_project_icons, codex_guard_hook

if (home / ".codex").is_dir():
    guard = codex_guard_hook(home)
    if guard is not None and (guard["trustStatus"] not in ("trusted", "managed") or not guard.get("enabled", True)):
        errors.append(f"Codex ignores the command guard ({guard['trustStatus']}): run `codex`, open /hooks and trust it")

t3_icon_res = check_all_t3_project_icons(home=home)
if t3_icon_res is not None and t3_icon_res[0] == "fail":
    errors.append(t3_icon_res[1])

tpl = subprocess.run(
    ["git", "config", "--global", "--get", "init.templateDir"],
    capture_output=True, text=True, check=False,
)
expected_tpl = (agents / "scripts/git-template").resolve()
if tpl.returncode != 0 or not tpl.stdout.strip():
    errors.append("missing git global init.templateDir (run ~/.agents/sync.sh --apply)")
elif Path(tpl.stdout.strip()).expanduser().resolve() != expected_tpl:
    errors.append(f"drift: git init.templateDir -> {tpl.stdout.strip()} (expected {expected_tpl})")

for name in ("pre-commit", "pre-push"):
    if git_common_res.returncode != 0 or not os.access(Path(git_common_res.stdout.strip()) / "hooks" / name, os.X_OK):
        errors.append(f"missing {name} hook in {agents} (run ~/.agents/sync.sh --apply)")

if errors:
    for e in errors:
        print(f"sync.sh: error: {e}", file=sys.stderr)
    sys.exit(1)

print("sync.sh: home links, hooks & settings OK")
PY
