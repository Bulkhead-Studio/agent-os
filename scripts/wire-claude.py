#!/usr/bin/env python3
"""Merge the shared guard and attribution settings into Claude Code.

Owns: `hooks/claude-settings.json` -> `~/.claude/settings.json`. Links belong to `sync.sh`.
WHY: Claude keeps hooks inside its own mutable settings.json, so it is merged, never symlinked.
INVARIANT: unrelated settings and hooks survive; malformed settings are reported, never overwritten.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUARD = "guard-command.py"


def merge(current: dict, required: dict) -> dict:
    out = copy.deepcopy(current)
    for key, value in required.items():
        if key != "hooks":
            out[key] = copy.deepcopy(value)
    hooks = out.setdefault("hooks", {})
    for event, groups in required["hooks"].items():
        existing = hooks.get(event, [])
        stale = any(
            GUARD in h.get("command", "") for g in existing if g not in groups for h in g.get("hooks", [])
        )
        if not stale and all(group in existing for group in groups):
            continue
        # Replace stale copies of our guard; leave every other handler alone.
        kept = []
        for group in existing:
            handlers = [h for h in group.get("hooks", []) if GUARD not in h.get("command", "")]
            if handlers:
                kept.append({**group, "hooks": handlers})
        hooks[event] = kept + copy.deepcopy(groups)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    home = Path.home()
    if not (home / ".claude").is_dir():
        return 0
    settings = home / ".claude/settings.json"
    required = json.loads((ROOT / "hooks/claude-settings.json").read_text(encoding="utf-8"))
    try:
        current = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
        merged = merge(current, required)
    except (ValueError, AttributeError, TypeError) as exc:
        print(f"unreadable {settings}: {exc}; fix it by hand", file=sys.stderr)
        return 1

    if args.check:
        if merged != current:
            print(f"drift: {settings} lacks hooks/claude-settings.json (run ~/.agents/sync.sh --apply)", file=sys.stderr)
        return int(merged != current)

    if merged != current:
        target = settings.resolve()
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
        if target.exists():
            shutil.copymode(target, tmp)
        os.replace(tmp, target)
        print(f"updated {settings}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
