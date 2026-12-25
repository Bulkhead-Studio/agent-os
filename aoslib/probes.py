"""Stack-agnostic Code-as-Truth checks, T3 project icon probe, and manifest-probed ecosystem adapters.

Owns: deterministic checks for module doc-headers, fail-closed Makefiles, Swift/Apple
signing & safety hygiene, Rust comment stripping & TLS checks, Python syntax checks,
read-only T3 Code project icon enforcement (active only while T3 state exists locally),
and Codex's own trust status for the command guard.
Excludes: repo scaffolding (`aoslib.scaffold`) and fleet scorecard formatting (`aoslib.doctor`).

INVARIANT: Ecosystem probes activate ONLY when the corresponding build manifest is present;
T3 project icon checks activate ONLY when local T3 `statev2.sqlite` exists—never enforce a
language or harness rule where that language or harness is not used.
"""

from __future__ import annotations

import ast
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
from pathlib import Path, PurePosixPath
from typing import Any

GOD_FILE_EXTS = frozenset({".rs", ".swift", ".py", ".ts", ".tsx", ".js", ".mjs", ".go", ".zig"})
GOD_FILE_SKIP_PARTS = frozenset({"third_party", "vendor", "node_modules", "target", ".build", ".venv", "dist", "out"})


def git_tracked_files(root: Path) -> list[str]:
    res = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-coz", "--exclude-standard"],
        capture_output=True,
        check=False,
    )
    if res.returncode == 0:
        return sorted(p.decode("utf-8", errors="replace") for p in res.stdout.split(b"\x00") if p)
    return sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts
    )


def fork_delta_files(root: Path, upstream_ref: str) -> set[str]:
    """Return paths added or modified relative to merge-base(upstream_ref, HEAD), including staged & untracked."""
    mb = subprocess.run(
        ["git", "-C", str(root), "merge-base", upstream_ref, "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if mb.returncode != 0 or not mb.stdout.strip():
        raise ValueError(
            f"mode='fork' cannot resolve merge-base with {upstream_ref!r} -> "
            "run `git fetch upstream` or update `[repo].upstream_ref` in .agents/contract.toml"
        )
    base = mb.stdout.strip()
    changed: set[str] = set()
    for cmd in (
        ["git", "-C", str(root), "diff", "--name-only", "-z", base],
        ["git", "-C", str(root), "diff", "--name-only", "--cached", "-z", base],
        ["git", "-C", str(root), "ls-files", "-z", "-o", "--exclude-standard"],
    ):
        res = subprocess.run(cmd, capture_output=True, check=False)
        if res.returncode == 0:
            for raw in res.stdout.split(b"\x00"):
                if raw:
                    changed.add(raw.decode("utf-8", errors="replace"))
    return changed


def _scoped_files(root: Path, only_files: set[str] | None) -> list[str]:
    files = git_tracked_files(root)
    if only_files is None:
        return files
    return [rel for rel in files if rel in only_files]


def strip_rust_comments(src: str) -> str:
    """Remove Rust `//` and nested `/* ... */` comments outside strings, preserving newlines."""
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
        # Raw strings r#"..."#, br#"..."#, cr#"..."#
        raw_start = None
        if ch == "r":
            raw_start = i + 1
        elif ch in ("b", "c") and i + 1 < n and src[i + 1] == "r":
            raw_start = i + 2
        if raw_start is not None:
            j = raw_start
            while j < n and src[j] == "#":
                j += 1
            if j < n and src[j] == '"':
                closing = '"' + ("#" * (j - raw_start))
                end = src.find(closing, j + 1)
                end_pos = n if end < 0 else end + len(closing)
                out.append(src[i:end_pos])
                i = end_pos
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


def _has_doc_header(path: Path) -> bool:
    """Return True if a top-level entry module opens with an intentional doc-comment header."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[:20]
    ext = path.suffix.lower()
    meaningful = []
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if s.startswith(("#!", "// SPDX-", "<!-- SPDX-", "# SPDX-", "# -*-", "from __future__")):
            continue
        meaningful.append(s)
        if len(meaningful) >= 4:
            break
    if not meaningful:
        return True
    first = meaningful[0]
    if ext == ".rs":
        return first.startswith(("//!", "///", "/*!"))
    if ext == ".py":
        return first.startswith(('"""', "'''", "#"))
    if ext in (".swift", ".ts", ".tsx", ".js", ".go", ".kt", ".zig"):
        return first.startswith(("///", "/**", "/*", "//"))
    return True


def check_module_doc_headers(root: Path, *, only_files: set[str] | None = None) -> tuple[str, str]:
    """Enforce Code-as-Truth module doc headers on primary crate/package entry files."""
    files = _scoped_files(root, only_files)
    entry_re = re.compile(
        r"^(?:src/(?:lib|main)\.rs|crates/[^/]+/src/lib\.rs|aoslib/[^/]+\.py|"
        r"src/(?:app|main|cli|__init__)\.py|src/[^/]+/(?:__init__|cli|app|main)\.py|"
        r"(?:(?:apps|tools)/[^/]+/(?:App/)?)?Sources/(?:[^/]+/)?(?:[^/]+App|main)\.swift)$"
    )
    targets = [rel for rel in files if entry_re.match(rel) and (root / rel).is_file()]
    if not targets:
        return "pass", "no top-level entry modules matched"
    missing = [rel for rel in targets if not _has_doc_header(root / rel)]
    if missing:
        return (
            "fail",
            f"missing module doc-header in {', '.join(missing[:5])} -> add a 3-8 line ownership/invariant header",
        )
    return "pass", f"{len(targets)} entry module header(s) documented"


def check_no_silent_skip_in_makefile(root: Path, *, only_files: set[str] | None = None) -> tuple[str, str]:
    """Catch Makefiles that print 'Skipping' and exit 0 on missing linters/test tools."""
    if only_files is not None and "Makefile" not in only_files:
        return "pass", "Makefile unchanged in fork delta"
    mk = root / "Makefile"
    if not mk.is_file():
        return "pass", "no Makefile"
    text = mk.read_text(encoding="utf-8", errors="replace")
    hits: list[int] = []
    for idx, line in enumerate(text.splitlines(), 1):
        if re.search(r"Skipping\b", line, re.IGNORECASE) and not re.search(r"\bexit\s+[1-9]", line):
            hits.append(idx)
    if hits:
        locs = ", ".join(f"Makefile:{n}" for n in hits)
        return (
            "fail",
            f"silent linter/tool skip in {locs} -> fail closed (exit 1) with install command instead of skipping",
        )
    return "pass", "Makefile fail-closed"


def _is_git_ignored(root: Path, rel_path: str) -> bool:
    """Return True if `rel_path` is ignored by Git (or listed in `.gitignore` outside Git)."""
    if (root / ".git").exists():
        res = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "-q", rel_path],
            capture_output=True,
            check=False,
        )
        return res.returncode == 0
    gi = root / ".gitignore"
    if not gi.is_file():
        return False
    basename = Path(rel_path).name
    for line in gi.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("!"):
            continue
        if s in (rel_path, basename, f"**/{basename}"):
            return True
    return False


def check_swift_apple_probe(root: Path, *, only_files: set[str] | None = None) -> tuple[str, str]:
    """Manifest-probed hygiene for Swift / macOS / iOS repositories and multi-app Swift monorepos."""
    files = _scoped_files(root, only_files)
    errors: list[str] = []

    # 1. XcodeGen SSOT: if any live .xcodeproj exists, expect a sibling project.yml.
    live_pbxproj = [rel for rel in files if rel.endswith(".xcodeproj/project.pbxproj") and (root / rel).is_file()]
    xcodeprojs = sorted({str(Path(f).parent) for f in live_pbxproj})
    for rel in live_pbxproj:
        proj_parent = Path(rel).parent.parent
        if not (root / proj_parent / "project.yml").is_file():
            errors.append(
                f"{Path(rel).parent}: Xcode project without sibling project.yml -> manage .xcodeproj via XcodeGen or remove stale bundle"
            )

    # 2. Unannotated `try!` or `fatalError(` in production Swift Sources/ (skip Tests/ & Previews).
    unsafe_re = re.compile(r"\b(?:try!|fatalError\()")
    unsafe_hits = 0
    for rel in files:
        if not rel.endswith(".swift"):
            continue
        p = Path(rel)
        if any(part in ("Tests", "Previews", "third_party") or part.endswith("Tests") for part in p.parts):
            continue
        full = root / rel
        if not full.is_file():
            continue
        for lineno, line in enumerate(full.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("//"):
                continue
            if unsafe_re.search(line) and "WHY:" not in line and "INVARIANT:" not in line:
                errors.append(
                    f"{rel}:{lineno}: unannotated try!/fatalError in production Swift -> handle error or justify with `// WHY:`"
                )
                unsafe_hits += 1
                if unsafe_hits >= 6:
                    break
        if unsafe_hits >= 6:
            break

    # 3. Signing & xcconfig hygiene across project.yml (YAML `:`) and *.xcconfig (`=`).
    team_id_re = re.compile(
        r"\bDEVELOPMENT_TEAM\s*[:=]\s*[\"']?(?!YOUR_|REPLACE_|TEAM_ID|0000000000)[A-Z0-9]{10}\b"
    )
    mandatory_local_signing_re = re.compile(r'^\s*#include\s+"[^"]*LocalSigning\.xcconfig"')
    optional_local_signing_re = re.compile(r'^\s*#include\??\s+"[^"]*LocalSigning\.xcconfig"')
    prefix_or_team_assign_re = re.compile(r"^\s*(?:[A-Z0-9_]*BUNDLE_ID_PREFIX|DEVELOPMENT_TEAM)\s*=")
    for rel in files:
        p = Path(rel)
        if not (p.name == "project.yml" or p.suffix == ".xcconfig"):
            continue
        full = root / rel
        if not full.is_file():
            continue
        last_assign = 0
        last_local_include = 0
        for lineno, line in enumerate(full.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            stripped = line.strip()
            if p.suffix == ".xcconfig":
                if mandatory_local_signing_re.match(line):
                    errors.append(
                        f"{rel}:{lineno}: mandatory #include for LocalSigning.xcconfig breaks CI/fresh clones -> use optional `#include? \"LocalSigning.xcconfig\"`"
                    )
                if optional_local_signing_re.match(line):
                    last_local_include = lineno
                if not stripped.startswith(("//", "#")) and prefix_or_team_assign_re.match(line.split("//", 1)[0]):
                    last_assign = lineno
            if stripped.startswith(("//", "#")):
                continue
            if team_id_re.search(line):
                errors.append(
                    f"{rel}:{lineno}: hardcoded DEVELOPMENT_TEAM -> move signing identity to gitignored Config/LocalSigning.xcconfig"
                )
        if p.suffix == ".xcconfig" and last_assign and last_local_include and last_local_include < last_assign:
            errors.append(
                f"{rel}:{last_local_include}: LocalSigning.xcconfig included before default assignment at line {last_assign} -> move `#include? \"LocalSigning.xcconfig\"` last so local bundle prefixes override defaults"
            )

    # 4. Shared monorepo Config/Base.xcconfig invariants (local signing ignored + apps/*/project.yml inherit Base.xcconfig).
    has_shared_base = (root / "Config/Base.xcconfig").is_file()
    if has_shared_base:
        if only_files is None or "Config/Base.xcconfig" in only_files or ".gitignore" in only_files:
            if not _is_git_ignored(root, "Config/LocalSigning.xcconfig"):
                errors.append(
                    ".gitignore: Config/LocalSigning.xcconfig is not ignored -> add `LocalSigning.xcconfig` to .gitignore"
                )
        for rel in files:
            p = Path(rel)
            if len(p.parts) == 3 and p.parts[0] == "apps" and p.name == "project.yml" and not p.parts[1].startswith("legacy"):
                full = root / rel
                if full.is_file():
                    text = full.read_text(encoding="utf-8", errors="replace")
                    if "Base.xcconfig" not in text:
                        errors.append(
                            f"{rel}: monorepo app project.yml missing Base.xcconfig -> inherit shared defaults via `configFiles: ../../Config/Base.xcconfig`"
                        )

    if errors:
        return "fail", "; ".join(errors[:5])
    return "pass", f"swift-apple probe ok ({len(xcodeprojs)} xcodeproj checked)"


def check_rust_probe(root: Path, *, only_files: set[str] | None = None) -> tuple[str, str]:
    """Manifest-probed hygiene for Rust repositories."""
    files = _scoped_files(root, only_files)
    errors: list[str] = []
    for rel in files:
        if not rel.endswith(".rs") or "tests" in Path(rel).parts or "third_party" in Path(rel).parts:
            continue
        full = root / rel
        if not full.is_file():
            continue
        cleaned = strip_rust_comments(full.read_text(encoding="utf-8", errors="replace"))
        if "danger_accept_invalid_certs(true)" in cleaned:
            errors.append(f"{rel}: danger_accept_invalid_certs(true) forbidden in production Rust")
    if errors:
        return "fail", "; ".join(errors[:5])
    return "pass", "rust probe ok"


def check_python_probe(root: Path, *, only_files: set[str] | None = None) -> tuple[str, str]:
    """Manifest-probed hygiene for Python repositories."""
    files = _scoped_files(root, only_files)
    errors: list[str] = []
    checked = 0
    for rel in files:
        if not rel.endswith(".py") or "third_party" in Path(rel).parts:
            continue
        full = root / rel
        if not full.is_file() or full.is_symlink():
            continue
        checked += 1
        try:
            ast.parse(full.read_text(encoding="utf-8", errors="replace"), filename=rel)
        except SyntaxError as exc:
            errors.append(f"{rel}:{exc.lineno}: Python SyntaxError: {exc.msg}")
    if errors:
        return "fail", "; ".join(errors[:5])
    return "pass", f"python probe ok ({checked} .py parsed)"


def _parse_numstat_z(raw: bytes) -> list[tuple[int, int, str, str]]:
    """Parse `git diff --numstat -z` output into `(added, deleted, old_path, new_path)` tuples."""
    tokens = raw.split(b"\x00")
    entries: list[tuple[int, int, str, str]] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok:
            i += 1
            continue
        parts = tok.decode("utf-8", errors="replace").split("\t", 2)
        if len(parts) < 3:
            i += 1
            continue
        add_s, del_s, path_s = parts
        if path_s == "":
            if i + 2 < len(tokens):
                old_p = tokens[i + 1].decode("utf-8", errors="replace")
                new_p = tokens[i + 2].decode("utf-8", errors="replace")
                i += 3
            else:
                break
        else:
            old_p = path_s
            new_p = path_s
            i += 1
        if add_s == "-" or del_s == "-":
            continue
        try:
            entries.append((int(add_s), int(del_s), old_p, new_p))
        except ValueError:
            continue
    return entries


def _git_blob_lines(root: Path, rev: str, rel_path: str) -> int:
    spec = f":{rel_path}" if rev == "" else f"{rev}:{rel_path}"
    res = subprocess.run(["git", "-C", str(root), "show", spec], capture_output=True, check=False)
    if res.returncode != 0:
        return 0
    return len(res.stdout.splitlines())


def check_god_file_ratchet(
    root: Path,
    max_lines: int = 2000,
    *,
    only_files: set[str] | None = None,
) -> tuple[str, str]:
    """Fail if any tracked source file over `max_lines` has net-positive line additions in git diff."""
    if max_lines <= 0:
        return "pass", "god-file ratchet disabled"
    if subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        check=False,
    ).returncode != 0:
        return "pass", "not a git repository"
    if subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        check=False,
    ).returncode != 0:
        return "pass", "no commits yet"

    staged_res = subprocess.run(
        ["git", "-C", str(root), "diff", "--cached", "-M", "--numstat", "-z", "HEAD"],
        capture_output=True,
        check=False,
    )
    wt_res = subprocess.run(
        ["git", "-C", str(root), "diff", "-M", "--numstat", "-z", "HEAD"],
        capture_output=True,
        check=False,
    )
    staged_entries = _parse_numstat_z(staged_res.stdout) if (staged_res.returncode == 0 and staged_res.stdout) else []
    wt_entries = _parse_numstat_z(wt_res.stdout) if (wt_res.returncode == 0 and wt_res.stdout) else []

    batches: list[tuple[str, str, str | None, list[tuple[int, int, str, str]]]] = []
    if staged_entries or wt_entries:
        if staged_entries:
            batches.append(("staged", "HEAD", "", staged_entries))
        if wt_entries:
            batches.append(("working-tree", "HEAD", None, wt_entries))
        scope_label = "+".join(b[0] for b in batches)
    else:
        if subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD~1"],
            capture_output=True,
            check=False,
        ).returncode != 0:
            return "pass", "initial commit (no HEAD~1)"
        commit_res = subprocess.run(
            ["git", "-C", str(root), "diff", "-M", "--numstat", "-z", "HEAD~1..HEAD"],
            capture_output=True,
            check=False,
        )
        if commit_res.returncode != 0 or not commit_res.stdout:
            return "pass", f"god-file ratchet ok (max {max_lines}L, 0 diff entries)"
        batches.append(("HEAD~1..HEAD", "HEAD~1", "HEAD", _parse_numstat_z(commit_res.stdout)))
        scope_label = "HEAD~1..HEAD"

    violations: list[str] = []
    reported_paths: set[str] = set()
    for scope, base_rev, cur_rev, entries in batches:
        for added, deleted, old_path, new_path in entries:
            if new_path in reported_paths or added <= deleted:
                continue
            if only_files is not None and new_path not in only_files:
                continue
            p = PurePosixPath(new_path)
            if p.suffix.lower() not in GOD_FILE_EXTS:
                continue
            if any(part in GOD_FILE_SKIP_PARTS for part in p.parts):
                continue
            base_lines = _git_blob_lines(root, base_rev, old_path)
            if cur_rev is None:
                full = root / new_path
                cur_lines = len(full.read_bytes().splitlines()) if full.is_file() else 0
            else:
                cur_lines = _git_blob_lines(root, cur_rev, new_path)
            if base_lines > max_lines or cur_lines > max_lines:
                reported_paths.add(new_path)
                violations.append(
                    f"{new_path}: god-file diff ratchet ({scope}): {base_lines}L -> {cur_lines}L "
                    f"(+{added}/-{deleted}, max {max_lines}L) -> extract a deep module via codebase-deepen before adding lines"
                )
    if violations:
        return "fail", "; ".join(violations[:5])
    return "pass", f"god-file ratchet ok ({scope_label}, max {max_lines}L)"


def check_invariants_runner_contract(
    root: Path,
    gates_dir: str,
    custom_cmd: str = "",
    *,
    repo_mode: str = "standalone",
) -> tuple[str, str]:
    """Verify the repository exposes an executable invariant runner supporting --json, --scope, --self-test."""
    if custom_cmd:
        # Custom CLI runner (e.g., `uv run pytest --invariants`): verify help mentions flags if possible.
        return "pass", f"custom invariants command configured ({custom_cmd})"
    inv = root / gates_dir / "check-invariants.py"
    if not inv.is_file():
        if repo_mode == "fork":
            return (
                "pass",
                f"fork mode (no {gates_dir}/check-invariants.py yet; add one or set [gates].invariants_cmd for fork seams)",
            )
        return (
            "fail",
            f"missing {gates_dir}/check-invariants.py -> run `~/.agents/bin/aos adopt {root}` to scaffold a self-tested invariant runner",
        )
    text = inv.read_text(encoding="utf-8", errors="replace")
    missing_flags = [flag for flag in ("--json", "--scope", "--self-test") if flag not in text]
    if missing_flags:
        return (
            "fail",
            f"{gates_dir}/check-invariants.py missing CLI flags: {', '.join(missing_flags)} -> align to universal contract",
        )
    return "pass", f"{gates_dir}/check-invariants.py supports --json, --scope, --self-test"


def discover_t3_state_dbs(home: Path | None = None) -> list[Path]:
    """Discover local T3 Code `statev2.sqlite` databases (read-only); empty if T3 is absent."""
    override = os.environ.get("AOS_T3_STATE_DB")
    if override is not None:
        return [
            Path(p).expanduser().resolve()
            for p in override.split(os.pathsep)
            if p.strip() and Path(p).expanduser().is_file()
        ]
    base = (home if home is not None else Path.home()).expanduser()
    candidates: list[Path] = [base / ".t3/userdata/statev2.sqlite"]
    for match in sorted(glob.glob(str(base / "Library/Application Support/*/userdata/statev2.sqlite"))):
        candidates.append(Path(match))
    seen: set[Path] = set()
    dbs: list[Path] = []
    for cand in candidates:
        if cand.is_file():
            resolved = cand.resolve()
            if resolved not in seen:
                seen.add(resolved)
                dbs.append(resolved)
    return dbs


_ICON_SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "target",
        "dist",
        "build",
        ".venv",
        "venv",
        "vendor",
        "third_party",
        "data",
        ".next",
        ".wrangler",
        "__pycache__",
        "DerivedData",
        ".build",
        ".swiftpm",
    }
)


def _discover_native_repo_icons(workspace_root: str, *, home: Path | None = None) -> list[Path]:
    """Find native square/brand icon assets in a workspace (preferring SVG over PNG, never wide banners)."""
    if not workspace_root or not workspace_root.strip():
        return []
    root = Path(workspace_root.strip()).expanduser()
    if not root.is_dir():
        return []
    ranked: list[tuple[int, int, str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        rel_parts = dp.relative_to(root).parts
        if len(rel_parts) >= 5:
            dirnames[:] = []
        else:
            dirnames[:] = sorted(d for d in dirnames if d not in _ICON_SKIP_DIRS and not d.startswith("."))
        parent_name = dp.name.lower()
        for fname in sorted(filenames):
            fl = fname.lower()
            if "banner" in fl:
                continue
            cand = dp / fname
            rel = str(cand.relative_to(root))
            depth = len(rel_parts)
            if fl in ("favicon.svg", "icon.svg", "mark.svg", "logo-icon.svg") or fl.endswith("-icon.svg"):
                ranked.append((0, depth, rel, cand))
            elif parent_name == "brand" and fl.endswith(".svg"):
                ranked.append((1, depth, rel, cand))
            elif parent_name == "brand" and fl.endswith(".png") and (
                "internal" in rel_parts or "icon" in fl or "avatar" in fl or fl == f"{root.name.lower()}.png"
            ):
                ranked.append((2, depth, rel, cand))
    base = (home if home is not None else Path.home()).expanduser()
    cached_brand = base / ".t3/project-icons" / f"{root.name.lower()}-brand.svg"
    if cached_brand.is_file():
        ranked.append((3, 0, str(cached_brand), cached_brand))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    seen: set[Path] = set()
    out: list[Path] = []
    for _, _, _, p in ranked:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def _parse_t3_project_icon(project_icon_json: str | None) -> tuple[str | None, str | None]:
    """Return `(kind, summary)` for a valid T3 `project_icon_json` payload."""
    if not project_icon_json:
        return None, None
    try:
        data = json.loads(project_icon_json)
    except json.JSONDecodeError:
        return None, None
    if not isinstance(data, dict):
        return None, None
    kind = data.get("kind")
    if kind == "emoji" and isinstance(data.get("emoji"), str) and data["emoji"].strip():
        return "emoji", data["emoji"].strip()
    if kind == "lucide" and isinstance(data.get("name"), str) and data["name"].strip():
        return "lucide", f"lucide:{data['name'].strip()}"
    if kind == "monogram" and isinstance(data.get("text"), str) and data["text"].strip():
        return "monogram", f"monogram:{data['text'].strip()}"
    return None, None


def _resolve_t3_favicon(workspace_root: str, favicon_path: str | None) -> tuple[str | None, Path | None]:
    """Return `(raw_stripped, resolved_existing_path_or_None)` for `favicon_path`."""
    if not favicon_path or not favicon_path.strip():
        return None, None
    raw = favicon_path.strip()
    fav = Path(raw).expanduser()
    if not fav.is_absolute() and workspace_root:
        fav = Path(workspace_root).expanduser() / fav
    return raw, (fav if fav.is_file() else None)


def _t3_icon_summary(workspace_root: str, project_icon_json: str | None, favicon_path: str | None) -> str | None:
    """Return a short icon summary if a T3 project has a valid `projectIcon` or existing `faviconPath`."""
    _, icon_summary = _parse_t3_project_icon(project_icon_json)
    if icon_summary:
        return icon_summary
    raw_fav, fav_file = _resolve_t3_favicon(workspace_root, favicon_path)
    if raw_fav and fav_file is not None:
        return f"favicon:{raw_fav}"
    return None


def _diagnose_t3_project_icon(
    project: dict[str, Any], *, home: Path | None = None
) -> str | None:
    """Return actionable remediation when a T3 project icon is missing, shadowed, or uses emoji over a native icon."""
    pid = project["project_id"]
    title = project["title"]
    ws_root = project["workspace_root"]
    icon_kind, icon_summary = _parse_t3_project_icon(project.get("project_icon_json"))
    raw_fav, fav_file = _resolve_t3_favicon(ws_root, project.get("favicon_path"))
    native_icons = _discover_native_repo_icons(ws_root, home=home)

    # T3 Code renders `projectIcon` over `faviconPath`; having both set silently shadows the native icon.
    if icon_summary and raw_fav:
        if fav_file is not None:
            return (
                f"T3 project {title!r} ({pid}) has both projectIcon ({icon_summary}) and faviconPath ({raw_fav}); "
                f"T3 renders projectIcon and ignores faviconPath -> "
                f"call t3_project_update(projectId={pid!r}, faviconPath={str(fav_file)!r}, projectIcon=None)"
            )
        if native_icons:
            return (
                f"T3 project {title!r} ({pid}) has dangling faviconPath ({raw_fav}) alongside projectIcon -> "
                f"call t3_project_update(projectId={pid!r}, faviconPath={str(native_icons[0])!r}, projectIcon=None)"
            )
        return (
            f"T3 project {title!r} ({pid}) has dangling faviconPath ({raw_fav}) alongside projectIcon -> "
            f"call t3_project_update(projectId={pid!r}, faviconPath=None)"
        )

    if fav_file is not None:
        return None

    if icon_kind == "emoji" and native_icons:
        return (
            f"T3 project {title!r} ({pid}) uses emoji {icon_summary!r} despite native icon {native_icons[0]} -> "
            f"call t3_project_update(projectId={pid!r}, faviconPath={str(native_icons[0])!r}, projectIcon=None)"
        )

    if icon_summary:
        return None

    if native_icons:
        return (
            f"T3 project {title!r} ({pid}) missing icon (native icon found: {native_icons[0]}) -> "
            f"call t3_project_update(projectId={pid!r}, faviconPath={str(native_icons[0])!r}, projectIcon=None)"
        )
    return (
        f"T3 project {title!r} ({pid}) missing icon -> "
        f"call t3_project_update(projectId={pid!r}, faviconPath='<native-square-svg-or-~/.t3/project-icons/<slug>-brand.svg>', projectIcon=None) "
        f"(use projectIcon emoji/lucide only for non-repo scratch folders)"
    )


def _resolve_safe(raw_path: str) -> Path | None:
    if not raw_path or not raw_path.strip():
        return None
    try:
        return Path(raw_path.strip()).expanduser().resolve()
    except OSError:
        return None


def read_active_t3_projects(home: Path | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Read active (non-deleted, non-archived) T3 projects strictly read-only across local state DBs."""
    dbs = discover_t3_state_dbs(home)
    if not dbs:
        return [], []
    projects: list[dict[str, Any]] = []
    errors: list[str] = []
    for db in dbs:
        try:
            conn = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=2.0)
        except sqlite3.Error as exc:
            errors.append(f"unreadable T3 state DB {db}: {exc}")
            continue
        try:
            cur = conn.cursor()
            tbl = cur.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='projection_projects'"
            ).fetchone()
            if not tbl:
                continue
            cols = {row[1] for row in cur.execute("PRAGMA table_info(projection_projects)").fetchall()}
            if not {"project_id", "title", "workspace_root"}.issubset(cols):
                continue
            sel_icon = "project_icon_json" if "project_icon_json" in cols else "NULL"
            sel_fav = "favicon_path" if "favicon_path" in cols else "NULL"
            sel_tracked = "tracked_folders_json" if "tracked_folders_json" in cols else "'[]'"
            where_parts: list[str] = []
            if "deleted_at" in cols:
                where_parts.append("deleted_at IS NULL")
            if "archived_at" in cols:
                where_parts.append("archived_at IS NULL")
            where_sql = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""
            rows = cur.execute(
                f"SELECT project_id, title, workspace_root, {sel_icon}, {sel_fav}, {sel_tracked} "
                f"FROM projection_projects{where_sql} ORDER BY created_at"
                if "created_at" in cols
                else f"SELECT project_id, title, workspace_root, {sel_icon}, {sel_fav}, {sel_tracked} "
                f"FROM projection_projects{where_sql}"
            ).fetchall()
            for pid, title, ws_root, icon_json, fav_path, tracked_json in rows:
                tracked_paths: list[Path] = []
                if tracked_json:
                    try:
                        parsed = json.loads(tracked_json)
                    except json.JSONDecodeError:
                        parsed = []
                    if isinstance(parsed, list):
                        for item in parsed:
                            if isinstance(item, dict) and isinstance(item.get("path"), str):
                                rp = _resolve_safe(item["path"])
                                if rp is not None:
                                    tracked_paths.append(rp)
                icon_summary = _t3_icon_summary(ws_root or "", icon_json, fav_path)
                projects.append(
                    {
                        "project_id": str(pid),
                        "title": str(title),
                        "workspace_root": str(ws_root or ""),
                        "resolved_root": _resolve_safe(ws_root or ""),
                        "tracked_paths": tracked_paths,
                        "project_icon_json": icon_json,
                        "favicon_path": fav_path,
                        "icon": icon_summary,
                    }
                )
        except sqlite3.Error as exc:
            errors.append(f"failed reading projection_projects in {db}: {exc}")
        finally:
            conn.close()
    return projects, errors


def check_t3_project_icon(repo_root: Path, *, home: Path | None = None) -> tuple[str, str] | None:
    """Verify a repository registered in local T3 Code uses an explicit, unshadowed, native-preferred icon."""
    projects, errors = read_active_t3_projects(home)
    if errors:
        return "fail", "; ".join(errors[:3])
    if not projects:
        return None
    target = repo_root.resolve()
    matched = [
        p
        for p in projects
        if p["resolved_root"] == target or target in p["tracked_paths"]
    ]
    if not matched:
        return None
    issues = [msg for p in matched if (msg := _diagnose_t3_project_icon(p, home=home))]
    if issues:
        return "fail", "; ".join(issues[:3])
    summary = ", ".join(f"{p['title']}={p['icon']}" for p in matched)
    return "pass", f"T3 project icon set ({summary})"


def check_all_t3_project_icons(*, home: Path | None = None) -> tuple[str, str] | None:
    """Audit every active local T3 Code project for a valid, unshadowed, native-preferred icon."""
    projects, errors = read_active_t3_projects(home)
    if errors:
        return "fail", "; ".join(errors[:3])
    if not projects:
        return None
    issues = [msg for p in projects if (msg := _diagnose_t3_project_icon(p, home=home))]
    if issues:
        return "fail", "; ".join(issues)
    return "pass", f"{len(projects)}/{len(projects)} active T3 project(s) have valid icons"


def codex_guard_hook(home: Path, *, timeout_s: float = 20) -> dict[str, Any] | None:
    """Return Codex's own record of the shared command guard, or None when Codex is not installed.

    WHY: Codex silently skips hooks the user has not trusted, so a linked hooks.json proves nothing.
    """
    codex = shutil.which("codex") or shutil.which(str(home / ".local/bin/codex"))
    if codex is None:
        return None
    requests = (
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "agent-os", "version": "1"}}},
        {"method": "initialized"},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [str(home)]}},
    )
    proc = subprocess.Popen(
        [codex, "app-server"],
        env={**os.environ, "HOME": str(home), "CODEX_HOME": str(home / ".codex")},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    timer = threading.Timer(timeout_s, proc.kill)
    timer.start()
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
        proc.stdin.flush()
        for line in proc.stdout:
            reply = json.loads(line)
            if reply.get("id") == 2:
                for entry in reply.get("result", {}).get("data", []):
                    for hook in entry.get("hooks", []):
                        if "guard-command.py --driver codex" in (hook.get("command") or ""):
                            return hook
                break
    except (OSError, ValueError):
        pass
    finally:
        timer.cancel()
        proc.kill()
        proc.wait()
    return {"trustStatus": "not reported by codex app-server"}
