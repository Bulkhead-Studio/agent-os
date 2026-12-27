"""Isolated CLI, adoption, Swift monorepo, T3 icon, and sync.sh self-tests for Agent OS.

Owns: end-to-end temp-dir self-tests invoked by `scripts/check-invariants.py --self-test`.
Excludes: core repository invariant checks and fast unit self-tests (`scripts/check-invariants.py`).

INVARIANT: Every self-test operates strictly inside `tempfile.TemporaryDirectory()` and never
mutates the live repository checkout or the operator's real `$HOME` harness files.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def run_cmd(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin: str | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        env=env,
        input=stdin,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _copy_isolated_agents(root: Path, dest: Path) -> None:
    """Copy a pure tracked working tree of root into dest without local/ overlay or skill symlinks."""
    root_resolved = root.resolve()
    skills_resolved = (root_resolved / "skills").resolve()
    root_skip = {".git", "__pycache__", "reports", "local", ".generated", ".local-skill-links"}

    def _ignore(dirpath: str, names: list[str]) -> set[str]:
        dp = Path(dirpath).resolve()
        ignored = {n for n in names if n == "__pycache__"}
        if dp == root_resolved:
            ignored.update(n for n in names if n in root_skip)
        elif dp == skills_resolved:
            ignored.update(n for n in names if (dp / n).is_symlink())
        return ignored

    shutil.copytree(root, dest, symlinks=True, ignore=_ignore)
    run_cmd(["git", "init", "-q", str(dest)])
    run_cmd(["git", "-C", str(dest), "config", "user.email", "t@example.com"])
    run_cmd(["git", "-C", str(dest), "config", "user.name", "T"])
    run_cmd(["git", "-C", str(dest), "add", "-A"])
    run_cmd(["git", "-C", str(dest), "commit", "-q", "--no-verify", "-m", "baseline"])


def selftest_aos_cli(root: Path) -> tuple[str, str]:
    aos = str(root / "bin/aos")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        demo = Path(td) / "demo-app"
        # 1. `aos new` creates a Tier-2 repo with starter banner + badges green on commit #1
        r_new = run_cmd([aos, "new", str(demo), "--tier", "2", "--visibility", "public", "--json"])
        if r_new.returncode != 0:
            return "fail", f"aos new failed: {(r_new.stderr or r_new.stdout).strip()}"
        if not (demo / "assets/demo-app-banner.svg").is_file():
            errors.append("aos new Tier 2 did not stamp assets/demo-app-banner.svg")
        r_doc = run_cmd([aos, "doctor", str(demo), "--run-invariants", "--json"])
        if r_doc.returncode != 0:
            errors.append(f"fresh aos new repo failed doctor: {(r_doc.stdout or r_doc.stderr).strip()[:300]}")

        # 1b. Deleting the stamped banner asset must fail `aos doctor` (proves gate enforcement)
        banner_bytes = (demo / "assets/demo-app-banner.svg").read_bytes()
        (demo / "assets/demo-app-banner.svg").unlink()
        if run_cmd([aos, "doctor", str(demo), "--json"]).returncode == 0:
            errors.append("aos doctor missed deleted README hero banner on Tier-2 repo")
        (demo / "assets/demo-app-banner.svg").write_bytes(banner_bytes)

        # 2. Tampering a synced gate fails `aos gates sync --check`
        gate_file = demo / "scripts/check-docs.sh"
        gate_file.write_text(gate_file.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")
        r_drift = run_cmd([aos, "gates", "sync", str(demo), "--check", "--json"])
        if r_drift.returncode == 0:
            errors.append("aos gates sync --check missed tampered gate drift")

        # 3. `aos gates sync` repairs drift cleanly
        r_fix = run_cmd([aos, "gates", "sync", str(demo), "--json"])
        if r_fix.returncode != 0 or run_cmd([aos, "gates", "sync", str(demo), "--check"]).returncode != 0:
            errors.append("aos gates sync did not repair gate drift")

        # 4. Capitalized Docs/ fails `aos doctor`
        (demo / "Docs").mkdir()
        r_bad = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_bad.returncode == 0:
            errors.append("aos doctor missed capitalized Docs/ directory")
        (demo / "Docs").rmdir()

        # 4b. Active DECISIONS.md size cap + God-file diff ratchet + dead-code gate stamped on Tier 2
        contract_txt = (demo / ".agents/contract.toml").read_text(encoding="utf-8")
        if "decisions_max_bytes = 20480" not in contract_txt or "god_file_max_lines = 2000" not in contract_txt:
            errors.append("aos new Tier 2 did not enable decisions_max_bytes=20480 and god_file_max_lines=2000")
        if "[dead_code]" not in contract_txt or "sync_check_dead_code = true" not in contract_txt or not (demo / "scripts/check-dead-code.sh").is_file():
            errors.append("aos new Tier 2 did not stamp [dead_code] + scripts/check-dead-code.sh")

        # 4c. Dead-code gate enforces on aos new repo and surfaces advisory findings on legacy repos
        (demo / "unused_probe.py").write_text("import json\nVALUE = 1\n", encoding="utf-8")
        r_dc_bad = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_dc_bad.returncode == 0:
            errors.append("aos doctor missed unused Python import when [dead_code].enabled = true")
        else:
            dc_chks = {c["id"]: c for c in json.loads(r_dc_bad.stdout)["repos"][0]["checks"]}
            if dc_chks.get("check-dead-code", {}).get("status") != "fail":
                errors.append(f"check-dead-code did not fail on unused import: {dc_chks.get('check-dead-code')}")
        # Flip contract to legacy (omit [dead_code]) -> doctor stays green (rc=0) AND surfaces advisory visibly
        legacy_contract_txt = contract_txt.split("\n[dead_code]", 1)[0].replace("sync_check_dead_code = true\n", "") + "\n"
        (demo / ".agents/contract.toml").write_text(legacy_contract_txt, encoding="utf-8")
        r_dc_adv = run_cmd([aos, "doctor", str(demo), "--json"])
        r_dc_adv_cli = run_cmd([aos, "doctor", str(demo)])
        if r_dc_adv.returncode != 0:
            errors.append(f"legacy repo without [dead_code] failed aos doctor unexpectedly: {r_dc_adv.stdout[:240]}")
        else:
            adv_chk = {c["id"]: c for c in json.loads(r_dc_adv.stdout)["repos"][0]["checks"]}.get("check-dead-code", {})
            if adv_chk.get("status") != "pass" or "advisory (enable [dead_code]" not in adv_chk.get("detail", "") or "unused_probe.py" not in adv_chk.get("detail", ""):
                errors.append(f"legacy advisory dead-code visibility missing in JSON: {adv_chk}")
            if "advisory (enable [dead_code]" not in r_dc_adv_cli.stdout or "unused_probe.py" not in r_dc_adv_cli.stdout:
                errors.append(f"legacy advisory dead-code finding not surfaced in non-verbose CLI: {r_dc_adv_cli.stdout!r}")
        (demo / ".agents/contract.toml").write_text(contract_txt, encoding="utf-8")
        (demo / "unused_probe.py").unlink()
        orig_dec = (demo / "DECISIONS.md").read_text(encoding="utf-8")
        (demo / "DECISIONS.md").write_text(orig_dec + ("\n" + ("x" * 100)) * 220, encoding="utf-8")
        r_dec_bad = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_dec_bad.returncode == 0 or "DECISIONS-ARCHIVE.md" not in r_dec_bad.stdout:
            errors.append("aos doctor missed oversized DECISIONS.md (>20480B)")
        (demo / "DECISIONS.md").write_text(orig_dec, encoding="utf-8")

        run_cmd(["git", "-C", str(demo), "config", "user.email", "t@example.com"])
        run_cmd(["git", "-C", str(demo), "config", "user.name", "T"])
        big_lines = [f"V_{i} = {i}" for i in range(2005)]
        (demo / "big.py").write_text("\n".join(big_lines) + "\n", encoding="utf-8")
        run_cmd(["git", "-C", str(demo), "add", "-A"])
        run_cmd(["git", "-C", str(demo), "commit", "-q", "--no-verify", "-m", "initial"])
        (demo / "big.py").write_text("\n".join(big_lines + ["EXTRA = 1"]) + "\n", encoding="utf-8")
        r_gf_bad = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_gf_bad.returncode == 0 or "codebase-deepen" not in r_gf_bad.stdout:
            errors.append("aos doctor missed god-file diff ratchet violation")
        else:
            gf_chks = {c["id"]: c for c in json.loads(r_gf_bad.stdout)["repos"][0]["checks"]}
            if gf_chks.get("god-file-ratchet", {}).get("status") != "fail":
                errors.append(f"aoslib.probes god-file-ratchet did not fail: {gf_chks.get('god-file-ratchet')}")
        (demo / "big.py").write_text("\n".join(big_lines[:-4] + ["CLEAN = 1"]) + "\n", encoding="utf-8")
        if run_cmd([aos, "doctor", str(demo), "--json"]).returncode != 0:
            errors.append("aos doctor rejected net-negative god-file refactor")
        # Pure `git mv` passes even with `diff.renames=false`
        run_cmd(["git", "-C", str(demo), "add", "big.py"])
        run_cmd(["git", "-C", str(demo), "commit", "-q", "--no-verify", "-m", "shrink"])
        run_cmd(["git", "-C", str(demo), "config", "diff.renames", "false"])
        run_cmd(["git", "-C", str(demo), "mv", "big.py", "moved_big.py"])
        if run_cmd([aos, "doctor", str(demo), "--json"]).returncode != 0:
            errors.append("aos doctor false-flagged pure git mv under diff.renames=false")
        run_cmd(["git", "-C", str(demo), "commit", "-q", "--no-verify", "-m", "rename"])
        # Staged growth on >2000L file fails even when working tree reverts it + dirties unrelated file
        orig_mv = (demo / "moved_big.py").read_text(encoding="utf-8")
        (demo / "moved_big.py").write_text(orig_mv + "STAGED_ONLY_1 = 1\nSTAGED_ONLY_2 = 2\n", encoding="utf-8")
        run_cmd(["git", "-C", str(demo), "add", "moved_big.py"])
        (demo / "moved_big.py").write_text(orig_mv, encoding="utf-8")
        (demo / "README.md").write_text((demo / "README.md").read_text(encoding="utf-8") + "\n", encoding="utf-8")
        r_masked = run_cmd([aos, "doctor", str(demo), "--json"])
        if r_masked.returncode == 0 or "codebase-deepen" not in r_masked.stdout:
            errors.append("aos doctor missed staged god-file growth masked by unrelated dirty file")

        # 5. mode="fork" passes over legacy upstream Docs/, RFC1918 fixture, silent-skip Makefile &
        #    undocumented upstream module, while catching fork-delta syntax/privacy/Docs/ regressions.
        fk = Path(td) / "fork-demo"
        fk.mkdir()
        run_cmd(["git", "init", "-q", "-b", "main", str(fk)])
        run_cmd(["git", "-C", str(fk), "config", "user.email", "t@example.com"])
        run_cmd(["git", "-C", str(fk), "config", "user.name", "T"])
        (fk / "Docs").mkdir()
        (fk / "Docs/PRD.md").write_text("# Upstream\n[Broken](missing.md)\n", encoding="utf-8")
        (fk / "upstream_fixture.txt").write_text("ip = " + ".".join(["192", "168", "8", "8"]) + "\n", encoding="utf-8")
        (fk / "Makefile").write_text("lint:\n\t@echo Skipping.\n", encoding="utf-8")
        (fk / "pyproject.toml").write_text("[project]\nname = 'up'\n", encoding="utf-8")
        (fk / "src/up").mkdir(parents=True)
        (fk / "src/up/__init__.py").write_text("X = 1\n", encoding="utf-8")
        run_cmd(["git", "-C", str(fk), "add", "-A"])
        run_cmd(["git", "-C", str(fk), "commit", "-q", "--no-verify", "-m", "upstream"])
        run_cmd(["git", "-C", str(fk), "branch", "upstream-base"])
        run_cmd([str(root / "scripts/install-git-hooks.sh"), str(fk)])
        (fk / ".agents/rules").mkdir(parents=True)
        (fk / ".agents/contract.toml").write_text(
            '[repo]\ntier = 2\nmode = "fork"\nupstream_ref = "upstream-base"\nvisibility = "public"\n',
            encoding="utf-8",
        )
        (fk / ".agents/rules/fork.md").write_text("# Fork rules\nZero upstream collisions.\n", encoding="utf-8")
        r_fk_ok = run_cmd([aos, "doctor", str(fk), "--json"])
        if r_fk_ok.returncode != 0:
            errors.append(f"mode='fork' clean repo failed aos doctor: {(r_fk_ok.stdout or r_fk_ok.stderr).strip()[:300]}")
        else:
            fk_payload = json.loads(r_fk_ok.stdout)
            if fk_payload["repos"][0].get("mode") != "fork":
                errors.append("mode='fork' missing from aos doctor JSON report")
        # Fork negative control A: bad Python syntax in fork delta
        (fk / "fork_seam.py").write_text("def bad(:\n    pass\n", encoding="utf-8")
        if run_cmd([aos, "doctor", str(fk), "--json"]).returncode == 0:
            errors.append("mode='fork' aos doctor missed SyntaxError in fork delta")
        (fk / "fork_seam.py").unlink()
        # Fork negative control B: staged RFC1918 leak in fork delta
        (fk / "fork_leak.txt").write_text("ip = " + ".".join(["10", "0", "0", "9"]) + "\n", encoding="utf-8")
        run_cmd(["git", "-C", str(fk), "add", "fork_leak.txt"])
        if run_cmd([aos, "doctor", str(fk), "--json"]).returncode == 0:
            errors.append("mode='fork' aos doctor missed staged private IP in fork delta")
        run_cmd(["git", "-C", str(fk), "reset", "-q", "HEAD", "fork_leak.txt"])
        (fk / "fork_leak.txt").unlink()
        # Fork negative control C: fork adds a file inside upstream Docs/
        (fk / "Docs/fork-extra.md").write_text("# Nope\n", encoding="utf-8")
        if run_cmd([aos, "doctor", str(fk), "--json"]).returncode == 0:
            errors.append("mode='fork' aos doctor missed new file inside Docs/")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "aos CLI verified (new -> doctor+invariants, gate drift/repair, Docs/ ban, mode=fork delta controls)"


def selftest_aos_adopt(root: Path) -> tuple[str, str]:
    aos = str(root / "bin/aos")
    errors: list[str] = []
    env = os.environ.copy()
    env.pop("AOS_T3_STATE_DB", None)

    with tempfile.TemporaryDirectory() as td:
        base = Path(td).resolve()

        # 1. Messy legacy repo: preserves CLAUDE.md + README.md, scaffolds missing contract docs, emits all triage items
        legacy = base / "legacy-app"
        legacy.mkdir()
        run_cmd(["git", "init", "-q", "-b", "main", str(legacy)])
        orig_readme = "# Legacy App\n\nExisting human README.\n"
        orig_claude = "# Legacy Claude Rules\n" + "".join(f"- Rule {i}\n" for i in range(1, 50))
        (legacy / "README.md").write_text(orig_readme, encoding="utf-8")
        (legacy / "CLAUDE.md").write_text(orig_claude, encoding="utf-8")
        (legacy / "docs").mkdir()
        (legacy / "docs/arch.md").write_text("# Old Architecture\n", encoding="utf-8")
        (legacy / "TODO.md").write_text("- [ ] Ship v2\n", encoding="utf-8")
        (legacy / "NOTES.md").write_text("scratch notes\n", encoding="utf-8")
        (legacy / ".cursorrules").write_text("prefer spaces\n", encoding="utf-8")
        (legacy / ".github").mkdir()
        (legacy / ".github/copilot-instructions.md").write_text("copilot rules\n", encoding="utf-8")
        (legacy / "skills/foo").mkdir(parents=True)
        (legacy / "skills/foo/SKILL.md").write_text(
            "---\nname: foo\ndescription: Legacy bare skill.\n---\n# Foo\n", encoding="utf-8"
        )
        (legacy / "pyproject.toml").write_text("[project]\nname = 'legacy-app'\n", encoding="utf-8")
        (legacy / "src").mkdir()
        (legacy / "src/app.py").write_text("import sys\n\ndef main() -> int:\n    return 0\n", encoding="utf-8")

        r_leg = run_cmd([aos, "adopt", str(legacy), "--tier", "2", "--json"], env=env)
        if r_leg.returncode != 0:
            return "fail", f"aos adopt failed on legacy repo: {(r_leg.stderr or r_leg.stdout).strip()}"
        payload = json.loads(r_leg.stdout)
        if (legacy / "CLAUDE.md").read_text(encoding="utf-8") != orig_claude:
            errors.append("aos adopt overwrote existing non-pointer CLAUDE.md")
        if (legacy / "README.md").read_text(encoding="utf-8") != orig_readme:
            errors.append("aos adopt overwrote existing README.md")
        for expected_file in (
            "AGENTS.md",
            "DECISIONS.md",
            "SECURITY.md",
            ".gitignore",
            ".agents/contract.toml",
            "scripts/check-docs.sh",
            "scripts/check-private.sh",
            "scripts/check-invariants.py",
            ".git/hooks/pre-commit",
            ".git/hooks/pre-push",
        ):
            if not (legacy / expected_file).is_file():
                errors.append(f"aos adopt did not create missing {expected_file}")
        if ".gitignore" not in payload.get("changes", []):
            errors.append("aos adopt did not report created .gitignore in changes")
        if (legacy / "AGENTS.md").is_file():
            ag_txt = (legacy / "AGENTS.md").read_text(encoding="utf-8")
            if len(ag_txt.splitlines()) > 25 or "python" not in ag_txt or "check-invariants.py" not in ag_txt:
                errors.append("starter AGENTS.md exceeded 25L or omitted detected ecosystem/gate commands")
        if (legacy / ".agents/contract.toml").is_file():
            ct = (legacy / ".agents/contract.toml").read_text(encoding="utf-8")
            if "god_file_max_lines = 2000" not in ct or "decisions_max_bytes = 20480" not in ct:
                errors.append("aos adopt Tier 2 did not write god_file_max_lines=2000 and decisions_max_bytes=20480")

        triage_blob = "\n".join(payload.get("triage", []))
        for needle, label in (
            ("customize starter AGENTS.md", "starter AGENTS.md triage"),
            ("merge existing CLAUDE.md into AGENTS.md (<= 40L)", "CLAUDE.md merge triage"),
            ("docs/", "docs/ shadow dir triage"),
            ("TODO.md", "TODO.md triage"),
            ("NOTES.md", "NOTES.md triage"),
            (".cursorrules", ".cursorrules triage"),
            (".github/copilot-instructions.md", "copilot-instructions triage"),
            ("bare skills/", "bare skills/ triage"),
            ("src/app.py", "missing module header triage"),
            ("hero banner", "missing README banner triage"),
            ("linked badge", "missing README badge triage"),
        ):
            if needle not in triage_blob:
                errors.append(f"aos adopt missed {label} (expected {needle!r})")

        next_blob = "\n".join(payload.get("next_steps", []))
        if "repo-knowledge-stack/SKILL.md" not in next_blob or "--run-invariants" not in next_blob or "[dead_code]" not in next_blob:
            errors.append(f"aos adopt missing actionable next_steps: {payload.get('next_steps')}")

        # 1b. Oversized existing AGENTS.md triggers trim triage without overwriting, and non-JSON CLI prints `next:`
        long_agents = "# Legacy\n" + "".join(f"- Line {i}\n" for i in range(55))
        (legacy / "AGENTS.md").write_text(long_agents, encoding="utf-8")
        r_leg_cli = run_cmd([aos, "adopt", str(legacy), "--tier", "2"], env=env)
        if r_leg_cli.returncode != 0:
            errors.append(f"aos adopt CLI failed on oversized AGENTS.md: {r_leg_cli.stderr.strip()}")
        else:
            if (legacy / "AGENTS.md").read_text(encoding="utf-8") != long_agents:
                errors.append("aos adopt overwrote existing oversized AGENTS.md")
            if "trim AGENTS.md" not in r_leg_cli.stderr:
                errors.append("aos adopt missed trim AGENTS.md triage for >40L AGENTS.md")
            if "next:" not in r_leg_cli.stdout:
                errors.append("aos adopt non-JSON CLI omitted `next:` hint")

        # 2. Clean minimal repo (only README.md + documented src/app.py) passes `aos doctor --run-invariants`
        minimal = base / "minimal-app"
        minimal.mkdir()
        run_cmd(["git", "init", "-q", "-b", "main", str(minimal)])
        min_readme = "# Minimal App\n\nSmall focused tool.\n"
        min_gitignore = "custom-build/\n*.log\n"
        (minimal / "README.md").write_text(min_readme, encoding="utf-8")
        (minimal / ".gitignore").write_text(min_gitignore, encoding="utf-8")
        (minimal / "src").mkdir()
        (minimal / "src/app.py").write_text(
            '"""Minimal app entry point.\n\nOwns: CLI execution.\nExcludes: storage.\n"""\n\n\ndef main() -> int:\n    return 0\n',
            encoding="utf-8",
        )
        r_min = run_cmd([aos, "adopt", str(minimal), "--tier", "2", "--json"], env=env)
        if r_min.returncode != 0:
            errors.append(f"aos adopt failed on minimal repo: {(r_min.stderr or r_min.stdout).strip()}")
        else:
            min_payload = json.loads(r_min.stdout)
            if (minimal / "README.md").read_text(encoding="utf-8") != min_readme:
                errors.append("aos adopt overwrote minimal repo README.md")
            if (minimal / ".gitignore").read_text(encoding="utf-8") != min_gitignore or ".gitignore" in min_payload.get("changes", []):
                errors.append("aos adopt overwrote or modified existing .gitignore")
            if (minimal / "CLAUDE.md").read_text(encoding="utf-8").strip() != "@AGENTS.md":
                errors.append("aos adopt did not scaffold '@AGENTS.md' CLAUDE.md on minimal repo")
            if "src/app.py" in "\n".join(min_payload.get("triage", [])):
                errors.append("aos adopt false-flagged documented src/app.py for missing module header")
            r_min_doc = run_cmd([aos, "doctor", str(minimal), "--run-invariants", "--json"], env=env)
            if r_min_doc.returncode != 0:
                errors.append(
                    f"minimal repo failed aos doctor --run-invariants after adopt: {(r_min_doc.stdout or r_min_doc.stderr).strip()[:300]}"
                )

        # 3. Repo missing README.md gets starter README.md + banner SVG and passes doctor --run-invariants
        noreadme = base / "noreadme-app"
        noreadme.mkdir()
        run_cmd(["git", "init", "-q", "-b", "main", str(noreadme)])
        (noreadme / "src").mkdir()
        (noreadme / "src/app.py").write_text(
            '"""No-README app entry.\n\nOwns: core logic.\n"""\n\nX = 1\n', encoding="utf-8"
        )
        r_nr = run_cmd([aos, "adopt", str(noreadme), "--tier", "2", "--json"], env=env)
        if r_nr.returncode != 0:
            errors.append(f"aos adopt failed on repo missing README.md: {(r_nr.stderr or r_nr.stdout).strip()}")
        else:
            if not (noreadme / "README.md").is_file() or not (noreadme / "assets/noreadme-app-banner.svg").is_file():
                errors.append("aos adopt Tier 2 did not scaffold starter README.md + banner SVG when README.md was missing")
            if run_cmd([aos, "doctor", str(noreadme), "--run-invariants", "--json"], env=env).returncode != 0:
                errors.append("repo missing README.md failed aos doctor --run-invariants after adopt")

        # 4. discover_fleet_repos: adopted foreign-owner repo is included; unadopted one reports honest skip reason
        sys.path.insert(0, str(root))
        from aoslib.doctor import discover_fleet_repos

        code_dir = base / "code"
        code_dir.mkdir()
        adopted_oss = code_dir / "adopted-oss"
        adopted_oss.mkdir()
        run_cmd(["git", "init", "-q", str(adopted_oss)])
        run_cmd(["git", "-C", str(adopted_oss), "remote", "add", "origin", "https://github.com/alice/adopted-oss.git"])
        (adopted_oss / ".agents").mkdir()
        (adopted_oss / ".agents/contract.toml").write_text("[repo]\ntier = 2\nmanaged = true\n", encoding="utf-8")

        unadopted_oss = code_dir / "unadopted-oss"
        unadopted_oss.mkdir()
        run_cmd(["git", "init", "-q", str(unadopted_oss)])
        run_cmd(["git", "-C", str(unadopted_oss), "remote", "add", "origin", "https://github.com/alice/unadopted-oss.git"])

        fake_aos = base / "fake-aos"
        fake_aos.mkdir()
        run_cmd(["git", "init", "-q", str(fake_aos)])
        run_cmd(["git", "-C", str(fake_aos), "remote", "add", "origin", "https://github.com/Bulkhead-Studio/agent-os.git"])

        managed, skipped = discover_fleet_repos(fake_aos, code_dir)
        if adopted_oss.resolve() not in [p.resolve() for p in managed]:
            errors.append("discover_fleet_repos skipped adopted foreign-owner repo")
        skip_map = {s["name"]: s["reason"] for s in skipped}
        if "unadopted-oss" not in skip_map or "not adopted" not in skip_map["unadopted-oss"] or "aos adopt" not in skip_map["unadopted-oss"]:
            errors.append(f"discover_fleet_repos unexpected skip reason for unadopted repo: {skip_map}")
        managed_all, _ = discover_fleet_repos(fake_aos, code_dir, include_external=True)
        if len(managed_all) != 2:
            errors.append(f"discover_fleet_repos --include-external expected 2 repos, got {len(managed_all)}")

        # 5. Live-synced mode="fork" repo: adopt must NOT scaffold standalone check-invariants.py or upstream DECISIONS triage
        fk = base / "fork-adopt"
        fk.mkdir()
        run_cmd(["git", "init", "-q", "-b", "main", str(fk)])
        run_cmd(["git", "-C", str(fk), "config", "user.email", "t@example.com"])
        run_cmd(["git", "-C", str(fk), "config", "user.name", "T"])
        (fk / "Makefile").write_text("lint:\n\t@echo Skipping.\n", encoding="utf-8")
        (fk / "README.md").write_text("# Upstream\n", encoding="utf-8")
        (fk / "DECISIONS.md").write_text("# Upstream decisions\n" + ("x" * 21000) + "\n", encoding="utf-8")
        run_cmd(["git", "-C", str(fk), "add", "-A"])
        run_cmd(["git", "-C", str(fk), "commit", "-q", "--no-verify", "-m", "upstream"])
        run_cmd(["git", "-C", str(fk), "branch", "upstream-base"])
        (fk / ".agents").mkdir()
        (fk / ".agents/contract.toml").write_text(
            '[repo]\ntier = 2\nmode = "fork"\nupstream_ref = "upstream-base"\nvisibility = "public"\n',
            encoding="utf-8",
        )
        r_fk_adopt = run_cmd([aos, "adopt", str(fk), "--json"], env=env)
        if r_fk_adopt.returncode != 0:
            errors.append(f"aos adopt on mode='fork' failed: {(r_fk_adopt.stderr or r_fk_adopt.stdout).strip()[:200]}")
        else:
            fk_payload = json.loads(r_fk_adopt.stdout)
            if (fk / ".agents/check-invariants.py").exists():
                errors.append("aos adopt scaffolded standalone .agents/check-invariants.py in mode='fork'")
            if any("DECISIONS-ARCHIVE.md" in t for t in fk_payload.get("triage", [])):
                errors.append("aos adopt emitted upstream DECISIONS.md archive triage in mode='fork'")
            r_fk_doc = run_cmd([aos, "doctor", str(fk), "--run-invariants", "--json"], env=env)
            if r_fk_doc.returncode != 0:
                errors.append(f"mode='fork' failed aos doctor --run-invariants after adopt: {(r_fk_doc.stdout or r_fk_doc.stderr).strip()[:240]}")

    if errors:
        return "fail", "; ".join(errors[:6])
    return "pass", "aos adopt verified (legacy non-destructive triage + minimal/no-README + fork doctor pass + fleet discovery)"


def selftest_swift_monorepo(root: Path) -> tuple[str, str]:
    aos = str(root / "bin/aos")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "apple-monorepo-demo"
        r_new = run_cmd([aos, "new", str(repo), "--tier", "2", "--visibility", "public", "--json"])
        if r_new.returncode != 0:
            return "fail", f"aos new failed: {(r_new.stderr or r_new.stdout).strip()}"

        # Build a clean Swift monorepo layout: packages/, apps/, tools/, infra/, Config/Base.xcconfig
        (repo / "Config").mkdir()
        base_xcconfig = repo / "Config/Base.xcconfig"
        base_xcconfig.write_text(
            '// Shared build defaults\nSWIFT_VERSION = 6.0\nAPP_BUNDLE_ID_PREFIX = com.example.dev\n#include? "LocalSigning.xcconfig"\n',
            encoding="utf-8",
        )
        (repo / "packages/SharedCore/Sources/SharedCore").mkdir(parents=True)
        (repo / "packages/SharedCore/Package.swift").write_text(
            '// swift-tools-version: 6.0\nimport PackageDescription\nlet package = Package(name: "SharedCore")\n',
            encoding="utf-8",
        )
        (repo / "apps/demoapp/Sources").mkdir(parents=True)
        app_yml = repo / "apps/demoapp/project.yml"
        app_yml.write_text(
            "name: DemoApp\nconfigFiles:\n  Debug: ../../Config/Base.xcconfig\n  Release: ../../Config/Base.xcconfig\n",
            encoding="utf-8",
        )
        app_swift = repo / "apps/demoapp/Sources/DemoApp.swift"
        app_swift.write_text(
            "// DemoApp — entry point.\n// INVARIANT: Zero network calls.\nimport SwiftUI\nstruct DemoApp {}\n",
            encoding="utf-8",
        )
        (repo / "infra/deploy").mkdir(parents=True)
        (repo / "infra/deploy/deploy-wifi.sh").write_text("#!/usr/bin/env bash\nset -euo pipefail\n", encoding="utf-8")

        def run_doc() -> tuple[int, dict[str, Any]]:
            r = run_cmd([aos, "doctor", str(repo), "--json"])
            return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}

        # 1. Clean monorepo: detects swift-apple and passes all checks including code-module-headers & probe:swift-apple
        rc, payload = run_doc()
        if rc != 0:
            errors.append(f"clean swift monorepo failed aos doctor: {payload}")
        else:
            r0 = payload["repos"][0]
            if "swift-apple" not in r0.get("ecosystems", []):
                errors.append(f"swift-apple not detected in monorepo: {r0.get('ecosystems')}")
            chk_map = {c["id"]: c for c in r0.get("checks", [])}
            if "1 entry module header(s)" not in chk_map.get("code-module-headers", {}).get("detail", ""):
                errors.append(f"monorepo Swift app entry not checked: {chk_map.get('code-module-headers')}")

        # 2. Negative control A: mandatory `#include "LocalSigning.xcconfig"` without `?`
        base_xcconfig.write_text('#include "LocalSigning.xcconfig"\nSWIFT_VERSION = 6.0\n', encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed mandatory #include LocalSigning.xcconfig")

        # 2b. Negative control A2: LocalSigning.xcconfig included BEFORE default BUNDLE_ID_PREFIX
        base_xcconfig.write_text(
            '#include? "LocalSigning.xcconfig"\nAPP_BUNDLE_ID_PREFIX = com.example.dev\n',
            encoding="utf-8",
        )
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed LocalSigning.xcconfig included before default BUNDLE_ID_PREFIX")

        base_xcconfig.write_text(
            '// Shared build defaults\nSWIFT_VERSION = 6.0\nAPP_BUNDLE_ID_PREFIX = com.example.dev\n#include? "LocalSigning.xcconfig"\n',
            encoding="utf-8",
        )

        # 3. Negative control B: hardcoded YAML `DEVELOPMENT_TEAM:` in project.yml
        app_yml.write_text(
            "name: DemoApp\nconfigFiles:\n  Debug: ../../Config/Base.xcconfig\nsettings:\n  base:\n"
            "    DEVELOPMENT_" + "TEAM: AB12" + "CD34EF\n",
            encoding="utf-8",
        )
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed hardcoded YAML DEVELOPMENT_TEAM in project.yml")

        # 4. Negative control C: monorepo app project.yml missing Base.xcconfig
        app_yml.write_text("name: DemoApp\nsettings:\n  base:\n    SWIFT_VERSION: 6.0\n", encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed app project.yml omitting Base.xcconfig")
        app_yml.write_text(
            "name: DemoApp\nconfigFiles:\n  Debug: ../../Config/Base.xcconfig\n  Release: ../../Config/Base.xcconfig\n",
            encoding="utf-8",
        )

        # 5. Negative control D: LocalSigning.xcconfig removed from .gitignore
        gi = repo / ".gitignore"
        orig_gi = gi.read_text(encoding="utf-8")
        gi.write_text(orig_gi.replace("LocalSigning.xcconfig\n", ""), encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("probe:swift-apple missed unignored Config/LocalSigning.xcconfig")
        gi.write_text(orig_gi, encoding="utf-8")

        # 6. Negative control E: monorepo app entry missing module doc-header
        app_swift.write_text("import SwiftUI\nstruct DemoApp {}\n", encoding="utf-8")
        if run_doc()[0] == 0:
            errors.append("code-module-headers missed undocumented apps/demoapp/Sources/DemoApp.swift")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "swift monorepo verified (ecosystem detection + Base.xcconfig + 6 negative controls)"


def selftest_sync_isolated_home(root: Path) -> tuple[str, str]:
    errors: list[str] = []
    # 0. Fresh host with no ~/.codex, ~/.gemini, ~/.claude: sync --apply prints no-harness hint & passes --check
    with tempfile.TemporaryDirectory() as fresh_td:
        fresh_h = Path(fresh_td).resolve()
        fresh_agents = fresh_h / ".agents"
        _copy_isolated_agents(root, fresh_agents)
        fresh_env = os.environ.copy()
        fresh_env["HOME"] = str(fresh_h)
        fresh_env["XDG_CONFIG_HOME"] = str(fresh_h / ".config")
        fresh_env["XDG_DATA_HOME"] = str(fresh_h / ".local/share")
        fresh_env["XDG_STATE_HOME"] = str(fresh_h / ".local/state")
        fresh_env.pop("GIT_CONFIG_GLOBAL", None)
        fresh_env.pop("CODEX_HOME", None)
        fresh_env["AGENT_OS_SKIP_SELF_TEST"] = "1"
        r_fresh = run_cmd([str(fresh_agents / "sync.sh"), "--apply"], env=fresh_env)
        if r_fresh.returncode != 0:
            errors.append(f"fresh-host sync --apply failed: {(r_fresh.stderr or r_fresh.stdout).strip()}")
        else:
            if "no harness config dirs detected yet" not in r_fresh.stdout:
                errors.append(f"fresh-host sync --apply missing no-harness summary: {r_fresh.stdout.strip()}")
            if run_cmd([str(fresh_agents / "sync.sh"), "--check", "--home-only"], env=fresh_env).returncode != 0:
                errors.append("fresh-host sync --check --home-only failed with 0 harnesses")
        if (fresh_h / ".codex").exists():
            errors.append("fresh-host sync --apply unexpectedly created ~/.codex (check_codex_execpolicy leaked CODEX_HOME)")

    # 0b. Single-harness host (ONLY ~/.claude with pre-existing CLAUDE.md): backs up, prints migration + summary, passes --check
    with tempfile.TemporaryDirectory() as claude_td:
        ch = Path(claude_td).resolve()
        c_agents = ch / ".agents"
        _copy_isolated_agents(root, c_agents)
        (ch / ".claude").mkdir()
        (ch / ".claude/CLAUDE.md").write_text("# Personal Claude rule\n", encoding="utf-8")
        c_env = os.environ.copy()
        c_env["HOME"] = str(ch)
        c_env["XDG_CONFIG_HOME"] = str(ch / ".config")
        c_env["XDG_DATA_HOME"] = str(ch / ".local/share")
        c_env["XDG_STATE_HOME"] = str(ch / ".local/state")
        c_env.pop("GIT_CONFIG_GLOBAL", None)
        c_env.pop("CODEX_HOME", None)
        c_env["AGENT_OS_SKIP_SELF_TEST"] = "1"
        r_cl = run_cmd([str(c_agents / "sync.sh"), "--apply"], env=c_env)
        if r_cl.returncode != 0:
            errors.append(f"claude-only sync --apply failed: {(r_cl.stderr or r_cl.stdout).strip()}")
        else:
            if "sync.sh: wired harnesses: claude" not in r_cl.stdout:
                errors.append(f"claude-only sync --apply unexpected harness summary: {r_cl.stdout.strip()}")
            if "migrate any personal rules from " not in r_cl.stdout or "local/AGENTS.local.md" not in r_cl.stdout:
                errors.append(f"claude-only sync --apply missing backup migration hint: {r_cl.stdout.strip()}")
            c_backups = list(ch.glob(".agents-backup-*"))
            if not c_backups or not (c_backups[0] / ".claude/CLAUDE.md").is_file():
                errors.append("claude-only sync --apply did not back up ~/.claude/CLAUDE.md")
            if run_cmd([str(c_agents / "sync.sh"), "--check", "--home-only"], env=c_env).returncode != 0:
                errors.append("claude-only sync --check --home-only failed")
            if (ch / ".codex").exists() or (ch / ".gemini").exists():
                errors.append("claude-only sync --apply unexpectedly created ~/.codex or ~/.gemini")

    with tempfile.TemporaryDirectory() as fake_home:
        fh = Path(fake_home).resolve()
        # A disposable checkout, commit baseline so git status can verify clean overlay exclusion
        home_agents = fh / ".agents"
        _copy_isolated_agents(root, home_agents)
        for hook in ("pre-commit", "pre-push"):
            (home_agents / ".git/hooks" / hook).unlink(missing_ok=True)
        sync = str(home_agents / "sync.sh")
        (fh / ".codex").mkdir()
        (fh / ".codex/AGENTS.md").write_text("old custom rules\n", encoding="utf-8")
        (fh / ".gemini/config").mkdir(parents=True)
        (fh / ".claude").mkdir()
        claude_settings = fh / ".claude/settings.json"
        other_hook = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other-tool"}]}
        claude_settings.write_text(json.dumps({"theme": "auto", "hooks": {"PreToolUse": [other_hook]}}), encoding="utf-8")

        agy_root = fh / ".t3/userdata/providers/antigravity"
        (agy_root / "prof1/config").mkdir(parents=True)

        # T3 Code >=0.1.17 profile using config/skills.json + a stale redundant config/skills symlink
        prof_json = agy_root / "prof-skills-json"
        (prof_json / "config").mkdir(parents=True)
        valid_skills_json = json.dumps({"entries": [{"path": str(fh / ".gemini/config/skills")}]})
        (prof_json / "config/skills.json").write_text(valid_skills_json + "\n", encoding="utf-8")
        (prof_json / "config/skills").symlink_to(fh / ".gemini/config/skills")

        # Clean profile opted out via .no-hooks (even if a stale hooks.json symlink existed)
        clean_prof = agy_root / "prof-clean"
        (clean_prof / "config").mkdir(parents=True)
        (clean_prof / ".no-hooks").write_text("", encoding="utf-8")
        (clean_prof / "config/mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
        (clean_prof / "config/hooks.json").symlink_to(fh / ".gemini/config/hooks.json")

        # Clean profile auto-detected via settings.json textGenerationModelSelection
        auto_digest = hashlib.sha256(b"antigravity-titles").hexdigest()
        auto_prof = agy_root / auto_digest
        (auto_prof / "config").mkdir(parents=True)
        (auto_prof / "config/mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
        (fh / ".t3/userdata/settings.json").write_text(
            json.dumps({"textGenerationModelSelection": {"instanceId": "antigravity-titles", "model": "default"}}),
            encoding="utf-8",
        )

        env = os.environ.copy()
        env["HOME"] = str(fh)
        env["XDG_CONFIG_HOME"] = str(fh / ".config")
        env["XDG_DATA_HOME"] = str(fh / ".local/share")
        env["XDG_STATE_HOME"] = str(fh / ".local/state")
        env.pop("GIT_CONFIG_GLOBAL", None)
        env["AGENT_OS_SKIP_SELF_TEST"] = "1"
        # Links all point at ~/.agents, so applying from any other checkout must change nothing
        if run_cmd([str(root / "sync.sh"), "--apply"], env=env).returncode == 0 or (fh / ".codex/hooks.json").is_symlink():
            errors.append("sync --apply linked harnesses although ~/.agents is a different checkout")

        # Codex skips untrusted hooks, so trust the guard the way a user would (no-op without Codex)
        (fh / ".codex/hooks.json").symlink_to(home_agents / "hooks/codex-hooks.json")
        sys.path.insert(0, str(root))
        from aoslib.probes import codex_guard_hook

        guard = codex_guard_hook(fh)
        codex_config = fh / ".codex/config.toml"
        if guard is not None:
            if guard.get("trustStatus") != "untrusted":
                errors.append(f"expected Codex to report a new hook as untrusted, got {guard.get('trustStatus')}")
            codex_config.write_text(
                f"[hooks.state.{json.dumps(guard.get('key', ''))}]\ntrusted_hash = {json.dumps(guard.get('currentHash', ''))}\n",
                encoding="utf-8",
            )

        # A host-local skill whose disk is unplugged keeps its links
        (home_agents / "skills/unplugged-skill").unlink(missing_ok=True)
        (home_agents / "skills/unplugged-skill").symlink_to("/nonexistent/unplugged-skill")
        (home_agents / ".git/info").mkdir(parents=True, exist_ok=True)
        (home_agents / ".git/info/exclude").write_text("/skills/unplugged-skill\n", encoding="utf-8")

        # Harness directories keep their own skills; dead shared links are pruned
        for harness in (".claude/skills", ".gemini/config/skills"):
            (fh / harness / "own").mkdir(parents=True)
            (fh / harness / "own/SKILL.md").write_text("x", encoding="utf-8")
            (fh / harness / "removed").symlink_to(home_agents / "skills/removed")
            (fh / harness / "unplugged-skill").symlink_to(home_agents / "skills/unplugged-skill")
            (fh / harness / "foreign").symlink_to("/nonexistent/foreign")

        r_apply = run_cmd([sync, "--apply"], env=env)
        if r_apply.returncode != 0:
            errors.append(f"sync --apply failed in fake HOME: {(r_apply.stderr or r_apply.stdout).strip()}")
        else:
            if "sync.sh: wired harnesses: codex, agy, t3-agy, claude" not in r_apply.stdout:
                errors.append(f"multi-harness sync --apply missing expected wired summary: {r_apply.stdout.strip()}")
            if "migrate any personal rules from " not in r_apply.stdout:
                errors.append("multi-harness sync --apply missing backup migration hint")
            backups = list(fh.glob(".agents-backup-*"))
            if not backups or not (backups[0] / ".codex/AGENTS.md").is_file():
                errors.append("sync --apply did not back up replaced real file")
            # Plain OSS mode: harnesses resolve directly to AGENTS.md, no .generated/AGENTS.effective.md
            if (home_agents / ".generated/AGENTS.effective.md").exists():
                errors.append("plain OSS mode unexpectedly created .generated/AGENTS.effective.md")
            for link in (
                fh / ".codex/AGENTS.md",
                fh / ".gemini/config/AGENTS.md",
                fh / ".gemini/GEMINI.md",
                fh / ".claude/CLAUDE.md",
            ):
                if link.resolve() != (home_agents / "AGENTS.md").resolve():
                    errors.append(f"plain OSS mode: {link} -> {link.resolve()} (expected AGENTS.md)")
            for harness in (".claude/skills", ".gemini/config/skills"):
                skills = fh / harness
                if not (skills / "own/SKILL.md").is_file():
                    errors.append(f"sync --apply dropped a skill owned by {harness}")
                for kept in ("unplugged-skill", "foreign"):
                    if not (skills / kept).is_symlink():
                        errors.append(f"sync --apply pruned the {kept} link in {harness}")
                if (skills / "removed").is_symlink():
                    errors.append(f"sync --apply kept a dead shared link in {harness}")
                if (skills / "never-repeat").readlink() != fh / ".agents/skills/never-repeat":
                    errors.append(f"sync --apply did not link shared skills into {harness}")
                (skills / "never-repeat").unlink()
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append(f"sync --check missed an unlinked skill in {harness}")
                (skills / "never-repeat").symlink_to(fh / ".agents/skills/never-repeat")
            if not (home_agents / ".git/hooks/pre-commit").is_file():
                errors.append("sync --apply left its own checkout without git hooks")
            # Verify git init.templateDir equips fresh repos with pre-commit + pre-push hooks
            fresh_repo = fh / "fresh-git-repo"
            fresh_repo.mkdir()
            run_cmd(["git", "init", "-q", str(fresh_repo)], env=env)
            for hname in ("pre-commit", "pre-push"):
                if not (fresh_repo / ".git/hooks" / hname).is_file():
                    errors.append(f"git init.templateDir did not install {hname} in fresh repo")
            if (clean_prof / "config/hooks.json").exists() or (clean_prof / "config/hooks.json").is_symlink():
                errors.append("sync --apply left or linked hooks.json in .no-hooks profile")
            if (auto_prof / "config/hooks.json").exists() or (auto_prof / "config/hooks.json").is_symlink():
                errors.append("sync --apply linked hooks.json in textGenerationModelSelection profile")
            # Positive case B: legacy T3 profile without config/skills.json gets config/skills symlink
            legacy_skills = agy_root / "prof1/config/skills"
            if not legacy_skills.is_symlink() or legacy_skills.resolve() != (fh / ".gemini/config/skills").resolve():
                errors.append("sync --apply did not link config/skills for legacy T3 AGY profile")
            # Positive case A: T3 >=0.1.17 profile with config/skills.json drops redundant symlink & does not recreate it
            if (prof_json / "config/skills").exists() or (prof_json / "config/skills").is_symlink():
                errors.append("sync --apply did not remove redundant config/skills symlink alongside config/skills.json")
            if run_cmd([sync, "--check", "--home-only"], env=env).returncode != 0:
                errors.append("sync --check --home-only failed with valid T3 config/skills.json and legacy profile")
            # Duplicate-drift negative control: redundant config/skills symlink alongside valid config/skills.json fails --check
            (prof_json / "config/skills").symlink_to(fh / ".gemini/config/skills")
            if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                errors.append("sync --check missed redundant config/skills symlink alongside config/skills.json")
            if run_cmd([sync, "--apply", "--home-only"], env=env).returncode != 0 or (prof_json / "config/skills").is_symlink():
                errors.append("sync --apply did not clean redundant config/skills symlink on re-apply")
            # Negative case C: broken/unrelated/disabled config/skills.json without config/skills fails --check
            for label, bad_json in (
                ("malformed", "{not-json"),
                ("unrelated", json.dumps({"entries": [{"path": str(fh / "other-skills")}]})),
                ("disabled", json.dumps({"entries": [{"path": str(fh / ".gemini/config/skills"), "enabled": False}]})),
            ):
                (prof_json / "config/skills.json").write_text(bad_json, encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append(f"sync --check accepted {label} T3 config/skills.json without config/skills")
            (prof_json / "config/skills.json").write_text(valid_skills_json + "\n", encoding="utf-8")
            r_check = run_cmd([sync, "--check"], env=env)
            if r_check.returncode != 0:
                errors.append(f"sync --check failed in fake HOME: {(r_check.stderr or r_check.stdout).strip()}")

            if guard is not None:
                trusted = codex_config.read_text(encoding="utf-8")
                codex_config.write_text("", encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append("sync --check passed although Codex ignores the untrusted guard")
                codex_config.write_text(trusted, encoding="utf-8")

            # Claude: merge keeps foreign settings, is idempotent, and drift or bad JSON fails --check
            wire = [sys.executable, str(root / "scripts/wire-claude.py")]
            wired_text = claude_settings.read_text(encoding="utf-8")
            wired = json.loads(wired_text)
            if wired.get("theme") != "auto" or other_hook not in wired["hooks"]["PreToolUse"]:
                errors.append("wire-claude dropped unrelated Claude settings")
            run_cmd([*wire, "--apply"], env=env)
            if claude_settings.read_text(encoding="utf-8") != wired_text:
                errors.append("wire-claude --apply is not idempotent")
            for label, bad in (
                ("missing guard", json.dumps({**wired, "hooks": {"PreToolUse": [other_hook]}})),
                ("stale guard", json.dumps({**wired, "hooks": {"PreToolUse": [
                    *wired["hooks"]["PreToolUse"],
                    {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /old/guard-command.py"}]},
                ]}})),
                ("missing attribution", json.dumps({k: v for k, v in wired.items() if k != "attribution"})),
                ("malformed JSON", "{"),
            ):
                claude_settings.write_text(bad, encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append(f"sync --check missed Claude settings with {label}")
            if run_cmd([*wire, "--apply"], env=env).returncode == 0 or claude_settings.read_text(encoding="utf-8") != "{":
                errors.append("wire-claude overwrote malformed settings.json")
            reordered = {**wired, "hooks": {"PreToolUse": [*wired["hooks"]["PreToolUse"], {"matcher": "Edit", "hooks": []}]}}
            claude_settings.write_text(json.dumps(reordered), encoding="utf-8")
            if run_cmd([*wire, "--check"], env=env).returncode != 0:
                errors.append("wire-claude --check rejects hooks added after the guard")
            claude_settings.write_text(wired_text, encoding="utf-8")

            # Negative control 1: hooks.json planted in clean profile must fail --check
            (clean_prof / "config/hooks.json").symlink_to(fh / ".gemini/config/hooks.json")
            r_neg_hooks = run_cmd([sync, "--check", "--home-only"], env=env)
            if r_neg_hooks.returncode == 0:
                errors.append("sync --check missed hooks.json violation in clean profile")
            (clean_prof / "config/hooks.json").unlink()

            # Negative control 2: non-empty mcp_config.json in clean profile must fail --check
            (clean_prof / "config/mcp_config.json").write_text('{"mcpServers": {"demo": {}}}\n', encoding="utf-8")
            r_neg_mcp = run_cmd([sync, "--check", "--home-only"], env=env)
            if r_neg_mcp.returncode == 0:
                errors.append("sync --check missed non-empty mcp_config.json violation in clean profile")
            (clean_prof / "config/mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
            # Older layouts link the whole directory: replace the link, never write through it
            old = fh / "old-checkout/skills"
            (old / "never-repeat").mkdir(parents=True)
            (old / "never-repeat/SKILL.md").write_text("old", encoding="utf-8")
            for harness, linked_to in ((".claude/skills", old), (".gemini/config/skills", home_agents / "skills")):
                shutil.rmtree(fh / harness)
                (fh / harness).symlink_to(linked_to)
            r_again = run_cmd([sync, "--apply", "--home-only"], env=env)
            if r_again.returncode != 0:
                errors.append(f"sync --apply failed on a whole-directory link: {(r_again.stderr or r_again.stdout).strip()}")
            for source in (old, home_agents / "skills"):
                if (source / "never-repeat").is_symlink() or not (source / "never-repeat/SKILL.md").is_file():
                    errors.append(f"sync --apply wrote through a directory link into {source}")

            # Local private overlay mode: local/AGENTS.local.md + local/skills/* (directory AND symlinked local)
            local_dir = home_agents / "local"
            (local_dir / "skills/priv-ops").mkdir(parents=True)
            (local_dir / "AGENTS.local.md").write_text("## Local Rules\n- Private rule one.\n", encoding="utf-8")
            (local_dir / "skills/priv-ops/SKILL.md").write_text(
                "---\nname: priv-ops\ndescription: Private local ops skill.\n---\n# Priv Ops\n",
                encoding="utf-8",
            )
            # Trigger a real-file backup while local/AGENTS.local.md already exists -> no redundant migration hint
            (fh / ".claude/CLAUDE.md").unlink()
            (fh / ".claude/CLAUDE.md").write_text("replaced real file\n", encoding="utf-8")
            r_ov = run_cmd([sync, "--apply"], env=env)
            if r_ov.returncode != 0:
                errors.append(f"sync --apply failed in local/ overlay mode: {(r_ov.stderr or r_ov.stdout).strip()}")
            else:
                if "backing up replaced files to " not in r_ov.stdout or "migrate any personal rules from " in r_ov.stdout:
                    errors.append("local/ overlay backup emitted redundant migration hint or skipped backup")
                eff = home_agents / ".generated/AGENTS.effective.md"
                if not eff.is_file() or "Private rule one." not in eff.read_text(encoding="utf-8"):
                    errors.append("local/ overlay mode did not generate .generated/AGENTS.effective.md")
                for link in (
                    fh / ".codex/AGENTS.md",
                    fh / ".gemini/config/AGENTS.md",
                    fh / ".gemini/GEMINI.md",
                    agy_root / "prof1/GEMINI.md",
                    agy_root / "prof1/config/AGENTS.md",
                    fh / ".claude/CLAUDE.md",
                ):
                    if link.resolve() != eff.resolve():
                        errors.append(f"local/ overlay: {link} -> {link.resolve()} (expected {eff.resolve()})")
                for target_link in (
                    home_agents / "skills/priv-ops",
                    fh / ".gemini/config/skills/priv-ops",
                    fh / ".claude/skills/priv-ops",
                ):
                    if not target_link.is_symlink() or target_link.resolve() != (local_dir / "skills/priv-ops").resolve():
                        errors.append(f"local/ overlay did not link local skill at {target_link}")
                if os.readlink(home_agents / "skills/priv-ops") != "../local/skills/priv-ops":
                    errors.append(f"Codex local skill link should be relative, got {os.readlink(home_agents / 'skills/priv-ops')}")
                # Regression: t3-project-icon selftest must never mutate caller's live skills/ symlinks
                r_t3_iso = run_cmd(
                    [sys.executable, str(home_agents / "scripts/check-invariants.py"), "--root", str(home_agents), "--self-test", "--scope", "self-test:t3-project-icon"],
                    env=env,
                )
                if r_t3_iso.returncode != 0 or os.readlink(home_agents / "skills/priv-ops") != "../local/skills/priv-ops":
                    errors.append("self-test:t3-project-icon failed or mutated live local skill symlinks")
                git_st = run_cmd(["git", "-C", str(home_agents), "status", "--porcelain"], env=env).stdout.strip()
                if git_st:
                    errors.append(f"local/ overlay dirtied git status: {git_st}")
                # Stale AGENTS.effective.md must fail --check
                (local_dir / "AGENTS.local.md").write_text("## Local Rules\n- Updated rule.\n", encoding="utf-8")
                if run_cmd([sync, "--check", "--home-only"], env=env).returncode == 0:
                    errors.append("sync --check missed stale .generated/AGENTS.effective.md")
                run_cmd([sync, "--apply", "--home-only"], env=env)
                # Removing local/ cleans dead links, removes .generated/AGENTS.effective.md, reverts to AGENTS.md
                shutil.rmtree(local_dir)
                r_revert = run_cmd([sync, "--apply"], env=env)
                if r_revert.returncode != 0:
                    errors.append(f"sync --apply failed after removing local/: {(r_revert.stderr or r_revert.stdout).strip()}")
                if eff.exists() or (home_agents / "skills/priv-ops").is_symlink() or (fh / ".claude/skills/priv-ops").is_symlink():
                    errors.append("sync --apply left stale local overlay files/links after local/ removal")
                if (fh / ".codex/AGENTS.md").resolve() != (home_agents / "AGENTS.md").resolve():
                    errors.append("sync --apply did not revert Codex AGENTS.md after local/ removal")
                # Symlinked `local -> external_private_overlay` must stay git-clean and pass --apply/--check
                ext_local = fh / "private-ops-repo/agent-os-local"
                (ext_local / "skills/ext-skill").mkdir(parents=True)
                (ext_local / "AGENTS.local.md").write_text("## External Overlay\n- Linked cleanly.\n", encoding="utf-8")
                (ext_local / "skills/ext-skill/SKILL.md").write_text(
                    "---\nname: ext-skill\ndescription: External linked local skill.\n---\n# Ext\n",
                    encoding="utf-8",
                )
                local_dir.symlink_to(ext_local)
                r_sym = run_cmd([sync, "--apply"], env=env)
                if r_sym.returncode != 0:
                    errors.append(f"sync --apply failed with symlinked local/: {(r_sym.stderr or r_sym.stdout).strip()}")
                git_st_sym = run_cmd(["git", "-C", str(home_agents), "status", "--porcelain"], env=env).stdout.strip()
                if git_st_sym:
                    errors.append(f"symlinked local/ dirtied git status: {git_st_sym}")
    if errors:
        return "fail", "; ".join(errors)
    return "pass", "sync.sh --apply/--check + backup/migration hints + 0/1/all harnesses + local/ overlay verified in isolated HOME"


def selftest_t3_project_icon(root: Path) -> tuple[str, str]:
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        fh = Path(td).resolve()
        home_agents = fh / ".agents"
        _copy_isolated_agents(root, home_agents)
        aos = str(home_agents / "bin/aos")
        sync = str(home_agents / "sync.sh")
        env = os.environ.copy()
        env["HOME"] = str(fh)
        env["XDG_CONFIG_HOME"] = str(fh / ".config")
        env["XDG_DATA_HOME"] = str(fh / ".local/share")
        env["XDG_STATE_HOME"] = str(fh / ".local/state")
        env.pop("AOS_T3_STATE_DB", None)
        env.pop("GIT_CONFIG_GLOBAL", None)
        env.pop("CODEX_HOME", None)
        env["AGENT_OS_SKIP_SELF_TEST"] = "1"

        # Bootstrap isolated fake HOME checkout so sync.sh --apply never mutates live root
        r_apply = run_cmd([sync, "--apply"], env=env)
        if r_apply.returncode != 0:
            return "fail", f"sync --apply failed in fake HOME: {(r_apply.stderr or r_apply.stdout).strip()}"

        demo = fh / "demo-t3"
        if run_cmd([aos, "new", str(demo), "--tier", "1", "--visibility", "private"], env=env).returncode != 0:
            return "fail", "aos new failed in t3-project-icon selftest"

        # 1. Dormant when T3 statev2.sqlite does not exist
        r_dormant = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_dormant.returncode != 0:
            errors.append(f"aos doctor failed without T3 DB: {(r_dormant.stdout or r_dormant.stderr).strip()[:200]}")
        else:
            cids = [c["id"] for c in json.loads(r_dormant.stdout)["repos"][0]["checks"]]
            if "t3-project-icon" in cids:
                errors.append("t3-project-icon activated even without T3 statev2.sqlite")

        # 2. Plant local T3 statev2.sqlite with active iconless project + deleted/archived controls
        db_path = fh / ".t3/userdata/statev2.sqlite"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        tracked_repo = fh / "tracked-repo"
        run_cmd([aos, "new", str(tracked_repo), "--tier", "1", "--visibility", "private"], env=env)

        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """CREATE TABLE projection_projects (
                project_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                workspace_root TEXT NOT NULL,
                scripts_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT '2026-12-09T00:00:00Z',
                updated_at TEXT NOT NULL DEFAULT '2026-12-09T00:00:00Z',
                deleted_at TEXT,
                favicon_path TEXT,
                project_icon_json TEXT,
                archived_at TEXT,
                tracked_folders_json TEXT NOT NULL DEFAULT '[]'
            )"""
        )
        conn.executemany(
            "INSERT INTO projection_projects (project_id, title, workspace_root, deleted_at, favicon_path, project_icon_json, archived_at, tracked_folders_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("p-demo", "demo-t3", str(demo), None, None, None, None, json.dumps([{"path": str(tracked_repo), "name": "tracked"}])),
                ("p-del", "deleted-proj", str(fh / "del"), "2026-12-01T00:00:00Z", None, None, None, "[]"),
                ("p-arch", "archived-proj", str(fh / "arch"), None, None, None, "2026-12-01T00:00:00Z", "[]"),
            ],
        )
        conn.commit()

        # Negative control A: aos doctor fails on workspace_root and names t3_project_update
        r_miss = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_miss.returncode == 0:
            errors.append("aos doctor missed T3 project with NULL icon")
        else:
            chks = {c["id"]: c for c in json.loads(r_miss.stdout)["repos"][0]["checks"]}
            if chks.get("t3-project-icon", {}).get("status") != "fail" or "t3_project_update" not in chks.get("t3-project-icon", {}).get("detail", ""):
                errors.append(f"t3-project-icon missing remediation detail: {chks.get('t3-project-icon')}")

        # Negative control B: aos doctor catches tracked_folders_json repo of iconless project
        r_trk = run_cmd([aos, "doctor", str(tracked_repo), "--json"], env=env)
        if r_trk.returncode == 0:
            errors.append("aos doctor missed iconless T3 project matched via tracked_folders_json")

        # Negative control C: sync.sh --check fails globally and names t3_project_update
        r_sync_miss = run_cmd([sync, "--check"], env=env)
        if r_sync_miss.returncode == 0 or "t3_project_update" not in (r_sync_miss.stderr + r_sync_miss.stdout):
            errors.append("sync.sh --check missed active T3 project without icon")

        # Negative control D: dangling favicon_path without project_icon_json must still fail
        conn.execute("UPDATE projection_projects SET favicon_path = ? WHERE project_id = 'p-demo'", ("assets/nope.svg",))
        conn.commit()
        if run_cmd([aos, "doctor", str(demo), "--json"], env=env).returncode == 0:
            errors.append("aos doctor accepted nonexistent favicon_path")

        # Negative control E: emoji projectIcon must FAIL when a native repo icon exists, naming that SVG + projectIcon=None
        native_svg = demo / "packages/web/public/favicon.svg"
        native_svg.parent.mkdir(parents=True, exist_ok=True)
        native_svg.write_text("<svg/>\n", encoding="utf-8")
        conn.execute(
            "UPDATE projection_projects SET favicon_path = NULL, project_icon_json = ? WHERE project_id = 'p-demo'",
            (json.dumps({"kind": "emoji", "emoji": "🌳"}),),
        )
        conn.commit()
        r_emoji_native = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_emoji_native.returncode == 0:
            errors.append("aos doctor accepted emoji projectIcon despite native favicon.svg in repo")
        else:
            det = {c["id"]: c for c in json.loads(r_emoji_native.stdout)["repos"][0]["checks"]}.get("t3-project-icon", {}).get("detail", "")
            if "favicon.svg" not in det or "projectIcon=None" not in det:
                errors.append(f"emoji-over-native remediation missing svg path or projectIcon=None: {det}")

        # Negative control F: setting BOTH favicon_path and project_icon_json must FAIL (T3 shadows faviconPath with projectIcon)
        conn.execute(
            "UPDATE projection_projects SET favicon_path = ?, project_icon_json = ? WHERE project_id = 'p-demo'",
            (str(native_svg), json.dumps({"kind": "emoji", "emoji": "🌳"})),
        )
        conn.commit()
        r_shadow = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_shadow.returncode == 0:
            errors.append("aos doctor accepted shadowed favicon_path + project_icon_json pair")
        else:
            det = {c["id"]: c for c in json.loads(r_shadow.stdout)["repos"][0]["checks"]}.get("t3-project-icon", {}).get("detail", "")
            if "projectIcon=None" not in det:
                errors.append(f"shadowed favicon remediation missing projectIcon=None: {det}")

        # Positive control A: existing favicon_path with project_icon_json=NULL passes both doctor and sync.sh --check
        conn.execute(
            "UPDATE projection_projects SET favicon_path = ?, project_icon_json = NULL WHERE project_id = 'p-demo'",
            (str(native_svg),),
        )
        conn.commit()
        if run_cmd([aos, "doctor", str(demo), "--json"], env=env).returncode != 0:
            errors.append("aos doctor rejected valid existing favicon_path")
        r_sync_fav = run_cmd([sync, "--check"], env=env)
        if r_sync_fav.returncode != 0:
            errors.append(f"sync.sh --check failed with valid favicon + deleted/archived rows: {(r_sync_fav.stderr or r_sync_fav.stdout).strip()}")

        # Positive control B: valid emoji projectIcon passes ONLY when no native icon exists in the workspace
        native_svg.unlink()
        conn.execute(
            "UPDATE projection_projects SET favicon_path = NULL, project_icon_json = ? WHERE project_id = 'p-demo'",
            (json.dumps({"kind": "emoji", "emoji": "🤖"}),),
        )
        conn.commit()
        conn.close()
        r_ok = run_cmd([aos, "doctor", str(demo), "--json"], env=env)
        if r_ok.returncode != 0:
            errors.append(f"aos doctor rejected valid emoji projectIcon without native icon: {(r_ok.stdout or r_ok.stderr).strip()[:200]}")
        if run_cmd([sync, "--check"], env=env).returncode != 0:
            errors.append("sync.sh --check rejected valid emoji projectIcon without native icon")

    if errors:
        return "fail", "; ".join(errors)
    return "pass", "t3-project-icon verified (dormant w/o T3, NULL/tracked/bad-favicon/emoji-over-native/shadowed fail, native favicon+iconless emoji pass)"


def selftest_cloud_offload(root: Path) -> tuple[str, str]:
    guard = str(root / "hooks/guard-command.py")
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        allowed_repo = base / "allowed-repo"
        private_repo = base / "private-repo"
        plain_dir = base / "not-a-git-repo"
        wt_dir = base / "wt-isolated-branch"
        for d in (allowed_repo, private_repo, plain_dir):
            d.mkdir()
        for repo in (allowed_repo, private_repo):
            run_cmd(["git", "init", "-q", "-b", "main", str(repo)])
            run_cmd(["git", "-C", str(repo), "config", "user.email", "t@example.com"])
            run_cmd(["git", "-C", str(repo), "config", "user.name", "T"])
            (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
            run_cmd(["git", "-C", str(repo), "add", "README.md"])
            run_cmd(["git", "-C", str(repo), "commit", "-q", "--no-verify", "-m", "init"])
        r_wt = run_cmd(["git", "-C", str(allowed_repo), "worktree", "add", "-q", str(wt_dir), "-b", "wt-test"])
        if r_wt.returncode != 0:
            return "fail", f"failed to create temp git worktree: {r_wt.stderr.strip()}"

        cfg_path = base / "guard.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "offload_hosts": ["worker-a"],
                    "cloud_offload": {
                        "allowed-repo": {
                            "command": "codex exec --cloud --env env_demo --json \"<task>\"",
                            "scope": "Rust crates only",
                        },
                        "*": {"command": "SHOULD_NEVER_MATCH_WILDCARD"},
                        "private-*": "SHOULD_NEVER_MATCH_GLOB",
                    },
                }
            ),
            encoding="utf-8",
        )
        load_env = {
            **os.environ,
            "AGENT_OS_LOCAL_GUARD_JSON": str(cfg_path),
            "AGENT_MAX_BUILD_LOAD_PER_CORE": "0.0001",
            "AGENT_MIN_BUILD_FREE_GIB": "0",
        }

        def invoke_guard(driver: str, cwd_arg: Path | None, payload_cwd: Path | None = None) -> tuple[int, str]:
            if driver == "agy":
                payload: dict[str, Any] = {"toolCall": {"args": {"CommandLine": "cargo test"}}}
                if payload_cwd is not None:
                    payload["toolCall"]["args"]["Cwd"] = str(payload_cwd)
            else:
                payload = {"tool_input": {"command": "cargo test"}}
                if payload_cwd is not None:
                    payload["cwd"] = str(payload_cwd)
            r = run_cmd([sys.executable, guard, "--driver", driver], cwd=cwd_arg, env=load_env, stdin=json.dumps(payload))
            if driver == "agy":
                parsed = json.loads(r.stdout) if r.stdout.strip() else {}
                return (0 if parsed.get("decision") == "allow" else 2), str(parsed.get("reason", ""))
            return r.returncode, r.stderr

        # Positive control A: allowlisted repo checkout triggers vendor-cloud hint across all 3 drivers
        for driver in ("agy", "codex", "claude"):
            rc, msg = invoke_guard(driver, allowed_repo)
            if rc != 2 or "env_demo" not in msg or "Rust crates only" not in msg or "playbooks/cloud-offload/SKILL.md" not in msg:
                errors.append(f"{driver} missed cloud_offload hint on allowlisted checkout: rc={rc} msg={msg[:180]!r}")

        # Positive control B: git worktree whose basename differs still resolves canonical repo slug via payload cwd
        for driver in ("agy", "codex", "claude"):
            rc, msg = invoke_guard(driver, plain_dir, payload_cwd=wt_dir)
            if rc != 2 or "env_demo" not in msg or "'allowed-repo'" not in msg:
                errors.append(f"{driver} failed canonical worktree resolution for cloud_offload: rc={rc} msg={msg[:180]!r}")

        # Negative control C: unconfigured private repo stays fail-closed (no cloud-offload hint, wildcards rejected)
        for driver in ("agy", "codex", "claude"):
            rc, msg = invoke_guard(driver, private_repo)
            if rc != 2:
                errors.append(f"{driver} failed to block heavy cmd under load in private-repo: rc={rc}")
            elif "cloud-offload" in msg or "env_demo" in msg or "SHOULD_NEVER_MATCH" in msg:
                errors.append(f"{driver} leaked cloud_offload hint into unconfigured private-repo: {msg[:180]!r}")

        # Negative control D: non-git directory stays fail-closed
        rc_plain, msg_plain = invoke_guard("codex", plain_dir)
        if rc_plain != 2 or "cloud-offload" in msg_plain or "SHOULD_NEVER_MATCH" in msg_plain:
            errors.append(f"non-git dir leaked cloud_offload hint: rc={rc_plain} msg={msg_plain[:180]!r}")

        # Negative control E: malformed cloud_offload shapes never crash any driver
        bad_cfg = base / "bad-cloud-guard.json"
        for bad_val in (["not-a-dict"], {"allowed-repo": 123}, {"allowed-repo": {"command": "   "}}):
            bad_cfg.write_text(json.dumps({"cloud_offload": bad_val}), encoding="utf-8")
            bad_env = {**load_env, "AGENT_OS_LOCAL_GUARD_JSON": str(bad_cfg)}
            for driver in ("agy", "codex", "claude"):
                pl = {"toolCall": {"args": {"CommandLine": "cargo test"}}} if driver == "agy" else {"tool_input": {"command": "cargo test"}}
                r_bad = run_cmd([sys.executable, guard, "--driver", driver], cwd=allowed_repo, env=bad_env, stdin=json.dumps(pl))
                if driver == "agy":
                    parsed = json.loads(r_bad.stdout) if r_bad.stdout.strip() else {}
                    if r_bad.returncode != 0 or parsed.get("decision") != "deny" or "cloud-offload" in parsed.get("reason", ""):
                        errors.append(f"agy failed on malformed cloud_offload {bad_val!r}: rc={r_bad.returncode} out={r_bad.stdout[:180]!r}")
                elif r_bad.returncode != 2 or "cloud-offload" in r_bad.stderr:
                    errors.append(f"{driver} failed on malformed cloud_offload {bad_val!r}: rc={r_bad.returncode}")

        # Negative/positive control F: tool-level Cwd/cwd/workdir overrides session-level payload["cwd"]
        for drv, pl, expect_hint in (
            ("agy", {"cwd": str(allowed_repo), "toolCall": {"args": {"CommandLine": "cargo test", "Cwd": str(private_repo)}}}, False),
            ("codex", {"cwd": str(allowed_repo), "tool_input": {"command": "cargo test", "cwd": str(private_repo)}}, False),
            ("codex", {"cwd": str(allowed_repo), "tool_input": {"command": "cargo test", "workdir": str(private_repo)}}, False),
            ("claude", {"cwd": str(allowed_repo), "tool_input": {"command": "cargo test", "cwd": str(private_repo)}}, False),
            ("agy", {"cwd": str(base), "toolCall": {"args": {"CommandLine": "cargo test", "Cwd": str(allowed_repo)}}}, True),
            ("codex", {"cwd": str(base), "tool_input": {"command": "cargo test", "workdir": "allowed-repo"}}, True),
        ):
            r_ov = run_cmd([sys.executable, guard, "--driver", drv], cwd=private_repo, env=load_env, stdin=json.dumps(pl))
            blob = r_ov.stdout if drv == "agy" else r_ov.stderr
            has_hint = "env_demo" in blob
            if has_hint != expect_hint:
                errors.append(f"{drv} cwd precedence mismatch (expect_hint={expect_hint}): {blob[:180]!r}")

        # Negative/positive control G: submodules (even with allowlisted slug name) and worktrees-of-submodules stay fail-closed; bare-repo worktrees resolve canonically
        run_cmd(["git", "-c", "protocol.file.allow=always", "-C", str(allowed_repo), "submodule", "add", "-q", str(private_repo), "vendor/private-sub"])
        run_cmd(["git", "-C", str(allowed_repo), "commit", "-q", "--no-verify", "-m", "add submodule"])
        wt_sub = base / "wt-sub"
        run_cmd(["git", "-C", str(allowed_repo), "worktree", "add", "-q", str(wt_sub), "-b", "br-sub"])
        run_cmd(["git", "-c", "protocol.file.allow=always", "-C", str(wt_sub), "submodule", "update", "--init", "-q"])

        run_cmd(["git", "-c", "protocol.file.allow=always", "-C", str(private_repo), "submodule", "add", "-q", str(allowed_repo), "vendor/allowed-repo"])
        run_cmd(["git", "-C", str(private_repo), "commit", "-q", "--no-verify", "-m", "add colliding submodule"])
        wt_priv = base / "wt-priv"
        run_cmd(["git", "-C", str(private_repo), "worktree", "add", "-q", str(wt_priv), "-b", "br-priv"])
        run_cmd(["git", "-c", "protocol.file.allow=always", "-C", str(wt_priv), "submodule", "update", "--init", "-q"])
        wt_of_sub = base / "wt-of-sub"
        run_cmd(["git", "-C", str(private_repo / "vendor/allowed-repo"), "worktree", "add", "-q", str(wt_of_sub), "-b", "br-sub-wt"])

        bare_allowed, bare_private = base / "allowed-repo.git", base / "private-repo.git"
        run_cmd(["git", "clone", "--bare", "-q", str(allowed_repo), str(bare_allowed)])
        run_cmd(["git", "clone", "--bare", "-q", str(private_repo), str(bare_private)])
        wt_bare_ok = base / "wt-bare-ok"
        run_cmd(["git", "-C", str(bare_allowed), "worktree", "add", "-q", str(wt_bare_ok), "-b", "b-ok"])
        (base / "spoof").mkdir()
        wt_bare_spoof = base / "spoof" / "allowed-repo"
        run_cmd(["git", "-C", str(bare_private), "worktree", "add", "-q", str(wt_bare_spoof), "-b", "b-spoof"])

        corrupt_allowed = base / "corrupt-dir" / "allowed-repo"
        corrupt_allowed.mkdir(parents=True)
        (corrupt_allowed / ".git").write_text("gitdir: /nonexistent/broken\n", encoding="utf-8")

        spoof_empty_cd = base / "spoof-empty-cd" / "allowed-repo"
        spoof_empty_cd.parent.mkdir(parents=True)
        run_cmd(["git", "-C", str(private_repo), "worktree", "add", "-q", str(spoof_empty_cd), "-b", "br-empty-cd"])
        gd_rel = (spoof_empty_cd / ".git").read_text(encoding="utf-8").split(":", 1)[1].strip()
        ((spoof_empty_cd / gd_rel).resolve() / "commondir").write_text("", encoding="utf-8")

        for label, target_dir, expect_hint in (
            ("submod-in-normal", allowed_repo / "vendor/private-sub", False),
            ("submod-in-worktree", wt_sub / "vendor/private-sub", False),
            ("colliding-submod-in-private", private_repo / "vendor/allowed-repo", False),
            ("colliding-submod-in-private-wt", wt_priv / "vendor/allowed-repo", False),
            ("worktree-of-submodule", wt_of_sub, False),
            ("bare-allowed-wt", wt_bare_ok, True),
            ("bare-private-spoof-wt", wt_bare_spoof, False),
            ("corrupt-gitdir-allowed-name", corrupt_allowed, False),
            ("empty-commondir-spoof-wt", spoof_empty_cd, False),
        ):
            rc_g, msg_g = invoke_guard("codex", target_dir)
            if rc_g != 2 or (("env_demo" in msg_g) != expect_hint):
                errors.append(f"{label} failed (rc={rc_g}, expect_hint={expect_hint}): {msg_g[:180]!r}")

        # Negative control H: malformed cwd (~unknown, NUL byte), malformed session_cwd + relative tool cwd, and corrupt .git gitdir never crash or fail open
        corrupt_repo = base / "corrupt-repo"
        corrupt_repo.mkdir()
        (corrupt_repo / ".git").write_text("gitdir: /tmp/foo\x00bar\n", encoding="utf-8")
        for label, cwd_val, sess_val, cwd_proc in (
            ("tilde-unknown", "~nonexistent_user_xyz_aos/repo", None, plain_dir),
            ("nul-cwd", "foo\x00bar", None, plain_dir),
            ("corrupt-gitdir", None, None, corrupt_repo),
            ("tilde-session-rel-dot", ".", "~nonexistent_user_xyz_aos", allowed_repo),
            ("nul-session-rel-dot", ".", "/tmp/bad\x00dir", allowed_repo),
            ("tilde-session-rel-allowed", "allowed-repo", "~nonexistent_user_xyz_aos", base),
            ("nul-session-rel-allowed", "allowed-repo", "/tmp/bad\x00dir", base),
        ):
            for drv in ("agy", "codex", "claude"):
                if drv == "agy":
                    pl: dict[str, Any] = {"toolCall": {"args": {"CommandLine": "cargo test"}}}
                    if cwd_val is not None:
                        pl["toolCall"]["args"]["Cwd"] = cwd_val
                    if sess_val is not None:
                        pl["cwd"] = sess_val
                else:
                    pl = {"tool_input": {"command": "cargo test"}}
                    if cwd_val is not None:
                        pl["tool_input"]["workdir" if sess_val is not None else "cwd"] = cwd_val
                    if sess_val is not None:
                        pl["cwd"] = sess_val
                r_m = run_cmd([sys.executable, guard, "--driver", drv], cwd=cwd_proc, env=load_env, stdin=json.dumps(pl))
                if drv == "agy":
                    parsed = json.loads(r_m.stdout) if r_m.stdout.strip() else {}
                    if r_m.returncode != 0 or parsed.get("decision") != "deny" or "env_demo" in parsed.get("reason", ""):
                        errors.append(f"{label} {drv} failed: rc={r_m.returncode} out={r_m.stdout[:160]!r} err={r_m.stderr[:160]!r}")
                elif r_m.returncode != 2 or "Traceback" in r_m.stderr or "env_demo" in r_m.stderr:
                    errors.append(f"{label} {drv} failed: rc={r_m.returncode} err={r_m.stderr[:160]!r}")

    if errors:
        return "fail", "; ".join(errors[:5])
    return "pass", "cloud-offload verified across agy+codex+claude (allowlist + worktree/bare/submodule resolution + cwd precedence + fail-closed private/non-git/malformed/NUL)"
