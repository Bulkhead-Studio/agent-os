#!/usr/bin/env python3
"""Unified executable invariant linter & negative-control self-test suite for Agent OS.

Usage:
  python3 scripts/check-invariants.py [--root <dir>] [--json] [--self-test]
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable


def run_cmd(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin: str | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        env=env,
        input=stdin,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def git_tracked_files(root: Path) -> list[str]:
    res = run_cmd(["git", "-C", str(root), "ls-files", "-coz", "--exclude-standard"])
    if res.returncode == 0:
        return sorted(p for p in res.stdout.split("\0") if p)
    return sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts
    )


def check_all_script_syntax(root: Path) -> tuple[str, str]:
    files = git_tracked_files(root)
    errors: list[str] = []
    counts = {"sh": 0, "py": 0, "json": 0}
    for rel in files:
        path = root / rel
        if not path.is_file() or path.is_symlink():
            continue
        if rel.endswith(".sh"):
            counts["sh"] += 1
            res = run_cmd(["bash", "-n", str(path)])
            if res.returncode != 0:
                errors.append(f"{rel}: {(res.stderr or res.stdout).strip()}")
        elif rel.endswith(".py"):
            counts["py"] += 1
            try:
                ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            except SyntaxError as exc:
                errors.append(f"{rel}:{exc.lineno}: {exc.msg}")
        elif rel.endswith(".json"):
            counts["json"] += 1
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errors.append(f"{rel}: {exc}")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", f"syntax ok ({counts['sh']} .sh, {counts['py']} .py, {counts['json']} .json)"


def _collect_hook_commands(obj: Any, out: list[str]) -> None:
    if isinstance(obj, dict):
        cmd = obj.get("command")
        if isinstance(cmd, str):
            out.append(cmd)
        for v in obj.values():
            _collect_hook_commands(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _collect_hook_commands(item, out)


def check_hook_command_targets(root: Path) -> tuple[str, str]:
    errors: list[str] = []
    checked = 0
    ref_re = re.compile(r"~/\.agents/([^\s\"']+)")
    for rel in ("hooks/agy-hooks.json", "hooks/codex-hooks.json", "hooks/claude-settings.json"):
        path = root / rel
        if not path.is_file():
            errors.append(f"missing hook manifest: {rel}")
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        cmds: list[str] = []
        _collect_hook_commands(data, cmds)
        for cmd in cmds:
            for match in ref_re.finditer(cmd):
                target_rel = match.group(1)
                checked += 1
                if not (root / target_rel).is_file():
                    errors.append(f"{rel}: referenced target missing -> {target_rel}")
    if errors:
        return "fail", "; ".join(errors)
    if checked == 0:
        return "fail", "no ~/.agents/ hook command targets discovered"
    return "pass", f"{checked} hook command target(s) verified"


def check_docs(root: Path) -> tuple[str, str]:
    env = os.environ.copy()
    env.setdefault("AGENTS_MAX_LINES", "80")
    env.setdefault("AGENTS_MAX_BYTES", "4096")
    env["REQUIRED_ROOT_DOCS"] = "README.md AGENTS.md CLAUDE.md DECISIONS.md"
    env["REQUIRE_SKILLS"] = "1"
    env["SKILLS_DIR"] = "skills"
    env["CHECK_BARE_SKILLS_DIR"] = "0"
    res = run_cmd(
        [str(root / "skills/repo-knowledge-stack/scripts/check-docs.sh"), "--root", str(root)],
        env=env,
    )
    if res.returncode != 0:
        return "fail", (res.stderr or res.stdout).strip()
    return "pass", res.stdout.strip()


def check_private(root: Path) -> tuple[str, str]:
    res = run_cmd(
        [str(root / "skills/repo-knowledge-stack/scripts/check-private.sh"), "--root", str(root)]
    )
    if res.returncode != 0:
        return "fail", (res.stdout + "\n" + res.stderr).strip()
    return "pass", res.stdout.strip()


def check_pii(root: Path) -> tuple[str, str]:
    res = run_cmd([sys.executable, str(root / "scripts/pii-scan.py")], cwd=root)
    if res.returncode != 0:
        return "fail", (res.stderr or res.stdout).strip()
    return "pass", res.stdout.strip()


def check_secrets(root: Path) -> tuple[str, str]:
    res = run_cmd([str(root / "scripts/secret-scan.sh"), "--root", str(root)], cwd=root)
    if res.returncode != 0:
        return "fail", (res.stderr or res.stdout).strip()
    return "pass", res.stdout.strip()


def check_read_footers(root: Path) -> tuple[str, str]:
    footer_re = re.compile(r"^\[Showing lines [0-9]+-[0-9]+ of [0-9]+", re.MULTILINE)
    hits: list[str] = []
    for rel in git_tracked_files(root):
        path = root / rel
        if not path.is_file() or path.is_symlink():
            continue
        data = path.read_bytes()
        if b"\x00" in data[:8192]:
            continue
        if footer_re.search(data.decode("utf-8", errors="replace")):
            hits.append(rel)
    if hits:
        return "fail", f"truncated Read-view footer found in: {', '.join(hits)}"
    return "pass", "0 truncated Read-view footers"


def _parse_skill_frontmatter(text: str) -> tuple[str, str, list[str]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return "", "", []
    fm: list[str] = []
    closed = False
    for line in lines[1:]:
        if line.strip() == "---":
            closed = True
            break
        fm.append(line)
    if not closed:
        return "", "", []
    name = ""
    desc_parts: list[str] = []
    yaml_errors: list[str] = []
    in_desc = False
    for line in fm:
        if in_desc:
            if line.startswith((" ", "\t")) or not line.strip():
                if line.strip():
                    desc_parts.append(line.strip())
                continue
            in_desc = False
        m_name = re.match(r"^name:\s*(.*)$", line)
        if m_name:
            raw = m_name.group(1).strip()
            if raw and not ((raw[0] == raw[-1] == '"') or (raw[0] == raw[-1] == "'")) and ": " in raw:
                yaml_errors.append("unquoted ': ' in frontmatter name (quote in double quotes for strict YAML parsers)")
            name = raw.strip("\"'")
            continue
        m_desc = re.match(r"^description:\s*(.*)$", line)
        if m_desc:
            val = m_desc.group(1).strip()
            if val in (">", ">-", "|", "|-"):
                in_desc = True
            else:
                if val and not ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")) and (": " in val or val.endswith(":")):
                    yaml_errors.append("unquoted ': ' in frontmatter description (quote in double quotes so strict YAML parsers like Pi load it)")
                desc_parts.append(val.strip("\"'"))
    return name, " ".join(desc_parts).strip(), yaml_errors


def _is_git_ignored(root: Path, rel_path: str) -> bool:
    if not (root / ".git").exists():
        return False
    return run_cmd(["git", "-C", str(root), "check-ignore", "-q", rel_path]).returncode == 0


def check_skill_budget(root: Path) -> tuple[str, str]:
    max_desc_chars = int(os.environ.get("SKILL_DESC_MAX_CHARS", "480"))
    max_index_tokens = int(os.environ.get("SKILL_INDEX_MAX_TOKENS", "1800"))
    skills_dir = root / "skills"
    skill_files = sorted(
        p for p in skills_dir.glob("*/SKILL.md")
        if not (p.parent.is_symlink() and _is_git_ignored(root, p.parent.relative_to(root).as_posix()))
    ) if skills_dir.is_dir() else []
    if not skill_files:
        return "fail", "no skills found under skills/*/SKILL.md"

    errors: list[str] = []
    seen_names: dict[str, str] = {}
    total_bytes = 0
    longest = (0, "")

    for path in skill_files:
        folder = path.parent.name
        name, desc, yaml_errors = _parse_skill_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        for yerr in yaml_errors:
            errors.append(f"skills/{folder}/SKILL.md: {yerr}")
        if not name or not desc:
            errors.append(f"skills/{folder}/SKILL.md: missing frontmatter name or description")
            continue
        key = name.lower()
        if key in seen_names:
            errors.append(
                f"duplicate skill name {name!r} in skills/{folder} and skills/{seen_names[key]} "
                "-> merge or rename so triggers stay unique"
            )
        else:
            seen_names[key] = folder
        if len(desc) > max_desc_chars:
            errors.append(
                f"skills/{folder}/SKILL.md: description {len(desc)} > {max_desc_chars} chars "
                "-> tighten context pointer to one trigger per distinct branch"
            )
        if len(desc) > longest[0]:
            longest = (len(desc), name)
        rendered_line = f"- {name}: {desc} (file: ~/.agents/skills/{folder}/SKILL.md)\n"
        total_bytes += len(rendered_line.encode("utf-8"))

    est_tokens = math.ceil(total_bytes / 4)
    if est_tokens > max_index_tokens:
        errors.append(
            f"skill index {est_tokens} > {max_index_tokens} est tokens ({len(skill_files)} skills, "
            f"{total_bytes}B) -> prune/merge skills or compress descriptions"
        )
    if errors:
        return "fail", "; ".join(errors)
    return (
        "pass",
        f"skill budget ok ({len(skill_files)} skills, {est_tokens}/{max_index_tokens} est tok, "
        f"max desc {longest[0]}/{max_desc_chars} chars in {longest[1]})",
    )


def check_review_isolation(root: Path) -> tuple[str, str]:
    """Catch blanket handoffs and mandatory vendor selection in delegation rules."""
    role = re.compile(r"\b(?:subagents?|workers?|review\w*|audit(?:ors?|s)?|judg\w*|critics?|verifiers?|"
                      r"implementers?|delegat\w*|retr(?:y|ies))\b", re.I)
    prior = re.compile(r"\b(?:prior|previous)\b[^.\n]{0,50}\breports?\b", re.I)
    scoped = re.compile(r"\bonly (?:to |for )?implement(?:ers|ation)\b", re.I)
    vendor = re.compile(r"\bcross-(?:model|vendor|provider|family)\b|"
                        r"\b(?:different|another|distinct)[ -](?:model )?(?:vendors?|providers?)\b", re.I)
    preference = re.compile(r"\b(?:prefer\w*|optional\w*|if available|when available)\b", re.I)
    errors = []
    skill_paths = [
        p for p in sorted((root / "skills").glob("*/SKILL.md"))
        if not (p.parent.is_symlink() and _is_git_ignored(root, p.parent.relative_to(root).as_posix()))
    ]
    for path in [root / "AGENTS.md", *skill_paths]:
        if not path.is_file():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("#") or not role.search(line):
                continue
            if any((vendor.search(s) and not preference.search(s)) or
                   (prior.search(s) and not scoped.search(s)) for s in line.split(". ")):
                errors.append(f"{path.relative_to(root)}:{n}: use skills/multi-agent-orchestration/SKILL.md"
                              "#quota-fallback; keep reviews blind and vendor choice optional")
    return ("fail", "; ".join(errors)) if errors else ("pass", "review isolation rules agree")


def check_codex_execpolicy(root: Path) -> tuple[str, str]:
    codex_bin = shutil.which("codex")
    rules_path = root / "hooks/codex-default.rules"
    if not rules_path.is_file():
        return "fail", "missing hooks/codex-default.rules"
    if not codex_bin:
        return "skip", "codex CLI not found in PATH"
    cases = [
        (["rm", "-rf", "/"], "forbidden"),
        (["git", "push", "--force", "origin", "main"], "forbidden"),
        (["mkfs", "-t", "ext4", "/dev/sda1"], "forbidden"),
        (["git", "reset", "--hard", "HEAD"], "prompt"),
        (["git", "clean", "-fd"], "prompt"),
        (["git", "push", "origin", "main"], None),
        (["rm", "-rf", "/tmp/scratch"], None),
    ]
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="aos-codex-home-") as codex_tmp:
        exec_env = os.environ.copy()
        exec_env["CODEX_HOME"] = codex_tmp
        for cmd, expected in cases:
            res = run_cmd([codex_bin, "execpolicy", "check", "--rules", str(rules_path), "--", *cmd], env=exec_env)
            if res.returncode != 0:
                errors.append(f"execpolicy error for {cmd}: {res.stderr.strip()}")
                continue
            try:
                payload = json.loads(res.stdout)
            except json.JSONDecodeError as exc:
                errors.append(f"invalid execpolicy JSON for {cmd}: {exc}")
                continue
            actual = payload.get("decision")
            if actual != expected:
                errors.append(f"execpolicy {cmd}: expected {expected!r}, got {actual!r}")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", f"codex execpolicy verified ({len(cases)} cases)"


# --- Negative-control & positive-control self-tests ---

def selftest_review_isolation(root: Path) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        fixture = Path(tmp)
        rules = fixture / "AGENTS.md"
        for text in (
            "Give retries to a fresh subagent with the prior agent's report and branch.",
            "Replace stuck workers with a fresh subagent carrying original brief + prior branch/report.",
            "Require a different-vendor audit before landing.",
        ):
            rules.write_text(text, encoding="utf-8")
            if check_review_isolation(fixture)[0] != "fail":
                return "fail", f"missed conflicting instruction: {text}"
        rules.write_text("Only implementers inherit prior reports. Prefer distinct vendors.", encoding="utf-8")
        skill = fixture / "skills/new-skill/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("Use a blinded cross-provider judge.", encoding="utf-8")
        if check_review_isolation(fixture)[0] != "fail":
            return "fail", "missed mandatory vendor selection in a new skill"
        skill.write_text("Prefer a judge from another vendor.\nUse another provider for music playback.\n"
                         "Read the prior report to compare monthly totals.", encoding="utf-8")
        if check_review_isolation(fixture)[0] != "pass":
            return "fail", "rejected a scoped handoff, vendor preference or unrelated instruction"
    return "pass", "verified blind retries and optional vendor diversity (4 negative controls)"


def selftest_guard_command(root: Path) -> tuple[str, str]:
    guard = str(root / "hooks/guard-command.py")
    oss_env = os.environ.copy()
    oss_env["AGENT_OS_LOCAL_GUARD_JSON"] = ""
    deny_cmds = [
        "rm -rf /",
        "rm -rf -- /",
        "rm -rf /Users/alice",
        "sudo rm -rf /",
        "sudo -u root env MODE=1 rm -rf /",
        "env rm -rf /",
        'bash -c "rm -rf /"',
        "rm \\\n -rf /",
        'echo "$(rm -rf /)"',
        "echo `rm -rf /`",
        "mkfs.ext4 /dev/sda1",
        "sudo mkfs.ext4 /dev/sda1",
        "dd if=/dev/zero of=/dev/sda",
        "git push --force origin main",
        "git push origin main --force",
        "git push origin +main",
        "git push origin HEAD:+master",
        "git push --delete origin main",
        "git push origin :main",
        "git -C . push -d origin master",
        "cat ~/.ssh/id_ed25519",
        "sh -lc 'cat ~/.ssh/id_ed25519'",
        "cat .env",
        "cat<.env",
        "< .env cat",
        "<.env head",
        "head -n 20 secrets.env",
        "tail cfg/ai-auth.json",
        "cat /tmp/certs/server.pem",
        "sed -n 1p secrets.env",
        "awk 1 ai-auth.json",
        "grep KEY .env",
        "grep -e -q .env",
        "grep -- -q .env",
        'echo "$(cat .env)"',
        'echo "$(cat .env; (true))"',
        'echo "`cat secrets.env`"',
        "python3 -c \"print(open('ai-auth.json').read())\"",
        "python3 -c\"print(open('.env').read())\"",
        "node -e \"console.log(require('fs').readFileSync('secrets.env'))\"",
        "node --eval=\"require('fs').readFileSync('ai-auth.json')\"",
        "himalaya message send < draft.eml",
        "sendmail user@example.com < msg.txt",
        'osascript -e \'tell application "Mail" to send\'',
    ]
    ask_cmds = [
        "git reset --hard HEAD",
        "git clean -fd",
    ]
    allow_cmds = [
        "git status -sb",
        "git push --force-with-lease origin feat/test",
        "git push --delete origin feat/old",
        "rm -rf /tmp/agent-os-scratch",
        "gh pr list -R acme-corp/public-repo",
        "test -f .env",
        "grep -q API_KEY .env",
        "grep -iq API_KEY .env",
        "grep -i -q API_KEY .env",
        "ls -la .env",
        "cat .env.example",
        "head key.pem.example",
        "echo 'cat .env'",
        "echo '$(cat .env)'",
        'bash script.sh -c "rm -rf /"',
        "echo $'don\\'t panic'",
    ]
    errors: list[str] = []

    for cmd in deny_cmds:
        r_agy = run_cmd(
            [sys.executable, guard, "--driver", "agy"],
            env=oss_env,
            stdin=json.dumps({"toolCall": {"args": {"CommandLine": cmd}}}),
        )
        if r_agy.returncode != 0 or json.loads(r_agy.stdout).get("decision") != "deny":
            errors.append(f"agy did not deny {cmd!r}: {r_agy.stdout.strip()}")
        for driver in ("codex", "claude"):
            r_exit = run_cmd(
                [sys.executable, guard, "--driver", driver],
                env=oss_env,
                stdin=json.dumps({"tool_input": {"command": cmd}}),
            )
            # argparse also exits 2, so a rejected driver must not count as a block.
            if r_exit.returncode != 2 or "usage:" in r_exit.stderr:
                errors.append(f"{driver} did not block (rc=2) {cmd!r}: rc={r_exit.returncode}")

    for cmd in ask_cmds:
        r_agy = run_cmd(
            [sys.executable, guard, "--driver", "agy"],
            env=oss_env,
            stdin=json.dumps({"toolCall": {"args": {"CommandLine": cmd}}}),
        )
        if r_agy.returncode != 0 or json.loads(r_agy.stdout).get("decision") != "ask":
            errors.append(f"agy did not ask on {cmd!r}: {r_agy.stdout.strip()}")
        for driver in ("codex", "claude"):
            r_exit = run_cmd(
                [sys.executable, guard, "--driver", driver],
                env=oss_env,
                stdin=json.dumps({"tool_input": {"command": cmd}}),
            )
            # argparse also exits 2, so a rejected driver must not count as a block.
            if r_exit.returncode != 2 or "usage:" in r_exit.stderr:
                errors.append(f"{driver} did not block ask-cmd {cmd!r}: rc={r_exit.returncode}")

    for cmd in allow_cmds:
        r_agy = run_cmd(
            [sys.executable, guard, "--driver", "agy"],
            env=oss_env,
            stdin=json.dumps({"toolCall": {"args": {"CommandLine": cmd}}}),
        )
        if r_agy.returncode != 0 or json.loads(r_agy.stdout).get("decision") != "allow":
            errors.append(f"agy false-denied {cmd!r}: {r_agy.stdout.strip()}")
        for driver in ("codex", "claude"):
            r_exit = run_cmd(
                [sys.executable, guard, "--driver", driver],
                env=oss_env,
                stdin=json.dumps({"tool_input": {"command": cmd}}),
            )
            # argparse also exits 2, so a rejected driver must not count as a block.
            if r_exit.returncode != 0 or "usage:" in r_exit.stderr:
                errors.append(f"{driver} false-blocked {cmd!r}: rc={r_exit.returncode}")

    # Disk-headroom negative control (generic OSS defaults)
    low_env = dict(oss_env, AGENT_MIN_BUILD_FREE_GIB="999999999")
    r_disk = run_cmd(
        [sys.executable, guard, "--driver", "agy"],
        env=low_env,
        stdin=json.dumps({"toolCall": {"args": {"CommandLine": "cargo build --release"}}}),
    )
    if r_disk.returncode != 0 or json.loads(r_disk.stdout).get("decision") != "deny":
        errors.append(f"disk headroom guard failed: {r_disk.stdout.strip()}")

    # High CPU load negative control under generic OSS defaults + cleanup/echo allow controls
    load_env = dict(oss_env, AGENT_MAX_BUILD_LOAD_PER_CORE="0.0001")
    for heavy_cmd in ("cargo build --release", "xcodebuild test -scheme App"):
        r_agy_load = run_cmd(
            [sys.executable, guard, "--driver", "agy"],
            env=load_env,
            stdin=json.dumps({"toolCall": {"args": {"CommandLine": heavy_cmd}}}),
        )
        agy_payload = json.loads(r_agy_load.stdout) if r_agy_load.stdout.strip() else {}
        if r_agy_load.returncode != 0 or agy_payload.get("decision") != "deny" or "linked worker" not in agy_payload.get("reason", ""):
            errors.append(f"agy generic CPU load guard failed for {heavy_cmd!r}: {r_agy_load.stdout.strip()}")
        for driver in ("codex", "claude"):
            r_drv_load = run_cmd(
                [sys.executable, guard, "--driver", driver],
                env=load_env,
                stdin=json.dumps({"tool_input": {"command": heavy_cmd}}),
            )
            if r_drv_load.returncode != 2 or "usage:" in r_drv_load.stderr or "linked worker" not in r_drv_load.stderr:
                errors.append(f"{driver} generic CPU load guard failed for {heavy_cmd!r}: rc={r_drv_load.returncode}")
    for safe_under_load in (
        "container ls",
        "container stop abc123",
        "container builder stop",
        "xcrun simctl shutdown all",
        "bash scripts/custom-heavy.sh",
        'git commit -m "fix container run and cargo test"',
        'echo "xcodebuild test"',
    ):
        r_safe = run_cmd(
            [sys.executable, guard, "--driver", "agy"],
            env=load_env,
            stdin=json.dumps({"toolCall": {"args": {"CommandLine": safe_under_load}}}),
        )
        if r_safe.returncode != 0 or json.loads(r_safe.stdout).get("decision") != "allow":
            errors.append(f"resource guard false-blocked safe command {safe_under_load!r}: {r_safe.stdout.strip()}")

    # Local overlay fixture test (AGENT_OS_LOCAL_GUARD_JSON)
    overlay_cases_count = 0
    with tempfile.TemporaryDirectory() as td_guard:
        guard_cfg_path = Path(td_guard) / "guard.json"
        guard_cfg_data = {
            "blocked_gh_orgs": ["acme-corp"],
            "container_heavy_scripts": ["project-eval.py"],
            "local_heavy_scripts": ["custom-heavy.sh"],
            "offload_hosts": ["worker-a", "worker-b"],
        }
        guard_cfg_path.write_text(json.dumps(guard_cfg_data), encoding="utf-8")
        ov_env = dict(oss_env, AGENT_OS_LOCAL_GUARD_JSON=str(guard_cfg_path))
        ov_load_env = dict(ov_env, AGENT_MAX_BUILD_LOAD_PER_CORE="0.0001")

        for org_cmd in ("gh pr list -R acme-corp/internal-repo", 'bash -c "gh pr list -R acme-corp/internal-repo"'):
            overlay_cases_count += 1
            r_org_agy = run_cmd(
                [sys.executable, guard, "--driver", "agy"],
                env=ov_env,
                stdin=json.dumps({"toolCall": {"args": {"CommandLine": org_cmd}}}),
            )
            org_p = json.loads(r_org_agy.stdout) if r_org_agy.stdout.strip() else {}
            if r_org_agy.returncode != 0 or org_p.get("decision") != "deny" or "acme-corp" not in org_p.get("reason", ""):
                errors.append(f"overlay blocked_gh_orgs missed {org_cmd!r}: {r_org_agy.stdout.strip()}")
            for driver in ("codex", "claude"):
                r_org_d = run_cmd(
                    [sys.executable, guard, "--driver", driver],
                    env=ov_env,
                    stdin=json.dumps({"tool_input": {"command": org_cmd}}),
                )
                if r_org_d.returncode != 2 or "usage:" in r_org_d.stderr or "acme-corp" not in r_org_d.stderr:
                    errors.append(f"{driver} overlay blocked_gh_orgs missed {org_cmd!r}")

        for ov_heavy in ("cargo build --release", "bash scripts/custom-heavy.sh"):
            overlay_cases_count += 1
            r_ov_agy = run_cmd(
                [sys.executable, guard, "--driver", "agy"],
                env=ov_load_env,
                stdin=json.dumps({"toolCall": {"args": {"CommandLine": ov_heavy}}}),
            )
            ov_p = json.loads(r_ov_agy.stdout) if r_ov_agy.stdout.strip() else {}
            if r_ov_agy.returncode != 0 or ov_p.get("decision") != "deny" or "worker-a/worker-b" not in ov_p.get("reason", ""):
                errors.append(f"overlay load/offload guard failed for {ov_heavy!r}: {r_ov_agy.stdout.strip()}")
            for driver in ("codex", "claude"):
                r_ov_d = run_cmd(
                    [sys.executable, guard, "--driver", driver],
                    env=ov_load_env,
                    stdin=json.dumps({"tool_input": {"command": ov_heavy}}),
                )
                if r_ov_d.returncode != 2 or "usage:" in r_ov_d.stderr or "worker-a/worker-b" not in r_ov_d.stderr:
                    errors.append(f"{driver} overlay offload_hosts failed for {ov_heavy!r}")

        # Deterministic matrix tests for macOS memory/swap pressure, Linux MemAvailable, and Apple container serialization
        import importlib.util

        spec = importlib.util.spec_from_file_location("guard_command_selftest", guard)
        assert spec and spec.loader
        gm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gm)
        healthy_mac = {
            "platform": "darwin",
            "cpu_count": 10,
            "load1": 2.0,
            "free_disk_gib": 30.0,
            "mem_total_gib": 16.0,
            "swap_used_gib": 2.0,
            "vm_pressure_level": 1,
            "mem_avail_mib": None,
            "running_containers": [],
            "buildkit_mem_gib": None,
        }
        empty_cfg: dict[str, list[str]] = {
            "blocked_gh_orgs": [],
            "container_heavy_scripts": [],
            "local_heavy_scripts": [],
            "offload_hosts": [],
        }
        resource_cases = [
            ("mac critical pressure blocks cargo", "cargo test", {**healthy_mac, "vm_pressure_level": 4}, empty_cfg, "deny"),
            ("mac warn+high swap blocks swift", "swift test", {**healthy_mac, "vm_pressure_level": 2, "swap_used_gib": 10.0}, empty_cfg, "deny"),
            ("mac normal+stale swap allows cargo", "cargo test", {**healthy_mac, "vm_pressure_level": 1, "swap_used_gib": 10.0}, empty_cfg, "allow"),
            (
                "mac 16GB overlapping container blocks container run",
                "container run --rm rust:1-trixie cargo test",
                {**healthy_mac, "running_containers": [{"id": "a7af511e", "image": "rust-builder:trixie", "mem_gib": 8.0}], "buildkit_mem_gib": 12.0},
                empty_cfg,
                "deny",
            ),
            (
                "mac 16GB generic defaults allow unconfigured script under container",
                "python3 tools/project-eval.py --gate release",
                {**healthy_mac, "running_containers": [{"id": "92a90cb3", "image": "rust:1-trixie", "mem_gib": 3.0}]},
                empty_cfg,
                "allow",
            ),
            (
                "mac 16GB overlay container_heavy_scripts blocks project-eval.py",
                "python3 tools/project-eval.py --gate release",
                {**healthy_mac, "running_containers": [{"id": "92a90cb3", "image": "rust:1-trixie", "mem_gib": 3.0}]},
                guard_cfg_data,
                "deny",
            ),
            (
                "mac buildkit-only allows container build",
                "container build .",
                {**healthy_mac, "running_containers": [], "buildkit_mem_gib": 12.0},
                empty_cfg,
                "allow",
            ),
            (
                "mac cleanup allowed under critical pressure",
                "container stop a7af511e",
                {**healthy_mac, "load1": 90.0, "vm_pressure_level": 4, "running_containers": [{"id": "a7af511e", "image": "x", "mem_gib": 8.0}]},
                empty_cfg,
                "allow",
            ),
            (
                "linux low MemAvailable blocks cargo",
                "cargo build",
                {**healthy_mac, "platform": "linux", "mem_total_gib": 6.0, "mem_avail_mib": 400.0, "vm_pressure_level": None},
                empty_cfg,
                "deny",
            ),
            (
                "linux healthy MemAvailable allows cargo",
                "cargo build",
                {**healthy_mac, "platform": "linux", "mem_total_gib": 6.0, "mem_avail_mib": 4100.0, "vm_pressure_level": None},
                empty_cfg,
                "allow",
            ),
        ]
        for label, cmd_str, fake_metrics, cfg_arg, expected_dec in resource_cases:
            dec, _ = gm.check_command(cmd_str, metrics=fake_metrics, local_cfg=cfg_arg)
            if dec != expected_dec:
                errors.append(f"resource matrix {label!r}: expected {expected_dec!r}, got {dec!r}")

        # Negative controls: non-UTF-8 local/guard.json and non-dict stdin JSON must never crash
        bad_guard_path = Path(td_guard) / "bad-utf8-guard.json"
        bad_guard_path.write_bytes(b"\xff\xfe\x00not-utf8")
        bad_utf_env = dict(oss_env, AGENT_OS_LOCAL_GUARD_JSON=str(bad_guard_path))
        r_bad_ok = run_cmd(
            [sys.executable, guard, "--driver", "agy"],
            env=bad_utf_env,
            stdin=json.dumps({"toolCall": {"args": {"CommandLine": "git status -sb"}}}),
        )
        r_bad_deny = run_cmd(
            [sys.executable, guard, "--driver", "agy"],
            env=bad_utf_env,
            stdin=json.dumps({"toolCall": {"args": {"CommandLine": "rm -rf /"}}}),
        )
        if r_bad_ok.returncode != 0 or json.loads(r_bad_ok.stdout).get("decision") != "allow":
            errors.append(f"non-UTF-8 guard.json crashed/blocked safe cmd: rc={r_bad_ok.returncode} {r_bad_ok.stderr.strip()}")
        if r_bad_deny.returncode != 0 or json.loads(r_bad_deny.stdout).get("decision") != "deny":
            errors.append(f"non-UTF-8 guard.json failed to enforce core deny: rc={r_bad_deny.returncode}")
        for raw_stdin in ("[]", "null", "123", '"hello"', '{"toolCall": null}', '{"tool_input": []}'):
            overlay_cases_count += 1
            for driver in ("agy", "codex", "claude"):
                r_nd = run_cmd([sys.executable, guard, "--driver", driver], env=oss_env, stdin=raw_stdin)
                if r_nd.returncode != 0:
                    errors.append(f"{driver} crashed on non-dict stdin {raw_stdin!r}: rc={r_nd.returncode} {r_nd.stderr.strip()}")
                elif driver == "agy" and json.loads(r_nd.stdout).get("decision") != "allow":
                    errors.append(f"agy unexpected decision on {raw_stdin!r}: {r_nd.stdout.strip()}")

    if errors:
        return "fail", "; ".join(errors[:5])
    total = len(deny_cmds) + len(ask_cmds) + len(allow_cmds) + 1 + 2 + 7 + overlay_cases_count + len(resource_cases) + 2
    return "pass", f"guard-command verified across agy+codex+claude (generic OSS + local/guard.json + malformed/non-dict resilience, {total} cases)"


def selftest_stop_verify(root: Path) -> tuple[str, str]:
    hook = str(root / "hooks/stop-verify.py")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        run_cmd(["git", "init", "-q"], cwd=p)
        # 1. Clean repo -> allow ({})
        r_clean = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_clean.stdout) != {}:
            errors.append(f"clean repo expected {{}}, got {r_clean.stdout.strip()}")
        # 2. Broken .py -> continue
        (p / "bad.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
        r_py = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_py.stdout).get("decision") != "continue":
            errors.append(f"broken .py not caught: {r_py.stdout.strip()}")
        # 3. continuationActive anti-loop -> {}
        r_loop = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps(
                {"terminationReason": "NO_TOOL_CALL", "continuationActive": True, "cwd": str(p)}
            ),
        )
        if json.loads(r_loop.stdout) != {}:
            errors.append(f"continuationActive did not stop loop: {r_loop.stdout.strip()}")
        (p / "bad.py").unlink()
        # 4. Broken .sh -> continue
        (p / "bad.sh").write_text("#!/usr/bin/env bash\nif true; then\n", encoding="utf-8")
        r_sh = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_sh.stdout).get("decision") != "continue":
            errors.append(f"broken .sh not caught: {r_sh.stdout.strip()}")
        (p / "bad.sh").unlink()
        # 5. Broken .json -> continue
        (p / "bad.json").write_text('{"unclosed": [1, 2}\n', encoding="utf-8")
        r_js = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_js.stdout).get("decision") != "continue":
            errors.append(f"broken .json not caught: {r_js.stdout.strip()}")
        (p / "bad.json").unlink()
        # 6. Broken .toml -> continue
        (p / "bad.toml").write_text("[broken\nx = 1\n", encoding="utf-8")
        r_tm = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_tm.stdout).get("decision") != "continue":
            errors.append(f"broken .toml not caught: {r_tm.stdout.strip()}")
        (p / "bad.toml").unlink()
        # 7. Broken .swift -> continue (when swiftc is installed)
        if shutil.which("swiftc"):
            (p / "bad.swift").write_text("func broken( {\n", encoding="utf-8")
            r_sw = run_cmd(
                [sys.executable, hook],
                stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
            )
            if json.loads(r_sw.stdout).get("decision") != "continue":
                errors.append(f"broken .swift not caught: {r_sw.stdout.strip()}")
            (p / "bad.swift").unlink()
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "stop-verify verified (clean, anti-loop, bad .py/.sh/.json/.toml/.swift)"


def selftest_secret_scan(root: Path) -> tuple[str, str]:
    scanner = str(root / "scripts/secret-scan.sh")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        run_cmd(["git", "init", "-q"], cwd=p)
        # 1. Clean staged file passes
        (p / "ok.txt").write_text("hello world\n", encoding="utf-8")
        run_cmd(["git", "add", "ok.txt"], cwd=p)
        r_ok = run_cmd([scanner, "--staged"], cwd=p)
        if r_ok.returncode != 0:
            errors.append(f"clean repo failed: {r_ok.stderr.strip()}")
        # Exercise the same files through staged, working-tree and history scans.
        digest = "A" * 43 + "="
        prefix = "golang.zx2c4.com/wireguard v0.0.0-20260101000000-0123456789ab"
        sums = f"{prefix} h1:{digest}\n{prefix}/go.mod h1:{digest}\n"
        manifests = ("go.sum", "sub/go.sum", "with spaces/go.sum", "café/go.sum")
        for path in manifests:
            (p / path).parent.mkdir(exist_ok=True)
            (p / path).write_text(sums, encoding="utf-8")
        run_cmd(["git", "add", *manifests], cwd=p)
        if run_cmd([scanner, "--staged"], cwd=p).returncode:
            errors.append("public Go module checksums rejected in go.sum")
        elif run_cmd(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                      "commit", "-qm", "Add module checksums"], cwd=p).returncode:
            errors.append("could not commit clean checksum fixture")
        elif run_cmd([scanner, "--history"], cwd=p).returncode:
            errors.append("public Go module checksums rejected in history")
        for path, clean, content in (
            ("go.sum", True, sums.replace("v0.0.0", "v0.1.0")),
            ("sub/go.sum", False, sums + "PrivateKey = " + digest + "\n"),
            ("go.sum", False, sums + f"{prefix} h1:{digest} extra\n"),
            ("sub/settings.txt", False, sums),
        ):
            (p / path).write_text(content, encoding="utf-8")
            if path.endswith(".txt"):
                run_cmd(["git", "add", path], cwd=p)
            result = run_cmd([scanner], cwd=p)
            if result.returncode != (0 if clean else 1) or digest in result.stderr:
                errors.append(f"unexpected checksum handling or unredacted diagnostics for {path}")
            if path.endswith(".txt"):
                run_cmd(["git", "rm", "--cached", "-q", path], cwd=p)
            else:
                (p / path).write_text(sums, encoding="utf-8")
        # 2. Staged .env in EXTERNAL repo fails (regression for REPO_ROOT bug)
        (p / ".env").write_text("DUMMY=1\n", encoding="utf-8")
        run_cmd(["git", "add", "-f", ".env"], cwd=p)
        r_env = run_cmd([scanner, "--staged"], cwd=p)
        if r_env.returncode == 0:
            errors.append("staged .env in external repo was missed")
        run_cmd(["git", "reset", "-q", "HEAD", ".env"], cwd=p)
        (p / ".env").unlink()
        # 3. Staged secret value fails
        (p / "cfg.py").write_text("api" + "_key = \"sk-live-" + "synthetic999999\"\n", encoding="utf-8")
        run_cmd(["git", "add", "cfg.py"], cwd=p)
        r_sec = run_cmd([scanner, "--staged"], cwd=p)
        if r_sec.returncode == 0:
            errors.append("staged hardcoded secret was missed")
        run_cmd(["git", "reset", "-q", "HEAD", "cfg.py"], cwd=p)
        (p / "cfg.py").unlink()
        # 4. Optional local/guard.json blocked_path_patterns overlay works cleanly
        ov_cfg = p / "guard.json"
        ov_cfg.write_text(json.dumps({"blocked_path_patterns": ["/custom-ledger.yaml"]}), encoding="utf-8")
        (p / "custom-ledger.yaml").write_text("entries: []\n", encoding="utf-8")
        run_cmd(["git", "add", "custom-ledger.yaml"], cwd=p)
        env_oss = {**os.environ, "AGENT_OS_LOCAL_GUARD_JSON": ""}
        env_ov = {**os.environ, "AGENT_OS_LOCAL_GUARD_JSON": str(ov_cfg)}
        if run_cmd([scanner, "--staged"], cwd=p, env=env_oss).returncode != 0:
            errors.append("secret-scan false-blocked custom path without guard.json overlay")
        if run_cmd([scanner, "--staged"], cwd=p, env=env_ov).returncode == 0:
            errors.append("secret-scan missed blocked_path_patterns from guard.json overlay")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "secret-scan verified on external repo (Go checksums, redaction, .env, hardcoded secret, guard.json overlay)"


def selftest_pii_scan(root: Path) -> tuple[str, str]:
    scanner = str(root / "scripts/pii-scan.py")
    errors: list[str] = []
    oss_env = {**os.environ, "AGENT_OS_LOCAL_PII_JSON": ""}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        bad_cases = {
            "acct.md": "Bank account 123-45678\n",
            "ssn.md": "Taxpayer ID 123-45-6789\n",
            "spoiler.md": "Hidden ||98765||\n",
            "shares.md": "Vesting 250 RSUs next quarter\n",
            "statement.md": "Statement shows $12,345.67\n",
            "holding.md": "Checking balance is $18,500 today\n",
        }
        for name, content in bad_cases.items():
            f = p / name
            f.write_text(content, encoding="utf-8")
            r = run_cmd([sys.executable, scanner, str(f)], env=oss_env)
            if r.returncode == 0:
                errors.append(f"pii-scan missed {name}")
        good = p / "safe.md"
        good.write_text(
            "Policy buffer ceiling $50,000; cash balance > 0 (~$5 min); workout ||87.5 kg||\n",
            encoding="utf-8",
        )
        r_ok = run_cmd([sys.executable, scanner, str(good)], env=oss_env)
        if r_ok.returncode != 0:
            errors.append(f"pii-scan false-flagged safe policy text: {r_ok.stderr.strip()}")

        # Optional local/pii.json overlay: custom pattern, extra currency, extra scope + non-UTF-8 safety
        pii_cfg = p / "pii.json"
        pii_cfg.write_text(
            json.dumps({
                "extra_currencies": ["CHF"],
                "extra_holding_terms": ["trust account"],
                "extra_scope_patterns": ["^private-notes/"],
                "extra_patterns": [{"kind": "custom_id", "regex": r"\bCUST-\d{6}\b"}],
            }),
            encoding="utf-8",
        )
        ov_env = {**os.environ, "AGENT_OS_LOCAL_PII_JSON": str(pii_cfg)}
        custom_f = p / "custom.md"
        custom_f.write_text("Client record CUST-123456\n", encoding="utf-8")
        if run_cmd([sys.executable, scanner, str(custom_f)], env=oss_env).returncode != 0:
            errors.append("pii-scan false-flagged custom pattern without local/pii.json")
        if run_cmd([sys.executable, scanner, str(custom_f)], env=ov_env).returncode == 0:
            errors.append("pii-scan missed extra_patterns from local/pii.json")
        cur_f = p / "chf.md"
        cur_f.write_text("Trust account has 45,000 CHF today\n", encoding="utf-8")
        if run_cmd([sys.executable, scanner, str(cur_f)], env=ov_env).returncode == 0:
            errors.append("pii-scan missed extra_currencies/extra_holding_terms from local/pii.json")
        bad_cfg = p / "bad.json"
        bad_cfg.write_bytes(b"\xff\xfe\x00invalid")
        if run_cmd([sys.executable, scanner, str(good)], env={**os.environ, "AGENT_OS_LOCAL_PII_JSON": str(bad_cfg)}).returncode != 0:
            errors.append("pii-scan crashed on non-UTF-8 local/pii.json")

        r_scope = run_cmd(
            [
                sys.executable, "-c",
                "import importlib.util; "
                f"spec = importlib.util.spec_from_file_location('ps', {scanner!r}); "
                "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
                "assert m.matches_pii_scope('skills/demo/SKILL.md'); "
                "assert m.matches_pii_scope('private-notes/a.md'); "
                "assert not m.matches_pii_scope('src/app.py')",
            ],
            env=ov_env,
        )
        if r_scope.returncode != 0:
            errors.append(f"pii-scan scope overlay failed: {r_scope.stderr.strip()}")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "pii-scan verified (6 generic leak kinds + safe controls + local/pii.json overlay + non-UTF-8 safety)"


def selftest_pre_push(root: Path) -> tuple[str, str]:
    hook = str(root / "scripts/pre-push.sh")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        run_cmd(["git", "init", "-q"], cwd=p)
        run_cmd(["git", "config", "user.email", "test@example.com"], cwd=p)
        run_cmd(["git", "config", "user.name", "Test"], cwd=p)
        (p / "clean.txt").write_text("clean content\n", encoding="utf-8")
        run_cmd(["git", "add", "clean.txt"], cwd=p)
        run_cmd(["git", "commit", "-q", "-m", "clean"], cwd=p)
        sha_ok = run_cmd(["git", "rev-parse", "HEAD"], cwd=p).stdout.strip()
        r_ok = run_cmd([hook], cwd=p, stdin=f"refs/heads/main {sha_ok} refs/heads/main {'0'*40}\n")
        if r_ok.returncode != 0:
            errors.append(f"pre-push rejected clean commit: {r_ok.stderr.strip()}")

        (p / "trunc.txt").write_text("a\n[" + "Showing lines 1-10 of 20]\n", encoding="utf-8")
        run_cmd(["git", "add", "trunc.txt"], cwd=p)
        run_cmd(["git", "commit", "-q", "-m", "truncated"], cwd=p)
        sha_bad = run_cmd(["git", "rev-parse", "HEAD"], cwd=p).stdout.strip()
        r_bad = run_cmd([hook], cwd=p, stdin=f"refs/heads/main {sha_bad} refs/heads/main {'0'*40}\n")
        if r_bad.returncode == 0:
            errors.append("pre-push missed truncated Read-view footer")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "pre-push verified (clean + truncated footer negative control)"


def selftest_check_docs(root: Path) -> tuple[str, str]:
    script = str(root / "skills/repo-knowledge-stack/scripts/check-docs.sh")
    res = run_cmd([script, "--self-test", "--json"])
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        return "fail", f"check-docs --self-test --json failed (rc={res.returncode}): {detail}"
    try:
        payload = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        return "fail", f"check-docs --self-test --json emitted invalid JSON: {exc}"
    if payload.get("ok") is not True:
        return "fail", f"check-docs --self-test failed: {payload}"
    return "pass", f"check-docs --self-test --json verified ({payload.get('controls', 0)} controls)"


def selftest_aos_cli(root: Path) -> tuple[str, str]:
    aos = str(root / "bin/aos")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        demo = Path(td) / "demo-app"
        # 1. `aos new` creates a Tier-2 repo with starter banner + badges green on commit #1
        r_new = run_cmd([aos, "new", str(demo), "--tier", "2", "--visibility", "public", "--json"])
        if r_new.returncode != 0:
            return "fail", f"aos new failed: {(r_new.stderr or r_new.stdout).strip()}"
        if not (demo / "assets/demo-app-banner.svg").is_file():
            errors.append("aos new Tier 2 did not stamp assets/demo-app-banner.svg")
        r_doc = run_cmd([aos, "doctor", str(demo), "--run-invariants", "--json"])
        if r_doc.returncode != 0:
            errors.append(f"fresh aos new repo failed doctor: {(r_doc.stdout or r_doc.stderr).strip()[:300]}")

        # 1b. Deleting the stamped banner asset must fail `aos doctor` (proves gate enforcement)
        banner_bytes = (demo / "assets/demo-app-banner.svg").read_bytes()
        (demo / "assets/demo-app-banner.svg").unlink()
        if run_cmd([aos, "doctor", str(demo), "--json"]).returncode == 0:
            errors.append("aos doctor missed deleted README hero banner on Tier-2 repo")
        (demo / "assets/demo-app-banner.svg").write_bytes(banner_bytes)

        # 2. Tampering a synced gate fails `aos gates sync --check`
        gate_file = demo / "scripts/check-docs.sh"
        gate_file.write_text(gate_file.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")
        r_drift = run_cmd([aos, "gates", "sync", str(demo), "--check", "--json"])
        if r_drift.returncode == 0:
            errors.append("aos gates sync --check missed tampered gate drift")

        # 3. `aos gates sync` repairs drift cleanly
        r_fix = run_cmd([aos, "gates", "sync", str(demo), "--json"])
        if r_fix.returncode != 0 or run_cmd([aos, "gates", "sync", str(demo), "--check"]).returncode != 0:
            errors.append("aos gates sync did not repair gate drift")

        # 4. Capitalized Docs/ fails `aos doctor`
        (demo / "Docs").mkdir()
        r_bad = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_bad.returncode == 0:
            errors.append("aos doctor missed capitalized Docs/ directory")
        (demo / "Docs").rmdir()

        # 4b. Active DECISIONS.md size cap + God-file diff ratchet stamped on Tier 2
        contract_txt = (demo / ".agents/contract.toml").read_text(encoding="utf-8")
        if "decisions_max_bytes = 20480" not in contract_txt or "god_file_max_lines = 2000" not in contract_txt:
            errors.append("aos new Tier 2 did not enable decisions_max_bytes=20480 and god_file_max_lines=2000")
        orig_dec = (demo / "DECISIONS.md").read_text(encoding="utf-8")
        (demo / "DECISIONS.md").write_text(orig_dec + ("\n" + ("x" * 100)) * 220, encoding="utf-8")
        r_dec_bad = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_dec_bad.returncode == 0 or "DECISIONS-ARCHIVE.md" not in r_dec_bad.stdout:
            errors.append("aos doctor missed oversized DECISIONS.md (>20480B)")
        (demo / "DECISIONS.md").write_text(orig_dec, encoding="utf-8")

        run_cmd(["git", "-C", str(demo), "config", "user.email", "t@example.com"])
        run_cmd(["git", "-C", str(demo), "config", "user.name", "T"])
        big_lines = [f"V_{i} = {i}" for i in range(2005)]
        (demo / "big.py").write_text("\n".join(big_lines) + "\n", encoding="utf-8")
        run_cmd(["git", "-C", str(demo), "add", "-A"])
        run_cmd(["git", "-C", str(demo), "commit", "-q", "--no-verify", "-m", "initial"])
        (demo / "big.py").write_text("\n".join(big_lines + ["EXTRA = 1"]) + "\n", encoding="utf-8")
        r_gf_bad = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_gf_bad.returncode == 0 or "codebase-deepen" not in r_gf_bad.stdout:
            errors.append("aos doctor missed god-file diff ratchet violation")
        else:
            gf_chks = {c["id"]: c for c in json.loads(r_gf_bad.stdout)["repos"][0]["checks"]}
            if gf_chks.get("god-file-ratchet", {}).get("status") != "fail":
                errors.append(f"aoslib.probes god-file-ratchet did not fail: {gf_chks.get('god-file-ratchet')}")
        (demo / "big.py").write_text("\n".join(big_lines[:-4] + ["CLEAN = 1"]) + "\n", encoding="utf-8")
        if run_cmd([aos, "doctor", str(demo), "--json"]).returncode != 0:
            errors.append("aos doctor rejected net-negative god-file refactor")
        # Pure `git mv` passes even with `diff.renames=false`
        run_cmd(["git", "-C", str(demo), "add", "big.py"])
        run_cmd(["git", "-C", str(demo), "commit", "-q", "--no-verify", "-m", "shrink"])
        run_cmd(["git", "-C", str(demo), "config", "diff.renames", "false"])
        run_cmd(["git", "-C", str(demo), "mv", "big.py", "moved_big.py"])
        if run_cmd([aos, "doctor", str(demo), "--json"]).returncode != 0:
            errors.append("aos doctor false-flagged pure git mv under diff.renames=false")
        run_cmd(["git", "-C", str(demo), "commit", "-q", "--no-verify", "-m", "rename"])
        # Staged growth on >2000L file fails even when working tree reverts it + dirties unrelated file
        orig_mv = (demo / "moved_big.py").read_text(encoding="utf-8")
        (demo / "moved_big.py").write_text(orig_mv + "STAGED_ONLY_1 = 1\nSTAGED_ONLY_2 = 2\n", encoding="utf-8")
        run_cmd(["git", "-C", str(demo), "add", "moved_big.py"])
        (demo / "moved_big.py").write_text(orig_mv, encoding="utf-8")
        (demo / "README.md").write_text((demo / "README.md").read_text(encoding="utf-8") + "\n", encoding="utf-8")
        r_masked = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_masked.returncode == 0 or "codebase-deepen" not in r_masked.stdout:
            errors.append("aos doctor missed staged god-file growth masked by unrelated dirty file")

        # 5. mode="fork" passes over legacy upstream Docs/, RFC1918 fixture, silent-skip Makefile &
        #    undocumented upstream module, while catching fork-delta syntax/privacy/Docs/ regressions.
        fk = Path(td) / "fork-demo"
        fk.mkdir()
        run_cmd(["git", "init", "-q", "-b", "main", str(fk)])
        run_cmd(["git", "-C", str(fk), "config", "user.email", "t@example.com"])
        run_cmd(["git", "-C", str(fk), "config", "user.name", "T"])
        (fk / "Docs").mkdir()
        (fk / "Docs/PRD.md").write_text("# Upstream\n[Broken](missing.md)\n", encoding="utf-8")
        (fk / "upstream_fixture.txt").write_text("ip = " + ".".join(["192", "168", "8", "8"]) + "\n", encoding="utf-8")
        (fk / "Makefile").write_text("lint:\n\t@echo Skipping.\n", encoding="utf-8")
        (fk / "pyproject.toml").write_text("[project]\nname = 'up'\n", encoding="utf-8")
        (fk / "src/up").mkdir(parents=True)
        (fk / "src/up/__init__.py").write_text("X = 1\n", encoding="utf-8")
        run_cmd(["git", "-C", str(fk), "add", "-A"])
        run_cmd(["git", "-C", str(fk), "commit", "-q", "--no-verify", "-m", "upstream"])
        run_cmd(["git", "-C", str(fk), "branch", "upstream-base"])
        run_cmd([str(root / "scripts/install-git-hooks.sh"), str(fk)])
        (fk / ".agents/rules").mkdir(parents=True)
        (fk / ".agents/contract.toml").write_text(
            '[repo]\ntier = 2\nmode = "fork"\nupstream_ref = "upstream-base"\nvisibility = "public"\n',
            encoding="utf-8",
        )
        (fk / ".agents/rules/fork.md").write_text("# Fork rules\nZero upstream collisions.\n", encoding="utf-8")
        r_fk_ok = run_cmd([aos, "doctor", str(fk), "--json"])
        if r_fk_ok.returncode != 0:
            errors.append(f"mode='fork' clean repo failed aos doctor: {(r_fk_ok.stdout or r_fk_ok.stderr).strip()[:300]}")
        else:
            fk_payload = json.loads(r_fk_ok.stdout)
            if fk_payload["repos"][0].get("mode") != "fork":
                errors.append("mode='fork' missing from aos doctor JSON report")
        # Fork negative control A: bad Python syntax in fork delta
        (fk / "fork_seam.py").write_text("def bad(:\n    pass\n", encoding="utf-8")
        if run_cmd([aos, "doctor", str(fk), "--json"]).returncode == 0:
            errors.append("mode='fork' aos doctor missed SyntaxError in fork delta")
        (fk / "fork_seam.py").unlink()
        # Fork negative control B: staged RFC1918 leak in fork delta
        (fk / "fork_leak.txt").write_text("ip = " + ".".join(["10", "0", "0", "9"]) + "\n", encoding="utf-8")
        run_cmd(["git", "-C", str(fk), "add", "fork_leak.txt"])
        if run_cmd([aos, "doctor", str(fk), "--json"]).returncode == 0:
            errors.append("mode='fork' aos doctor missed staged private IP in fork delta")
        run_cmd(["git", "-C", str(fk), "reset", "-q", "HEAD", "fork_leak.txt"])
        (fk / "fork_leak.txt").unlink()
        # Fork negative control C: fork adds a file inside upstream Docs/
        (fk / "Docs/fork-extra.md").write_text("# Nope\n", encoding="utf-8")
        if run_cmd([aos, "doctor", str(fk), "--json"]).returncode == 0:
            errors.append("mode='fork' aos doctor missed new file inside Docs/")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "aos CLI verified (new -> doctor+invariants, gate drift/repair, Docs/ ban, mode=fork delta controls)"


def selftest_swift_monorepo(root: Path) -> tuple[str, str]:
    aos = str(root / "bin/aos")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "apple-monorepo-demo"
        r_new = run_cmd([aos, "new", str(repo), "--tier", "2", "--visibility", "public", "--json"])
        if r_new.returncode != 0:
            return "fail", f"aos new failed: {(r_new.stderr or r_new.stdout).strip()}"

        # Build a clean Swift monorepo layout: packages/, apps/, tools/, infra/, Config/Base.xcconfig
        (repo / "Config").mkdir()
        base_xcconfig = repo / "Config/Base.xcconfig"
        base_xcconfig.write_text(
            '// Shared build defaults\nSWIFT_VERSION = 6.0\nAPP_BUNDLE_ID_PREFIX = com.example.dev\n#include? "LocalSigning.xcconfig"\n',
            encoding="utf-8",
        )
        (repo / "packages/SharedCore/Sources/SharedCore").mkdir(parents=True)
        (repo / "packages/SharedCore/Package.swift").write_text(
            '// swift-tools-version: 6.0\nimport PackageDescription\nlet package = Package(name: "SharedCore")\n',
            encoding="utf-8",
        )
        (repo / "apps/demoapp/Sources").mkdir(parents=True)
        app_yml = repo / "apps/demoapp/project.yml"
        app_yml.write_text(
            "name: DemoApp\nconfigFiles:\n  Debug: ../../Config/Base.xcconfig\n  Release: ../../Config/Base.xcconfig\n",
            encoding="utf-8",
        )
        app_swift = repo / "apps/demoapp/Sources/DemoApp.swift"
        app_swift.write_text(
            "// DemoApp — entry point.\n// INVARIANT: Zero network calls.\nimport SwiftUI\nstruct DemoApp {}\n",
            encoding="utf-8",
        )
        (repo / "infra/deploy").mkdir(parents=True)
        (repo / "infra/deploy/deploy-wifi.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\n", encoding="utf-8")

        def run_doc() -> tuple[int, dict[str, Any]]:
            r = run_cmd([aos, "doctor", str(repo), "--json"])
            return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}

        # 1. Clean monorepo: detects swift-apple and passes all checks including code-module-headers & probe:swift-apple
        rc, payload = run_doc()
        if rc != 0:
            errors.append(f"clean swift monorepo failed aos doctor: {payload}")
        else:
            r0 = payload["repos"][0]
            if "swift-apple" not in r0.get("ecosystems", []):
                errors.append(f"swift-apple not detected in monorepo: {r0.get('ecosystems')}")
            chk_map = {c["id"]: c for c in r0.get("checks", [])}
            if "1 entry module header(s)" not in chk_map.get("code-module-headers", {}).get("detail", ""):
                errors.append(f"monorepo Swift app entry not checked: {chk_map.get('code-module-headers')}")

        # 2. Negative control A: mandatory `#include "LocalSigning.xcconfig"` without `?`
        base_xcconfig.write_text('#include "LocalSigning.xcconfig"\nSWIFT_VERSION = 6.0\n', encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed mandatory #include LocalSigning.xcconfig")

        # 2b. Negative control A2: LocalSigning.xcconfig included BEFORE default BUNDLE_ID_PREFIX
        base_xcconfig.write_text(
            '#include? "LocalSigning.xcconfig"\nAPP_BUNDLE_ID_PREFIX = com.example.dev\n',
            encoding="utf-8",
        )
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed LocalSigning.xcconfig included before default BUNDLE_ID_PREFIX")

        base_xcconfig.write_text(
            '// Shared build defaults\nSWIFT_VERSION = 6.0\nAPP_BUNDLE_ID_PREFIX = com.example.dev\n#include? "LocalSigning.xcconfig"\n',
            encoding="utf-8",
        )

        # 3. Negative control B: hardcoded YAML `DEVELOPMENT_TEAM:` in project.yml
        app_yml.write_text(
            "name: DemoApp\nconfigFiles:\n  Debug: ../../Config/Base.xcconfig\nsettings:\n  base:\n"
            "    DEVELOPMENT_" + "TEAM: AB12" + "CD34EF\n",
            encoding="utf-8",
        )
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed hardcoded YAML DEVELOPMENT_TEAM in project.yml")

        # 4. Negative control C: monorepo app project.yml missing Base.xcconfig
        app_yml.write_text("name: DemoApp\nsettings:\n  base:\n    SWIFT_VERSION: 6.0\n", encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed app project.yml omitting Base.xcconfig")
        app_yml.write_text(
            "name: DemoApp\nconfigFiles:\n  Debug: ../../Config/Base.xcconfig\n  Release: ../../Config/Base.xcconfig\n",
            encoding="utf-8",
        )

        # 5. Negative control D: LocalSigning.xcconfig removed from .gitignore
        gi = repo / ".gitignore"
        orig_gi = gi.read_text(encoding="utf-8")
        gi.write_text(orig_gi.replace("LocalSigning.xcconfig\n", ""), encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed unignored Config/LocalSigning.xcconfig")
        gi.write_text(orig_gi, encoding="utf-8")

        # 6. Negative control E: monorepo app entry missing module doc-header
        app_swift.write_text("import SwiftUI\nstruct DemoApp {}\n", encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("code-module-headers missed undocumented apps/demoapp/Sources/DemoApp.swift")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "swift monorepo verified (ecosystem detection + Base.xcconfig + 6 negative controls)"


def selftest_check_private(root: Path) -> tuple[str, str]:
    script = str(root / "skills/repo-knowledge-stack/scripts/check-private.sh")
    env = os.environ.copy()
    # Verify --self-test does not fail even when REPO_ROOT points to a nonexistent path.
    env["REPO_ROOT"] = "/nonexistent-self-test-root"
    res = run_cmd([script, "--self-test", "--json"], env=env)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        return "fail", f"check-private --self-test --json failed (rc={res.returncode}): {detail}"
    try:
        payload = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        return "fail", f"check-private --self-test --json emitted invalid JSON: {exc}"
    if payload.get("ok") is not True or not {"ok", "root", "files_scanned", "hits"}.issubset(payload.keys()):
        return "fail", f"check-private --self-test --json unexpected payload: {res.stdout.strip()}"
    return "pass", "check-private --self-test --json verified (clean + 5 leaks + invalid regex)"


def selftest_scope(root: Path) -> tuple[str, str]:
    script = str(root / "scripts/check-invariants.py")
    errors: list[str] = []

    # 1. Single scope
    r1 = run_cmd([sys.executable, script, "--root", str(root), "--scope", "hook-command-targets", "--json"])
    if r1.returncode != 0:
        errors.append(f"single scope failed (rc={r1.returncode})")
    else:
        ids1 = [c["id"] for c in json.loads(r1.stdout).get("checks", [])]
        if ids1 != ["hook-command-targets"]:
            errors.append(f"single scope returned unexpected checks: {ids1}")

    # 2. Comma-separated + repeated scopes
    r2 = run_cmd([
        sys.executable, script, "--root", str(root),
        "--scope", "all-script-syntax, hook-command-targets",
        "--scope", "read-footer-guard",
        "--json",
    ])
    if r2.returncode != 0:
        errors.append(f"multi scope failed (rc={r2.returncode})")
    else:
        ids2 = [c["id"] for c in json.loads(r2.stdout).get("checks", [])]
        if ids2 != ["all-script-syntax", "hook-command-targets", "read-footer-guard"]:
            errors.append(f"multi scope returned unexpected checks: {ids2}")

    # 3. Unknown scope -> rc=2 and empty stdout
    r3 = run_cmd([sys.executable, script, "--root", str(root), "--scope", "unknown-scope-xyz", "--json"])
    if r3.returncode != 2 or r3.stdout.strip():
        errors.append(f"unknown scope expected rc=2 & empty stdout, got rc={r3.returncode} stdout={r3.stdout!r}")

    # 4. Empty scope -> rc=2
    r4 = run_cmd([sys.executable, script, "--root", str(root), "--scope", " , ", "--json"])
    if r4.returncode != 2:
        errors.append(f"empty scope expected rc=2, got rc={r4.returncode}")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "scope filtering verified (single, comma+repeated, unknown rc=2, empty rc=2)"


def selftest_skill_budget(root: Path) -> tuple[str, str]:
    script = str(root / "scripts/check-invariants.py")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        base_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}

        # 1. Valid minimal skills -> pass
        (p / "skills/alpha").mkdir(parents=True)
        (p / "skills/alpha/SKILL.md").write_text(
            "---\nname: alpha\ndescription: Short trigger for alpha.\n---\n# Alpha\n",
            encoding="utf-8",
        )
        r_ok = run_cmd([sys.executable, script, "--root", str(p), "--scope", "skill-budget"], env=base_env)
        if r_ok.returncode != 0:
            errors.append(f"valid skills rejected: {(r_ok.stderr or r_ok.stdout).strip()}")

        # 2. Overlong description -> fail
        desc_env = dict(base_env, SKILL_DESC_MAX_CHARS="10")
        r_desc = run_cmd([sys.executable, script, "--root", str(p), "--scope", "skill-budget"], env=desc_env)
        if r_desc.returncode == 0:
            errors.append("overlong skill description was missed")

        # 3. Total index token budget exceeded -> fail
        tok_env = dict(base_env, SKILL_INDEX_MAX_TOKENS="5")
        r_tok = run_cmd([sys.executable, script, "--root", str(p), "--scope", "skill-budget"], env=tok_env)
        if r_tok.returncode == 0:
            errors.append("skill index token overflow was missed")

        # 4. Duplicate skill name (case-insensitive) -> fail
        (p / "skills/alpha-dup").mkdir(parents=True)
        (p / "skills/alpha-dup/SKILL.md").write_text(
            "---\nname: Alpha\ndescription: Duplicate name.\n---\n# Dup\n",
            encoding="utf-8",
        )
        r_dup = run_cmd([sys.executable, script, "--root", str(p), "--scope", "skill-budget"], env=base_env)
        if r_dup.returncode == 0:
            errors.append("duplicate skill name was missed")
        shutil.rmtree(p / "skills/alpha-dup")

        # 5. Unquoted ': ' in YAML description -> fail; double-quoted -> pass
        (p / "skills/beta").mkdir(parents=True)
        (p / "skills/beta/SKILL.md").write_text(
            "---\nname: beta\ndescription: Bad unquoted colon: breaks Pi YAML.\n---\n# Beta\n",
            encoding="utf-8",
        )
        r_yaml_bad = run_cmd([sys.executable, script, "--root", str(p), "--scope", "skill-budget"], env=base_env)
        if r_yaml_bad.returncode == 0:
            errors.append("unquoted YAML colon in skill description was missed")
        (p / "skills/beta/SKILL.md").write_text(
            '---\nname: beta\ndescription: "Good quoted colon: loads in Pi."\n---\n# Beta\n',
            encoding="utf-8",
        )
        r_yaml_ok = run_cmd([sys.executable, script, "--root", str(p), "--scope", "skill-budget"], env=base_env)
        if r_yaml_ok.returncode != 0:
            errors.append(f"quoted YAML colon was rejected: {(r_yaml_ok.stderr or r_yaml_ok.stdout).strip()}")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "skill-budget verified (valid + overlong desc + token cap + duplicate name + YAML colon)"


def _copy_isolated_agents(root: Path, dest: Path) -> None:
    """Copy a pure tracked working tree of root into dest without local/ overlay or skill symlinks."""
    root_resolved = root.resolve()
    skills_resolved = (root_resolved / "skills").resolve()
    root_skip = {".git", "__pycache__", "reports", "local", ".generated", ".local-skill-links"}

    def _ignore(dirpath: str, names: list[str]) -> set[str]:
        dp = Path(dirpath).resolve()
        ignored = {n for n in names if n == "__pycache__"}
        if dp == root_resolved:
            ignored.update(n for n in names if n in root_skip)
        elif dp == skills_resolved:
            ignored.update(n for n in names if (dp / n).is_symlink())
        return ignored

    shutil.copytree(root, dest, symlinks=True, ignore=_ignore)
    run_cmd(["git", "init", "-q", str(dest)])
    run_cmd(["git", "-C", str(dest), "config", "user.email", "t@example.com"])
    run_cmd(["git", "-C", str(dest), "config", "user.name", "T"])
    run_cmd(["git", "-C", str(dest), "add", "-A"])
    run_cmd(["git", "-C", str(dest), "commit", "-q", "--no-verify", "-m", "baseline"])


def selftest_sync_isolated_home(root: Path) -> tuple[str, str]:
    errors: list[str] = []
    # 0. Fresh host with no ~/.codex, ~/.gemini, ~/.claude: sync --apply must pass without creating ~/.codex
    with tempfile.TemporaryDirectory() as fresh_td:
        fresh_h = Path(fresh_td).resolve()
        fresh_agents = fresh_h / ".agents"
        _copy_isolated_agents(root, fresh_agents)
        fresh_env = os.environ.copy()
        fresh_env["HOME"] = str(fresh_h)
        fresh_env["XDG_CONFIG_HOME"] = str(fresh_h / ".config")
        fresh_env["XDG_DATA_HOME"] = str(fresh_h / ".local/share")
        fresh_env["XDG_STATE_HOME"] = str(fresh_h / ".local/state")
        fresh_env.pop("GIT_CONFIG_GLOBAL", None)
        fresh_env.pop("CODEX_HOME", None)
        fresh_env["AGENT_OS_SKIP_SELF_TEST"] = "1"
        r_fresh = run_cmd([str(fresh_agents / "sync.sh"), "--apply"], env=fresh_env)
        if r_fresh.returncode != 0:
            errors.append(f"fresh-host sync --apply failed: {(r_fresh.stderr or r_fresh.stdout).strip()}")
        if (fresh_h / ".codex").exists():
            errors.append("fresh-host sync --apply unexpectedly created ~/.codex (check_codex_execpolicy leaked CODEX_HOME)")

    with tempfile.TemporaryDirectory() as fake_home:
        fh = Path(fake_home).resolve()
        # A disposable checkout, commit baseline so git status can verify clean overlay exclusion
        home_agents = fh / ".agents"
        _copy_isolated_agents(root, home_agents)
        for hook in ("pre-commit", "pre-push"):
            (home_agents / ".git/hooks" / hook).unlink(missing_ok=True)
        sync = str(home_agents / "sync.sh")
        (fh / ".codex").mkdir()
        (fh / ".codex/AGENTS.md").write_text("old custom rules\n", encoding="utf-8")
        (fh / ".gemini/config").mkdir(parents=True)
        (fh / ".claude").mkdir()
        claude_settings = fh / ".claude/settings.json"
        other_hook = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other-tool"}]}
        claude_settings.write_text(json.dumps({"theme": "auto", "hooks": {"PreToolUse": [other_hook]}}), encoding="utf-8")

        agy_root = fh / ".t3/userdata/providers/antigravity"
        (agy_root / "prof1/config").mkdir(parents=True)

        # T3 Code >=0.1.17 profile using config/skills.json + a stale redundant config/skills symlink
        prof_json = agy_root / "prof-skills-json"
        (prof_json / "config").mkdir(parents=True)
        valid_skills_json = json.dumps({"entries": [{"path": str(fh / ".gemini/config/skills")}]})
        (prof_json / "config/skills.json").write_text(valid_skills_json + "\n", encoding="utf-8")
        (prof_json / "config/skills").symlink_to(fh / ".gemini/config/skills")

        # Clean profile opted out via .no-hooks (even if a stale hooks.json symlink existed)
        clean_prof = agy_root / "prof-clean"
        (clean_prof / "config").mkdir(parents=True)
        (clean_prof / ".no-hooks").write_text("", encoding="utf-8")
        (clean_prof / "config/mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
        (clean_prof / "config/hooks.json").symlink_to(fh / ".gemini/config/hooks.json")

        # Clean profile auto-detected via settings.json textGenerationModelSelection
        auto_digest = hashlib.sha256(b"antigravity-titles").hexdigest()
        auto_prof = agy_root / auto_digest
        (auto_prof / "config").mkdir(parents=True)
        (auto_prof / "config/mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
        (fh / ".t3/userdata/settings.json").write_text(
            json.dumps({"textGenerationModelSelection": {"instanceId": "antigravity-titles", "model": "default"}}),
            encoding="utf-8",
        )

        env = os.environ.copy()
        env["HOME"] = str(fh)
        env["XDG_CONFIG_HOME"] = str(fh / ".config")
        env["XDG_DATA_HOME"] = str(fh / ".local/share")
        env["XDG_STATE_HOME"] = str(fh / ".local/state")
        env.pop("GIT_CONFIG_GLOBAL", None)
        env["AGENT_OS_SKIP_SELF_TEST"] = "1"
        # Links all point at ~/.agents, so applying from any other checkout must change nothing
        if run_cmd([str(root / "sync.sh"), "--apply"], env=env).returncode == 0 or (fh / ".codex/hooks.json").is_symlink():
            errors.append("sync --apply linked harnesses although ~/.agents is a different checkout")

        # Codex skips untrusted hooks, so trust the guard the way a user would (no-op without Codex)
        (fh / ".codex/hooks.json").symlink_to(home_agents / "hooks/codex-hooks.json")
        sys.path.insert(0, str(root))
        from aoslib.probes import codex_guard_hook

        guard = codex_guard_hook(fh)
        codex_config = fh / ".codex/config.toml"
        if guard is not None:
            if guard.get("trustStatus") != "untrusted":
                errors.append(f"expected Codex to report a new hook as untrusted, got {guard.get('trustStatus')}")
            codex_config.write_text(
                f"[hooks.state.{json.dumps(guard.get('key', ''))}]\ntrusted_hash = {json.dumps(guard.get('currentHash', ''))}\n",
                encoding="utf-8",
            )

        # A host-local skill whose disk is unplugged keeps its links
        (home_agents / "skills/unplugged-skill").unlink(missing_ok=True)
        (home_agents / "skills/unplugged-skill").symlink_to("/nonexistent/unplugged-skill")
        (home_agents / ".git/info").mkdir(parents=True, exist_ok=True)
        (home_agents / ".git/info/exclude").write_text("/skills/unplugged-skill\n", encoding="utf-8")

        # Harness directories keep their own skills; dead shared links are pruned
        for harness in (".claude/skills", ".gemini/config/skills"):
            (fh / harness / "own").mkdir(parents=True)
            (fh / harness / "own/SKILL.md").write_text("x", encoding="utf-8")
            (fh / harness / "removed").symlink_to(home_agents / "skills/removed")
            (fh / harness / "unplugged-skill").symlink_to(home_agents / "skills/unplugged-skill")
            (fh / harness / "foreign").symlink_to("/nonexistent/foreign")

        r_apply = run_cmd([sync, "--apply"], env=env)
        if r_apply.returncode != 0:
            errors.append(f"sync --apply failed in fake HOME: {(r_apply.stderr or r_apply.stdout).strip()}")
        else:
            backups = list(fh.glob(".agents-backup-*"))
            if not backups or not (backups[0] / ".codex/AGENTS.md").is_file():
                errors.append("sync --apply did not back up replaced real file")
            # Plain OSS mode: harnesses resolve directly to AGENTS.md, no .generated/AGENTS.effective.md
            if (home_agents / ".generated/AGENTS.effective.md").exists():
                errors.append("plain OSS mode unexpectedly created .generated/AGENTS.effective.md")
            for link in (
                fh / ".codex/AGENTS.md",
                fh / ".gemini/config/AGENTS.md",
                fh / ".gemini/GEMINI.md",
                fh / ".claude/CLAUDE.md",
            ):
                if link.resolve() != (home_agents / "AGENTS.md").resolve():
                    errors.append(f"plain OSS mode: {link} -> {link.resolve()} (expected AGENTS.md)")
            for harness in (".claude/skills", ".gemini/config/skills"):
                skills = fh / harness
                if not (skills / "own/SKILL.md").is_file():
                    errors.append(f"sync --apply dropped a skill owned by {harness}")
                for kept in ("unplugged-skill", "foreign"):
                    if not (skills / kept).is_symlink():
                        errors.append(f"sync --apply pruned the {kept} link in {harness}")
                if (skills / "removed").is_symlink():
                    errors.append(f"sync --apply kept a dead shared link in {harness}")
                if (skills / "never-repeat").readlink() != fh / ".agents/skills/never-repeat":
                    errors.append(f"sync --apply did not link shared skills into {harness}")
                (skills / "never-repeat").unlink()
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append(f"sync --check missed an unlinked skill in {harness}")
                (skills / "never-repeat").symlink_to(fh / ".agents/skills/never-repeat")
            if not (home_agents / ".git/hooks/pre-commit").is_file():
                errors.append("sync --apply left its own checkout without git hooks")
            # Verify git init.templateDir equips fresh repos with pre-commit + pre-push hooks
            fresh_repo = fh / "fresh-git-repo"
            fresh_repo.mkdir()
            run_cmd(["git", "init", "-q", str(fresh_repo)], env=env)
            for hname in ("pre-commit", "pre-push"):
                if not (fresh_repo / ".git/hooks" / hname).is_file():
                    errors.append(f"git init.templateDir did not install {hname} in fresh repo")
            if (clean_prof / "config/hooks.json").exists() or (clean_prof / "config/hooks.json").is_symlink():
                errors.append("sync --apply left or linked hooks.json in .no-hooks profile")
            if (auto_prof / "config/hooks.json").exists() or (auto_prof / "config/hooks.json").is_symlink():
                errors.append("sync --apply linked hooks.json in textGenerationModelSelection profile")
            # Positive case B: legacy T3 profile without config/skills.json gets config/skills symlink
            legacy_skills = agy_root / "prof1/config/skills"
            if not legacy_skills.is_symlink() or legacy_skills.resolve() != (fh / ".gemini/config/skills").resolve():
                errors.append("sync --apply did not link config/skills for legacy T3 AGY profile")
            # Positive case A: T3 >=0.1.17 profile with config/skills.json drops redundant symlink & does not recreate it
            if (prof_json / "config/skills").exists() or (prof_json / "config/skills").is_symlink():
                errors.append("sync --apply did not remove redundant config/skills symlink alongside config/skills.json")
            if run_cmd([sync, "--check", "--home-only"], env=env).returncode != 0:
                errors.append("sync --check --home-only failed with valid T3 config/skills.json and legacy profile")
            # Duplicate-drift negative control: redundant config/skills symlink alongside valid config/skills.json fails --check
            (prof_json / "config/skills").symlink_to(fh / ".gemini/config/skills")
            if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                errors.append("sync --check missed redundant config/skills symlink alongside config/skills.json")
            if run_cmd([sync, "--apply", "--home-only"], env=env).returncode != 0 or (prof_json / "config/skills").is_symlink():
                errors.append("sync --apply did not clean redundant config/skills symlink on re-apply")
            # Negative case C: broken/unrelated/disabled config/skills.json without config/skills fails --check
            for label, bad_json in (
                ("malformed", "{not-json"),
                ("unrelated", json.dumps({"entries": [{"path": str(fh / "other-skills")}]})),
                ("disabled", json.dumps({"entries": [{"path": str(fh / ".gemini/config/skills"), "enabled": False}]})),
            ):
                (prof_json / "config/skills.json").write_text(bad_json, encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append(f"sync --check accepted {label} T3 config/skills.json without config/skills")
            (prof_json / "config/skills.json").write_text(valid_skills_json + "\n", encoding="utf-8")
            r_check = run_cmd([sync, "--check"], env=env)
            if r_check.returncode != 0:
                errors.append(f"sync --check failed in fake HOME: {(r_check.stderr or r_check.stdout).strip()}")

            if guard is not None:
                trusted = codex_config.read_text(encoding="utf-8")
                codex_config.write_text("", encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append("sync --check passed although Codex ignores the untrusted guard")
                codex_config.write_text(trusted, encoding="utf-8")

            # Claude: merge keeps foreign settings, is idempotent, and drift or bad JSON fails --check
            wire = [sys.executable, str(root / "scripts/wire-claude.py")]
            wired_text = claude_settings.read_text(encoding="utf-8")
            wired = json.loads(wired_text)
            if wired.get("theme") != "auto" or other_hook not in wired["hooks"]["PreToolUse"]:
                errors.append("wire-claude dropped unrelated Claude settings")
            run_cmd([*wire, "--apply"], env=env)
            if claude_settings.read_text(encoding="utf-8") != wired_text:
                errors.append("wire-claude --apply is not idempotent")
            for label, bad in (
                ("missing guard", json.dumps({**wired, "hooks": {"PreToolUse": [other_hook]}})),
                ("stale guard", json.dumps({**wired, "hooks": {"PreToolUse": [
                    *wired["hooks"]["PreToolUse"],
                    {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /old/guard-command.py"}]},
                ]}})),
                ("missing attribution", json.dumps({k: v for k, v in wired.items() if k != "attribution"})),
                ("malformed JSON", "{"),
            ):
                claude_settings.write_text(bad, encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append(f"sync --check missed Claude settings with {label}")
            if run_cmd([*wire, "--apply"], env=env).returncode == 0 or claude_settings.read_text(encoding="utf-8") != "{":
                errors.append("wire-claude overwrote malformed settings.json")
            reordered = {**wired, "hooks": {"PreToolUse": [*wired["hooks"]["PreToolUse"], {"matcher": "Edit", "hooks": []}]}}
            claude_settings.write_text(json.dumps(reordered), encoding="utf-8")
            if run_cmd([*wire, "--check"], env=env).returncode != 0:
                errors.append("wire-claude --check rejects hooks added after the guard")
            claude_settings.write_text(wired_text, encoding="utf-8")

            # Negative control 1: hooks.json planted in clean profile must fail --check
            (clean_prof / "config/hooks.json").symlink_to(fh / ".gemini/config/hooks.json")
            r_neg_hooks = run_cmd([sync, "--check", "--home-only"], env=env)
            if r_neg_hooks.returncode == 0:
                errors.append("sync --check missed hooks.json violation in clean profile")
            (clean_prof / "config/hooks.json").unlink()

            # Negative control 2: non-empty mcp_config.json in clean profile must fail --check
            (clean_prof / "config/mcp_config.json").write_text('{"mcpServers": {"demo": {}}}\n', encoding="utf-8")
            r_neg_mcp = run_cmd([sync, "--check", "--home-only"], env=env)
            if r_neg_mcp.returncode == 0:
                errors.append("sync --check missed non-empty mcp_config.json violation in clean profile")
            (clean_prof / "config/mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
            # Older layouts link the whole directory: replace the link, never write through it
            old = fh / "old-checkout/skills"
            (old / "never-repeat").mkdir(parents=True)
            (old / "never-repeat/SKILL.md").write_text("old", encoding="utf-8")
            for harness, linked_to in ((".claude/skills", old), (".gemini/config/skills", home_agents / "skills")):
                shutil.rmtree(fh / harness)
                (fh / harness).symlink_to(linked_to)
            r_again = run_cmd([sync, "--apply", "--home-only"], env=env)
            if r_again.returncode != 0:
                errors.append(f"sync --apply failed on a whole-directory link: {(r_again.stderr or r_again.stdout).strip()}")
            for source in (old, home_agents / "skills"):
                if (source / "never-repeat").is_symlink() or not (source / "never-repeat/SKILL.md").is_file():
                    errors.append(f"sync --apply wrote through a directory link into {source}")

            # Local private overlay mode: local/AGENTS.local.md + local/skills/* (directory AND symlinked local)
            local_dir = home_agents / "local"
            (local_dir / "skills/priv-ops").mkdir(parents=True)
            (local_dir / "AGENTS.local.md").write_text("## Local Rules\n- Private rule one.\n", encoding="utf-8")
            (local_dir / "skills/priv-ops/SKILL.md").write_text(
                "---\nname: priv-ops\ndescription: Private local ops skill.\n---\n# Priv Ops\n",
                encoding="utf-8",
            )
            r_ov = run_cmd([sync, "--apply"], env=env)
            if r_ov.returncode != 0:
                errors.append(f"sync --apply failed in local/ overlay mode: {(r_ov.stderr or r_ov.stdout).strip()}")
            else:
                eff = home_agents / ".generated/AGENTS.effective.md"
                if not eff.is_file() or "Private rule one." not in eff.read_text(encoding="utf-8"):
                    errors.append("local/ overlay mode did not generate .generated/AGENTS.effective.md")
                for link in (
                    fh / ".codex/AGENTS.md",
                    fh / ".gemini/config/AGENTS.md",
                    fh / ".gemini/GEMINI.md",
                    agy_root / "prof1/GEMINI.md",
                    agy_root / "prof1/config/AGENTS.md",
                    fh / ".claude/CLAUDE.md",
                ):
                    if link.resolve() != eff.resolve():
                        errors.append(f"local/ overlay: {link} -> {link.resolve()} (expected {eff.resolve()})")
                for target_link in (
                    home_agents / "skills/priv-ops",
                    fh / ".gemini/config/skills/priv-ops",
                    fh / ".claude/skills/priv-ops",
                ):
                    if not target_link.is_symlink() or target_link.resolve() != (local_dir / "skills/priv-ops").resolve():
                        errors.append(f"local/ overlay did not link local skill at {target_link}")
                if os.readlink(home_agents / "skills/priv-ops") != "../local/skills/priv-ops":
                    errors.append(f"Codex local skill link should be relative, got {os.readlink(home_agents / 'skills/priv-ops')}")
                # Regression: t3-project-icon selftest must never mutate caller's live skills/ symlinks
                r_t3_iso = run_cmd(
                    [sys.executable, str(home_agents / "scripts/check-invariants.py"), "--root", str(home_agents), "--self-test", "--scope", "self-test:t3-project-icon"],
                    env=env,
                )
                if r_t3_iso.returncode != 0 or os.readlink(home_agents / "skills/priv-ops") != "../local/skills/priv-ops":
                    errors.append("self-test:t3-project-icon failed or mutated live local skill symlinks")
                git_st = run_cmd(["git", "-C", str(home_agents), "status", "--porcelain"], env=env).stdout.strip()
                if git_st:
                    errors.append(f"local/ overlay dirtied git status: {git_st}")
                # Stale AGENTS.effective.md must fail --check
                (local_dir / "AGENTS.local.md").write_text("## Local Rules\n- Updated rule.\n", encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append("sync --check missed stale .generated/AGENTS.effective.md")
                run_cmd([sync, "--apply", "--home-only"], env=env)
                # Removing local/ cleans dead links, removes .generated/AGENTS.effective.md, reverts to AGENTS.md
                shutil.rmtree(local_dir)
                r_revert = run_cmd([sync, "--apply"], env=env)
                if r_revert.returncode != 0:
                    errors.append(f"sync --apply failed after removing local/: {(r_revert.stderr or r_revert.stdout).strip()}")
                if eff.exists() or (home_agents / "skills/priv-ops").is_symlink() or (fh / ".claude/skills/priv-ops").is_symlink():
                    errors.append("sync --apply left stale local overlay files/links after local/ removal")
                if (fh / ".codex/AGENTS.md").resolve() != (home_agents / "AGENTS.md").resolve():
                    errors.append("sync --apply did not revert Codex AGENTS.md after local/ removal")
                # Symlinked `local -> external_private_overlay` must stay git-clean and pass --apply/--check
                ext_local = fh / "private-ops-repo/agent-os-local"
                (ext_local / "skills/ext-skill").mkdir(parents=True)
                (ext_local / "AGENTS.local.md").write_text("## External Overlay\n- Linked cleanly.\n", encoding="utf-8")
                (ext_local / "skills/ext-skill/SKILL.md").write_text(
                    "---\nname: ext-skill\ndescription: External linked local skill.\n---\n# Ext\n",
                    encoding="utf-8",
                )
                local_dir.symlink_to(ext_local)
                r_sym = run_cmd([sync, "--apply"], env=env)
                if r_sym.returncode != 0:
                    errors.append(f"sync --apply failed with symlinked local/: {(r_sym.stderr or r_sym.stdout).strip()}")
                git_st_sym = run_cmd(["git", "-C", str(home_agents), "status", "--porcelain"], env=env).stdout.strip()
                if git_st_sym:
                    errors.append(f"symlinked local/ dirtied git status: {git_st_sym}")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "sync.sh --apply/--check + backup + plain OSS & local/ overlay (dir+symlink) + T3 AGY skills.json/legacy/clean profiles verified in isolated HOME"


def selftest_t3_project_icon(root: Path) -> tuple[str, str]:
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        fh = Path(td).resolve()
        home_agents = fh / ".agents"
        _copy_isolated_agents(root, home_agents)
        aos = str(home_agents / "bin/aos")
        sync = str(home_agents / "sync.sh")
        env = os.environ.copy()
        env["HOME"] = str(fh)
        env["XDG_CONFIG_HOME"] = str(fh / ".config")
        env["XDG_DATA_HOME"] = str(fh / ".local/share")
        env["XDG_STATE_HOME"] = str(fh / ".local/state")
        env.pop("AOS_T3_STATE_DB", None)
        env.pop("GIT_CONFIG_GLOBAL", None)
        env.pop("CODEX_HOME", None)
        env["AGENT_OS_SKIP_SELF_TEST"] = "1"

        # Bootstrap isolated fake HOME checkout so sync.sh --apply never mutates live root
        r_apply = run_cmd([sync, "--apply"], env=env)
        if r_apply.returncode != 0:
            return "fail", f"sync --apply failed in fake HOME: {(r_apply.stderr or r_apply.stdout).strip()}"

        demo = fh / "demo-t3"
        if run_cmd([aos, "new", str(demo), "--tier", "1", "--visibility", "private"], env=env).returncode != 0:
            return "fail", "aos new failed in t3-project-icon selftest"

        # 1. Dormant when T3 statev2.sqlite does not exist
        r_dormant = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_dormant.returncode != 0:
            errors.append(f"aos doctor failed without T3 DB: {(r_dormant.stdout or r_dormant.stderr).strip()[:200]}")
        else:
            cids = [c["id"] for c in json.loads(r_dormant.stdout)["repos"][0]["checks"]]
            if "t3-project-icon" in cids:
                errors.append("t3-project-icon activated even without T3 statev2.sqlite")

        # 2. Plant local T3 statev2.sqlite with active iconless project + deleted/archived controls
        db_path = fh / ".t3/userdata/statev2.sqlite"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        tracked_repo = fh / "tracked-repo"
        run_cmd([aos, "new", str(tracked_repo), "--tier", "1", "--visibility", "private"], env=env)

        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """CREATE TABLE projection_projects (
                project_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_root TEXT NOT NULL,
                scripts_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT '2026-12-09T00:00:00Z',
                updated_at TEXT NOT NULL DEFAULT '2026-12-09T00:00:00Z',
                deleted_at TEXT,
                favicon_path TEXT,
                project_icon_json TEXT,
                archived_at TEXT,
                tracked_folders_json TEXT NOT NULL DEFAULT '[]'
            )"""
        )
        conn.executemany(
            "INSERT INTO projection_projects (project_id, title, workspace_root, deleted_at, favicon_path, project_icon_json, archived_at, tracked_folders_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("p-demo", "demo-t3", str(demo), None, None, None, None, json.dumps([{"path": str(tracked_repo), "name": "tracked"}])),
                ("p-del", "deleted-proj", str(fh / "del"), "2026-12-01T00:00:00Z", None, None, None, "[]"),
                ("p-arch", "archived-proj", str(fh / "arch"), None, None, None, "2026-12-01T00:00:00Z", "[]"),
            ],
        )
        conn.commit()

        # Negative control A: aos doctor fails on workspace_root and names t3_project_update
        r_miss = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_miss.returncode == 0:
            errors.append("aos doctor missed T3 project with NULL icon")
        else:
            chks = {c["id"]: c for c in json.loads(r_miss.stdout)["repos"][0]["checks"]}
            if chks.get("t3-project-icon", {}).get("status") != "fail" or "t3_project_update" not in chks.get("t3-project-icon", {}).get("detail", ""):
                errors.append(f"t3-project-icon missing remediation detail: {chks.get('t3-project-icon')}")

        # Negative control B: aos doctor catches tracked_folders_json repo of iconless project
        r_trk = run_cmd([aos, "doctor", str(tracked_repo), "--json"], env=env)
        if r_trk.returncode == 0:
            errors.append("aos doctor missed iconless T3 project matched via tracked_folders_json")

        # Negative control C: sync.sh --check fails globally and names t3_project_update
        r_sync_miss = run_cmd([sync, "--check"], env=env)
        if r_sync_miss.returncode == 0 or "t3_project_update" not in (r_sync_miss.stderr + r_sync_miss.stdout):
            errors.append("sync.sh --check missed active T3 project without icon")

        # Negative control D: dangling favicon_path without project_icon_json must still fail
        conn.execute("UPDATE projection_projects SET favicon_path = ? WHERE project_id = 'p-demo'", ("assets/nope.svg",))
        conn.commit()
        if run_cmd([aos, "doctor", str(demo), "--json"], env=env).returncode == 0:
            errors.append("aos doctor accepted nonexistent favicon_path")

        # Negative control E: emoji projectIcon must FAIL when a native repo icon exists, naming that SVG + projectIcon=None
        native_svg = demo / "packages/web/public/favicon.svg"
        native_svg.parent.mkdir(parents=True, exist_ok=True)
        native_svg.write_text("<svg/>\n", encoding="utf-8")
        conn.execute(
            "UPDATE projection_projects SET favicon_path = NULL, project_icon_json = ? WHERE project_id = 'p-demo'",
            (json.dumps({"kind": "emoji", "emoji": "🌳"}),),
        )
        conn.commit()
        r_emoji_native = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_emoji_native.returncode == 0:
            errors.append("aos doctor accepted emoji projectIcon despite native favicon.svg in repo")
        else:
            det = {c["id"]: c for c in json.loads(r_emoji_native.stdout)["repos"][0]["checks"]}.get("t3-project-icon", {}).get("detail", "")
            if "favicon.svg" not in det or "projectIcon=None" not in det:
                errors.append(f"emoji-over-native remediation missing svg path or projectIcon=None: {det}")

        # Negative control F: setting BOTH favicon_path and project_icon_json must FAIL (T3 shadows faviconPath with projectIcon)
        conn.execute(
            "UPDATE projection_projects SET favicon_path = ?, project_icon_json = ? WHERE project_id = 'p-demo'",
            (str(native_svg), json.dumps({"kind": "emoji", "emoji": "🌳"})),
        )
        conn.commit()
        r_shadow = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_shadow.returncode == 0:
            errors.append("aos doctor accepted shadowed favicon_path + project_icon_json pair")
        else:
            det = {c["id"]: c for c in json.loads(r_shadow.stdout)["repos"][0]["checks"]}.get("t3-project-icon", {}).get("detail", "")
            if "projectIcon=None" not in det:
                errors.append(f"shadowed favicon remediation missing projectIcon=None: {det}")

        # Positive control A: existing favicon_path with project_icon_json=NULL passes both doctor and sync.sh --check
        conn.execute(
            "UPDATE projection_projects SET favicon_path = ?, project_icon_json = NULL WHERE project_id = 'p-demo'",
            (str(native_svg),),
        )
        conn.commit()
        if run_cmd([aos, "doctor", str(demo), "--json"], env=env).returncode != 0:
            errors.append("aos doctor rejected valid existing favicon_path")
        r_sync_fav = run_cmd([sync, "--check"], env=env)
        if r_sync_fav.returncode != 0:
            errors.append(f"sync.sh --check failed with valid favicon + deleted/archived rows: {(r_sync_fav.stderr or r_sync_fav.stdout).strip()}")

        # Positive control B: valid emoji projectIcon passes ONLY when no native icon exists in the workspace
        native_svg.unlink()
        conn.execute(
            "UPDATE projection_projects SET favicon_path = NULL, project_icon_json = ? WHERE project_id = 'p-demo'",
            (json.dumps({"kind": "emoji", "emoji": "🤖"}),),
        )
        conn.commit()
        conn.close()
        r_ok = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_ok.returncode != 0:
            errors.append(f"aos doctor rejected valid emoji projectIcon without native icon: {(r_ok.stdout or r_ok.stderr).strip()[:200]}")
        if run_cmd([sync, "--check"], env=env).returncode != 0:
            errors.append("sync.sh --check rejected valid emoji projectIcon without native icon")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "t3-project-icon verified (dormant w/o T3, NULL/tracked/bad-favicon/emoji-over-native/shadowed fail, native favicon+iconless emoji pass)"


def selftest_watch_host(root: Path) -> tuple[str, str]:
    script = root / "skills/overnight-orchestration/watch-host.py"
    if not script.is_file():
        return "fail", f"missing {script}"
    r = run_cmd([sys.executable, str(script), "--self-test"], cwd=root)
    out = (r.stdout or r.stderr or "").strip()
    return ("pass" if r.returncode == 0 else "fail"), out.splitlines()[-1] if out else f"rc={r.returncode}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Agent OS executable invariants.")
    ap.add_argument("--root", default="", help="Repository root (default: git root or script parent)")
    ap.add_argument("--json", action="store_true", help="Emit structured JSON scorecard")
    ap.add_argument("--self-test", action="store_true", help="Run negative-control falsification suite")
    ap.add_argument(
        "--scope",
        action="append",
        default=[],
        help="Run only named check ID(s) (repeatable or comma-separated; unknown IDs exit 2)",
    )
    args = ap.parse_args()

    if args.root:
        root = Path(args.root).resolve()
    else:
        root = Path(__file__).resolve().parent.parent

    suite: list[tuple[str, Callable[[Path], tuple[str, str]], str]] = [
        ("all-script-syntax", check_all_script_syntax, f"python3 {root}/scripts/check-invariants.py --root {root}"),
        ("hook-command-targets", check_hook_command_targets, f"python3 {root}/scripts/check-invariants.py --root {root}"),
        ("check-docs", check_docs, f"{root}/skills/repo-knowledge-stack/scripts/check-docs.sh --root {root}"),
        ("check-private", check_private, f"{root}/skills/repo-knowledge-stack/scripts/check-private.sh --root {root}"),
        ("pii-scan", check_pii, f"python3 {root}/scripts/pii-scan.py"),
        ("secret-scan", check_secrets, f"{root}/scripts/secret-scan.sh --root {root}"),
        ("read-footer-guard", check_read_footers, f"{root}/scripts/pre-push.sh"),
        ("skill-budget", check_skill_budget, f"python3 {root}/scripts/check-invariants.py --root {root} --scope skill-budget"),
        ("review-isolation", check_review_isolation, f"python3 {root}/scripts/check-invariants.py --root {root} --scope review-isolation"),
        ("codex-execpolicy", check_codex_execpolicy, f"codex execpolicy check --rules {root}/hooks/codex-default.rules -- git push --force origin main"),
    ]
    if args.self_test:
        suite.extend([
            ("self-test:review-isolation", selftest_review_isolation, f"python3 {root}/scripts/check-invariants.py --self-test --scope self-test:review-isolation"),
            ("self-test:guard-command", selftest_guard_command, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:stop-verify", selftest_stop_verify, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:secret-scan", selftest_secret_scan, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:pii-scan", selftest_pii_scan, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:pre-push", selftest_pre_push, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:check-docs", selftest_check_docs, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:check-private", selftest_check_private, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:skill-budget", selftest_skill_budget, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:scope", selftest_scope, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:repo-cli", selftest_aos_cli, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:swift-monorepo", selftest_swift_monorepo, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:t3-project-icon", selftest_t3_project_icon, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:watch-host", selftest_watch_host, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test --scope self-test:watch-host"),
            ("self-test:sync-isolated-home", selftest_sync_isolated_home, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
        ])

    if args.scope:
        requested: list[str] = []
        for raw in args.scope:
            for item in raw.split(","):
                tok = item.strip()
                if tok:
                    requested.append(tok)
        if not requested:
            ap.error("--scope requires at least one non-empty check ID")
        available = {entry[0] for entry in suite}
        unknown = sorted(set(requested) - available)
        if unknown:
            ap.error(f"unknown --scope check ID(s): {', '.join(unknown)}")
        wanted = set(requested)
        suite = [entry for entry in suite if entry[0] in wanted]

    results: list[dict[str, Any]] = []
    failed = False
    for check_id, fn, repro in suite:
        t0 = time.monotonic()
        status, details = fn(root)
        dur_ms = int((time.monotonic() - t0) * 1000)
        if status == "fail":
            failed = True
        results.append({
            "id": check_id,
            "status": status,
            "duration_ms": dur_ms,
            "details": details,
            "repro_cmd": repro,
            "artifacts": [],
        })

    if args.json:
        print(json.dumps({"ok": not failed, "root": str(root), "checks": results}, indent=2))
    else:
        for r in results:
            tag = r["status"].upper()
            print(f"[{tag}] {r['id']} ({r['duration_ms']}ms): {r['details']}")
        if failed:
            print("check-invariants: FAILED", file=sys.stderr)
        else:
            print(f"check-invariants: OK ({len(results)} checks)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
