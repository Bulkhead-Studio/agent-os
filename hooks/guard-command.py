#!/usr/bin/env python3
"""Shared PreToolUse command safety guard for Antigravity (AGY), Codex CLI and Claude Code.

Enforces deterministic guardrails for:
  1. Catastrophic filesystem / raw-disk wipe commands (rm -rf /|~, mkfs, dd of=/dev/*)
  2. Destructive git history / protected-branch ops (force-push or delete main/master, git reset --hard)
  3. Direct stdout dumps of local credential/secret/key files (including shell wrappers & subshells)
  4. Optional org boundary protection on gh commands (configured via ~/.agents/local/guard.json)
  5. Outbound email send blocking
  6. Host resource preflight before heavy builds/VMs (disk <5 GiB, high CPU load,
     macOS memory/swap pressure, Linux low MemAvailable, overlapping Apple containers on <=24 GiB Macs)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

MIN_BUILD_FREE_GIB = float(os.environ.get("AGENT_MIN_BUILD_FREE_GIB", "5"))
MAX_BUILD_LOAD_PER_CORE = float(os.environ.get("AGENT_MAX_BUILD_LOAD_PER_CORE", "3.0"))
MAX_BUILD_SWAP_RATIO = float(os.environ.get("AGENT_MAX_BUILD_SWAP_RATIO", "0.50"))
MIN_BUILD_FREE_RAM_MIB = float(os.environ.get("AGENT_MIN_BUILD_FREE_RAM_MIB", "768"))
SMALL_HOST_RAM_GIB = 24.0
MAX_SHELL_DEPTH = 12

HARD_DENY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?:^|[;&|]\s*)rm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*|-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*|-r\s+-f|-f\s+-r)\s+(?:--\s+)?(?:/\s*$|/\s*[;&|]|/\*|~(?:/\s*$|/\s*[;&|]|\s*$|\s*[;&|])|\$HOME(?:/\s*$|/\s*[;&|]|\s*$|\s*[;&|])|/(?:home|Users)/[^/\s]+/?(?:\s*$|\s*[;&|]))"
        ),
        "Blocked catastrophic recursive delete targeting root or home directory.",
    ),
    (
        re.compile(r"(?:^|[;&|]\s*)(?:sudo\s+)?mkfs(?:\.[a-z0-9]+)?\b"),
        "Blocked raw filesystem format command (mkfs).",
    ),
    (
        re.compile(r"\bdd\b[^\n;&|]*\bof=/dev/(?:sd[a-z]|nvme\d+n\d+|mmcblk\d+|vd[a-z]|hd[a-z]|disk\d+)"),
        "Blocked raw block-device write via dd (of=/dev/...).",
    ),
    (
        re.compile(
            r"\bgit\b(?:\s+-C\s+\S+)?\s+push\b[^\n;&|]*(?:"
            r"(?:\s--force\b|\s-f\b)(?!-with-lease)[^\n;&|]*\b(?:main|master)\b"
            r"|\b(?:main|master)\b[^\n;&|]*(?:\s--force\b|\s-f\b)(?!-with-lease)"
            r"|(?:^|\s|\S*:)\+(?:main|master)\b"
            r")"
        ),
        "Blocked force-push to main/master. Use a feature branch or ask explicitly.",
    ),
    (
        re.compile(
            r"\b(?:cat|head|tail|less|more|sed|awk|nl|bat)\b[^\n;&|]*(?:~/\.codex/auth\.json|/\.codex/auth\.json|~/\.claude/\.credentials\.json|/\.claude/\.credentials\.json|(?:[a-z0-9._-]+-)?oauth-token(?:\.json)?|~/\.ssh/id_(?:rsa|ed25519|ecdsa)\b|/\.ssh/id_(?:rsa|ed25519|ecdsa)\b)"
        ),
        "Blocked printing credential or private key file to stdout. Use silent existence checks (test -f / grep -q) instead.",
    ),
    (
        re.compile(
            r"\bhimalaya\b[^\n;&|]*\b(?:message|template)\s+send\b"
            r"|(?:^|[;&|]\s*)(?:sendmail|msmtp|mailx|mutt)\b"
            r"|\bosascript\b[^\n;&|]*\bMail\b[^\n;&|]*\b(?:outgoing\s+message|send\b)",
            re.IGNORECASE,
        ),
        "Blocked outbound email send command. Agents have read-only email access; draft instead and let the user send.",
    ),
]

ASK_OR_WARN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+reset\s+--hard\b"),
        "Requires confirmation: 'git reset --hard' discards uncommitted edits (possibly from sibling threads).",
    ),
    (
        re.compile(r"\bgit\b(?:\s+-C\s+\S+)?\s+clean\s+-[a-zA-Z]*f[a-zA-Z]*d"),
        "Requires confirmation: 'git clean -fd' permanently removes untracked files and directories.",
    ),
]

CARGO_HEAVY_SUBCMDS = {"build", "test", "check", "clippy", "install", "bench"}
SWIFT_HEAVY_SUBCMDS = {"build", "test"}
CONTAINER_LAUNCH_SUBCMDS = {"run", "build"}
DEFAULT_CONTAINER_HEAVY_SCRIPTS: frozenset[str] = frozenset()
DEFAULT_LOCAL_HEAVY_SCRIPTS: frozenset[str] = frozenset({"verify-release.sh", "build-pgo-arm64.sh"})
SWAP_USED_RE = re.compile(r"\bused\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGTP])?", re.IGNORECASE)

READER_COMMANDS = {"cat", "head", "tail", "less", "more", "sed", "awk", "nl", "bat", "grep"}
WRAPPER_COMMANDS = {"sudo", "env", "command", "exec", "nohup", "time", "nice"}
WRAPPER_VALUE_OPTS = {
    "-u", "-g", "-h", "-C", "-p", "-n",
    "--user", "--group", "--host", "--unset", "--chdir", "--adjustment",
}
SHELL_COMMANDS = {"sh", "bash", "zsh", "dash", "ksh"}
PROTECTED_BRANCHES = {"main", "master", "refs/heads/main", "refs/heads/master"}
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

# Sensitive files whose content must not be dumped to stdout (templates like *.example stay allowed).
SECRET_FILE_RE = re.compile(
    r"""(?:^|[/\s'"=<>(\[{,:])(?:"""
    r"""\.env|secrets\.env|ai-auth\.json|[^/\s'"=<>()\[\]{},:]+\.pem"""
    r"""|\.codex/auth\.json|\.claude/\.credentials\.json|(?:[a-z0-9._-]+-)?oauth-token(?:\.json)?"""
    r"""|\.ssh/id_(?:rsa|ed25519|ecdsa)"""
    r""")(?=$|[\s'")\]};:,])"""
)


def _normalize_cloud_offload(raw: Any) -> dict[str, dict[str, str]]:
    """Normalize optional fail-closed cloud_offload allowlist (explicit repo slugs only; rejects wildcards)."""
    out: dict[str, dict[str, str]] = {}
    if not isinstance(raw, dict):
        return out
    for raw_repo, raw_entry in raw.items():
        if not isinstance(raw_repo, str):
            continue
        repo_key = raw_repo.strip().lower()
        if not repo_key or "*" in repo_key or "?" in repo_key:
            continue
        if isinstance(raw_entry, str) and raw_entry.strip():
            out[repo_key] = {"command": raw_entry.strip(), "scope": ""}
        elif isinstance(raw_entry, dict):
            cmd_val = raw_entry.get("command")
            scope_val = raw_entry.get("scope")
            if isinstance(cmd_val, str) and cmd_val.strip():
                out[repo_key] = {
                    "command": cmd_val.strip(),
                    "scope": scope_val.strip() if isinstance(scope_val, str) else "",
                }
    return out


def load_local_guard_config() -> dict[str, Any]:
    """Load optional local overlay from ~/.agents/local/guard.json (or AGENT_OS_LOCAL_GUARD_JSON)."""
    cfg: dict[str, Any] = {
        "blocked_gh_orgs": [],
        "container_heavy_scripts": [],
        "local_heavy_scripts": [],
        "offload_hosts": [],
        "cloud_offload": {},
    }
    env_override = os.environ.get("AGENT_OS_LOCAL_GUARD_JSON")
    if env_override is not None:
        if not env_override.strip():
            return cfg
        path = Path(env_override).expanduser()
    else:
        path = Path(__file__).resolve().parent.parent / "local" / "guard.json"
    if not path.is_file():
        return cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cfg
    if not isinstance(data, dict):
        return cfg
    for key in ("blocked_gh_orgs", "container_heavy_scripts", "local_heavy_scripts", "offload_hosts"):
        val = data.get(key)
        if isinstance(val, list):
            cfg[key] = [item.strip() for item in val if isinstance(item, str) and item.strip()]
    cfg["cloud_offload"] = _normalize_cloud_offload(data.get("cloud_offload"))
    return cfg


def _is_inside_git_modules(path: Path) -> bool:
    """Return True if path sits inside a Git superproject's submodule admin tree."""
    for idx, part in enumerate(path.parts):
        if part == "modules" and idx > 0:
            parent_dir = Path(*path.parts[:idx])
            try:
                if (
                    parent_dir.name == ".git"
                    or (parent_dir / "HEAD").is_file()
                    or (parent_dir / "commondir").is_file()
                ):
                    return True
            except (OSError, ValueError):
                return True
    return False


def detect_repo_name(cwd: Optional[str] = None) -> Optional[str]:
    """Resolve the canonical Git repository directory name from cwd without spawning subprocesses.

    Fail-closed: gitfiles (`.git` files) only resolve when they point to a real top-level worktree
    admin directory (`<common>/worktrees/<name>` with a valid `commondir` outside any submodule
    `modules/` tree). Submodules, corrupt gitfiles, and invalid paths return None.
    """
    try:
        start = Path(cwd).expanduser().resolve() if cwd else Path.cwd().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    try:
        if start.is_file():
            start = start.parent
    except (OSError, ValueError):
        return None
    for cur in (start, *start.parents):
        dot_git = cur / ".git"
        try:
            is_dir = dot_git.is_dir()
            is_file = (not is_dir) and dot_git.is_file()
        except (OSError, ValueError):
            return None
        if is_dir:
            try:
                if not (dot_git / "HEAD").is_file():
                    return None
            except (OSError, ValueError):
                return None
            return cur.name or None
        if is_file:
            try:
                lines = dot_git.read_text(encoding="utf-8", errors="ignore").splitlines()
                first_line = lines[0].strip() if lines else ""
                if not first_line.lower().startswith("gitdir:"):
                    return None
                raw_dir = first_line.split(":", 1)[1].strip()
                if not raw_dir or "\x00" in raw_dir:
                    return None
                gd = Path(raw_dir)
                gd = gd.resolve() if gd.is_absolute() else (cur / gd).resolve()
                commondir_file = gd / "commondir"
                if not gd.is_dir() or not commondir_file.is_file():
                    return None
                cd_lines = commondir_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                raw_common = cd_lines[0].strip() if cd_lines else ""
                if not raw_common or "\x00" in raw_common:
                    return None
                common = Path(raw_common)
                common = common.resolve() if common.is_absolute() else (gd / common).resolve()
                if (
                    not common.is_dir()
                    or not (common / "HEAD").is_file()
                    or gd.parent.name != "worktrees"
                    or gd.parent.parent != common
                    or _is_inside_git_modules(common)
                ):
                    return None
                if common.name == ".git":
                    return common.parent.name or None
                if common.name.endswith(".git") and len(common.name) > 4:
                    return common.name[:-4]
                return common.name or None
            except (OSError, RuntimeError, ValueError):
                return None
    return None


def _resolve_cloud_offload(
    cloud_offload: Optional[dict[str, Any]],
    cwd: Optional[str],
) -> tuple[Optional[str], Optional[dict[str, str]]]:
    normalized = _normalize_cloud_offload(cloud_offload)
    if not normalized:
        return None, None
    repo_name = detect_repo_name(cwd)
    if not repo_name:
        return None, None
    entry = normalized.get(repo_name.lower())
    if not entry:
        return None, None
    return repo_name, entry


def _build_resource_remediation(
    offload_hosts: list[str],
    cloud_hint: Optional[dict[str, str]] = None,
    repo_name: Optional[str] = None,
) -> str:
    target = "/".join(offload_hosts) if offload_hosts else "a linked worker"
    base = (
        "Check uptime, container ls, and active T3 threads (t3_thread_list + t3_thread_send); "
        "stop idle containers/buildkit/simulators, cap concurrency (CARGO_BUILD_JOBS=1, <=4 CPUs / <=6G VM), "
        f"or offload eligible work via T3 (t3_environment_links + t3_environment_read -> delegate_task to {target})."
    )
    if cloud_hint and cloud_hint.get("command"):
        scope_note = f" (scope: {cloud_hint['scope']})" if cloud_hint.get("scope") else ""
        label = repo_name or "this repo"
        base += (
            f" Or offload '{label}' to vendor cloud via `{cloud_hint['command']}`"
            f"{scope_note}; see ~/.agents/playbooks/cloud-offload/SKILL.md."
        )
    return base


def _effective_hard_deny_patterns(local_cfg: dict[str, Any]) -> list[tuple[re.Pattern[str], str]]:
    patterns = list(HARD_DENY_PATTERNS)
    for org in local_cfg.get("blocked_gh_orgs", []):
        patterns.append(
            (
                re.compile(
                    rf"\bgh\b[^\n;&|]*(?:-R\s+|--repo(?:=|\s+)|github\.com/){re.escape(org)}/",
                    re.IGNORECASE,
                ),
                f"Blocked gh command targeting configured org '{org}'. Confirm org/account scope before proceeding.",
            )
        )
    return patterns


def extract_substitutions(cmd: str) -> list[str]:
    """Extract unquoted and double-quoted $(...) and `...` command substitutions,
    ignoring single-quoted literals and handling nested parentheses."""
    subs: list[str] = []
    n = len(cmd)
    i = 0
    in_single = False
    in_double = False

    while i < n:
        ch = cmd[i]
        if ch == "\\" and not in_single:
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if not in_single:
            if ch == "$" and i + 1 < n and cmd[i + 1] == "(":
                start = i + 2
                j = start
                depth = 1
                sub_s = False
                sub_d = False
                while j < n and depth > 0:
                    c2 = cmd[j]
                    if c2 == "\\" and not sub_s:
                        j += 2
                        continue
                    if c2 == "'" and not sub_d:
                        sub_s = not sub_s
                    elif c2 == '"' and not sub_s:
                        sub_d = not sub_d
                    elif not sub_s and not sub_d:
                        if c2 == "(":
                            depth += 1
                        elif c2 == ")":
                            depth -= 1
                            if depth == 0:
                                subs.append(cmd[start:j])
                                break
                    j += 1
                i = j + 1
                continue
            if ch == "`":
                start = i + 1
                j = start
                while j < n:
                    if cmd[j] == "\\":
                        j += 2
                        continue
                    if cmd[j] == "`":
                        subs.append(cmd[start:j])
                        break
                    j += 1
                i = j + 1
                continue
        i += 1
    return subs


def split_shell_segments(cmd: str) -> list[list[str]]:
    """Tokenize shell text into simple-command word lists separated by ; & | ( ) \\n."""
    normalized = cmd.replace("\\\n", "")
    lexer = shlex.shlex(normalized, posix=True, punctuation_chars=";&|()\n<>")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = "#"
    segments: list[list[str]] = []
    current: list[str] = []
    try:
        for tok in lexer:
            if tok and all(c in ";&|()\n" for c in tok):
                if current:
                    segments.append(current)
                    current = []
            else:
                current.append(tok)
    except ValueError:
        # Preserve partial tokens; avoid false positives on valid bash ($'don\'t', heredocs).
        pass
    if current:
        segments.append(current)
    return segments


def _is_quiet_grep(args: list[str]) -> bool:
    """True only when grep receives -q/--quiet/--silent as a real option (before -- or pattern)."""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return False
        if not arg.startswith("-") or arg == "-":
            return False
        if arg in ("--quiet", "--silent"):
            return True
        if arg in ("-e", "-f", "-m", "-A", "-B", "-C", "--regexp", "--file", "--max-count"):
            i += 2
            continue
        if not arg.startswith("--") and "q" in arg[1:]:
            return True
        i += 1
    return False


def _git_push_deletes_protected(args: list[str]) -> bool:
    """Detect `git ... push --delete|-d origin main` and `git ... push origin :main`."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "push":
            push_args = args[i + 1 :]
            deleting = "--delete" in push_args or "-d" in push_args
            for ref in push_args:
                if ref.startswith("-"):
                    continue
                if ref.startswith(":") and ref[1:] in PROTECTED_BRANCHES:
                    return True
                if deleting and ref in PROTECTED_BRANCHES:
                    return True
            return False
        if tok in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return False
    return False


def _has_inline_interpreter_flag(name: str, args: list[str]) -> bool:
    if name == "python" or name.startswith("python3"):
        for arg in args:
            if arg == "--":
                break
            if arg == "-c" or (arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]):
                return True
    if name == "node":
        for arg in args:
            if arg == "--":
                break
            if arg in ("-e", "--eval", "-p", "--print") or arg.startswith(("-e", "-p", "--eval=", "--print=")):
                return True
    return False


def _strip_wrappers_and_redirs(words: list[str]) -> tuple[Optional[str], list[str], list[str]]:
    """Strip redirections, env assignments, and wrapper commands; return (cmd_basename, args, redir_targets)."""
    redir_targets: list[str] = []
    cleaned: list[str] = []
    i = 0
    while i < len(words):
        tok = words[i]
        if tok in ("<", "<<", "<<<"):
            if i + 1 < len(words):
                redir_targets.append(words[i + 1])
                i += 2
                continue
            i += 1
            continue
        if tok.startswith("<") and len(tok) > 1:
            redir_targets.append(tok.lstrip("<"))
            i += 1
            continue
        cleaned.append(tok)
        i += 1

    idx = 0
    while idx < len(cleaned):
        tok = cleaned[idx]
        if ENV_ASSIGN_RE.match(tok):
            idx += 1
            continue
        base = os.path.basename(tok)
        if base not in WRAPPER_COMMANDS:
            break
        idx += 1
        while idx < len(cleaned):
            opt = cleaned[idx]
            if opt == "--":
                idx += 1
                break
            if ENV_ASSIGN_RE.match(opt) and base == "env":
                idx += 1
                continue
            if not opt.startswith("-"):
                break
            idx += 2 if opt in WRAPPER_VALUE_OPTS else 1

    if idx >= len(cleaned):
        return None, [], redir_targets
    return os.path.basename(cleaned[idx]), cleaned[idx + 1 :], redir_targets


def _extract_shell_c_script(name: str, args: list[str]) -> Optional[str]:
    if name not in SHELL_COMMANDS:
        return None
    j = 0
    while j < len(args):
        opt = args[j]
        if opt == "--" or not opt.startswith("-") or opt == "-":
            break
        if not opt.startswith("--") and "c" in opt[1:]:
            if j + 1 < len(args):
                return args[j + 1]
            break
        j += 1
    return None


def _first_subcommand(args: list[str], *, value_opts: set[str] | None = None, skip_plus: bool = False) -> Optional[str]:
    opts = value_opts or set()
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            return args[i + 1] if i + 1 < len(args) else None
        if skip_plus and tok.startswith("+"):
            i += 1
            continue
        if tok in opts:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok
    return None


def classify_heavy_command(
    cmd: str,
    depth: int = 0,
    *,
    container_heavy_scripts: frozenset[str] | set[str] | None = None,
    local_heavy_scripts: frozenset[str] | set[str] | None = None,
) -> tuple[bool, bool]:
    """Return (is_heavy_build, launches_apple_container) for parsed command segments only."""
    if depth > MAX_SHELL_DEPTH:
        return False, False
    if container_heavy_scripts is None or local_heavy_scripts is None:
        local_cfg = load_local_guard_config()
        if container_heavy_scripts is None:
            container_heavy_scripts = DEFAULT_CONTAINER_HEAVY_SCRIPTS | set(local_cfg["container_heavy_scripts"])
        if local_heavy_scripts is None:
            local_heavy_scripts = DEFAULT_LOCAL_HEAVY_SCRIPTS | set(local_cfg["local_heavy_scripts"])

    is_heavy = False
    launches_container = False

    for sub in extract_substitutions(cmd):
        h, c = classify_heavy_command(
            sub,
            depth + 1,
            container_heavy_scripts=container_heavy_scripts,
            local_heavy_scripts=local_heavy_scripts,
        )
        is_heavy = is_heavy or h
        launches_container = launches_container or c

    for words in split_shell_segments(cmd):
        name, args, _ = _strip_wrappers_and_redirs(words)
        if not name:
            continue
        shell_script = _extract_shell_c_script(name, args)
        if shell_script is not None:
            h, c = classify_heavy_command(
                shell_script,
                depth + 1,
                container_heavy_scripts=container_heavy_scripts,
                local_heavy_scripts=local_heavy_scripts,
            )
            is_heavy = is_heavy or h
            launches_container = launches_container or c
            continue
        if name in container_heavy_scripts:
            is_heavy = True
            launches_container = True
        elif name in local_heavy_scripts or name == "xcodebuild":
            is_heavy = True
        elif name == "cargo":
            subcmd = _first_subcommand(args, value_opts={"-C", "--config", "-Z"}, skip_plus=True)
            if subcmd in CARGO_HEAVY_SUBCMDS:
                is_heavy = True
        elif name == "swift":
            subcmd = _first_subcommand(args, value_opts={"--package-path", "--scratch-path"})
            if subcmd in SWIFT_HEAVY_SUBCMDS:
                is_heavy = True
        elif name in ("docker", "podman"):
            subcmd = _first_subcommand(args, value_opts={"-H", "--host", "--context", "--config"})
            if subcmd in ("build", "buildx"):
                is_heavy = True
        elif name == "container":
            subcmd = _first_subcommand(args)
            if subcmd in CONTAINER_LAUNCH_SUBCMDS:
                is_heavy = True
                launches_container = True
        elif name in SHELL_COMMANDS or name == "python" or name.startswith("python3") or name == "uv":
            scan_args = args[1:] if name == "uv" and args and args[0] == "run" else args
            script_tok = _first_subcommand(scan_args, value_opts={"-m", "-W", "-X", "--python", "--with"})
            if script_tok:
                script_base = os.path.basename(script_tok)
                if script_base in container_heavy_scripts:
                    is_heavy = True
                    launches_container = True
                elif script_base in local_heavy_scripts:
                    is_heavy = True

    return is_heavy, launches_container


def _parse_size_to_gib(val_str: str, unit: Optional[str]) -> float:
    val = float(val_str)
    u = (unit or "M").upper()
    if u == "K":
        return val / (1024.0 * 1024.0)
    if u == "M":
        return val / 1024.0
    if u == "G":
        return val
    if u == "T":
        return val * 1024.0
    if u == "P":
        return val * 1024.0 * 1024.0
    return val / (1024.0 ** 3)


def collect_host_metrics(*, need_containers: bool) -> dict[str, Any]:
    metrics: dict[str, Any] = {
        "platform": sys.platform,
        "cpu_count": os.cpu_count() or 1,
        "load1": None,
        "free_disk_gib": None,
        "mem_total_gib": None,
        "swap_used_gib": None,
        "vm_pressure_level": None,
        "mem_avail_mib": None,
        "running_containers": [],
        "buildkit_mem_gib": None,
    }
    try:
        metrics["free_disk_gib"] = shutil.disk_usage("/").free / (1024 ** 3)
    except OSError:
        pass
    try:
        metrics["load1"] = os.getloadavg()[0]
    except OSError:
        pass

    if sys.platform == "darwin":
        try:
            res = subprocess.run(
                ["sysctl", "-n", "hw.memsize", "vm.swapusage", "kern.memorystatus_vm_pressure_level"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if res.returncode == 0:
                lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
                if len(lines) >= 1:
                    metrics["mem_total_gib"] = int(lines[0]) / (1024 ** 3)
                if len(lines) >= 2:
                    m = SWAP_USED_RE.search(lines[1])
                    if m:
                        metrics["swap_used_gib"] = _parse_size_to_gib(m.group(1), m.group(2))
                if len(lines) >= 3:
                    metrics["vm_pressure_level"] = int(lines[2])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

        if need_containers and shutil.which("container"):
            try:
                res = subprocess.run(
                    ["container", "ls", "--format", "json"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if res.returncode == 0 and res.stdout.strip():
                    items = json.loads(res.stdout)
                    if isinstance(items, list):
                        workloads: list[dict[str, Any]] = []
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            status = item.get("status") or {}
                            if status.get("state") != "running":
                                continue
                            cid = str(item.get("id") or "")
                            cfg = item.get("configuration") or {}
                            labels = cfg.get("labels") or {}
                            res_cfg = cfg.get("resources") or {}
                            mem_gib = float(res_cfg.get("memoryInBytes") or 0) / (1024 ** 3)
                            is_builder = cid == "buildkit" or labels.get("com.apple.container.resource.role") == "builder"
                            if is_builder:
                                metrics["buildkit_mem_gib"] = mem_gib
                                continue
                            img = (cfg.get("image") or {}).get("reference") or "unknown"
                            workloads.append({"id": cid[:12], "image": str(img), "mem_gib": mem_gib})
                        metrics["running_containers"] = workloads
            except (OSError, ValueError, json.JSONDecodeError, subprocess.SubprocessError):
                pass
    elif sys.platform.startswith("linux"):
        try:
            meminfo: dict[str, float] = {}
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].endswith(":"):
                        meminfo[parts[0][:-1]] = float(parts[1]) / 1024.0
            if "MemTotal" in meminfo:
                metrics["mem_total_gib"] = meminfo["MemTotal"] / 1024.0
            if "MemAvailable" in meminfo:
                metrics["mem_avail_mib"] = meminfo["MemAvailable"]
        except (OSError, ValueError):
            pass

    return metrics


def check_host_resources(
    is_heavy: bool,
    launches_container: bool,
    metrics: Optional[dict[str, Any]] = None,
    *,
    offload_hosts: Optional[list[str]] = None,
    cloud_offload: Optional[dict[str, Any]] = None,
    cwd: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    if not is_heavy and not launches_container:
        return "allow", None

    m = metrics if metrics is not None else collect_host_metrics(need_containers=launches_container)
    loaded_cfg = load_local_guard_config() if (offload_hosts is None or cloud_offload is None) else None
    hosts = offload_hosts if offload_hosts is not None else (loaded_cfg or {}).get("offload_hosts", [])
    cloud_cfg = cloud_offload if cloud_offload is not None else (loaded_cfg or {}).get("cloud_offload", {})
    repo_name, cloud_hint = _resolve_cloud_offload(cloud_cfg, cwd)
    remediation = _build_resource_remediation(hosts, cloud_hint=cloud_hint, repo_name=repo_name)

    min_disk = float(os.environ.get("AGENT_MIN_BUILD_FREE_GIB", str(MIN_BUILD_FREE_GIB)))
    free_disk = m.get("free_disk_gib")
    if free_disk is not None and free_disk < min_disk:
        return (
            "deny",
            f"Blocked heavy build: low disk space on / ({free_disk:.1f} GiB free < {min_disk:.0f} GiB). "
            "Prune stale /tmp/* or unused build targets (du -sh /tmp/* ~/.cache/*) first.",
        )

    max_load_per_core = float(os.environ.get("AGENT_MAX_BUILD_LOAD_PER_CORE", str(MAX_BUILD_LOAD_PER_CORE)))
    cpu_count = max(1, int(m.get("cpu_count") or 1))
    load1 = m.get("load1")
    if load1 is not None and max_load_per_core > 0 and (load1 / cpu_count) >= max_load_per_core:
        return (
            "deny",
            f"Blocked heavy build: host CPU load is high ({load1:.1f} across {cpu_count} cores, "
            f"{load1 / cpu_count:.1f}/core >= {max_load_per_core:.1f}). {remediation}",
        )

    platform = str(m.get("platform") or sys.platform)
    mem_total_gib = m.get("mem_total_gib")
    if platform == "darwin":
        pressure = m.get("vm_pressure_level")
        swap_used_gib = m.get("swap_used_gib")
        max_swap_ratio = float(os.environ.get("AGENT_MAX_BUILD_SWAP_RATIO", str(MAX_BUILD_SWAP_RATIO)))
        swap_ratio = (swap_used_gib / mem_total_gib) if (swap_used_gib is not None and mem_total_gib) else 0.0
        if pressure is not None and (
            pressure >= 4 or (pressure >= 2 and max_swap_ratio > 0 and swap_ratio >= max_swap_ratio)
        ):
            swap_note = (
                f" with {swap_used_gib:.1f}/{mem_total_gib:.1f} GiB swap/RAM"
                if (swap_used_gib is not None and mem_total_gib)
                else ""
            )
            return (
                "deny",
                f"Blocked heavy build: macOS memory pressure level={pressure}{swap_note}. {remediation}",
            )
    elif platform.startswith("linux"):
        min_ram_mib = float(os.environ.get("AGENT_MIN_BUILD_FREE_RAM_MIB", str(MIN_BUILD_FREE_RAM_MIB)))
        avail_mib = m.get("mem_avail_mib")
        if avail_mib is not None and min_ram_mib > 0 and avail_mib < min_ram_mib:
            return (
                "deny",
                f"Blocked heavy build: low available RAM ({avail_mib:.0f} MiB < {min_ram_mib:.0f} MiB). {remediation}",
            )

    if launches_container and platform == "darwin":
        env_max = os.environ.get("AGENT_MAX_RUNNING_CONTAINERS")
        if env_max is not None and env_max.strip():
            max_containers = int(env_max)
        elif mem_total_gib is not None and mem_total_gib <= SMALL_HOST_RAM_GIB:
            max_containers = 1
        else:
            max_containers = 0
        running = m.get("running_containers") or []
        if max_containers > 0 and len(running) >= max_containers:
            summary = ", ".join(f"{c['id']} ({c['image']}, {c['mem_gib']:.1f} GiB)" for c in running[:3])
            bk = m.get("buildkit_mem_gib")
            bk_note = f"; buildkit also running ({bk:.1f} GiB -> container builder stop)" if bk else ""
            return (
                "deny",
                f"Blocked overlapping Apple container VM: {len(running)} workload container(s) already running "
                f"[{summary}{bk_note}]. {remediation}",
            )

    return "allow", None


def _inspect_segment(
    words: list[str],
    depth: int,
    deny_patterns: list[tuple[re.Pattern[str], str]],
) -> Optional[str]:
    name, args, redir_targets = _strip_wrappers_and_redirs(words)
    if not name:
        return None
    all_targets = [*args, *redir_targets]

    # Unwrap `sh`/`bash`/`zsh` -c / -lc scripts (stopping option scan at first non-option arg).
    shell_script = _extract_shell_c_script(name, args)
    if shell_script is not None:
        return inspect_shell(shell_script, depth + 1, deny_patterns=deny_patterns)

    # Re-run ALL effective hard-deny patterns unconditionally on the unwrapped command.
    unwrapped = " ".join([name, *args])
    for pattern, reason in deny_patterns:
        if pattern.search(unwrapped):
            return reason

    # Protected-branch deletion via git push --delete / :main.
    if name == "git" and _git_push_deletes_protected(args):
        return "Blocked deletion of main/master. Use a feature branch or ask explicitly."

    # Sensitive file reads via text readers or inline python/node interpreters.
    is_reader = name in READER_COMMANDS
    is_inline = _has_inline_interpreter_flag(name, args)
    if is_reader or is_inline:
        if name == "grep" and _is_quiet_grep(args):
            return None
        if any(SECRET_FILE_RE.search(tok) for tok in all_targets):
            return "Blocked reading credential or secret file to stdout. Use silent existence checks (test -f / grep -q) instead."

    return None


def inspect_shell(
    cmd: str,
    depth: int = 0,
    *,
    deny_patterns: Optional[list[tuple[re.Pattern[str], str]]] = None,
) -> Optional[str]:
    if depth > MAX_SHELL_DEPTH:
        return "Blocked deeply nested shell command."

    patterns = deny_patterns if deny_patterns is not None else _effective_hard_deny_patterns(load_local_guard_config())

    # Inspect embedded $(...) and `...` command substitutions (outside single quotes).
    for sub in extract_substitutions(cmd):
        reason = inspect_shell(sub, depth + 1, deny_patterns=patterns)
        if reason:
            return reason

    for words in split_shell_segments(cmd):
        reason = _inspect_segment(words, depth, patterns)
        if reason:
            return reason
    return None


def extract_command(payload: dict, driver: str) -> str:
    if not isinstance(payload, dict):
        return ""
    if driver == "agy":
        tool_call = payload.get("toolCall")
        args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        if isinstance(args, dict):
            return str(args.get("CommandLine") or args.get("command") or "")
        return ""
    tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
    if isinstance(tool_input, dict):
        return str(tool_input.get("command") or tool_input.get("cmd") or "")
    return ""


def extract_cwd(payload: dict, driver: str) -> Optional[str]:
    if not isinstance(payload, dict):
        return None
    top_cwd_raw = payload.get("cwd")
    session_cwd = top_cwd_raw.strip() if isinstance(top_cwd_raw, str) and top_cwd_raw.strip() else None

    tool_cwd: Optional[str] = None
    if driver == "agy":
        tool_call = payload.get("toolCall")
        args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        if isinstance(args, dict):
            for key in ("Cwd", "cwd"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    tool_cwd = val.strip()
                    break
    else:
        tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
        if isinstance(tool_input, dict):
            for key in ("cwd", "workdir"):
                val = tool_input.get(key)
                if isinstance(val, str) and val.strip():
                    tool_cwd = val.strip()
                    break

    if tool_cwd:
        if "\x00" in tool_cwd:
            return tool_cwd
        try:
            tp = Path(tool_cwd).expanduser()
        except (OSError, RuntimeError, ValueError):
            return tool_cwd
        if not tp.is_absolute() and session_cwd is not None:
            if "\x00" in session_cwd:
                return session_cwd
            try:
                sp = Path(session_cwd).expanduser()
            except (OSError, RuntimeError, ValueError):
                return session_cwd
            return str(sp / tp)
        return str(tp)
    return session_cwd


def check_command(
    cmd: str,
    *,
    metrics: Optional[dict[str, Any]] = None,
    local_cfg: Optional[dict[str, Any]] = None,
    cwd: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    if not cmd.strip():
        return "allow", None

    cfg = local_cfg if local_cfg is not None else load_local_guard_config()
    deny_patterns = _effective_hard_deny_patterns(cfg)

    for pattern, reason in deny_patterns:
        if pattern.search(cmd):
            return "deny", reason

    reason = inspect_shell(cmd, deny_patterns=deny_patterns)
    if reason:
        return "deny", reason

    for pattern, reason in ASK_OR_WARN_PATTERNS:
        if pattern.search(cmd):
            return "ask", reason

    container_scripts = DEFAULT_CONTAINER_HEAVY_SCRIPTS | set(cfg.get("container_heavy_scripts", []))
    local_scripts = DEFAULT_LOCAL_HEAVY_SCRIPTS | set(cfg.get("local_heavy_scripts", []))
    is_heavy, launches_container = classify_heavy_command(
        cmd,
        container_heavy_scripts=container_scripts,
        local_heavy_scripts=local_scripts,
    )
    if is_heavy or launches_container:
        return check_host_resources(
            is_heavy,
            launches_container,
            metrics=metrics,
            offload_hosts=cfg.get("offload_hosts", []),
            cloud_offload=cfg.get("cloud_offload", {}),
            cwd=cwd,
        )

    return "allow", None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--driver", choices=("agy", "codex", "claude"), required=True)
    args = parser.parse_args()

    raw = sys.stdin.read()
    try:
        parsed = json.loads(raw) if raw.strip() else {}
    except ValueError:
        parsed = {}
    payload = parsed if isinstance(parsed, dict) else {}

    cmd = extract_command(payload, args.driver)
    cwd = extract_cwd(payload, args.driver)
    decision, reason = check_command(cmd, cwd=cwd)

    if args.driver == "agy":
        out: dict[str, str] = {"decision": decision}
        if reason:
            out["reason"] = reason
        sys.stdout.write(json.dumps(out) + "\n")
        return 0

    # Codex and Claude PreToolUse protocol: exit 0 allows; exit 2 blocks with reason on stderr.
    if decision in ("deny", "ask"):
        sys.stderr.write((reason or "Command blocked by ~/.agents/hooks/guard-command.py") + "\n")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
