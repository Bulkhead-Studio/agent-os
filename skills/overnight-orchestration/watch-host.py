#!/usr/bin/env python3
"""Read-only PC & fleet resource watchdog for overnight-orchestration.

Collects CPU load, memory/swap pressure, disk headroom, optional Apple workload
container count (excluding buildkit), sanitized top CPU/RSS signatures, and
runaway recursive/high-pressure worker storms locally (macOS/Linux) or over SSH
(--ssh <host>). Module-level threshold constants below are customizable defaults.

Exit codes (priority: RED > PROBE_ERROR > YELLOW > GREEN):
  0 = GREEN       (normal headroom)
  1 = YELLOW      (throttle / offload / local probe degraded)
  2 = RED         (active crisis or confirmed high-pressure runaway; never masked)
  3 = PROBE_ERROR (remote SSH probe failed while local host is not RED)
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

# Customizable default thresholds — tune to your host RAM, disk size, and build concurrency.
YELLOW_LOAD_PER_CORE = 1.5
RED_LOAD_PER_CORE = 3.0
YELLOW_SWAP_GIB = 12.0
RED_SWAP_GIB = 20.0
YELLOW_ROOT_FREE_GIB = 15.0
RED_ROOT_FREE_GIB = 10.0
YELLOW_EXTRA_MOUNT_FREE_GIB = 40.0
RED_EXTRA_MOUNT_FREE_GIB = 20.0
YELLOW_LINUX_MEM_AVAIL_MIB = 1536.0
RED_LINUX_MEM_AVAIL_MIB = 768.0
SMALL_HOST_RAM_GIB = 24.0

# Customizable default runaway-process thresholds.
RUNAWAY_CHAIN_DEPTH = 8
RUNAWAY_DUP_COUNT = 12
STORM_RED_RSS_MIB = 2048.0
STORM_RED_CPU_PCT = 250.0
STORM_YELLOW_RSS_MIB = 768.0
STORM_YELLOW_CPU_PCT = 100.0

SWAP_USED_RE = re.compile(r"\bused\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGTP])?", re.IGNORECASE)
MEM_FREE_PCT_RE = re.compile(r"memory\s+free\s+percentage:\s*([0-9]+(?:\.[0-9]+)?)%", re.IGNORECASE)
PY_VERSION_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?$", re.IGNORECASE)
SAFE_TARGET_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SAFE_EXE_RE = re.compile(r"[^A-Za-z0-9._+-]+")

SHELL_WRAPPERS = {"sh", "bash", "zsh", "dash", "ksh", "env", "nice", "nohup", "timeout", "time", "sudo", "xargs"}
WATCHED_EXES = {
    "python", "node", "blender", "chrome", "chromium", "rustc", "cargo",
    "swift", "xcodebuild", "clang", "clang++", "ffmpeg", "bash", "sh", "zsh",
}
INTERPRETER_EXES = {"python", "node", "bash", "sh", "zsh", "blender"}
CHROME_EXES = {"chrome", "chromium"}
EXE_ALIASES = {
    "google chrome helper": "chrome",
    "google chrome helper (renderer)": "chrome",
    "google chrome helper (gpu)": "chrome",
    "google chrome": "chrome",
    "chromium-browser": "chromium",
    "swift-frontend": "swift",
    "swiftc": "swift",
    "nodejs": "node",
}

SCRIPT_EXTS = {
    "python": (".py", ".pyw"),
    "node": (".js", ".mjs", ".cjs", ".ts", ".mts"),
    "bash": (".sh", ".bash"),
    "sh": (".sh",),
    "zsh": (".zsh", ".sh"),
    "blender": (".py", ".blend"),
    "clang": (".c", ".cc", ".cpp", ".cxx", ".m", ".mm", ".o"),
    "clang++": (".c", ".cc", ".cpp", ".cxx", ".m", ".mm", ".o"),
    "swift": (".swift", ".o"),
    "ffmpeg": (".mp4", ".mkv", ".mov", ".webm", ".wav", ".mp3", ".m4a", ".png", ".jpg"),
}
VALUE_FLAGS = {
    "python": {"-W", "-X", "--check-hash-based-pycs"},
    "node": {"-r", "--require", "--import", "--loader", "--conditions", "--env-file", "-C"},
    "bash": {"-o", "+o", "-O", "+O"},
    "sh": {"-o", "+o"},
    "zsh": {"-o", "+o"},
    "blender": {"-b", "--factory-startup"},
}
INLINE_SHORT_FLAGS = {
    "python": set("c"),
    "node": set("ep"),
    "bash": set("c"),
    "sh": set("c"),
    "zsh": set("c"),
}


def _to_gib(value: float, unit: str | None) -> float:
    u = (unit or "B").upper()
    if u == "K":
        return value / (1024.0 * 1024.0)
    if u == "M":
        return value / 1024.0
    if u == "G":
        return value
    if u == "T":
        return value * 1024.0
    if u == "P":
        return value * 1024.0 * 1024.0
    return value / (1024.0 ** 3)


def _run(cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        cp = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return cp.returncode, (cp.stdout or "").strip(), (cp.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return -2, "", "timeout"
    except OSError as exc:
        return -1, "", str(exc)


def parse_swap_used_gib(raw: str) -> float | None:
    m = SWAP_USED_RE.search(raw)
    if not m:
        return None
    return round(_to_gib(float(m.group(1)), m.group(2)), 2)


def parse_macos_mem_free_pct(raw: str) -> float | None:
    m = MEM_FREE_PCT_RE.search(raw)
    return float(m.group(1)) if m else None


def parse_linux_meminfo(raw: str) -> tuple[float | None, float | None, float | None]:
    meminfo: dict[str, int] = {}
    for line in raw.splitlines():
        k, _, rest = line.partition(":")
        toks = rest.split()
        if toks and toks[0].isdigit():
            meminfo[k] = int(toks[0])
    ram_gib = round(meminfo["MemTotal"] / (1024.0 * 1024.0), 2) if "MemTotal" in meminfo else None
    avail_mib = round(meminfo["MemAvailable"] / 1024.0, 1) if "MemAvailable" in meminfo else None
    swap_gib = (
        round((meminfo["SwapTotal"] - meminfo["SwapFree"]) / (1024.0 * 1024.0), 2)
        if "SwapTotal" in meminfo and "SwapFree" in meminfo
        else None
    )
    return ram_gib, avail_mib, swap_gib


def parse_running_workload_containers(raw: str) -> int:
    """Count running Apple workload containers, excluding buildkit."""
    count = 0
    for line in raw.splitlines()[1:]:
        low = line.strip().lower()
        if not low or "running" not in low:
            continue
        if "buildkit" in low:
            continue
        count += 1
    return count


def _canonical_exe(comm: str, args: str) -> str:
    raw = (comm or "").strip()
    if raw:
        # Strip any flag/URL suffix before taking basename (guards `/usr/bin/foo --url https://h/SECRET`).
        clipped = re.split(r"\s+-|://", raw, maxsplit=1)[0].strip()
        full_base = os.path.basename(clipped.rstrip("/")).lower()
        if full_base in EXE_ALIASES:
            return EXE_ALIASES[full_base]
        for prefix in ("google chrome", "chromium"):
            if full_base.startswith(prefix):
                return "chrome"
        if " " in clipped and not clipped.startswith("/"):
            token = (clipped.split() or ["unknown"])[0]
        else:
            token = (full_base.split() or ["unknown"])[0]
        first = os.path.basename(token.rstrip("/")).lower()
    else:
        first = os.path.basename(((args.split() or ["unknown"])[0]).rstrip("/")).lower()
    if PY_VERSION_RE.match(first):
        return "python"
    if first in EXE_ALIASES:
        return EXE_ALIASES[first]
    return SAFE_EXE_RE.sub("", first)[:32] or "unknown"


def _sanitize_target(tok: str) -> str:
    tok = tok.strip().strip("'\"")
    if not tok or "=" in tok or "://" in tok or "@" in tok:
        return ""
    base = os.path.basename(tok)
    if not base or not SAFE_TARGET_RE.match(base):
        return ""
    return base[:64]


def _rest_after_argv0(comm: str, args: str) -> list[str]:
    """Strip argv[0] using the known `comm` prefix (handles spaces in .app paths accurately)."""
    a = (args or "").strip()
    c = (comm or "").strip()
    if not a:
        return []
    if c and (a == c or a.startswith(c + " ") or a.startswith(c + "\t")):
        return a[len(c) :].strip().split()
    # Fallback when comm is shortened (e.g. Linux 15-char comm) or basename-only:
    if c and "/" not in c:
        toks = a.split()
        if toks and os.path.basename(toks[0]).lower().startswith(c.lower()):
            return toks[1:]
    # Fallback for space-bearing macOS .app path when comm was omitted
    if ".app/" in a:
        m = re.match(r"^(?:[^\s]*\s)*?[^\s]+\.app/Contents/(?:MacOS|Frameworks)/.+?(?=\s-|\s/|$\Z)", a)
        if m:
            return a[m.end() :].strip().split()
    toks = a.split()
    return toks[1:] if len(toks) > 1 else []


def _extract_target(exe: str, comm: str, args: str) -> str:
    """Extract a strict, secret-free script/module/crate/file identifier."""
    rest = _rest_after_argv0(comm, args)
    if not rest:
        return ""

    if exe == "rustc":
        for i, t in enumerate(rest):
            if t == "--crate-name" and i + 1 < len(rest):
                safe = _sanitize_target(rest[i + 1])
                return f"crate:{safe}" if safe else ""
            if t.startswith("--crate-name="):
                safe = _sanitize_target(t.split("=", 1)[1])
                return f"crate:{safe}" if safe else ""
        return ""

    if exe in CHROME_EXES:
        for t in rest:
            if t.startswith("--type="):
                val = _sanitize_target(t.split("=", 1)[1])
                return f"type:{val}" if val else ""
        return ""

    if exe in ("clang", "clang++", "swift", "ffmpeg"):
        exts = SCRIPT_EXTS.get(exe, ())
        if exe == "swift":
            for i, t in enumerate(rest):
                if t == "-primary-file" and i + 1 < len(rest):
                    safe = _sanitize_target(rest[i + 1])
                    if safe:
                        return safe
        for i, t in enumerate(rest):
            if t in ("-o", "-i") and i + 1 < len(rest):
                raw_val = rest[i + 1]
                if "://" in raw_val:
                    continue
                safe = _sanitize_target(raw_val)
                if safe and (not exts or safe.lower().endswith(exts) or "/" in raw_val):
                    return safe
            if not t.startswith("-") and "://" not in t and t.lower().endswith(exts):
                safe = _sanitize_target(t)
                if safe:
                    return safe
        return ""

    if exe == "blender":
        for i, t in enumerate(rest):
            if t in ("-P", "--python") and i + 1 < len(rest):
                safe = _sanitize_target(rest[i + 1])
                if safe:
                    return safe
            if not t.startswith("-") and t.lower().endswith(".blend"):
                safe = _sanitize_target(t)
                if safe:
                    return safe
        return ""

    if exe in ("python", "node", "bash", "sh", "zsh"):
        inline_chars = INLINE_SHORT_FLAGS.get(exe, set())
        val_flags = VALUE_FLAGS.get(exe, set())
        exts = SCRIPT_EXTS.get(exe, ())
        i = 0
        while i < len(rest):
            t = rest[i]
            if t == "--":
                i += 1
                break
            if exe == "python" and t == "-m" and i + 1 < len(rest):
                mod = _sanitize_target(rest[i + 1])
                return f"-m:{mod}" if mod else ""
            if t in ("--eval", "--print"):
                return "inline"
            if t.startswith("-") and len(t) >= 2 and not t.startswith("--"):
                flag_chars = set(t[1:])
                if flag_chars & inline_chars:
                    return "inline"
                if t in val_flags:
                    i += 2
                    continue
                i += 1
                continue
            if t.startswith("--") or t.startswith("+"):
                if t in val_flags:
                    i += 2
                    continue
                i += 1
                continue
            # First positional argument: accept ONLY if it looks like a real script/path (never KEY=VAL or bare token)
            if "=" in t:
                return ""
            if "/" in t or t.lower().endswith(exts):
                return _sanitize_target(t)
            return ""
        if i < len(rest):
            t = rest[i]
            if "=" not in t and ("/" in t or t.lower().endswith(exts)):
                return _sanitize_target(t)
        return ""

    return ""


def normalize_signature(comm: str, args: str) -> tuple[str, str]:
    """Return (canonical_exe, sanitized_signature) with zero secrets/tokens."""
    exe = _canonical_exe(comm, args)
    target = _extract_target(exe, comm, args)
    sig = f"{exe} {target}".strip()
    return exe, sig


def parse_ps_lines(raw: str) -> list[dict[str, Any]]:
    """Parse tab-delimited `pid\\tppid\\tcpu\\trss\\tcomm\\targs` or whitespace `ps` rows."""
    procs: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if "\t" in line:
            parts = line.split("\t", 5)
            if len(parts) < 5:
                continue
            try:
                pid = int(parts[0].strip())
                ppid = int(parts[1].strip())
                cpu = float(parts[2].strip())
                rss_kib = int(parts[3].strip())
            except ValueError:
                continue
            comm = parts[4].strip()
            args = parts[5].strip() if len(parts) > 5 else comm
        else:
            parts = line.split(None, 4)
            if len(parts) < 5:
                continue
            try:
                pid = int(parts[0])
                ppid = int(parts[1])
                cpu = float(parts[2])
                rss_kib = int(parts[3])
            except ValueError:
                continue
            args = parts[4]
            comm = args.split()[0]
            if ".app/" in args:
                m = re.match(r"^(?:[^\s]*\s)*?[^\s]+\.app/Contents/(?:MacOS|Frameworks)/.+?(?=\s-|\s/|$\Z)", args)
                if m:
                    comm = m.group(0).strip()
        exe, sig = normalize_signature(comm, args)
        procs.append({
            "pid": pid,
            "ppid": ppid,
            "cpu": cpu,
            "rss_mib": round(rss_kib / 1024.0, 1),
            "exe": exe,
            "sig": sig,
        })
    return procs


def detect_runaway_trees(procs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect recursive fork chains (through shell wrappers) and high-pressure duplicate storms."""
    by_pid = {p["pid"]: p for p in procs}
    flags: list[dict[str, Any]] = []

    # 1. Duplicate-worker storms: exact sanitized signature + actual resource pressure
    groups: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for p in procs:
        if p["exe"] in WATCHED_EXES:
            groups[p["sig"]].append(p)
    for sig, members in sorted(groups.items()):
        if len(members) < RUNAWAY_DUP_COUNT:
            continue
        exe = members[0]["exe"]
        rss_total = round(sum(m["rss_mib"] for m in members), 1)
        cpu_total = round(sum(m["cpu"] for m in members), 1)
        if exe in CHROME_EXES:
            # Healthy idle browser tabs use ~80-120 MiB each at ~0% CPU; require real CPU burn for Chrome storms.
            if cpu_total >= STORM_RED_CPU_PCT:
                sev = "RED"
            elif cpu_total >= STORM_YELLOW_CPU_PCT:
                sev = "YELLOW"
            else:
                continue
        else:
            if rss_total >= STORM_RED_RSS_MIB or cpu_total >= STORM_RED_CPU_PCT:
                sev = "RED"
            elif rss_total >= STORM_YELLOW_RSS_MIB or cpu_total >= STORM_YELLOW_CPU_PCT:
                sev = "YELLOW"
            else:
                continue
        flags.append({
            "kind": "duplicate_storm",
            "severity": sev,
            "signature": sig,
            "count": len(members),
            "rss_mib": rss_total,
            "cpu_pct": cpu_total,
            "sample_pids": [m["pid"] for m in members[:5]],
        })

    # 2. Recursive parent->child chains: walk ancestors through shell wrappers, count matching signatures
    deepest_by_sig: dict[str, dict[str, Any]] = {}
    for p in procs:
        if p["exe"] not in WATCHED_EXES:
            continue
        if p["exe"] in INTERPRETER_EXES and " " not in p["sig"]:
            continue
        matches = 1
        root_pid = p["pid"]
        cur = p
        seen = {cur["pid"]}
        while cur["ppid"] in by_pid and cur["ppid"] not in seen:
            parent = by_pid[cur["ppid"]]
            seen.add(parent["pid"])
            if parent["sig"] == p["sig"]:
                matches += 1
                root_pid = parent["pid"]
                cur = parent
            elif parent["exe"] in SHELL_WRAPPERS:
                cur = parent
            else:
                break
        if matches >= RUNAWAY_CHAIN_DEPTH:
            prev = deepest_by_sig.get(p["sig"])
            if prev is None or matches > prev["depth"]:
                deepest_by_sig[p["sig"]] = {
                    "kind": "recursive_chain",
                    "severity": "RED",
                    "signature": p["sig"],
                    "depth": matches,
                    "root_pid": root_pid,
                    "leaf_pid": p["pid"],
                }
    for sig in sorted(deepest_by_sig):
        flags.append(deepest_by_sig[sig])
    return flags


def classify(snapshot: dict[str, Any]) -> tuple[str, list[str]]:
    """Classify a host snapshot into (GREEN|YELLOW|RED, reasons). Fails closed to YELLOW on probe gaps."""
    reasons: list[str] = []
    level = 0  # 0=GREEN, 1=YELLOW, 2=RED

    def bump(new_level: int, msg: str) -> None:
        nonlocal level
        if new_level > level:
            level = new_level
        reasons.append(msg)

    for perr in snapshot.get("probe_errors") or []:
        bump(1, f"YELLOW probe unavailable: {perr}")

    cores = max(1, int(snapshot.get("cpu_cores") or 1))
    load1 = snapshot.get("load_1m")
    if isinstance(load1, (int, float)):
        ratio = load1 / cores
        if ratio >= RED_LOAD_PER_CORE:
            bump(2, f"RED load {load1:.2f} ({ratio:.2f}/core >= {RED_LOAD_PER_CORE})")
        elif ratio >= YELLOW_LOAD_PER_CORE:
            bump(1, f"YELLOW load {load1:.2f} ({ratio:.2f}/core >= {YELLOW_LOAD_PER_CORE})")

    swap_gib = snapshot.get("swap_used_gib")
    if isinstance(swap_gib, (int, float)):
        if swap_gib >= RED_SWAP_GIB:
            bump(2, f"RED swap {swap_gib:.1f} GiB >= {RED_SWAP_GIB:.0f} GiB")
        elif swap_gib >= YELLOW_SWAP_GIB:
            bump(1, f"YELLOW swap {swap_gib:.1f} GiB >= {YELLOW_SWAP_GIB:.0f} GiB")

    pressure = snapshot.get("macos_pressure_level")
    if isinstance(pressure, int):
        if pressure >= 4:
            bump(2, f"RED macOS memory pressure={pressure}")
        elif pressure >= 2:
            bump(1, f"YELLOW macOS memory pressure={pressure}")

    mem_free_pct = snapshot.get("macos_mem_free_pct")
    if isinstance(mem_free_pct, (int, float)):
        if mem_free_pct < 10.0:
            bump(2, f"RED macOS free memory {mem_free_pct:.0f}% < 10%")
        elif mem_free_pct < 20.0:
            bump(1, f"YELLOW macOS free memory {mem_free_pct:.0f}% < 20%")

    linux_avail = snapshot.get("linux_mem_avail_mib")
    if isinstance(linux_avail, (int, float)):
        if linux_avail < RED_LINUX_MEM_AVAIL_MIB:
            bump(2, f"RED Linux MemAvailable {linux_avail:.0f} MiB < {RED_LINUX_MEM_AVAIL_MIB:.0f} MiB")
        elif linux_avail < YELLOW_LINUX_MEM_AVAIL_MIB:
            bump(1, f"YELLOW Linux MemAvailable {linux_avail:.0f} MiB < {YELLOW_LINUX_MEM_AVAIL_MIB:.0f} MiB")

    root_free = snapshot.get("root_free_gib")
    if isinstance(root_free, (int, float)):
        if root_free < RED_ROOT_FREE_GIB:
            bump(2, f"RED root disk / free {root_free:.1f} GiB < {RED_ROOT_FREE_GIB:.0f} GiB")
        elif root_free < YELLOW_ROOT_FREE_GIB:
            bump(1, f"YELLOW root disk / free {root_free:.1f} GiB < {YELLOW_ROOT_FREE_GIB:.0f} GiB")

    extra_mounts = snapshot.get("extra_mounts_free_gib")
    if isinstance(extra_mounts, dict):
        for mount_path, free_gib in sorted(extra_mounts.items()):
            if not isinstance(free_gib, (int, float)):
                continue
            if free_gib < RED_EXTRA_MOUNT_FREE_GIB:
                bump(2, f"RED {mount_path} free {free_gib:.1f} GiB < {RED_EXTRA_MOUNT_FREE_GIB:.0f} GiB")
            elif free_gib < YELLOW_EXTRA_MOUNT_FREE_GIB:
                bump(1, f"YELLOW {mount_path} free {free_gib:.1f} GiB < {YELLOW_EXTRA_MOUNT_FREE_GIB:.0f} GiB")

    ram_gib = snapshot.get("ram_total_gib")
    containers = snapshot.get("running_containers")
    if isinstance(containers, int) and (ram_gib is None or ram_gib <= SMALL_HOST_RAM_GIB):
        if containers > 2:
            bump(2, f"RED {containers} Apple workload containers running on <={SMALL_HOST_RAM_GIB:.0f} GiB host (max 1)")
        elif containers > 1:
            bump(1, f"YELLOW {containers} Apple workload containers running on <={SMALL_HOST_RAM_GIB:.0f} GiB host (max 1)")

    for flag in snapshot.get("runaway_trees") or []:
        if flag.get("kind") == "recursive_chain":
            bump(2, f"RED runaway recursive chain: {flag['signature']} (depth={flag['depth']}, root_pid={flag['root_pid']}, leaf_pid={flag['leaf_pid']})")
        else:
            sev_num = 2 if flag.get("severity") == "RED" else 1
            sev_lbl = "RED" if sev_num == 2 else "YELLOW"
            pids = ",".join(str(x) for x in (flag.get("sample_pids") or []))
            bump(
                sev_num,
                f"{sev_lbl} worker storm: {flag['signature']} (count={flag['count']}, rss={flag['rss_mib']} MiB, cpu={flag.get('cpu_pct', 0)}%, pids={pids})",
            )

    return ("GREEN", "YELLOW", "RED")[level], reasons


def aggregate_exit_code(reports: list[dict[str, Any]]) -> tuple[str, int]:
    """Compute overall status & exit code; RED (2) is never masked by PROBE_ERROR (3)."""
    statuses = [r.get("status", "PROBE_ERROR") for r in reports]
    if "RED" in statuses:
        return "RED", 2
    if "PROBE_ERROR" in statuses:
        return "PROBE_ERROR", 3
    if "YELLOW" in statuses:
        return "YELLOW", 1
    return "GREEN", 0


def _collect_ps(ps_bin: str = "ps") -> tuple[list[dict[str, Any]], str | None]:
    rc1, comm_out, err1 = _run([ps_bin, "-axo", "pid=,ppid=,pcpu=,rss=,comm="])
    if rc1 != 0:
        return [], f"ps comm failed (rc={rc1}: {err1})"
    rc2, args_out, err2 = _run([ps_bin, "-axo", "pid=,args="])
    args_by_pid: dict[int, str] = {}
    if rc2 == 0:
        for line in args_out.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                args_by_pid[int(parts[0])] = parts[1]
    tab_lines: list[str] = []
    for line in comm_out.splitlines():
        parts = line.strip().split(None, 4)
        if len(parts) < 5 or not parts[0].isdigit():
            continue
        pid = int(parts[0])
        comm = parts[4]
        args = args_by_pid.get(pid, comm)
        tab_lines.append(f"{parts[0]}\t{parts[1]}\t{parts[2]}\t{parts[3]}\t{comm}\t{args}")
    procs = parse_ps_lines("\n".join(tab_lines))
    if not procs:
        return [], "ps returned 0 process rows"
    if rc2 != 0:
        err = f"ps args failed (rc={rc2}: {err2})"
    elif not args_by_pid:
        err = "ps args returned 0 process rows"
    else:
        err = None
    return procs, err


def parse_extra_disk_paths(cli_paths: list[str] | None = None, env_raw: str | None = None) -> list[str]:
    """Combine `--extra-mount` paths and `AGENT_OS_EXTRA_DISK_PATHS` (`:`/os.pathsep-delimited)."""
    raw_env = os.environ.get("AGENT_OS_EXTRA_DISK_PATHS", "") if env_raw is None else env_raw
    combined: list[str] = []
    for item in [*(cli_paths or []), *(raw_env.split(os.pathsep) if raw_env else [])]:
        cleaned = item.strip()
        if cleaned and cleaned not in combined:
            combined.append(cleaned)
    return combined


def collect_local(extra_mounts: list[str] | None = None) -> dict[str, Any]:
    sysname = platform.system().lower()
    cores = os.cpu_count() or 1
    probe_errors: list[str] = []

    try:
        load_1m, load_5m, _ = os.getloadavg()
    except OSError as exc:
        load_1m = load_5m = None
        probe_errors.append(f"getloadavg: {exc}")

    try:
        root_free_gib: float | None = round(shutil.disk_usage("/").free / (1024.0 ** 3), 2)
    except OSError as exc:
        root_free_gib = None
        probe_errors.append(f"disk_usage(/): {exc}")

    extra_mounts_free_gib: dict[str, float] = {}
    for mount_path in parse_extra_disk_paths(extra_mounts):
        if os.path.ismount(mount_path):
            try:
                extra_mounts_free_gib[mount_path] = round(shutil.disk_usage(mount_path).free / (1024.0 ** 3), 2)
            except OSError as exc:
                probe_errors.append(f"disk_usage({mount_path}): {exc}")

    ram_total_gib: float | None = None
    swap_used_gib: float | None = None
    macos_pressure: int | None = None
    macos_mem_free_pct: float | None = None
    linux_mem_avail_mib: float | None = None
    running_containers: int | None = None

    if sysname == "darwin":
        rc, out, err = _run(["sysctl", "-n", "hw.memsize"])
        if rc == 0 and out.isdigit():
            ram_total_gib = round(int(out) / (1024.0 ** 3), 2)
        else:
            probe_errors.append(f"sysctl hw.memsize failed ({err or rc})")

        rc, out, err = _run(["sysctl", "-n", "vm.swapusage"])
        swap_used_gib = parse_swap_used_gib(out) if rc == 0 else None
        if swap_used_gib is None:
            probe_errors.append(f"sysctl vm.swapusage unavailable ({err or rc})")

        rc, out, err = _run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
        if rc == 0 and out.isdigit():
            macos_pressure = int(out)
        else:
            probe_errors.append(f"sysctl memory pressure unavailable ({err or rc})")

        rc, out, _ = _run(["memory_pressure", "-Q"])
        macos_mem_free_pct = parse_macos_mem_free_pct(out) if rc == 0 else None

        if shutil.which("container"):
            rc, out, err = _run(["container", "ls"])
            if rc == 0:
                running_containers = parse_running_workload_containers(out)
            else:
                probe_errors.append(f"container ls failed ({err or rc})")
    elif sysname == "linux":
        try:
            with open("/proc/meminfo", encoding="utf-8") as fh:
                ram_total_gib, linux_mem_avail_mib, swap_used_gib = parse_linux_meminfo(fh.read())
            if linux_mem_avail_mib is None:
                probe_errors.append("/proc/meminfo missing MemAvailable")
        except OSError as exc:
            probe_errors.append(f"/proc/meminfo: {exc}")

    procs, ps_err = _collect_ps()
    if ps_err:
        probe_errors.append(ps_err)

    def _public_proc(p: dict[str, Any]) -> dict[str, Any]:
        return {"pid": p["pid"], "ppid": p["ppid"], "cpu": p["cpu"], "rss_mib": p["rss_mib"], "sig": p["sig"]}

    top_cpu = [_public_proc(p) for p in sorted(procs, key=lambda p: p["cpu"], reverse=True)[:5]]
    top_rss = [_public_proc(p) for p in sorted(procs, key=lambda p: p["rss_mib"], reverse=True)[:5]]
    runaway = detect_runaway_trees(procs)

    return {
        "host": platform.node(),
        "os": sysname,
        "cpu_cores": cores,
        "load_1m": round(load_1m, 2) if load_1m is not None else None,
        "load_5m": round(load_5m, 2) if load_5m is not None else None,
        "ram_total_gib": ram_total_gib,
        "swap_used_gib": swap_used_gib,
        "macos_pressure_level": macos_pressure,
        "macos_mem_free_pct": macos_mem_free_pct,
        "linux_mem_avail_mib": linux_mem_avail_mib,
        "root_free_gib": root_free_gib,
        "extra_mounts_free_gib": extra_mounts_free_gib,
        "running_containers": running_containers,
        "runaway_trees": runaway,
        "probe_errors": probe_errors,
        "top_cpu": top_cpu,
        "top_rss": top_rss,
    }


def parse_remote_json(stdout: str) -> dict[str, Any] | None:
    """Extract a valid remote report dict (must contain `status` and `host`) tolerating SSH banners/trailers."""
    text = (stdout or "").strip()
    if not text:
        return None
    decoder = json.JSONDecoder()
    idx = text.find("{")
    while idx != -1:
        try:
            obj, _ = decoder.raw_decode(text, idx)
            if isinstance(obj, dict) and obj.get("status") in ("GREEN", "YELLOW", "RED", "PROBE_ERROR") and obj.get("host"):
                return obj
        except json.JSONDecodeError:
            pass
        idx = text.find("{", idx + 1)
    return None


def collect_remote_ssh(host: str, ssh_bin: str = "ssh", timeout: float = 15.0) -> dict[str, Any]:
    """Run this script remotely via SSH. Never raises; returns PROBE_ERROR report on failure."""
    script_path = os.path.abspath(__file__)
    try:
        with open(script_path, encoding="utf-8") as fh:
            source = fh.read()
        cp = subprocess.run(
            [ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, "python3", "-", "--json"],
            input=source,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"host": host, "status": "PROBE_ERROR", "reasons": [f"PROBE_ERROR ssh timeout after {timeout:.1f}s"]}
    except OSError as exc:
        return {"host": host, "status": "PROBE_ERROR", "reasons": [f"PROBE_ERROR ssh launch failed: {exc}"]}

    if cp.returncode not in (0, 1, 2):
        detail = (cp.stderr or cp.stdout or "").strip()[:160]
        return {"host": host, "status": "PROBE_ERROR", "reasons": [f"PROBE_ERROR ssh rc={cp.returncode}: {detail}"]}
    parsed = parse_remote_json(cp.stdout)
    if parsed is None:
        return {"host": host, "status": "PROBE_ERROR", "reasons": ["PROBE_ERROR ssh returned invalid/incomplete JSON"]}
    return parsed


def run_self_test() -> tuple[bool, int, list[str]]:
    errors: list[str] = []
    count = 0

    def check(cond: bool, msg: str) -> None:
        nonlocal count
        count += 1
        if not cond:
            errors.append(msg)

    def expect_cls(name: str, snap: dict[str, Any], want: str, substr: str = "") -> None:
        got, reasons = classify(snap)
        ok = got == want and (not substr or any(substr in r for r in reasons))
        check(ok, f"{name}: expected {want} ({substr}), got {got} ({reasons})")

    def mk_proc(pid: int, ppid: int, cpu: float, rss: float, comm: str, args: str) -> dict[str, Any]:
        exe, sig = normalize_signature(comm, args)
        return {"pid": pid, "ppid": ppid, "cpu": cpu, "rss_mib": rss, "exe": exe, "sig": sig}

    base = {
        "cpu_cores": 10,
        "load_1m": 3.0,
        "ram_total_gib": 16.0,
        "swap_used_gib": 4.0,
        "macos_pressure_level": 1,
        "macos_mem_free_pct": 65.0,
        "root_free_gib": 35.0,
        "extra_mounts_free_gib": {"/mnt/data": 500.0},
        "running_containers": 1,
        "runaway_trees": [],
        "probe_errors": [],
    }
    # 1. Exact boundary pairs (just below vs at threshold) for every scalar rule
    expect_cls("green-baseline", dict(base), "GREEN")
    expect_cls("load-below-yellow", {**base, "load_1m": 14.9}, "GREEN")
    expect_cls("load-at-yellow", {**base, "load_1m": 15.0}, "YELLOW", "load")
    expect_cls("load-below-red", {**base, "load_1m": 29.9}, "YELLOW", "load")
    expect_cls("load-at-red", {**base, "load_1m": 30.0}, "RED", "load")
    expect_cls("swap-below-yellow", {**base, "swap_used_gib": 11.99}, "GREEN")
    expect_cls("swap-at-yellow", {**base, "swap_used_gib": 12.0}, "YELLOW", "swap")
    expect_cls("swap-below-red", {**base, "swap_used_gib": 19.99}, "YELLOW", "swap")
    expect_cls("swap-at-red", {**base, "swap_used_gib": 20.0}, "RED", "swap")
    expect_cls("pressure-below-yellow", {**base, "macos_pressure_level": 1}, "GREEN")
    expect_cls("pressure-at-yellow", {**base, "macos_pressure_level": 2}, "YELLOW", "pressure=2")
    expect_cls("pressure-at-red", {**base, "macos_pressure_level": 4}, "RED", "pressure=4")
    expect_cls("free-pct-at-20", {**base, "macos_mem_free_pct": 20.0}, "GREEN")
    expect_cls("free-pct-below-20", {**base, "macos_mem_free_pct": 19.9}, "YELLOW", "free memory")
    expect_cls("free-pct-below-10", {**base, "macos_mem_free_pct": 9.9}, "RED", "free memory")
    expect_cls("root-at-15", {**base, "root_free_gib": 15.0}, "GREEN")
    expect_cls("root-below-15", {**base, "root_free_gib": 14.9}, "YELLOW", "root disk")
    expect_cls("root-at-10", {**base, "root_free_gib": 10.0}, "YELLOW", "root disk")
    expect_cls("root-below-10", {**base, "root_free_gib": 9.9}, "RED", "root disk")
    expect_cls("extra-mount-at-40", {**base, "extra_mounts_free_gib": {"/mnt/data": 40.0}}, "GREEN")
    expect_cls("extra-mount-below-40", {**base, "extra_mounts_free_gib": {"/mnt/data": 39.9}}, "YELLOW", "/mnt/data")
    expect_cls("extra-mount-at-20", {**base, "extra_mounts_free_gib": {"/mnt/data": 20.0}}, "YELLOW", "/mnt/data")
    expect_cls("extra-mount-below-20", {**base, "extra_mounts_free_gib": {"/mnt/data": 19.9}}, "RED", "/mnt/data")
    check(
        parse_extra_disk_paths(["/mnt/a"], f"/mnt/b{os.pathsep}/mnt/a{os.pathsep}") == ["/mnt/a", "/mnt/b"],
        "parse_extra_disk_paths dedupe",
    )
    expect_cls("containers-at-1", {**base, "running_containers": 1}, "GREEN")
    expect_cls("containers-at-2", {**base, "running_containers": 2}, "YELLOW", "containers")
    expect_cls("containers-at-3", {**base, "running_containers": 3}, "RED", "containers")
    expect_cls("linux-mem-at-1536", {"cpu_cores": 2, "load_1m": 1.0, "linux_mem_avail_mib": 1536.0, "root_free_gib": 50.0}, "GREEN")
    expect_cls("linux-mem-below-1536", {"cpu_cores": 2, "load_1m": 1.0, "linux_mem_avail_mib": 1535.0, "root_free_gib": 50.0}, "YELLOW", "MemAvailable")
    expect_cls("linux-mem-below-768", {"cpu_cores": 2, "load_1m": 1.0, "linux_mem_avail_mib": 767.0, "root_free_gib": 50.0}, "RED", "MemAvailable")
    expect_cls("fail-closed-probe-error", {**base, "probe_errors": ["sysctl failed"]}, "YELLOW", "probe unavailable")

    # 2. Exit-code precedence (local RED must never be masked by remote PROBE_ERROR)
    check(aggregate_exit_code([{"status": "RED"}, {"status": "PROBE_ERROR"}]) == ("RED", 2), "RED masked by PROBE_ERROR")
    check(aggregate_exit_code([{"status": "GREEN"}, {"status": "PROBE_ERROR"}]) == ("PROBE_ERROR", 3), "PROBE_ERROR should exit 3")
    check(aggregate_exit_code([{"status": "GREEN"}, {"status": "YELLOW"}]) == ("YELLOW", 1), "YELLOW should exit 1")

    # 3. Parsers (swap, pressure, meminfo, buildkit, tab ps with Python.app & Chrome, invalid remote JSON)
    check(parse_swap_used_gib("total = 11264.00M  used = 9728.00M  free = 1536.00M") == 9.5, "parse_swap_used_gib")
    check(parse_macos_mem_free_pct("System-wide memory free percentage: 42%") == 42.0, "parse_macos_mem_free_pct")
    check(
        parse_linux_meminfo("MemTotal: 6291456 kB\nMemAvailable: 1048576 kB\nSwapTotal: 2097152 kB\nSwapFree: 1048576 kB\n") == (6.0, 1024.0, 1.0),
        "parse_linux_meminfo",
    )
    check(
        parse_running_workload_containers("ID IMAGE OS ARCH STATE\nbuildkit oci linux arm64 running\napp-worker oci linux arm64 running\n") == 1,
        "buildkit exclusion",
    )
    py_app = "/opt/homebrew/Cellar/python@3.15/Frameworks/Python.framework/Versions/3.15/Resources/Python.app/Contents/MacOS/Python"
    parsed_tab = parse_ps_lines(f"42\t1\t12.5\t102400\t{py_app}\t{py_app} /tmp/crash4.py --token FAKESECRET\n")
    check(len(parsed_tab) == 1 and parsed_tab[0]["sig"] == "python crash4.py", f"Python.app tab parse failed: {parsed_tab}")
    check(parse_remote_json('Welcome!\n{"status": "RED", "host": "box"}\nConnection closed.') == {"status": "RED", "host": "box"}, "SSH banner+trailer JSON parse")
    check(parse_remote_json('{"host": "box"}') is None, "remote JSON without status must be rejected")
    check(parse_remote_json('{"status": "GREEN"}') is None, "remote JSON without host must be rejected")

    # 4. Secret-redaction controls across clustered flags, rewritten process titles, and RTSP/HTTP URLs
    secret_cases = [
        ("bash", "bash -lc API_KEY=FAKESECRET ./run.sh", "bash inline"),
        (py_app, f"{py_app} /tmp/crash4.py --token FAKESECRET", "python crash4.py"),
        ("python3", "python3 -Ic TOKEN='FAKESECRET'", "python inline"),
        ("node", "node -p FAKESECRET", "node inline"),
        ("zsh", "zsh -o nopromptsp", "zsh"),
        ("npm exec fakemcp --api-key FAKESECRET", "npm exec fakemcp --api-key FAKESECRET", "npm"),
        ("npm exec @scope/pkg --api-key FAKESECRET", "npm exec @scope/pkg --api-key FAKESECRET", "npm"),
        ("/usr/bin/foo --url " + "https" + "://h/FAKESECRET", "/usr/bin/foo --url " + "https" + "://h/FAKESECRET", "foo"),
        ("/", "/", "unknown"),
        ("ffmpeg", "ffmpeg -i " + "rtsps" + "://192.0.2.1:7441/FAKESECRET out.mp4", "ffmpeg out.mp4"),
        ("ffmpeg", "ffmpeg -i " + "rtsp" + "://user:" + "FAKESECRET" + "@192.0.2.1 out.mp4", "ffmpeg out.mp4"),
        ("bash", "bash " + "https" + "://u:" + "FAKESECRET" + "@h", "bash"),
    ]
    for comm, args, want_sig in secret_cases:
        _, got_sig = normalize_signature(comm, args)
        check(got_sig == want_sig and "FAKESECRET" not in got_sig, f"secret/sig leak for {args!r}: got {got_sig!r}, want {want_sig!r}")

    # 5. False-positive controls: healthy workers MUST stay GREEN
    healthy_cases = {
        "idle-chrome-20-at-110MiB": [
            mk_proc(100 + i, 1, 0.1, 110.0, "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper",
                    "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper --type=renderer")
            for i in range(20)
        ],
        "distinct-python-app-scripts-12": [
            mk_proc(150 + i, 1, 60.0, 100.0, py_app, f"{py_app} /work/task_{i}.py")
            for i in range(12)
        ],
        "distinct-rustc-12": [
            mk_proc(200 + i, 1, 80.0, 200.0, "rustc", f"rustc --crate-name crate_{i} src/lib.rs")
            for i in range(12)
        ],
        "distinct-clang-12": [
            mk_proc(250 + i, 1, 80.0, 200.0, "clang", f"clang -c src/file_{i}.c -o build/file_{i}.o")
            for i in range(12)
        ],
        "distinct-swift-primary-file-12": [
            mk_proc(270 + i, 1, 80.0, 200.0, "swift-frontend", f"swift-frontend -frontend -c Shared.swift -primary-file Mod_{i}.swift")
            for i in range(12)
        ],
        "distinct-python-mods-12": [
            mk_proc(300 + i, 1, 5.0, 60.0, "python3", f"python3 -m worker_mod_{i}")
            for i in range(12)
        ],
        "distinct-node-apps-12": [
            mk_proc(400 + i, 1, 2.0, 80.0, "node", f"node --max-old-space-size=4096 /srv/app_{i}.js")
            for i in range(12)
        ],
        "idle-python-pool-14": [
            mk_proc(500 + i, 1, 0.0, 25.0, "python3", "python3 worker.py")
            for i in range(14)
        ],
        "below-dup-count-11": [
            mk_proc(550 + i, 1, 50.0, 250.0, "bash", "bash ./bomb.sh")
            for i in range(11)
        ],
    }
    for name, procs in healthy_cases.items():
        got = detect_runaway_trees(procs)
        check(not got, f"false positive on {name}: {got}")

    # 6. Chain depth boundary (7 GREEN vs 8 RED) using real Python.app + sh -c wrapper
    for depth, should_fire in ((7, False), (8, True)):
        chain: list[dict[str, Any]] = []
        ppid, pid = 1, 1000
        for i in range(depth):
            comm_i = py_app if i % 2 == 0 else "python3.15"
            chain.append(mk_proc(pid, ppid, 1.0, 30.0, comm_i, f"{comm_i} /tmp/run{i}/crash4.py"))
            chain.append(mk_proc(pid + 1, pid, 0.1, 2.0, "sh", "sh -c 'python3 crash4.py'"))
            ppid, pid = pid + 1, pid + 2
        flags = detect_runaway_trees(chain)
        fired = any(f["kind"] == "recursive_chain" and f["depth"] == depth for f in flags)
        check(fired == should_fire, f"chain depth={depth}: expected fired={should_fire}, got {flags}")

    # 7. Storm RSS/CPU boundary + watched compiler/media binaries (ffmpeg, swift-frontend, chrome)
    # 12 procs at 170 MiB = 2040 MiB (<2048) & low CPU -> YELLOW; at 171 MiB = 2052 MiB -> RED
    y_storm = [mk_proc(1800 + i, 1, 5.0, 170.0, "ffmpeg", "ffmpeg -i clip.mp4 out.mp4") for i in range(12)]
    r_storm = [mk_proc(1850 + i, 1, 5.0, 171.0, "ffmpeg", "ffmpeg -i clip.mp4 out.mp4") for i in range(12)]
    check(any(f["severity"] == "YELLOW" for f in detect_runaway_trees(y_storm)), "ffmpeg storm below RED RSS should be YELLOW")
    check(any(f["severity"] == "RED" for f in detect_runaway_trees(r_storm)), "ffmpeg storm at RED RSS should be RED")

    # Storm YELLOW CPU boundary: 12 procs * 8.0% = 96% (<100%) GREEN vs 12 * 8.5% = 102% (>=100%) YELLOW
    low_cpu_storm = [mk_proc(1870 + i, 1, 8.0, 20.0, "bash", "bash ./spin.sh") for i in range(12)]
    y_cpu_storm = [mk_proc(1885 + i, 1, 8.5, 20.0, "bash", "bash ./spin.sh") for i in range(12)]
    check(not detect_runaway_trees(low_cpu_storm), "storm below YELLOW CPU/RSS should stay GREEN")
    check(any(f["severity"] == "YELLOW" for f in detect_runaway_trees(y_cpu_storm)), "storm at YELLOW CPU should be YELLOW")

    swift_storm = [mk_proc(1900 + i, 1, 30.0, 200.0, "swift-frontend", "swift-frontend -c Foo.swift") for i in range(12)]
    check(any(f["severity"] == "RED" for f in detect_runaway_trees(swift_storm)), "swift-frontend RED storm missed")

    heavy_chrome = [
        mk_proc(2000 + i, 1, 30.0, 260.0, "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper",
                "/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Helper --type=renderer --token=FAKESECRET")
        for i in range(14)
    ]
    cflags = detect_runaway_trees(heavy_chrome)
    check(any(f["severity"] == "RED" and "FAKESECRET" not in f["signature"] for f in cflags), f"heavy chrome storm: {cflags}")

    # 8. Real subprocess resilience: non-UTF-8 byte, empty ps, hanging/missing SSH stub
    rc_utf, out_utf, _ = _run([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'caf\\xe9\\n')"])
    check(rc_utf == 0 and "caf" in out_utf, f"non-UTF-8 _run crashed: rc={rc_utf} out={out_utf!r}")
    with tempfile.TemporaryDirectory(prefix="watch-host-test-") as td:
        empty_ps = os.path.join(td, "empty-ps")
        with open(empty_ps, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(empty_ps, 0o755)
        _, ps_err = _collect_ps(ps_bin=empty_ps)
        check(ps_err is not None and "0 process rows" in ps_err, f"empty ps should fail closed: {ps_err}")

        empty_args_ps = os.path.join(td, "empty-args-ps")
        with open(empty_args_ps, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\ncase \"$*\" in *comm*) echo '10 1 1.0 1024 python3';; esac\n")
        os.chmod(empty_args_ps, 0o755)
        _, args_err = _collect_ps(ps_bin=empty_args_ps)
        check(args_err is not None and "ps args" in args_err, f"empty ps args should fail closed: {args_err}")

        hang_ssh = os.path.join(td, "hang-ssh")
        with open(hang_ssh, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nsleep 5\n")
        os.chmod(hang_ssh, 0o755)
        r_hang = collect_remote_ssh("fake", ssh_bin=hang_ssh, timeout=0.3)
        check(r_hang.get("status") == "PROBE_ERROR" and "timeout" in str(r_hang.get("reasons")), f"hang ssh: {r_hang}")

        bad_utf_ssh = os.path.join(td, "utf-ssh")
        with open(bad_utf_ssh, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nprintf 'caf\\351\\n{\"status\":\"GREEN\",\"host\":\"h\"}\\n'\n")
        os.chmod(bad_utf_ssh, 0o755)
        r_utf = collect_remote_ssh("fake", ssh_bin=bad_utf_ssh, timeout=2.0)
        check(r_utf.get("status") == "GREEN" and r_utf.get("host") == "h", f"non-UTF-8 SSH banner failed: {r_utf}")

        r_miss = collect_remote_ssh("fake", ssh_bin=os.path.join(td, "nope"))
        check(r_miss.get("status") == "PROBE_ERROR", f"missing ssh: {r_miss}")

    return len(errors) == 0, count, errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ssh", action="append", default=[], help="Also probe remote host(s) over SSH")
    ap.add_argument(
        "--extra-mount",
        action="append",
        default=[],
        help="Additional mounted volume path(s) to check for disk headroom (also reads AGENT_OS_EXTRA_DISK_PATHS)",
    )
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    ap.add_argument("--self-test", action="store_true", help="Run deterministic threshold, parser, and runaway controls")
    args = ap.parse_args()

    if args.self_test:
        ok, total, errs = run_self_test()
        if ok:
            print(f"watch-host --self-test: ok ({total} controls)")
            return 0
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
        return 1

    local_snap = collect_local(extra_mounts=args.extra_mount)
    local_status, local_reasons = classify(local_snap)
    local_report = {**local_snap, "status": local_status, "reasons": local_reasons}

    reports = [local_report]
    for remote in args.ssh:
        reports.append(collect_remote_ssh(remote))

    worst, rc = aggregate_exit_code(reports)

    if args.json:
        payload = local_report if len(reports) == 1 else {"status": worst, "hosts": reports}
        print(json.dumps(payload, indent=2))
    else:
        for r in reports:
            st = r.get("status", "PROBE_ERROR")
            host = r.get("host", "?")
            load1 = r.get("load_1m")
            cores = r.get("cpu_cores")
            swap = r.get("swap_used_gib")
            root_g = r.get("root_free_gib")
            cont = r.get("running_containers")
            print(f"[{st}] {host} | load={load1}/{cores}c swap={swap}GiB /free={root_g}GiB containers={cont}")
            for reason in r.get("reasons") or []:
                print(f"  ! {reason}")
            if st in ("YELLOW", "RED"):
                for p in (r.get("top_rss") or [])[:3]:
                    print(f"  rss pid={p['pid']} {p['rss_mib']}MiB cpu={p['cpu']}% {p['sig']}")

    return rc


if __name__ == "__main__":
    raise SystemExit(main())
