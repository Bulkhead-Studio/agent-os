#!/usr/bin/env python3
"""Antigravity Stop hook: catch syntax errors in modified files before finishing.

Owns: fast, read-only parse-only checks on dirty git files (.py, .sh, .json, .toml, .swift).
Excludes: heavy builds, test execution, or writing any files (.pyc, caches).

Pipeline: stdin JSON -> continuationActive guard -> git status --porcelain -> parse check -> JSON decision.

INVARIANT: Always returns `{}` on `continuationActive: true` so the Stop hook can never loop.
INVARIANT: Runs under strict timeouts and never mutates repository state.
"""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

SKIP_PREFIXES = ("third_party/", "out/", "target/", ".venv/", "node_modules/", ".build/")
CHECKED_EXTS = (".py", ".sh", ".json", ".toml", ".swift")
MAX_FILES = 20


def check_repo_scripts(cwd: Path) -> list[str]:
    try:
        res = subprocess.run(
            ["git", "-C", str(cwd), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if res.returncode != 0:
        return []

    swiftc_bin = shutil.which("swiftc")
    errors: list[str] = []
    checked = 0
    for line in res.stdout.splitlines():
        if len(line) < 4:
            continue
        status = line[:2]
        if "D" in status:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        rel = rel.strip('"')
        if any(rel.startswith(p) or f"/{p}" in rel for p in SKIP_PREFIXES):
            continue
        if not rel.endswith(CHECKED_EXTS):
            continue
        path = cwd / rel
        if not path.is_file():
            continue
        checked += 1
        if checked > MAX_FILES:
            break

        if rel.endswith(".py"):
            try:
                ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=rel)
            except SyntaxError as exc:
                errors.append(f"{rel}:{exc.lineno}: Python SyntaxError: {exc.msg}")
        elif rel.endswith(".json"):
            try:
                json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                errors.append(f"{rel}:{exc.lineno}: JSON syntax error: {exc.msg}")
        elif rel.endswith(".toml") and tomllib is not None:
            try:
                tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
            except tomllib.TOMLDecodeError as exc:
                errors.append(f"{rel}: TOML syntax error: {exc}")
        elif rel.endswith(".sh"):
            try:
                chk = subprocess.run(
                    ["bash", "-n", str(path)],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if chk.returncode != 0:
                    first = (chk.stderr or chk.stdout or "syntax error").strip().splitlines()[0]
                    errors.append(f"{rel}: bash -n failed: {first}")
            except (OSError, subprocess.SubprocessError):
                pass
        elif rel.endswith(".swift") and swiftc_bin:
            # WHY: `swiftc -parse` parses single files without type-checking or Xcode SDK linking (<80ms).
            try:
                chk = subprocess.run(
                    [swiftc_bin, "-parse", str(path)],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if chk.returncode != 0:
                    first = (chk.stderr or chk.stdout or "syntax error").strip().splitlines()[0]
                    errors.append(f"{rel}: swiftc -parse failed: {first}")
            except (OSError, subprocess.SubprocessError):
                pass
    return errors


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        sys.stdout.write("{}\n")
        return 0

    if payload.get("terminationReason") != "NO_TOOL_CALL" or payload.get("continuationActive"):
        sys.stdout.write("{}\n")
        return 0

    cwd_str = payload.get("cwd")
    if not cwd_str:
        sys.stdout.write("{}\n")
        return 0

    errors = check_repo_scripts(Path(cwd_str))
    if errors:
        summary = "; ".join(errors[:5])
        out = {
            "decision": "continue",
            "reason": f"Modified file syntax check failed: {summary}. Fix before finishing.",
        }
        sys.stdout.write(json.dumps(out) + "\n")
        return 0

    sys.stdout.write("{}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
