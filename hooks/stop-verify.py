#!/usr/bin/env python3
"""Antigravity Stop hook: catch syntax errors & newly introduced dead code in modified files.

Owns: fast (<20ms/file), read-only parse & dead-code checks on dirty git files
(.py, .rs, .sh, .json, .toml, .swift) — catches syntax errors, unused Python imports,
and blanket/unjustified Rust #[allow(dead_code)] suppressions in production code.
Excludes: heavy builds, test execution, or writing any files (.pyc, caches).

Pipeline: stdin JSON -> continuationActive guard -> git status --porcelain -> parse + dead-code check -> JSON decision.

INVARIANT: Always returns `{}` on `continuationActive: true` so the Stop hook can never loop.
INVARIANT: Runs under strict timeouts and never mutates repository state.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

SKIP_PREFIXES = ("third_party/", "out/", "target/", ".venv/", "node_modules/", ".build/")
CHECKED_EXTS = (".py", ".rs", ".sh", ".json", ".toml", ".swift")
MAX_FILES = 20

NOQA_RE = re.compile(r"#\s*noqa\b(?:\s*:\s*([A-Za-z0-9_,\s]+))?", re.IGNORECASE)
WHY_COMMENT_RE = re.compile(r"(?://|/\*)\s*(?:WHY|INVARIANT)\s*:")
RUST_BLANKET_ALLOW_RE = re.compile(
    r"#!\s*\[\s*(?:cfg_attr\([^)]*,\s*)?allow\s*\(([^)]*)\)\s*\]"
)
RUST_ITEM_ALLOW_RE = re.compile(
    r"(?<!#)#\s*\[\s*(?:cfg_attr\([^)]*,\s*)?allow\s*\(([^)]*)\)\s*\]"
)
RUST_DEAD_LINT_RE = re.compile(r"\b(?:dead_code|unused)\b")
RUST_CFG_TEST_RE = re.compile(r"#\s*\[\s*cfg\s*\(\s*(?:test|all\s*\(\s*test\b[^)]*\))\s*\)\s*\]")


def _line_has_noqa_f401(lines: list[str], lineno: int) -> bool:
    if lineno < 1 or lineno > len(lines):
        return False
    m = NOQA_RE.search(lines[lineno - 1])
    if not m:
        return False
    raw = m.group(1)
    if not raw:
        return True
    return "F401" in {tok.strip().upper() for tok in raw.split(",") if tok.strip()}


def _annotation_string_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()

    def harvest(node: ast.AST | None) -> None:
        if node is None:
            return
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                val = sub.value.strip()
                if val and len(val) <= 300:
                    try:
                        expr = ast.parse(val, mode="eval")
                    except SyntaxError:
                        continue
                    for n in ast.walk(expr):
                        if isinstance(n, ast.Name):
                            names.add(n.id)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            harvest(node.returns)
            for arg in (
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
                *([] if node.args.vararg is None else [node.args.vararg]),
                *([] if node.args.kwarg is None else [node.args.kwarg]),
            ):
                harvest(arg.annotation)
        elif isinstance(node, ast.AnnAssign):
            harvest(node.annotation)
    return names


def _dunder_all_names(tree: ast.Module) -> set[str]:
    exported: set[str] = set()
    for stmt in tree.body:
        val: ast.AST | None = None
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in stmt.targets):
            val = stmt.value
        elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)) and isinstance(stmt.target, ast.Name) and stmt.target.id == "__all__":
            val = stmt.value
        if isinstance(val, (ast.List, ast.Tuple, ast.Set)):
            for elt in val.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    exported.add(elt.value)
    return exported


def _check_py_unused_imports(rel: str, src: str, tree: ast.Module) -> list[str]:
    if Path(rel).name == "__init__.py":
        return []
    lines = src.splitlines()
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    used |= _annotation_string_names(tree)
    used |= _dunder_all_names(tree)

    errors: list[str] = []
    seen: set[str] = set()

    def scan_body(stmts: list[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.asname is not None and alias.asname == alias.name:
                        continue
                    bound = alias.asname if alias.asname else alias.name.split(".", 1)[0]
                    ln = getattr(alias, "lineno", stmt.lineno)
                    if bound not in used and bound not in seen and not _line_has_noqa_f401(lines, ln) and not _line_has_noqa_f401(lines, stmt.lineno):
                        seen.add(bound)
                        errors.append(f"{rel}:{ln}: unused Python import '{bound}'")
            elif isinstance(stmt, ast.ImportFrom):
                if stmt.module == "__future__":
                    continue
                for alias in stmt.names:
                    if alias.name == "*" or (alias.asname is not None and alias.asname == alias.name):
                        continue
                    bound = alias.asname if alias.asname else alias.name
                    ln = getattr(alias, "lineno", stmt.lineno)
                    if bound not in used and bound not in seen and not _line_has_noqa_f401(lines, ln) and not _line_has_noqa_f401(lines, stmt.lineno):
                        seen.add(bound)
                        errors.append(f"{rel}:{ln}: unused Python import '{bound}'")
            elif isinstance(stmt, ast.If):
                scan_body(stmt.body)
                scan_body(stmt.orelse)
            elif isinstance(stmt, (ast.Try,)) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
                scan_body(stmt.body)
                for h in stmt.handlers:
                    scan_body(h.body)
                scan_body(stmt.orelse)
                scan_body(stmt.finalbody)

    scan_body(tree.body)
    return errors


def _strip_rust_comments(src: str) -> str:
    out: list[str] = []
    n = len(src)
    i = 0
    while i < n:
        ch = src[i]
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            end = n if nl < 0 else nl
            out.append(" " * (end - i))
            i = end
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if j + 1 < n and src[j] == "/" and src[j + 1] == "*":
                    depth += 1
                    j += 2
                elif j + 1 < n and src[j] == "*" and src[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            out.append("".join("\n" if c == "\n" else " " for c in src[i:j]))
            i = j
            continue
        if ch == '"':
            j = i + 1
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == '"':
                    j += 1
                    break
                j += 1
            out.append(src[i:j])
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _check_rs_dead_code_allows(rel: str, src: str) -> list[str]:
    p = Path(rel)
    if any(part in ("tests", "benches", "examples", "third_party") for part in p.parts):
        return []
    if p.name.endswith(("_test.rs", "tests.rs")):
        return []

    raw_lines = src.splitlines()
    cleaned_lines = _strip_rust_comments(src).splitlines()
    errors: list[str] = []
    in_cfg_test = False
    pending_cfg_test = False
    cfg_brace_depth = 0

    for idx, clean_ln in enumerate(cleaned_lines):
        lineno = idx + 1
        stripped = clean_ln.strip()
        if not in_cfg_test and RUST_CFG_TEST_RE.search(clean_ln):
            pending_cfg_test = True

        for m in RUST_BLANKET_ALLOW_RE.finditer(clean_ln):
            if RUST_DEAD_LINT_RE.search(m.group(1)):
                errors.append(f"{rel}:{lineno}: blanket {m.group(0).strip()} forbidden in production Rust")

        if not in_cfg_test and not pending_cfg_test:
            for m in RUST_ITEM_ALLOW_RE.finditer(clean_ln):
                if "dead_code" in m.group(1):
                    window = raw_lines[max(0, idx - 2) : idx + 1]
                    if not any(WHY_COMMENT_RE.search(w) for w in window):
                        errors.append(
                            f"{rel}:{lineno}: {m.group(0).strip()} missing '// WHY:' or '// INVARIANT:' comment"
                        )

        if pending_cfg_test and not in_cfg_test:
            opens = clean_ln.count("{")
            closes = clean_ln.count("}")
            if opens > 0:
                cfg_brace_depth = opens - closes
                pending_cfg_test = False
                in_cfg_test = cfg_brace_depth > 0
            elif stripped and not stripped.startswith("#[") and ";" in clean_ln:
                pending_cfg_test = False
        elif in_cfg_test:
            cfg_brace_depth += clean_ln.count("{") - clean_ln.count("}")
            if cfg_brace_depth <= 0:
                in_cfg_test = False
                cfg_brace_depth = 0

    return errors


def check_repo_scripts(cwd: Path) -> list[str]:
    try:
        res = subprocess.run(
            ["git", "-C", str(cwd), "status", "--porcelain", "-uall"],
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
            src = path.read_text(encoding="utf-8", errors="replace")
            try:
                tree = ast.parse(src, filename=rel)
            except SyntaxError as exc:
                errors.append(f"{rel}:{exc.lineno}: Python SyntaxError: {exc.msg}")
            else:
                errors.extend(_check_py_unused_imports(rel, src, tree))
        elif rel.endswith(".rs"):
            src = path.read_text(encoding="utf-8", errors="replace")
            errors.extend(_check_rs_dead_code_allows(rel, src))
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
                    timeout=5,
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
            "reason": f"Modified file syntax/dead-code check failed: {summary}. Fix before finishing.",
        }
        sys.stdout.write(json.dumps(out) + "\n")
        return 0

    sys.stdout.write("{}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
