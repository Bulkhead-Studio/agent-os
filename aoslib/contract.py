"""Repository contract, manifest ecosystem probes, and canonical gate stamping.

Owns: `.agents/contract.toml` schema & defaults, stack-agnostic ecosystem detection from
actual build manifests, and deterministic `# aos-gate-sha:` stamping for standalone OSS gates.
Excludes: mutating repositories (owned by `aoslib.scaffold`) and running audits (`aoslib.doctor`).

INVARIANT: Gate SHA digests are computed over the canonical script excluding any `# aos-gate-sha:`
header line so stamping and verification are idempotent across syncs.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

GATE_STAMP_PREFIX = "# aos-gate-sha: "
CANONICAL_GATES: dict[str, str] = {
    "check-docs.sh": "skills/repo-knowledge-stack/scripts/check-docs.sh",
    "check-private.sh": "skills/repo-knowledge-stack/scripts/check-private.sh",
    "check-dead-code.sh": "skills/repo-knowledge-stack/scripts/check-dead-code.sh",
}

TIER_DEFAULTS: dict[int, dict[str, Any]] = {
    1: {
        "agents_max_lines": 80,
        "agents_max_bytes": 4096,
        "decisions_max_bytes": 0,
        "god_file_max_lines": 0,
        "required_root_docs": ["README.md", "AGENTS.md", "CLAUDE.md"],
        "nested_readme_max_lines": 60,
        "require_readme_banner": False,
        "require_readme_badges": False,
        "dead_code_enabled": True,
    },
    2: {
        "agents_max_lines": 40,
        "agents_max_bytes": 4096,
        "decisions_max_bytes": 20480,
        "god_file_max_lines": 2000,
        "required_root_docs": ["README.md", "AGENTS.md", "CLAUDE.md", "DECISIONS.md", "SECURITY.md"],
        "nested_readme_max_lines": 60,
        "require_readme_banner": True,
        "require_readme_badges": True,
        "dead_code_enabled": True,
    },
    3: {
        "agents_max_lines": 40,
        "agents_max_bytes": 4096,
        "decisions_max_bytes": 20480,
        "god_file_max_lines": 2000,
        "required_root_docs": ["README.md", "AGENTS.md", "CLAUDE.md", "DECISIONS.md", "SECURITY.md"],
        "nested_readme_max_lines": 60,
        "require_readme_banner": True,
        "require_readme_badges": True,
        "dead_code_enabled": True,
    },
}


def canonical_gate_path(agent_os_root: Path, gate_name: str) -> Path:
    if gate_name not in CANONICAL_GATES:
        raise KeyError(f"unknown canonical gate: {gate_name}")
    return agent_os_root / CANONICAL_GATES[gate_name]


SPDX_LINE_RE = re.compile(r"^#\s*SPDX-(?:License-Identifier|FileCopyrightText):")


def _strip_stamp_line(text: str) -> str:
    # INVARIANT: Strip both `# aos-gate-sha:` and top SPDX header comments so canonical digests match
    # identically across MIT and GPL-3.0-or-later repositories without forking gate logic.
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    for idx, ln in enumerate(lines):
        if ln.startswith(GATE_STAMP_PREFIX):
            continue
        if idx < 8 and SPDX_LINE_RE.match(ln):
            continue
        out.append(ln)
    return "".join(out)


def compute_gate_sha(text: str) -> str:
    normalized = _strip_stamp_line(text).replace("\r\n", "\n").encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()[:12]


def canonical_gate_sha(agent_os_root: Path, gate_name: str) -> str:
    raw = canonical_gate_path(agent_os_root, gate_name).read_text(encoding="utf-8")
    return compute_gate_sha(raw)


def render_stamped_gate(
    agent_os_root: Path,
    gate_name: str,
    *,
    spdx_license: str = "MIT",
    spdx_copyright: list[str] | None = None,
) -> tuple[str, str]:
    raw = canonical_gate_path(agent_os_root, gate_name).read_text(encoding="utf-8").replace("\r\n", "\n")
    body = _strip_stamp_line(raw)
    sha = compute_gate_sha(body)
    lines = body.splitlines(keepends=True)
    header = [f"{GATE_STAMP_PREFIX}{sha}\n", f"# SPDX-License-Identifier: {spdx_license}\n"]
    for holder in spdx_copyright or []:
        header.append(f"# SPDX-FileCopyrightText: {holder}\n")
    if lines and lines[0].startswith("#!"):
        rendered = lines[0] + "".join(header) + "".join(lines[1:])
    else:
        rendered = "".join(header) + body
    return rendered, sha


def read_gate_stamp(path: Path) -> tuple[str | None, str]:
    """Return (declared_stamp_or_None, actual_body_sha) for an installed gate script."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    declared: str | None = None
    for line in raw.splitlines()[:5]:
        if line.startswith(GATE_STAMP_PREFIX):
            declared = line[len(GATE_STAMP_PREFIX) :].strip()
            break
    return declared, compute_gate_sha(raw)


def detect_ecosystems(repo_root: Path) -> list[str]:
    """Auto-detect active ecosystems from repository manifests (zero fixed stack lock-in)."""
    found: list[str] = []

    def has_any(patterns: tuple[str, ...]) -> bool:
        for pat in patterns:
            if "*" in pat:
                if any(repo_root.glob(pat)):
                    return True
            elif (repo_root / pat).exists():
                return True
        return False

    probes: list[tuple[str, tuple[str, ...]]] = [
        (
            "swift-apple",
            (
                "Package.swift",
                "project.yml",
                "*.xcodeproj",
                "Config/Base.xcconfig",
                "ios/*/Package.swift",
                "ios/*/project.yml",
                "ios/*/*.xcodeproj",
                "packages/*/Package.swift",
                "apps/*/project.yml",
                "apps/*/Package.swift",
                "apps/*/*.xcodeproj",
                "tools/*/Package.swift",
            ),
        ),
        ("rust", ("Cargo.toml",)),
        ("python", ("pyproject.toml", "requirements.txt", "setup.py")),
        ("node-ts", ("package.json", "tsconfig.json")),
        ("go", ("go.mod",)),
        ("jvm-kotlin", ("build.gradle.kts", "build.gradle", "pom.xml")),
        ("zig", ("build.zig",)),
        ("cpp-cmake", ("CMakeLists.txt",)),
        ("docker", ("Dockerfile", "docker-compose.yml", "compose.yml", "stack/*/docker-compose.yml")),
        ("nix", ("flake.nix",)),
    ]
    for name, pats in probes:
        if has_any(pats):
            found.append(name)

    if not found and (any((repo_root / "scripts").glob("*.sh")) or any((repo_root / "scripts").glob("*.py"))):
        found.append("scripts")
    return found


def detect_gates_dir(repo_root: Path, contract: dict[str, Any] | None = None) -> str:
    if contract:
        gdir = contract.get("gates", {}).get("dir")
        if isinstance(gdir, str) and gdir.strip():
            return gdir.strip().strip("/")
    if (repo_root / "tools" / "check-invariants.py").is_file() or (repo_root / "tools" / "check-docs.sh").is_file():
        return "tools"
    return "scripts"


def detect_remote_owner(repo_root: Path) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo_root), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return ""
    url = res.stdout.strip()
    m = re.search(r"[:/]([^/]+)/[^/]+?(?:\.git)?$", url)
    return m.group(1) if m else ""


def is_agent_os_repo(repo_root: Path, agent_os_root: Path) -> bool:
    return repo_root.resolve() == agent_os_root.resolve()


def load_repo_contract(repo_root: Path, agent_os_root: Path) -> dict[str, Any]:
    """Load `.agents/contract.toml` merged over smart tier defaults."""
    raw: dict[str, Any] = {}
    contract_file = repo_root / ".agents" / "contract.toml"
    if contract_file.is_file() and tomllib is not None:
        raw = tomllib.loads(contract_file.read_text(encoding="utf-8"))

    repo_sec = raw.get("repo", {}) if isinstance(raw.get("repo"), dict) else {}
    docs_sec = raw.get("docs", {}) if isinstance(raw.get("docs"), dict) else {}
    skills_sec = raw.get("skills", {}) if isinstance(raw.get("skills"), dict) else {}
    gates_sec = raw.get("gates", {}) if isinstance(raw.get("gates"), dict) else {}
    dead_code_sec = raw.get("dead_code", {}) if isinstance(raw.get("dead_code"), dict) else {}

    tier = int(repo_sec.get("tier", 1 if is_agent_os_repo(repo_root, agent_os_root) else 2))
    tier_def = TIER_DEFAULTS.get(tier, TIER_DEFAULTS[2])
    agent_os_self = is_agent_os_repo(repo_root, agent_os_root)
    repo_mode = str(repo_sec.get("mode", "standalone"))
    upstream_ref = str(repo_sec.get("upstream_ref", "upstream/main"))
    is_fork = repo_mode == "fork"

    default_skills_dir = "skills" if agent_os_self else ".agents/skills"
    default_req_docs = list(tier_def["required_root_docs"])
    default_sync_gates = (not agent_os_self) and (not is_fork)
    # INVARIANT: Default dead_code.enabled to False when omitted from existing legacy contracts
    # so untouched repos get advisory visibility without sudden CI breakage; `aos new` stamps True.
    dead_code_enabled = bool(dead_code_sec.get("enabled", False))
    default_sync_dead_code = default_sync_gates and dead_code_enabled
    if is_fork and not gates_sec.get("dir") and not (
        (repo_root / "scripts" / "check-invariants.py").is_file()
        or (repo_root / "tools" / "check-invariants.py").is_file()
    ):
        gates_dir = ".agents"
    else:
        gates_dir = detect_gates_dir(repo_root, {"gates": gates_sec})

    contract: dict[str, Any] = {
        "has_file": contract_file.is_file(),
        "repo": {
            "tier": tier,
            "mode": repo_mode,
            "upstream_ref": upstream_ref,
            "visibility": str(repo_sec.get("visibility", "private")),
            "managed": bool(repo_sec.get("managed", True)),
            "ecosystems": list(repo_sec.get("ecosystems", detect_ecosystems(repo_root))),
        },
        "docs": {
            "agents_max_lines": int(docs_sec.get("agents_max_lines", tier_def["agents_max_lines"])),
            "agents_max_bytes": int(docs_sec.get("agents_max_bytes", tier_def["agents_max_bytes"])),
            # Opt-in when omitted from legacy contracts; enabled by default in `aos new` Tier 2/3.
            "decisions_max_bytes": int(docs_sec.get("decisions_max_bytes", 0)),
            "required_root_docs": list(docs_sec.get("required_root_docs", default_req_docs)),
            "forbid_docs_dir": bool(docs_sec.get("forbid_docs_dir", True)),
            "forbid_shadow_dirs": list(docs_sec.get("forbid_shadow_dirs", ["docs", "specs", "notes"])),
            "allow_shadow_dirs": list(docs_sec.get("allow_shadow_dirs", [])),
            "forbid_root_task_docs": list(
                docs_sec.get("forbid_root_task_docs", ["TODO.md", "FOLLOWUPS.md", "PRD.md", "PROGRESS.md"])
            ),
            "nested_readme_max_lines": int(docs_sec.get("nested_readme_max_lines", tier_def["nested_readme_max_lines"])),
            "check_nested_readme_headings": bool(docs_sec.get("check_nested_readme_headings", True)),
            "check_mermaid": bool(docs_sec.get("check_mermaid", True)),
            "require_claude_pointer": bool(docs_sec.get("require_claude_pointer", True)),
            # INVARIANT: Default require_readme_banner/badges to False when omitted from an existing
            # contract so legacy fleet repos stay green until opted in or newly stamped via `aos new`.
            "require_readme_banner": bool(docs_sec.get("require_readme_banner", False)),
            "require_readme_badges": bool(docs_sec.get("require_readme_badges", False)),
            "readme_min_badges": int(docs_sec.get("readme_min_badges", 2)),
            "allow_nested_readme_paths": list(docs_sec.get("allow_nested_readme_paths", [])),
        },
        "skills": {
            "dir": str(skills_sec.get("dir", default_skills_dir)),
            "require": bool(skills_sec.get("require", agent_os_self)),
            "check_bare_skills_dir": bool(skills_sec.get("check_bare_skills_dir", not agent_os_self)),
        },
        "gates": {
            "dir": gates_dir,
            "sync_check_docs": bool(gates_sec.get("sync_check_docs", default_sync_gates)),
            "sync_check_private": bool(gates_sec.get("sync_check_private", default_sync_gates)),
            "sync_check_dead_code": bool(gates_sec.get("sync_check_dead_code", default_sync_dead_code)),
            "invariants_cmd": str(gates_sec.get("invariants_cmd", "")),
            "check_module_headers": bool(gates_sec.get("check_module_headers", True)),
            "god_file_max_lines": int(gates_sec.get("god_file_max_lines", 0)),
            "spdx_license": str(gates_sec.get("spdx_license", "MIT")),
            "spdx_copyright": list(gates_sec.get("spdx_copyright", [])),
        },
        "dead_code": {
            "enabled": dead_code_enabled,
            "allow_paths": list(dead_code_sec.get("allow_paths", [])),
            "allow_unused_deps": list(dead_code_sec.get("allow_unused_deps", [])),
            "allow_test_only": list(dead_code_sec.get("allow_test_only", [])),
            "require_ts_unused_flags": bool(dead_code_sec.get("require_ts_unused_flags", True)),
            "check_scripts": bool(dead_code_sec.get("check_scripts", True)),
        },
    }
    return contract


def _toml_str(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _toml_list(items: list[str]) -> str:
    return "[" + ", ".join(_toml_str(i) for i in items) + "]"


def render_contract_toml(
    *,
    tier: int,
    visibility: str,
    gates_dir: str,
    skills_dir: str = ".agents/skills",
    require_skills: bool = False,
    agents_max_lines: int | None = None,
    decisions_max_bytes: int | None = None,
    god_file_max_lines: int | None = None,
    required_root_docs: list[str] | None = None,
    require_readme_banner: bool | None = None,
    require_readme_badges: bool | None = None,
    invariants_cmd: str = "",
    sync_check_docs: bool = True,
    sync_check_private: bool = True,
    sync_check_dead_code: bool | None = None,
    dead_code_enabled: bool | None = None,
    dead_code_allow_paths: list[str] | None = None,
    dead_code_allow_unused_deps: list[str] | None = None,
    dead_code_allow_test_only: list[str] | None = None,
    dead_code_require_ts_unused_flags: bool = True,
    dead_code_check_scripts: bool = True,
    allow_nested_readme_paths: list[str] | None = None,
) -> str:
    tdef = TIER_DEFAULTS.get(tier, TIER_DEFAULTS[2])
    max_lines = agents_max_lines if agents_max_lines is not None else int(tdef["agents_max_lines"])
    dec_max = decisions_max_bytes if decisions_max_bytes is not None else int(tdef["decisions_max_bytes"])
    god_max = god_file_max_lines if god_file_max_lines is not None else int(tdef["god_file_max_lines"])
    req_docs = required_root_docs if required_root_docs is not None else list(tdef["required_root_docs"])
    req_banner = require_readme_banner if require_readme_banner is not None else bool(tdef["require_readme_banner"])
    req_badges = require_readme_badges if require_readme_badges is not None else bool(tdef["require_readme_badges"])
    dc_enabled = dead_code_enabled if dead_code_enabled is not None else bool(tdef["dead_code_enabled"])
    sync_dc = sync_check_dead_code if sync_check_dead_code is not None else dc_enabled

    lines = [
        "# Repository Agent OS contract (read by check-docs.sh, check-dead-code.sh, and `aos doctor`).",
        "# Precedence: CLI flags > env vars > .agents/contract.toml > defaults.",
        "",
        "[repo]",
        f"tier = {tier}",
        f"visibility = {_toml_str(visibility)}",
        "managed = true",
        "",
        "[docs]",
        f"agents_max_lines = {max_lines}",
        f"agents_max_bytes = {int(tdef['agents_max_bytes'])}",
    ]
    if dec_max > 0:
        lines.append(f"decisions_max_bytes = {dec_max}")
    lines.extend([
        f"required_root_docs = {_toml_list(req_docs)}",
        "forbid_docs_dir = true",
        f"nested_readme_max_lines = {int(tdef['nested_readme_max_lines'])}",
        "require_claude_pointer = true",
        f"require_readme_banner = {'true' if req_banner else 'false'}",
        f"require_readme_badges = {'true' if req_badges else 'false'}",
    ])
    if allow_nested_readme_paths:
        lines.append(f"allow_nested_readme_paths = {_toml_list(allow_nested_readme_paths)}")
    lines.extend([
        "",
        "[skills]",
        f"dir = {_toml_str(skills_dir)}",
        f"require = {'true' if require_skills else 'false'}",
        f"check_bare_skills_dir = {'false' if skills_dir == 'skills' else 'true'}",
        "",
        "[gates]",
        f"dir = {_toml_str(gates_dir)}",
        f"sync_check_docs = {'true' if sync_check_docs else 'false'}",
        f"sync_check_private = {'true' if sync_check_private else 'false'}",
        f"sync_check_dead_code = {'true' if sync_dc else 'false'}",
    ])
    if god_max > 0:
        lines.append(f"god_file_max_lines = {god_max}")
    if invariants_cmd:
        lines.append(f"invariants_cmd = {_toml_str(invariants_cmd)}")
    lines.extend([
        "",
        "[dead_code]",
        f"enabled = {'true' if dc_enabled else 'false'}",
    ])
    if dead_code_allow_paths:
        lines.append(f"allow_paths = {_toml_list(dead_code_allow_paths)}")
    if dead_code_allow_unused_deps:
        lines.append(f"allow_unused_deps = {_toml_list(dead_code_allow_unused_deps)}")
    if dead_code_allow_test_only:
        lines.append(f"allow_test_only = {_toml_list(dead_code_allow_test_only)}")
    if not dead_code_require_ts_unused_flags:
        lines.append("require_ts_unused_flags = false")
    if not dead_code_check_scripts:
        lines.append("check_scripts = false")
    lines.append("")
    return "\n".join(lines)
