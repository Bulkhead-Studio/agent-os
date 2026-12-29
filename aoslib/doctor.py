"""Repository and fleet compliance auditor (`aos doctor`).

Owns: auditing one repository or all managed repositories under `~/Code` against the
unified Agent OS contract (git hooks, canonical gates, gate hash freshness, skill discovery,
privacy/signing hygiene, invariant runner contract, and Code-as-Truth probes).
Excludes: mutating repositories (read-only by design).

Pipeline:
  discover repos -> load contract -> run checks (hooks, docs, private, gate-sha, probes) -> scorecard
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

from aoslib.contract import (
    canonical_gate_path,
    canonical_gate_sha,
    detect_ecosystems,
    detect_remote_owner,
    is_agent_os_repo,
    load_repo_contract,
    read_gate_stamp,
)
from aoslib.probes import (
    check_god_file_ratchet,
    check_invariants_runner_contract,
    check_module_doc_headers,
    check_no_silent_skip_in_makefile,
    check_python_probe,
    check_rust_probe,
    check_swift_apple_probe,
    check_t3_project_icon,
    fork_delta_files,
)


def _check_git_hooks(repo_root: Path) -> tuple[str, str]:
    res = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return "fail", "not a git repository"
    hooks_dir = Path(res.stdout.strip()) / "hooks"
    missing = [h for h in ("pre-commit", "pre-push") if not (hooks_dir / h).is_file() or not os.access(hooks_dir / h, os.X_OK)]
    if missing:
        return (
            "fail",
            f"missing executable git hook(s): {', '.join(missing)} -> run `~/.agents/scripts/install-git-hooks.sh {repo_root}`",
        )
    return "pass", "pre-commit + pre-push installed"


def _check_docs_gate(agent_os_root: Path, repo_root: Path, contract: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    script = canonical_gate_path(agent_os_root, "check-docs.sh")
    env = os.environ.copy()
    docs = contract["docs"]
    skills = contract["skills"]
    # Pass contract defaults only when repo lacks its own .agents/contract.toml so contract.toml is tested natively.
    if not contract["has_file"]:
        env["AGENTS_MAX_LINES"] = str(docs["agents_max_lines"])
        env["AGENTS_MAX_BYTES"] = str(docs["agents_max_bytes"])
        env["DECISIONS_MAX_BYTES"] = str(docs["decisions_max_bytes"])
        env["GOD_FILE_MAX_LINES"] = str(contract["gates"]["god_file_max_lines"])
        env["REQUIRED_ROOT_DOCS"] = " ".join(docs["required_root_docs"])
        env["SKILLS_DIR"] = str(skills["dir"])
        env["REQUIRE_SKILLS"] = "1" if skills["require"] else "0"
        env["CHECK_BARE_SKILLS_DIR"] = "1" if skills["check_bare_skills_dir"] else "0"
        env["NESTED_README_MAX_LINES"] = str(docs["nested_readme_max_lines"])
        env["REQUIRE_README_BANNER"] = "1" if docs["require_readme_banner"] else "0"
        env["REQUIRE_README_BADGES"] = "1" if docs["require_readme_badges"] else "0"
        env["README_MIN_BADGES"] = str(docs["readme_min_badges"])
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
        return "fail", f"check-docs invalid output: {(res.stderr or res.stdout).strip()[:200]}", {}
    if res.returncode != 0 or not payload.get("ok"):
        errs = payload.get("errors", [])
        summary = "; ".join(errs[:3])
        if len(errs) > 3:
            summary += f" (+{len(errs) - 3} more)"
        return "fail", summary or "check-docs failed", payload
    inv = payload.get("inventory", {})
    return (
        "pass",
        f"AGENTS {payload['agents_lines']}L/{payload['agents_max_lines']}L, "
        f"{payload['skills_count']} skill(s), {payload['md_count']} md "
        f"(root={inv.get('root', 0)}, nested-readme={inv.get('nested_readmes', 0)}, other={inv.get('other_md', 0)})",
        payload,
    )


def _check_private_gate(agent_os_root: Path, repo_root: Path) -> tuple[str, str]:
    script = canonical_gate_path(agent_os_root, "check-private.sh")
    res = subprocess.run(
        ["bash", str(script), "--root", str(repo_root), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        payload = json.loads(res.stdout)
    except json.JSONDecodeError:
        return "fail", f"check-private invalid output: {(res.stderr or res.stdout).strip()[:200]}"
    if res.returncode != 0 or not payload.get("ok"):
        hits = payload.get("hits", [])
        sample = ", ".join(f"{h['file']}:{h['line']}[{h['rule']}]" for h in hits[:4])
        if len(hits) > 4:
            sample += f" (+{len(hits) - 4} more)"
        return "fail", f"{len(hits)} private/signing hit(s): {sample}"
    return "pass", f"clean ({payload.get('files_scanned', 0)} files)"


def _check_dead_code_gate(agent_os_root: Path, repo_root: Path, contract: dict[str, Any]) -> tuple[str, str]:
    script = canonical_gate_path(agent_os_root, "check-dead-code.sh")
    dc_cfg = contract.get("dead_code", {})
    enabled = bool(dc_cfg.get("enabled", False))
    env = os.environ.copy()
    env["DEAD_CODE_ENABLED"] = "1" if enabled else "0"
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
        return "fail", f"check-dead-code invalid output: {(res.stderr or res.stdout).strip()[:200]}"
    if res.returncode == 2:
        errs = payload.get("errors", [])
        return "fail", "; ".join(errs[:3]) or "check-dead-code contract/mode error"
    if enabled:
        if res.returncode != 0 or not payload.get("ok"):
            errs = payload.get("errors", [])
            summary = "; ".join(errs[:3])
            if len(errs) > 3:
                summary += f" (+{len(errs) - 3} more)"
            return "fail", summary or "check-dead-code failed"
        c = payload.get("counts", {})
        return (
            "pass",
            f"clean ({c.get('scanned_py', 0)} py, {c.get('scanned_rs', 0)} rs, "
            f"{c.get('scanned_ts', 0)} ts/js, {c.get('scanned_swift_targets', 0)} swift, "
            f"{c.get('scanned_scripts', 0)} script(s))",
        )
    warns = payload.get("warnings", [])
    if warns:
        sample = "; ".join(warns[:3])
        if len(warns) > 3:
            sample += f" (+{len(warns) - 3} more)"
        return (
            "pass",
            f"advisory (enable [dead_code] in .agents/contract.toml): {len(warns)} finding(s) — {sample}",
        )
    return "pass", "advisory (enable [dead_code] in .agents/contract.toml): 0 finding(s)"


def _check_gate_sync(agent_os_root: Path, repo_root: Path, contract: dict[str, Any]) -> tuple[str, str]:
    if is_agent_os_repo(repo_root, agent_os_root):
        return "pass", "canonical gate source repo"
    gates_cfg = contract["gates"]
    gates_dir = gates_cfg["dir"]
    wanted: list[str] = []
    if gates_cfg.get("sync_check_docs", True):
        wanted.append("check-docs.sh")
    if gates_cfg.get("sync_check_private", True):
        wanted.append("check-private.sh")
    if gates_cfg.get("sync_check_dead_code", False):
        wanted.append("check-dead-code.sh")
    if not wanted:
        return "pass", "vendored gate sync disabled in contract"

    issues: list[str] = []
    for gname in wanted:
        expected_sha = canonical_gate_sha(agent_os_root, gname)
        target = repo_root / gates_dir / gname
        if not target.is_file():
            issues.append(f"missing {gates_dir}/{gname}")
            continue
        declared, actual_sha = read_gate_stamp(target)
        if declared != expected_sha:
            issues.append(f"stale {gates_dir}/{gname} ({declared or 'unstamped'} != {expected_sha})")
        elif actual_sha != expected_sha:
            issues.append(f"modified {gates_dir}/{gname} (body {actual_sha} != stamp {expected_sha})")
    if issues:
        return "fail", "; ".join(issues) + f" -> run `~/.agents/bin/aos gates sync {repo_root}`"
    return "pass", f"{', '.join(wanted)} synced in {gates_dir}/"


def audit_repo(
    agent_os_root: Path,
    repo_root: Path,
    *,
    run_invariants: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    repo_root = repo_root.resolve()
    contract = load_repo_contract(repo_root, agent_os_root)
    ecosystems = detect_ecosystems(repo_root)
    gates_dir = contract["gates"]["dir"]
    repo_mode = str(contract["repo"].get("mode", "standalone"))
    upstream_ref = str(contract["repo"].get("upstream_ref", "upstream/main"))

    checks: list[dict[str, Any]] = []

    def record(cid: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "status": status, "detail": detail})

    delta_files: set[str] | None = None
    if repo_mode not in ("standalone", "fork"):
        record("repo-mode", "fail", f"invalid [repo].mode={repo_mode!r} -> use 'standalone' or 'fork'")
    elif repo_mode == "fork":
        try:
            delta_files = fork_delta_files(repo_root, upstream_ref)
            record("fork-base", "pass", f"delta vs {upstream_ref} ({len(delta_files)} file(s))")
        except ValueError as exc:
            record("fork-base", "fail", str(exc))
            delta_files = set()

    st, det = _check_git_hooks(repo_root)
    record("git-hooks", st, det)

    st, det, docs_payload = _check_docs_gate(agent_os_root, repo_root, contract)
    record("check-docs", st, det)

    st, det = _check_private_gate(agent_os_root, repo_root)
    record("check-private", st, det)

    st, det = _check_dead_code_gate(agent_os_root, repo_root, contract)
    record("check-dead-code", st, det)

    st, det = _check_gate_sync(agent_os_root, repo_root, contract)
    record("gate-sync", st, det)

    st, det = check_invariants_runner_contract(
        repo_root, gates_dir, contract["gates"].get("invariants_cmd", ""), repo_mode=repo_mode
    )
    record("invariants-contract", st, det)

    st, det = check_no_silent_skip_in_makefile(repo_root, only_files=delta_files)
    record("makefile-fail-closed", st, det)

    if contract["gates"].get("check_module_headers", True):
        st, det = check_module_doc_headers(repo_root, only_files=delta_files)
        record("code-module-headers", st, det)

    god_max = int(contract["gates"].get("god_file_max_lines", 0))
    if god_max > 0:
        # WHY: check-docs.sh already ran the god-file diff ratchet when god_file_max_lines matches;
        # surface that result directly to avoid duplicating git diff subprocesses.
        if docs_payload and docs_payload.get("god_file_max_lines") == god_max:
            gf_errs = [e for e in docs_payload.get("errors", []) if ": god-file diff ratchet (" in e]
            if gf_errs:
                record("god-file-ratchet", "fail", "; ".join(gf_errs[:5]))
            else:
                record("god-file-ratchet", "pass", f"god-file ratchet ok (max {god_max}L, via check-docs)")
        else:
            st, det = check_god_file_ratchet(repo_root, god_max, only_files=delta_files)
            record("god-file-ratchet", st, det)

    # T3 Code project standard (active only when local T3 state exists and tracks this repo).
    t3_icon = check_t3_project_icon(repo_root)
    if t3_icon is not None:
        record("t3-project-icon", t3_icon[0], t3_icon[1])

    # Manifest-probed ecosystem adapters (zero lock-in: only run what the repo uses).
    if "swift-apple" in ecosystems:
        st, det = check_swift_apple_probe(repo_root, only_files=delta_files)
        record("probe:swift-apple", st, det)
    if "rust" in ecosystems:
        st, det = check_rust_probe(repo_root, only_files=delta_files)
        record("probe:rust", st, det)
    if "python" in ecosystems:
        st, det = check_python_probe(repo_root, only_files=delta_files)
        record("probe:python", st, det)

    if run_invariants:
        custom_cmd = contract["gates"].get("invariants_cmd", "")
        inv_path = repo_root / gates_dir / "check-invariants.py"
        run_argv: list[str] | None = None
        label = ""
        if custom_cmd:
            run_argv = shlex.split(custom_cmd) + ["--self-test"]
            label = f"{custom_cmd} --self-test"
        elif inv_path.is_file():
            run_argv = ["python3", str(inv_path), "--self-test"]
            label = f"{gates_dir}/check-invariants.py --self-test"
        if run_argv:
            r = subprocess.run(
                run_argv,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            if r.returncode == 0:
                record("run:invariants-selftest", "pass", f"{label} ok")
            else:
                msg = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["failed"]
                record("run:invariants-selftest", "fail", msg[0])

    ok = all(c["status"] == "pass" for c in checks)
    return {
        "name": repo_root.name,
        "path": str(repo_root),
        "tier": contract["repo"]["tier"],
        "mode": repo_mode,
        "visibility": contract["repo"]["visibility"],
        "ecosystems": ecosystems,
        "gates_dir": gates_dir,
        "has_contract": contract["has_file"],
        "ok": ok,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "inventory": docs_payload.get("inventory", {}),
        "checks": checks,
    }


def discover_fleet_repos(agent_os_root: Path, code_dir: Path, *, include_external: bool = False) -> tuple[list[Path], list[dict[str, str]]]:
    """Discover managed Git repos under `code_dir`; explicitly report skipped entries."""
    my_owner = detect_remote_owner(agent_os_root).lower()
    managed: list[Path] = []
    skipped: list[dict[str, str]] = []
    if not code_dir.is_dir():
        return managed, skipped

    for entry in sorted(code_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if not (entry / ".git").exists():
            skipped.append({"name": entry.name, "reason": "not a git repo"})
            continue
        contract = load_repo_contract(entry, agent_os_root)
        if not contract["repo"]["managed"]:
            skipped.append({"name": entry.name, "reason": "managed = false in .agents/contract.toml"})
            continue
        owner = detect_remote_owner(entry).lower()
        if not include_external and my_owner and owner and owner != my_owner and not contract["has_file"]:
            skipped.append({
                "name": entry.name,
                "reason": (
                    f"not adopted (no .agents/contract.toml; remote owner '{owner}'; "
                    "run aos adopt or pass --include-external)"
                ),
            })
            continue
        managed.append(entry)
    return managed, skipped
