"""Command-line interface for Agent OS (`aos`).

Owns: argument parsing, clig.dev stream separation (data on stdout, errors/status on stderr),
NO_COLOR handling, and dispatching `doctor`, `new`, `adopt`, and `gates sync`.
Excludes: repository mutation logic (`aoslib.scaffold`) and audit logic (`aoslib.doctor`).

Exit codes: 0 = pass/ok, 1 = check failure or runtime error, 2 = invalid CLI usage.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from aoslib import __version__
from aoslib.doctor import audit_repo, discover_fleet_repos
from aoslib.scaffold import adopt_repo, create_new_repo, sync_gates_for_repo

AGENT_OS_ROOT = Path(__file__).resolve().parent.parent


def _use_color() -> bool:
    if os.environ.get("NO_COLOR") is not None or os.environ.get("TERM") == "dumb":
        return False
    return sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    if not _use_color():
        return text
    return f"\033[{code}m{text}\033[0m"


def _cmd_doctor(args: argparse.Namespace) -> int:
    code_dir = Path(args.code_dir).expanduser().resolve()
    skipped: list[dict[str, str]] = []

    if args.all:
        targets, skipped = discover_fleet_repos(AGENT_OS_ROOT, code_dir, include_external=args.include_external)
    elif args.paths:
        targets = [Path(p).expanduser().resolve() for p in args.paths]
    else:
        targets = [Path.cwd().resolve()]

    reports = [audit_repo(AGENT_OS_ROOT, t, run_invariants=args.run_invariants) for t in targets]
    all_ok = all(r["ok"] for r in reports) and len(reports) > 0

    if args.json:
        print(json.dumps({"ok": all_ok, "repos": reports, "skipped": skipped}, indent=2))
        return 0 if all_ok else 1

    passed_repos = sum(1 for r in reports if r["ok"])
    for rep in reports:
        badge = _c("32;1", "PASS") if rep["ok"] else _c("31;1", "FAIL")
        eco = ",".join(rep["ecosystems"]) or "generic"
        mode_tag = " · fork" if rep.get("mode") == "fork" else ""
        print(f"[{badge}] {rep['name']} (T{rep['tier']}{mode_tag} · {eco} · {rep['gates_dir']}/ · {rep['duration_ms']}ms)")
        for chk in rep["checks"]:
            is_advisory = (
                chk["status"] == "pass"
                and chk["detail"].startswith("advisory")
                and ": 0 finding(s)" not in chk["detail"]
            )
            if chk["status"] != "pass" or is_advisory or args.verbose:
                if chk["status"] != "pass":
                    tag = _c("31", "fail")
                elif is_advisory:
                    tag = _c("33", "warn")
                else:
                    tag = _c("32", "ok")
                print(f"    {tag:4s} {chk['id']}: {chk['detail']}")

    if skipped:
        print(
            "skipped: " + ", ".join(f"{s['name']} ({s['reason']})" for s in skipped),
            file=sys.stderr,
        )

    summary = f"aos doctor: {passed_repos}/{len(reports)} repos green"
    print(summary if all_ok else _c("31;1", summary))
    return 0 if all_ok else 1


def _cmd_new(args: argparse.Namespace) -> int:
    try:
        res = create_new_repo(
            AGENT_OS_ROOT,
            Path(args.path),
            tier=args.tier,
            visibility=args.visibility,
            dry_run=args.dry_run,
        )
    except (ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"aos new: error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        prefix = "[dry-run] " if args.dry_run else ""
        print(f"{prefix}aos new: initialized {res['path']} (Tier {res['tier']}, {res['visibility']})")
        for item in res["created"]:
            print(f"  + {item}")
    return 0


def _cmd_adopt(args: argparse.Namespace) -> int:
    target = Path(args.path).expanduser().resolve() if args.path else Path.cwd().resolve()
    try:
        res = adopt_repo(
            AGENT_OS_ROOT,
            target,
            tier=args.tier,
            visibility=args.visibility,
            gates_dir=args.gates_dir,
            dry_run=args.dry_run,
        )
    except (ValueError, RuntimeError) as exc:
        print(f"aos adopt: error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        prefix = "[dry-run] " if args.dry_run else ""
        print(f"{prefix}aos adopt: {res['path']} (T{res['tier']}, {res['gates_dir']}/)")
        for ch in res["changes"]:
            print(f"  + {ch}")
        for tr in res["triage"]:
            print(f"  ! triage: {tr}", file=sys.stderr)
        for step in res.get("next_steps", []):
            print(f"  next: {step}")
    return 0


def _cmd_gates(args: argparse.Namespace) -> int:
    if args.gates_action != "sync":
        print(f"aos gates: unknown subcommand {args.gates_action!r}", file=sys.stderr)
        return 2
    code_dir = Path(args.code_dir).expanduser().resolve()
    if args.all:
        targets, _ = discover_fleet_repos(AGENT_OS_ROOT, code_dir)
    elif args.paths:
        targets = [Path(p).expanduser().resolve() for p in args.paths]
    else:
        targets = [Path.cwd().resolve()]

    results = [
        sync_gates_for_repo(AGENT_OS_ROOT, t, check_only=args.check, dry_run=args.dry_run)
        for t in targets
    ]
    all_ok = all(r["ok"] for r in results)

    if args.json:
        print(json.dumps({"ok": all_ok, "repos": results}, indent=2))
        return 0 if all_ok else 1

    for r in results:
        acts = ", ".join(f"{a['gate']}={a['status']}({a['sha']})" for a in r["actions"]) or "none"
        print(f"{r['repo']}: {acts}")
    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="aos",
        description="Agent OS repo tools: audit repos, scaffold & sync gates. Harness setup is ~/.agents/sync.sh.",
        epilog=(
            "Examples:\n"
            "  aos doctor --all --json\n"
            "  aos new ~/Code/my-app --tier 2 --visibility private\n"
            "  aos adopt ~/Code/my-legacy-repo --tier 2 --json\n"
            "  aos gates sync --all --check\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--version", action="version", version=f"aos {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Audit one repository or the entire ~/Code fleet")
    p_doc.add_argument("paths", nargs="*", help="Target repo path(s) (defaults to cwd unless --all)")
    p_doc.add_argument("--all", action="store_true", help="Audit all managed repos under --code-dir")
    p_doc.add_argument("--code-dir", default="~/Code", help="Root directory for --all discovery (default: ~/Code)")
    p_doc.add_argument("--include-external", action="store_true", help="Also audit external-owner clones")
    p_doc.add_argument("--run-invariants", action="store_true", help="Execute each repo's check-invariants.py --self-test")
    p_doc.add_argument("-v", "--verbose", action="store_true", help="Show passing checks as well as failures")
    p_doc.add_argument("--json", action="store_true", help="Emit structured JSON scorecard to stdout")
    p_doc.set_defaults(func=_cmd_doctor)

    p_new = sub.add_parser("new", help="Create a new repo meeting Agent OS contract on commit #1")
    p_new.add_argument("path", help="Path of the new repository directory")
    p_new.add_argument("--tier", type=int, choices=(1, 2, 3), default=2, help="Documentation/gate tier (default: 2)")
    p_new.add_argument("--visibility", choices=("private", "public"), default="private")
    p_new.add_argument("--dry-run", action="store_true", help="Report planned files without writing")
    p_new.add_argument("--json", action="store_true", help="Emit JSON result to stdout")
    p_new.set_defaults(func=_cmd_new)

    p_adopt = sub.add_parser(
        "adopt",
        help="Non-destructively adopt an existing repo onto Agent OS (scaffolds missing docs/gates + emits triage)",
    )
    p_adopt.add_argument("path", nargs="?", default="", help="Target repo path (default: cwd)")
    p_adopt.add_argument("--tier", type=int, choices=(1, 2, 3), default=None)
    p_adopt.add_argument("--visibility", choices=("private", "public"), default=None)
    p_adopt.add_argument("--gates-dir", choices=("scripts", "tools"), default=None)
    p_adopt.add_argument("--dry-run", action="store_true", help="Report planned changes without writing")
    p_adopt.add_argument("--json", action="store_true", help="Emit JSON result to stdout")
    p_adopt.set_defaults(func=_cmd_adopt)

    p_gates = sub.add_parser("gates", help="Manage standalone hash-stamped check-docs.sh, check-private.sh & check-dead-code.sh")
    gsub = p_gates.add_subparsers(dest="gates_action", required=True)
    p_gsync = gsub.add_parser("sync", help="Sync or verify stamped canonical gates across repos")
    p_gsync.add_argument("paths", nargs="*", help="Target repo path(s) (defaults to cwd unless --all)")
    p_gsync.add_argument("--all", action="store_true", help="Sync across all managed repos under --code-dir")
    p_gsync.add_argument("--code-dir", default="~/Code", help="Root directory for --all discovery")
    p_gsync.add_argument("--check", action="store_true", help="Fail (exit 1) if any gate is missing or stale")
    p_gsync.add_argument("--dry-run", action="store_true", help="Preview updates without writing")
    p_gsync.add_argument("--json", action="store_true", help="Emit JSON result to stdout")
    p_gsync.set_defaults(func=_cmd_gates)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))
