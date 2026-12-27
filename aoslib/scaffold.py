"""Repository creation, adoption, and hash-stamped gate sync (`aos new`, `adopt`, `gates`).

Owns: Day-0 repo scaffolding, non-destructive legacy adoption, and canonical gate distribution.
Excludes: read-only compliance auditing (`aoslib.doctor`) and global $HOME symlink wiring (`sync.sh`).

INVARIANT: `adopt` and `gates sync` never delete user documentation or overwrite custom
`check-invariants.py` files; they install/sync canonical gates and emit actionable triage items.
"""

from __future__ import annotations

import html
import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

from aoslib.contract import (
    CANONICAL_GATES,
    TIER_DEFAULTS,
    canonical_gate_path,
    detect_ecosystems,
    detect_gates_dir,
    load_repo_contract,
    read_gate_stamp,
    render_contract_toml,
    render_stamped_gate,
)
from aoslib.probes import check_module_doc_headers, check_t3_project_icon

_STARTER_GITIGNORE = (
    ".DS_Store\n"
    "__pycache__/\n"
    "*.py[cod]\n"
    ".env\n"
    ".env.*\n"
    "!.env.example\n"
    "LocalSigning.xcconfig\n"
    "*.p12\n"
    "*.p8\n"
    "*.mobileprovision\n"
)


def _write_text(path: Path, content: str, *, executable: bool = False, dry_run: bool = False) -> None:
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if executable:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def install_hooks(agent_os_root: Path, repo_root: Path, *, dry_run: bool = False) -> str:
    if dry_run:
        return f"would install git hooks in {repo_root}"
    installer = agent_os_root / "scripts" / "install-git-hooks.sh"
    res = subprocess.run([str(installer), str(repo_root)], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"install-git-hooks failed for {repo_root}: {(res.stderr or res.stdout).strip()}")
    return res.stdout.strip()


def render_starter_banner_svg(repo_name: str, *, tier: int = 2) -> str:
    """Render a Day-0 unified-fingerprint hero banner (1280x320, 4:1, dark+light safe).

    Shared fingerprint: 1280x320 canvas, rx=18 frame, left typographic lockup + right emblem.
    Customize surface gradient, accent token, and right-side motif to match each project's theme.
    """
    display_name = repo_name.strip() or "project"
    escaped_name = html.escape(display_name)
    tokens = [tok for tok in re.split(r"[^A-Za-z0-9]+", display_name) if tok]
    if len(tokens) >= 2:
        monogram = (tokens[0][0] + tokens[1][0]).upper()
    else:
        monogram = display_name[:2].upper()
    escaped_mono = html.escape(monogram)
    title_size = 84 if len(display_name) <= 14 else (66 if len(display_name) <= 20 else 50)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="320" viewBox="0 0 1280 320" role="img" aria-labelledby="banner-title banner-desc">
  <title id="banner-title">{escaped_name}</title>
  <desc id="banner-desc">{escaped_name} — minimalist project hero banner (1280x320 unified layout; customize theme palette and motif to fit project taste).</desc>
  <defs>
    <radialGradient id="surface" cx="28%" cy="32%" r="88%">
      <stop offset="0%" stop-color="#171b24"/>
      <stop offset="55%" stop-color="#0e1017"/>
      <stop offset="100%" stop-color="#08090d"/>
    </radialGradient>
    <radialGradient id="aura" cx="80%" cy="50%" r="34%">
      <stop offset="0%" stop-color="#6ec49c" stop-opacity="0.20"/>
      <stop offset="58%" stop-color="#6ec49c" stop-opacity="0.04"/>
      <stop offset="100%" stop-color="#6ec49c" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="core-rim" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#6ec49c" stop-opacity="0.72"/>
      <stop offset="100%" stop-color="#f2ede4" stop-opacity="0.22"/>
    </linearGradient>
    <linearGradient id="core-fill" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#161c26"/>
      <stop offset="100%" stop-color="#0d1118"/>
    </linearGradient>
  </defs>

  <rect x="0.5" y="0.5" width="1279" height="319" rx="18" fill="url(#surface)" stroke="#252a35" stroke-width="1"/>
  <rect x="1" y="1" width="1278" height="318" rx="17.5" fill="url(#aura)"/>

  <!-- Left: pure wordmark + short whisper tagline (keep text minimal) -->
  <g transform="translate(96 0)">
    <text x="-3" y="170" fill="#f2ede4" font-family="-apple-system, BlinkMacSystemFont, 'SF Pro Display', 'Inter', 'Segoe UI', sans-serif" font-size="{title_size}" font-weight="700" letter-spacing="-3.0">{escaped_name}</text>
    <text x="1" y="218" fill="#8b877f" font-family="-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Inter', 'Segoe UI', sans-serif" font-size="22" font-weight="400">Concise project tagline.</text>
  </g>

  <!-- Right: minimal geometric mark (customize motif & palette per project) -->
  <g transform="translate(1030 160)">
    <circle cx="0" cy="0" r="80" fill="none" stroke="#f2ede4" stroke-opacity="0.11" stroke-width="1.2"/>
    <rect x="-40" y="-40" width="80" height="80" rx="20" fill="url(#core-fill)" stroke="url(#core-rim)" stroke-width="1.5"/>
    <text x="0" y="12" text-anchor="middle" fill="#f2ede4" font-family="-apple-system, BlinkMacSystemFont, 'SF Pro Display', 'Inter', sans-serif" font-size="32" font-weight="700" letter-spacing="1">{escaped_mono}</text>
  </g>
</svg>
'''


def _probe_readme_visuals(agent_os_root: Path, repo_root: Path) -> tuple[bool, bool]:
    """Probe whether an existing repo already satisfies README banner and badge gates."""
    script = canonical_gate_path(agent_os_root, "check-docs.sh")
    env = os.environ.copy()
    env["REQUIRE_README_BANNER"] = "1"
    env["REQUIRE_README_BADGES"] = "1"
    res = subprocess.run(
        ["bash", str(script), "--root", str(repo_root), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        payload = json.loads(res.stdout)
    except json.JSONDecodeError:
        return False, False
    return bool(payload.get("readme_banner", False)), int(payload.get("readme_badges", 0)) >= 2


def render_starter_invariants_py(repo_name: str, gates_dir: str, *, include_dead_code: bool = True) -> str:
    """Render a standalone, self-tested starter `check-invariants.py` with --json, --scope, --self-test."""
    dead_code_fn = (
        f'''

def check_dead_code(root: Path) -> tuple[str, str]:
    gate = root / "{gates_dir}" / "check-dead-code.sh"
    if not gate.is_file():
        return "fail", "missing {gates_dir}/check-dead-code.sh -> run `aos gates sync`"
    r = run_cmd(["bash", str(gate), "--root", str(root)])
    if r.returncode != 0:
        return "fail", (r.stdout + "\\n" + r.stderr).strip()
    return "pass", r.stdout.strip()
'''
        if include_dead_code
        else ""
    )
    dead_code_suite_entry = '        ("check-dead-code", check_dead_code),\n' if include_dead_code else ""
    selftest_gates = '("check-docs.sh", "check-private.sh", "check-dead-code.sh")' if include_dead_code else '("check-docs.sh", "check-private.sh")'
    selftest_label = "docs, private, dead-code, syntax, makefile" if include_dead_code else "docs, private, syntax, makefile"
    return f'''#!/usr/bin/env python3
"""Executable repository invariants & negative-control self-tests for {repo_name}.

Owns: deterministic structural checks replacing prose guardrails in AGENTS.md.
Excludes: heavy builds or integration suites (invoked separately via repo test commands).

Pipeline:
  discover tracked files -> run scoped checks -> JSON or human scorecard (0=ok, 1=fail, 2=usage)
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable


def run_cmd(argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def git_tracked_files(root: Path) -> list[str]:
    res = run_cmd(["git", "-C", str(root), "ls-files", "-coz", "--exclude-standard"])
    if res.returncode == 0:
        return sorted(p for p in res.stdout.split("\\0") if p)
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and ".git" not in p.parts)


def check_script_syntax(root: Path) -> tuple[str, str]:
    errors: list[str] = []
    counts = {{"sh": 0, "py": 0, "json": 0}}
    for rel in git_tracked_files(root):
        p = root / rel
        if not p.is_file() or p.is_symlink() or "third_party" in Path(rel).parts:
            continue
        if rel.endswith(".sh"):
            counts["sh"] += 1
            r = run_cmd(["bash", "-n", str(p)])
            if r.returncode != 0:
                errors.append(f"{{rel}}: {{(r.stderr or r.stdout).strip()}}")
        elif rel.endswith(".py"):
            counts["py"] += 1
            try:
                ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=rel)
            except SyntaxError as exc:
                errors.append(f"{{rel}}:{{exc.lineno}}: {{exc.msg}}")
        elif rel.endswith(".json"):
            counts["json"] += 1
            try:
                json.loads(p.read_text(encoding="utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                errors.append(f"{{rel}}: {{exc}}")
    if errors:
        return "fail", "; ".join(errors[:5])
    return "pass", f"syntax ok ({{counts['sh']}} .sh, {{counts['py']}} .py, {{counts['json']}} .json)"


def check_docs(root: Path) -> tuple[str, str]:
    gate = root / "{gates_dir}" / "check-docs.sh"
    if not gate.is_file():
        return "fail", "missing {gates_dir}/check-docs.sh -> run `aos gates sync`"
    r = run_cmd(["bash", str(gate), "--root", str(root)])
    if r.returncode != 0:
        return "fail", (r.stderr or r.stdout).strip()
    return "pass", r.stdout.strip()


def check_private(root: Path) -> tuple[str, str]:
    gate = root / "{gates_dir}" / "check-private.sh"
    if not gate.is_file():
        return "fail", "missing {gates_dir}/check-private.sh -> run `aos gates sync`"
    r = run_cmd(["bash", str(gate), "--root", str(root)])
    if r.returncode != 0:
        return "fail", (r.stdout + "\\n" + r.stderr).strip()
    return "pass", r.stdout.strip(){dead_code_fn}


def check_makefile_fail_closed(root: Path) -> tuple[str, str]:
    mk = root / "Makefile"
    if not mk.is_file():
        return "pass", "no Makefile"
    hits = [
        idx
        for idx, line in enumerate(mk.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
        if re.search(r"Skipping\\b", line, re.IGNORECASE) and not re.search(r"\\bexit\\s+[1-9]", line)
    ]
    if hits:
        return "fail", f"silent skip in Makefile line(s) {{hits}} -> fail closed with non-zero exit"
    return "pass", "Makefile fail-closed"


def selftest_controls(root: Path) -> tuple[str, str]:
    errors: list[str] = []
    # 1. Verify bundled canonical gate negative controls
    for name in {selftest_gates}:
        gate = root / "{gates_dir}" / name
        if gate.is_file():
            r = run_cmd(["bash", str(gate), "--self-test"])
            if r.returncode != 0:
                errors.append(f"{{name}} --self-test failed: {{(r.stderr or r.stdout).strip()}}")
    # 2. Verify syntax & Makefile checks catch synthetic defects
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        (p / "bad.py").write_text("def broken(:\\n    pass\\n", encoding="utf-8")
        st, _ = check_script_syntax(p)
        if st != "fail":
            errors.append("check_script_syntax missed broken .py")
        (p / "Makefile").write_text("lint:\\n\\t@echo Skipping.\\n", encoding="utf-8")
        st_mk, _ = check_makefile_fail_closed(p)
        if st_mk != "fail":
            errors.append("check_makefile_fail_closed missed silent Skipping")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "self-tests ok ({selftest_label} negative controls)"


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify {repo_name} executable invariants.")
    ap.add_argument("--root", default="", help="Repository root")
    ap.add_argument("--json", action="store_true", help="Emit JSON scorecard")
    ap.add_argument("--self-test", action="store_true", help="Run negative-control self-tests")
    ap.add_argument("--scope", action="append", default=[], help="Comma-separated/repeatable check IDs")
    args = ap.parse_args()

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    suite: list[tuple[str, Callable[[Path], tuple[str, str]]]] = [
        ("script-syntax", check_script_syntax),
        ("check-docs", check_docs),
        ("check-private", check_private),
{dead_code_suite_entry}        ("makefile-fail-closed", check_makefile_fail_closed),
    ]
    if args.self_test:
        suite.append(("self-test:controls", selftest_controls))

    if args.scope:
        requested = [tok.strip() for raw in args.scope for tok in raw.split(",") if tok.strip()]
        if not requested:
            ap.error("--scope requires at least one non-empty check ID")
        available = {{cid for cid, _ in suite}}
        unknown = sorted(set(requested) - available)
        if unknown:
            ap.error(f"unknown --scope check ID(s): {{', '.join(unknown)}}")
        wanted = set(requested)
        suite = [item for item in suite if item[0] in wanted]

    results: list[dict[str, Any]] = []
    failed = False
    for cid, fn in suite:
        t0 = time.monotonic()
        status, detail = fn(root)
        if status == "fail":
            failed = True
        results.append({{"id": cid, "status": status, "duration_ms": int((time.monotonic() - t0) * 1000), "detail": detail}})

    if args.json:
        print(json.dumps({{"ok": not failed, "root": str(root), "checks": results}}, indent=2))
    else:
        for r in results:
            print(f"[{{r['status'].upper()}}] {{r['id']}} ({{r['duration_ms']}}ms): {{r['detail']}}")
        if failed:
            print("check-invariants: FAILED", file=sys.stderr)
        else:
            print(f"check-invariants: OK ({{len(results)}} checks)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _render_starter_agents_md(
    repo_name: str,
    gates_dir: str,
    *,
    ecosystems: list[str] | None = None,
    include_dead_code: bool = True,
) -> str:
    eco_line = f"- Detected ecosystems: {', '.join(ecosystems)}.\n" if ecosystems else ""
    gates_cmd = (
        f"./{gates_dir}/check-docs.sh && ./{gates_dir}/check-private.sh && ./{gates_dir}/check-dead-code.sh"
        if include_dead_code
        else f"./{gates_dir}/check-docs.sh && ./{gates_dir}/check-private.sh"
    )
    return (
        f"# {repo_name} (`AGENTS.md`)\n\n"
        f"Code, tests, module headers (`INVARIANT:`/`WHY:` tags), and `{gates_dir}/check-invariants.py` are the source of truth.\n\n"
        "## Commands\n\n"
        "```sh\n"
        f"./{gates_dir}/check-invariants.py && ./{gates_dir}/check-invariants.py --self-test\n"
        f"{gates_cmd}\n"
        "```\n\n"
        "## Rules Automated Checks Cannot Catch\n\n"
        f"{eco_line}"
        "- Document top-level modules with 3-8 line ownership/invariant headers and preserve `INVARIANT:`/`WHY:` comments unless the underlying constraint is removed.\n"
        "- Record consequential tooling, architecture, and rejected alternatives in `DECISIONS.md` (1-3 lines per entry).\n"
        "- Track roadmap and follow-up work in GitHub Issues, never Markdown checklists.\n"
    )


def _render_starter_decisions_md() -> str:
    return (
        "# Architectural Decisions & Rejected Graveyard (`DECISIONS.md`)\n\n"
        "Append-only ledger of *why* and *what was rejected* (1-3 lines per entry; code shows *how*).\n\n"
        "## Tooling & Architecture\n\n"
        "- **D-001 (Tooling & Rebuild vs. Reuse):** Pending initial stack selection — compare SOTA/niche options and record why we reused or rebuilt here before shipping v1.\n"
    )


def _render_starter_security_md() -> str:
    return (
        "# Security Policy\n\n"
        "- Never commit secrets, private keys, personal identifiers, RFC 1918 LAN addresses, or signing profiles.\n"
        "- Enforce trust boundaries deterministically in code with negative-control tests.\n"
    )


def _render_starter_readme_md(
    name: str,
    *,
    tier: int,
    gates_dir: str = "scripts",
    banner_rel: str = "",
    include_invariants_link: bool = True,
) -> str:
    inv_row = (
        f"| Executable invariants & negative controls | [`{gates_dir}/check-invariants.py`]({gates_dir}/check-invariants.py) |\n"
        if include_invariants_link
        else ""
    )
    if tier >= 2:
        inv_badge = (
            f'  <a href="{gates_dir}/check-invariants.py"><img src="https://img.shields.io/badge/Gates-Self--Tested-3f9972?style=flat-square&labelColor=101116" alt="Self-tested invariants" /></a>\n'
            if include_invariants_link
            else '  <a href="AGENTS.md"><img src="https://img.shields.io/badge/Rules-AGENTS.md-3f9972?style=flat-square&labelColor=101116" alt="Agent rules" /></a>\n'
        )
        return (
            '<p align="center">\n'
            f'  <img src="{banner_rel}" width="820" alt="{name} — project hero banner" />\n'
            "</p>\n\n"
            '<p align="center">\n'
            f'  <a href=".agents/contract.toml"><img src="https://img.shields.io/badge/Agent--OS-Tier_{tier}-efe9df?style=flat-square&labelColor=101116" alt="Agent-OS Tier {tier}" /></a>\n'
            f"{inv_badge}"
            '  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Security-SECURITY.md-3f9972?style=flat-square&labelColor=101116" alt="Security policy" /></a>\n'
            "</p>\n\n"
            "---\n\n"
            f"**{name}** — one-sentence purpose and core value proposition.\n\n"
            "## Start here\n\n"
            "| Need | Entry Point |\n"
            "|---|---|\n"
            "| Agent instructions & verification gates | [`AGENTS.md`](AGENTS.md) |\n"
            "| Architectural decisions & rejected options | [`DECISIONS.md`](DECISIONS.md) |\n"
            "| Trust boundaries & security policy | [`SECURITY.md`](SECURITY.md) |\n"
            f"{inv_row}"
        )
    return (
        f"# {name}\n\n"
        "One-sentence purpose and quickstart.\n\n"
        "## Start here\n\n"
        "| Need | Entry Point |\n"
        "|---|---|\n"
        "| Agent instructions & verification gates | [`AGENTS.md`](AGENTS.md) |\n"
        f"{inv_row}"
    )


_GATE_SYNC_FLAGS: dict[str, str] = {
    "check-docs.sh": "sync_check_docs",
    "check-private.sh": "sync_check_private",
    "check-dead-code.sh": "sync_check_dead_code",
}


def sync_gates_for_repo(
    agent_os_root: Path,
    repo_root: Path,
    *,
    check_only: bool = False,
    dry_run: bool = False,
    gates_dir: str | None = None,
) -> dict[str, Any]:
    repo_root = repo_root.resolve()
    contract = load_repo_contract(repo_root, agent_os_root)
    resolved_gates_dir = gates_dir if gates_dir is not None else contract["gates"]["dir"]
    gates_cfg = contract["gates"]

    actions: list[dict[str, str]] = []
    drifted = False

    for gname in CANONICAL_GATES:
        flag = _GATE_SYNC_FLAGS.get(gname)
        if not flag or not gates_cfg.get(flag, False):
            continue
        rendered, expected_sha = render_stamped_gate(
            agent_os_root,
            gname,
            spdx_license=str(gates_cfg.get("spdx_license", "MIT")),
            spdx_copyright=list(gates_cfg.get("spdx_copyright", [])),
        )
        target = repo_root / resolved_gates_dir / gname
        if target.is_file():
            declared, actual_sha = read_gate_stamp(target)
            if declared == expected_sha and actual_sha == expected_sha:
                actions.append({"gate": f"{resolved_gates_dir}/{gname}", "status": "up-to-date", "sha": expected_sha})
                continue
        drifted = True
        if check_only:
            actions.append({"gate": f"{resolved_gates_dir}/{gname}", "status": "drift", "sha": expected_sha})
        else:
            _write_text(target, rendered, executable=True, dry_run=dry_run)
            actions.append({
                "gate": f"{resolved_gates_dir}/{gname}",
                "status": "would-update" if dry_run else "updated",
                "sha": expected_sha,
            })

    return {
        "repo": repo_root.name,
        "path": str(repo_root),
        "gates_dir": resolved_gates_dir,
        "ok": (not drifted) if check_only else True,
        "actions": actions,
    }


def create_new_repo(
    agent_os_root: Path,
    target_dir: Path,
    *,
    tier: int = 2,
    visibility: str = "private",
    dry_run: bool = False,
) -> dict[str, Any]:
    target = target_dir.resolve()
    name = target.name
    created: list[str] = []

    if target.exists() and any(target.iterdir()):
        raise ValueError(f"target directory already exists and is non-empty: {target} (use `aos adopt` for existing repos)")

    if not dry_run:
        target.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(target)], check=True)
        install_hooks(agent_os_root, target, dry_run=False)

    contract_toml = render_contract_toml(tier=tier, visibility=visibility, gates_dir="scripts")
    _write_text(target / ".agents/contract.toml", contract_toml, dry_run=dry_run)
    created.append(".agents/contract.toml")

    _write_text(target / "AGENTS.md", _render_starter_agents_md(name, "scripts"), dry_run=dry_run)
    created.append("AGENTS.md")

    _write_text(target / "CLAUDE.md", "@AGENTS.md\n", dry_run=dry_run)
    created.append("CLAUDE.md")

    banner_rel = ""
    if tier >= 2:
        banner_rel = f"assets/{name}-banner.svg"
        _write_text(target / banner_rel, render_starter_banner_svg(name, tier=tier), dry_run=dry_run)
        created.append(banner_rel)

    _write_text(
        target / "README.md",
        _render_starter_readme_md(name, tier=tier, gates_dir="scripts", banner_rel=banner_rel),
        dry_run=dry_run,
    )
    created.append("README.md")

    if tier >= 2:
        _write_text(target / "DECISIONS.md", _render_starter_decisions_md(), dry_run=dry_run)
        created.append("DECISIONS.md")

        _write_text(target / "SECURITY.md", _render_starter_security_md(), dry_run=dry_run)
        created.append("SECURITY.md")

    _write_text(target / ".gitignore", _STARTER_GITIGNORE, dry_run=dry_run)
    created.append(".gitignore")

    sync_gates_for_repo(agent_os_root, target, dry_run=dry_run)
    created.extend(["scripts/check-docs.sh", "scripts/check-private.sh", "scripts/check-dead-code.sh"])

    inv_code = render_starter_invariants_py(name, "scripts", include_dead_code=True)
    _write_text(target / "scripts/check-invariants.py", inv_code, executable=True, dry_run=dry_run)
    created.append("scripts/check-invariants.py")

    return {
        "ok": True,
        "path": str(target),
        "tier": tier,
        "visibility": visibility,
        "dry_run": dry_run,
        "created": created,
    }


def adopt_repo(
    agent_os_root: Path,
    repo_root: Path,
    *,
    tier: int | None = None,
    visibility: str | None = None,
    gates_dir: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    root = repo_root.resolve()
    if not (root / ".git").exists():
        raise ValueError(f"not a git repository: {root}")

    existing = load_repo_contract(root, agent_os_root)
    chosen_tier = tier if tier is not None else int(existing["repo"]["tier"])
    chosen_vis = visibility if visibility is not None else str(existing["repo"]["visibility"])
    chosen_gdir = gates_dir if gates_dir is not None else detect_gates_dir(root, existing)
    skills_dir = str(existing["skills"]["dir"])
    ecosystems = detect_ecosystems(root)
    is_fork = existing["repo"].get("mode") == "fork"

    contract_path = root / ".agents" / "contract.toml"
    has_contract = contract_path.is_file()
    tdef = TIER_DEFAULTS.get(chosen_tier, TIER_DEFAULTS[2])
    max_lines = int(existing["docs"]["agents_max_lines"]) if has_contract else int(tdef["agents_max_lines"])
    max_bytes = int(existing["docs"]["agents_max_bytes"]) if has_contract else int(tdef["agents_max_bytes"])

    changes: list[str] = []
    triage: list[str] = []

    # 1. Install git hooks
    install_hooks(agent_os_root, root, dry_run=dry_run)
    changes.append("git hooks (pre-commit + pre-push)")

    # 2. Non-destructively scaffold missing root contract docs (standalone repos only; never overwrite existing files)
    inv_path = root / chosen_gdir / "check-invariants.py"
    has_invariants_script = inv_path.is_file() or not existing["gates"].get("invariants_cmd")

    has_banner, has_badges = False, False
    dead_code_enabled = bool(has_contract and existing["dead_code"]["enabled"])
    if not is_fork:
        readme_path = root / "README.md"
        if not readme_path.exists() and not readme_path.is_symlink():
            banner_rel = ""
            if chosen_tier >= 2:
                banner_rel = f"assets/{root.name}-banner.svg"
                banner_path = root / banner_rel
                if not banner_path.exists() and not banner_path.is_symlink():
                    _write_text(banner_path, render_starter_banner_svg(root.name, tier=chosen_tier), dry_run=dry_run)
                    changes.append(banner_rel)
                has_banner, has_badges = True, True
            _write_text(
                readme_path,
                _render_starter_readme_md(
                    root.name,
                    tier=chosen_tier,
                    gates_dir=chosen_gdir,
                    banner_rel=banner_rel,
                    include_invariants_link=has_invariants_script,
                ),
                dry_run=dry_run,
            )
            changes.append("README.md (starter)")
        else:
            has_banner, has_badges = _probe_readme_visuals(agent_os_root, root)

        agents_path = root / "AGENTS.md"
        if not agents_path.exists() and not agents_path.is_symlink():
            _write_text(
                agents_path,
                _render_starter_agents_md(
                    root.name, chosen_gdir, ecosystems=ecosystems, include_dead_code=dead_code_enabled
                ),
                dry_run=dry_run,
            )
            changes.append("AGENTS.md (starter)")
            triage.append(f"customize starter AGENTS.md with real build/test commands (keep <= {max_lines}L)")
        elif agents_path.is_file():
            agents_raw = agents_path.read_bytes()
            agents_bytes = len(agents_raw)
            agents_lines = len(agents_raw.decode("utf-8", errors="replace").splitlines())
            over: list[str] = []
            if agents_lines > max_lines:
                over.append(f"{agents_lines}L > {max_lines}L")
            if max_bytes > 0 and agents_bytes > max_bytes:
                over.append(f"{agents_bytes}B > {max_bytes}B")
            if over:
                triage.append(
                    f"trim AGENTS.md ({', '.join(over)}) -> move details into code/invariants and workflows into {skills_dir}/"
                )

        decisions_path = root / "DECISIONS.md"
        if chosen_tier >= 2 and not decisions_path.exists() and not decisions_path.is_symlink():
            _write_text(decisions_path, _render_starter_decisions_md(), dry_run=dry_run)
            changes.append("DECISIONS.md (starter)")

        security_path = root / "SECURITY.md"
        if chosen_tier >= 2 and not security_path.exists() and not security_path.is_symlink():
            _write_text(security_path, _render_starter_security_md(), dry_run=dry_run)
            changes.append("SECURITY.md (starter)")

        # Preserve existing non-pointer CLAUDE.md and emit explicit merge triage.
        claude_path = root / "CLAUDE.md"
        if claude_path.is_symlink() or not claude_path.exists():
            if claude_path.is_symlink() and not dry_run:
                claude_path.unlink()
            _write_text(claude_path, "@AGENTS.md\n", dry_run=dry_run)
            changes.append("CLAUDE.md (@AGENTS.md)")
        elif claude_path.is_file() and claude_path.read_text(encoding="utf-8", errors="replace").strip() != "@AGENTS.md":
            triage.append(
                f"merge existing CLAUDE.md into AGENTS.md (<= {max_lines}L) then replace CLAUDE.md with '@AGENTS.md'"
            )

        gitignore_path = root / ".gitignore"
        if not gitignore_path.exists() and not gitignore_path.is_symlink():
            _write_text(gitignore_path, _STARTER_GITIGNORE, dry_run=dry_run)
            changes.append(".gitignore")

    # 3. Ensure .agents/contract.toml exists
    decisions_path = root / "DECISIONS.md"
    existing_dec_bytes = len(decisions_path.read_bytes()) if decisions_path.is_file() else 0
    dec_cap = 20480 if (chosen_tier >= 2 and existing_dec_bytes <= 20480) else 0
    if not has_contract:
        toml_text = render_contract_toml(
            tier=chosen_tier,
            visibility=chosen_vis,
            gates_dir=chosen_gdir,
            skills_dir=skills_dir,
            require_skills=bool(existing["skills"]["require"]),
            decisions_max_bytes=dec_cap,
            require_readme_banner=has_banner if chosen_tier >= 2 else False,
            require_readme_badges=has_badges if chosen_tier >= 2 else False,
            dead_code_enabled=False,
            sync_check_dead_code=False,
        )
        _write_text(contract_path, toml_text, dry_run=dry_run)
        changes.append(".agents/contract.toml")
    if not is_fork and chosen_tier >= 2 and existing_dec_bytes > 20480:
        triage.append(
            f"DECISIONS.md is {existing_dec_bytes}B (> 20480B) -> archive older entries to DECISIONS-ARCHIVE.md and set decisions_max_bytes = 20480"
        )

    # 4. Sync canonical stamped gates
    sync_res = sync_gates_for_repo(agent_os_root, root, dry_run=dry_run, gates_dir=chosen_gdir)
    for act in sync_res["actions"]:
        if act["status"] != "up-to-date":
            changes.append(f"{act['gate']} ({act['status']})")

    # 5. Scaffold starter check-invariants.py only if absent (skipped on live-synced forks)
    if not is_fork and not inv_path.is_file() and not existing["gates"].get("invariants_cmd"):
        _write_text(
            inv_path,
            render_starter_invariants_py(root.name, chosen_gdir, include_dead_code=dead_code_enabled),
            executable=True,
            dry_run=dry_run,
        )
        changes.append(f"{chosen_gdir}/check-invariants.py (starter)")

    # 6. Non-destructive migration triage hints
    if not is_fork:
        banned_root_docs = {"todo.md", "followups.md", "prd.md", "progress.md", "notes.md"}
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir() and entry.name.lower() in ("docs", "specs", "notes"):
                count = sum(1 for p in entry.rglob("*") if p.is_file())
                triage.append(
                    f"migrate shadow dir {entry.name}/ ({count} files) via ~/.agents/skills/repo-knowledge-stack/SKILL.md"
                )
            elif entry.is_file() and entry.name.lower() in banned_root_docs:
                triage.append(
                    f"retire root planning doc {entry.name} -> move tasks to GitHub Issues and durable decisions to DECISIONS.md"
                )

        legacy_ai_paths = (
            ".cursorrules",
            ".cursor/rules",
            ".github/copilot-instructions.md",
            ".windsurfrules",
            ".clinerules",
        )
        for rel_ai in legacy_ai_paths:
            p_ai = root / rel_ai
            if p_ai.exists():
                label = f"{rel_ai}/" if p_ai.is_dir() else rel_ai
                triage.append(
                    f"consolidate legacy AI instructions {label} into AGENTS.md (<= {max_lines}L) or {skills_dir}/ and delete duplicate"
                )

        bare_skills = root / "skills"
        if skills_dir != "skills" and bare_skills.is_dir() and not bare_skills.is_symlink():
            found = list(bare_skills.glob("*/SKILL.md"))
            if found:
                triage.append(f"move {len(found)} skill(s) from bare skills/ -> {skills_dir}/ for AGY/Codex discovery")

        if chosen_tier >= 2 and (not has_banner or not has_badges):
            missing_parts = [
                p
                for p, ok in (
                    ("hero banner (1280x320, width=820)", has_banner),
                    ("linked badge strip (>=2)", has_badges),
                )
                if not ok
            ]
            triage.append(
                f"add README {' + '.join(missing_parts)} and enable require_readme_banner/require_readme_badges in .agents/contract.toml"
            )

        if existing["gates"].get("check_module_headers", True):
            mod_st, mod_det = check_module_doc_headers(root)
            if mod_st == "fail":
                triage.append(mod_det)

    t3_icon = check_t3_project_icon(root)
    if t3_icon is not None and t3_icon[0] == "fail":
        triage.append(t3_icon[1])

    next_steps: list[str] = []
    if triage:
        next_steps.append(
            f"Resolve {len(triage)} triage item(s) using ~/.agents/skills/repo-knowledge-stack/SKILL.md"
        )
    if not dead_code_enabled:
        next_steps.append(
            f"Enable [dead_code] enabled = true in .agents/contract.toml and run `~/.agents/bin/aos gates sync {root}` to enforce dead-code checks"
        )
    next_steps.append(f"Verify with: ~/.agents/bin/aos doctor {root} --run-invariants")

    return {
        "ok": True,
        "path": str(root),
        "tier": chosen_tier,
        "visibility": chosen_vis,
        "gates_dir": chosen_gdir,
        "ecosystems": ecosystems,
        "dry_run": dry_run,
        "changes": changes,
        "triage": triage,
        "next_steps": next_steps,
    }
