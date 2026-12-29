#!/usr/bin/env python3
"""Unified executable invariant linter & negative-control self-test suite for Agent OS.

Usage:
  python3 scripts/check-invariants.py [--root <dir>] [--json] [--self-test]
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from invariants_aos_selftests import (
    selftest_aos_adopt,
    selftest_aos_cli,
    selftest_platform_routing,
    selftest_swift_monorepo,
    selftest_sync_isolated_home,
    selftest_t3_project_icon,
)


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


def check_dead_code(root: Path) -> tuple[str, str]:
    res = run_cmd(
        [str(root / "skills/repo-knowledge-stack/scripts/check-dead-code.sh"), "--root", str(root)]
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
        # 8. Dead-code guard: unused Python import -> continue; noqa / __init__.py / __all__ / TYPE_CHECKING -> {}
        (p / "unused_imp.py").write_text("import json\nX = 1\n", encoding="utf-8")
        r_py_dc = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_py_dc.stdout).get("decision") != "continue" or "unused Python import 'json'" not in r_py_dc.stdout:
            errors.append(f"unused .py import not caught: {r_py_dc.stdout.strip()}")
        (p / "unused_imp.py").write_text(
            "from __future__ import annotations\n"
            "import json  # noqa: F401\n"
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    import pathlib\n"
            "import os as exported_os\n"
            "__all__ = ['exported_os']\n"
            "def f(x: 'pathlib.Path') -> str:\n"
            "    return str(x)\n",
            encoding="utf-8",
        )
        (p / "__init__.py").write_text("from .unused_imp import f\n", encoding="utf-8")
        r_py_ok = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_py_ok.stdout) != {}:
            errors.append(f"stop-verify false-flagged valid .py imports: {r_py_ok.stdout.strip()}")
        (p / "unused_imp.py").unlink()
        (p / "__init__.py").unlink()
        # 9. Dead-code guard: Rust blanket #![allow(dead_code)] & unjustified #[allow(dead_code)] -> continue; WHY / cfg(test) / tests/ -> {}
        (p / "src").mkdir()
        (p / "src/lib.rs").write_text("#![allow(dead_code)]\nfn a() {}\n", encoding="utf-8")
        r_rs_blanket = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_rs_blanket.stdout).get("decision") != "continue":
            errors.append(f"rust blanket #![allow(dead_code)] not caught: {r_rs_blanket.stdout.strip()}")
        (p / "src/lib.rs").write_text("#[allow(dead_code)]\nfn a() {}\n", encoding="utf-8")
        r_rs_item = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_rs_item.stdout).get("decision") != "continue":
            errors.append(f"rust unjustified #[allow(dead_code)] not caught: {r_rs_item.stdout.strip()}")
        (p / "src/lib.rs").write_text(
            "// WHY: FFI callback retained for C ABI\n"
            "#[allow(dead_code)]\n"
            "fn a() {}\n"
            "#[cfg(test)]\n"
            "mod tests {\n"
            "    #[allow(dead_code)]\n"
            "    fn helper() {}\n"
            "}\n",
            encoding="utf-8",
        )
        (p / "tests").mkdir()
        (p / "tests/it.rs").write_text("#[allow(dead_code)]\nfn t() {}\n", encoding="utf-8")
        r_rs_ok = run_cmd(
            [sys.executable, hook],
            stdin=json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(p)}),
        )
        if json.loads(r_rs_ok.stdout) != {}:
            errors.append(f"stop-verify false-flagged justified/test Rust allow: {r_rs_ok.stdout.strip()}")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "stop-verify verified (clean, anti-loop, bad .py/.sh/.json/.toml/.swift, dead-code .py/.rs guards)"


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


def selftest_check_dead_code(root: Path) -> tuple[str, str]:
    script = str(root / "skills/repo-knowledge-stack/scripts/check-dead-code.sh")
    env = os.environ.copy()
    env["REPO_ROOT"] = "/nonexistent-self-test-root"
    res = run_cmd([script, "--self-test", "--json"], env=env)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip()
        return "fail", f"check-dead-code --self-test --json failed (rc={res.returncode}): {detail}"
    try:
        payload = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        return "fail", f"check-dead-code --self-test --json emitted invalid JSON: {exc}"
    required_keys = {"ok", "enabled", "mode", "errors", "warnings", "counts"}
    if payload.get("ok") is not True or not required_keys.issubset(payload.keys()):
        return "fail", f"check-dead-code --self-test --json unexpected payload: {res.stdout.strip()}"
    return "pass", f"check-dead-code --self-test --json verified ({payload.get('controls', 0)} controls)"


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


def selftest_watch_host(root: Path) -> tuple[str, str]:
    script = root / "skills/overnight-orchestration/watch-host.py"
    if not script.is_file():
        return "fail", f"missing {script}"
    r = run_cmd([sys.executable, str(script), "--self-test"], cwd=root)
    out = (r.stdout or r.stderr or "").strip()
    return ("pass" if r.returncode == 0 else "fail"), out.splitlines()[-1] if out else f"rc={r.returncode}"


def selftest_x_bookmarks(root: Path) -> tuple[str, str]:
    script = root / "skills/hype-or-ripe/scripts/x-bookmarks.py"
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
        ("check-dead-code", check_dead_code, f"{root}/skills/repo-knowledge-stack/scripts/check-dead-code.sh --root {root}"),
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
            ("self-test:platform-routing", selftest_platform_routing, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test --scope self-test:platform-routing"),
            ("self-test:stop-verify", selftest_stop_verify, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:secret-scan", selftest_secret_scan, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:pii-scan", selftest_pii_scan, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:pre-push", selftest_pre_push, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:check-docs", selftest_check_docs, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:check-private", selftest_check_private, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:check-dead-code", selftest_check_dead_code, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test --scope self-test:check-dead-code"),
            ("self-test:skill-budget", selftest_skill_budget, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:scope", selftest_scope, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:repo-cli", selftest_aos_cli, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:aos-adopt", selftest_aos_adopt, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test --scope self-test:aos-adopt"),
            ("self-test:swift-monorepo", selftest_swift_monorepo, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:t3-project-icon", selftest_t3_project_icon, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test"),
            ("self-test:watch-host", selftest_watch_host, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test --scope self-test:watch-host"),
            ("self-test:x-bookmarks", selftest_x_bookmarks, f"python3 {root}/scripts/check-invariants.py --root {root} --self-test --scope self-test:x-bookmarks"),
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
