#!/usr/bin/env python3
"""Verify Bulkhead-Studio/agent-os handbook integrity (frontmatter, links, privacy, zero v1 coupling)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")
STALE_V1_RE = re.compile(
    r"~/\.agents/(?:sync\.sh|bin/aos|hooks/|scripts/|local/|skills/)|"
    r"\baos (?:adopt|new|doctor|gates sync)\b|"
    r"\bguard-command\.py\b|"
    r"\bcheck-docs\.sh\b|"
    r"\bcheck-dead-code\.sh\b"
)


def parse_frontmatter(text: str) -> tuple[str | None, str | None]:
    if not text.startswith("---\n"):
        return None, None
    end = text.find("\n---", 4)
    if end == -1:
        return None, None
    block = text[4:end]
    name = re.search(r"^name:\s*(.+)$", block, re.M)
    desc = re.search(r"^description:\s*(.+)$", block, re.M)
    return (
        name.group(1).strip().strip("\"'") if name else None,
        desc.group(1).strip() if desc else None,
    )


def main() -> int:
    errors: list[str] = []
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    # 1. Every skill & playbook has valid frontmatter and is indexed in README.md
    skill_files = sorted(
        list((ROOT / "skills").glob("*/SKILL.md"))
        + list((ROOT / "playbooks").glob("*/SKILL.md"))
    )
    if not skill_files:
        errors.append("no skills or playbooks found")
    for sf in skill_files:
        rel = sf.relative_to(ROOT).as_posix()
        text = sf.read_text(encoding="utf-8")
        name, desc = parse_frontmatter(text)
        expected = sf.parent.name
        if name != expected:
            errors.append(f"{rel}: frontmatter name {name!r} != dir {expected!r}")
        if not desc:
            errors.append(f"{rel}: missing frontmatter description")
        if rel not in readme:
            errors.append(f"README.md missing link to {rel}")

    # 2. Check local relative markdown links across all tracked markdown files
    for md in sorted(ROOT.rglob("*.md")):
        if ".git" in md.parts:
            continue
        rel = md.relative_to(ROOT).as_posix()
        text = md.read_text(encoding="utf-8")
        for m in LINK_RE.finditer(text):
            target = m.group(1)
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (md.parent / target).resolve()
            if not resolved.exists():
                errors.append(f"{rel}: broken link -> {target}")

    # 3. Zero stale v1 control-plane coupling inside active skills, playbooks, and AGENTS.md
    for p in [*skill_files, ROOT / "AGENTS.md"]:
        rel = p.relative_to(ROOT).as_posix()
        for lineno, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if STALE_V1_RE.search(line):
                errors.append(f"{rel}:{lineno}: stale v1 control-plane ref -> {line.strip()[:100]}")

    # 4. Run standalone check-private.sh + its self-test
    priv = ROOT / "skills" / "repo-knowledge-stack" / "scripts" / "check-private.sh"
    for args in (["--root", str(ROOT)], ["--self-test"]):
        res = subprocess.run(["bash", str(priv), *args], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            errors.append(f"check-private.sh {' '.join(args)} failed: {(res.stdout + res.stderr).strip()}")

    if errors:
        for e in errors:
            print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print(f"check-repo: OK ({len(skill_files)} skills/playbooks, all links valid, zero stale v1 refs, check-private ok)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
