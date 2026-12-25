"""Heuristic detector for personal financial PII in git-tracked text.

Diagnostics report only file path, 1-based line number, and pattern kind --
never the matched text -- so scan output is safe in logs and notifications.
Optional regional or private-repo rules may be supplied via
`~/.agents/local/pii.json` (or `AGENT_OS_LOCAL_PII_JSON` env override).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, NamedTuple

PII_SCOPE = re.compile(r"^(?:skills/|notes/|memories/|finance/(?!vendor/))")


class PiiHit(NamedTuple):
    """One suspected leak: 1-based line number and the pattern kind."""

    line: int
    kind: str


_BASE_CUR = r"(?:\$|€|£|\b(?:USD|EUR|GBP)\b)"
_NUM = r"\d[\d,]*(?:\.\d+)?"


def _compile_money_re(extra_currencies: list[str]) -> re.Pattern[str]:
    cur_parts = [_BASE_CUR]
    for raw in extra_currencies:
        tok = raw.strip()
        if not tok:
            continue
        escaped = re.escape(tok)
        cur_parts.append(rf"\b{escaped}\b" if tok.isalnum() else escaped)
    cur = "(?:" + "|".join(cur_parts) + ")"
    return re.compile(
        rf"{cur}\s?{_NUM}\s?[KkMm]?(?!\w)"
        rf"|(?<![\d,.]){_NUM}\s?[KkMm]?\s?{cur}"
        r"|~\s?\d+(?:\.\d+)?[Kk]\b"
        r"|\b\d+(?:\.\d+)?[Kk]\b"
    )


_MONEY = _compile_money_re([])

# 123-45678: bank branch/account number shape.
_ACCOUNT = re.compile(r"\b\d{3}-\d{5,6}\b")
# 123-45-6789: US SSN / tax ID shape (rejects invalid 000/666/9xx area, 00 group, 0000 serial).
_SSN = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
# $12,345.67 / 12,345.67 EUR: exact cents on a comma-grouped figure reads as a statement balance.
_EXACT_STATEMENT = re.compile(
    r"(?:\$|€|£)\s?\d{1,3}(?:,\d{3})+\.\d{2}(?!\d)"
    r"|\b\d{1,3}(?:,\d{3})+\.\d{2}\s?(?:USD|EUR|GBP)\b"
)

# ||value||: short and hugging its delimiters (a shell `a || b` has spaces).
_SPOILER = re.compile(r"\|\|(?=\S)([^|\n]{1,40}?)(?<=\S)\|\|")
# Real digits in a spoiler are a leak. Placeholders carry none, and workout figures are not financial.
_SPOILER_UNIT = re.compile(r"\d\s?(?:kg|lbs?|km|cm|bpm|reps?)\b", re.I)

_COUNT = r"(?:\d{1,3}(?:,\d{3})+|\d{2,})"
# 250 shares, 1,234 RSUs, 12-34 sh/qtr -- excluding statutory/form references.
_SHARES = re.compile(
    rf"(?<![\w.,§-])(?<!Section )(?<!Form )(?<!§ ){_COUNT}(?:\s?[–-]\s?{_COUNT})?"
    r"\s?(?:shares?|sh/q(?:tr|uarter)|RSUs?)\b",
    re.I,
)

_BASE_HOLDING_PATTERN = (
    r"(?<![a-z])(?:balances?|checking|savings|holdings?|brokerage"
    r"|bucket|keep level|cash balance|deposit\w*|portfolio|401k|pension)(?![a-z])"
)
_HOLDING = re.compile(_BASE_HOLDING_PATTERN, re.I)

# Policy targets, public figures, and examples stay in git on purpose.
_BASE_POLICY_PATTERN = (
    r"(?<![a-z])(?:buffers?|sacred|targets?|gates?|thresholds?|ceilings?|caps?"
    r"|ranges?|illustrative|planning|budgets?|triggers?"
    r"|examples?|comparison)(?![a-z])"
)
_POLICY = re.compile(_BASE_POLICY_PATTERN, re.I)

# ">NN,NNN", "above NN,NNN", "up to NN,NNN": a limit, not a balance.
_LIMIT_BEFORE = re.compile(
    r"(?:[<>≥≤]|\b(?:above|below|over|under|up to|exceed\w*|at least|at most"
    r"|more than|less than|max|min))\s?~?\s?$",
    re.I,
)
# "NN USD/month": a rate, not a balance; "$5 min": a policy floor/cap, not a balance.
_RATE_AFTER = re.compile(r"\s?(?:/|per\s)\s?(?:mo|month|yr|year|qtr|quarter)\b", re.I)
_LIMIT_AFTER = re.compile(r"[`\"'\s]*\b(?:min|max|minimum|maximum)\b", re.I)

_WINDOW = 40  # chars either side of an amount that still qualify it
_TIGHT = 12  # "right next to" the amount
_BREAK = re.compile(r"[.;!?]\s|\s[→—–]\s")  # sentence or clause edge


def load_local_pii_config() -> dict[str, Any]:
    """Load optional local overlay from ~/.agents/local/pii.json (or AGENT_OS_LOCAL_PII_JSON)."""
    cfg: dict[str, Any] = {
        "extra_patterns": [],
        "extra_holding_terms": [],
        "extra_policy_terms": [],
        "extra_currencies": [],
        "extra_scope_patterns": [],
    }
    env_override = os.environ.get("AGENT_OS_LOCAL_PII_JSON")
    if env_override is not None:
        if not env_override.strip():
            return cfg
        path = Path(env_override).expanduser()
    else:
        path = Path(__file__).resolve().parent.parent / "local" / "pii.json"
    if not path.is_file():
        return cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cfg
    if not isinstance(data, dict):
        return cfg
    for key in ("extra_holding_terms", "extra_policy_terms", "extra_currencies", "extra_scope_patterns"):
        val = data.get(key)
        if isinstance(val, list):
            cfg[key] = [item.strip() for item in val if isinstance(item, str) and item.strip()]
    raw_pats = data.get("extra_patterns")
    if isinstance(raw_pats, list):
        valid_pats: list[dict[str, str]] = []
        for item in raw_pats:
            if isinstance(item, dict) and isinstance(item.get("kind"), str) and isinstance(item.get("regex"), str):
                kind = item["kind"].strip()
                rx_str = item["regex"].strip()
                if kind and rx_str:
                    valid_pats.append({"kind": kind, "regex": rx_str})
        cfg["extra_patterns"] = valid_pats
    return cfg


def matches_pii_scope(rel_path: str, *, local_cfg: dict[str, Any] | None = None) -> bool:
    """Return True if a relative repo path falls inside default or configured PII scope."""
    if PII_SCOPE.match(rel_path):
        return True
    cfg = local_cfg if local_cfg is not None else load_local_pii_config()
    for pat in cfg.get("extra_scope_patterns", []):
        try:
            if re.match(pat, rel_path):
                return True
        except re.error:
            continue
    return False


def _compile_overlay(
    local_cfg: dict[str, Any] | None,
) -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str], list[tuple[str, re.Pattern[str]]]]:
    cfg = local_cfg if local_cfg is not None else load_local_pii_config()
    extra_cur = cfg.get("extra_currencies", [])
    money_re = _compile_money_re(extra_cur) if extra_cur else _MONEY

    extra_hold = cfg.get("extra_holding_terms", [])
    if extra_hold:
        hold_parts = [_BASE_HOLDING_PATTERN, *(re.escape(t) for t in extra_hold)]
        holding_re = re.compile("|".join(hold_parts), re.I)
    else:
        holding_re = _HOLDING

    extra_pol = cfg.get("extra_policy_terms", [])
    if extra_pol:
        pol_parts = [_BASE_POLICY_PATTERN, *(re.escape(t) for t in extra_pol)]
        policy_re = re.compile("|".join(pol_parts), re.I)
    else:
        policy_re = _POLICY

    extra_rules: list[tuple[str, re.Pattern[str]]] = []
    for item in cfg.get("extra_patterns", []):
        try:
            extra_rules.append((item["kind"], re.compile(item["regex"])))
        except re.error:
            continue
    return money_re, holding_re, policy_re, extra_rules


def _is_holding_amount(
    cell: str,
    amount: re.Match[str],
    subject: str,
    earlier: str,
    holding_re: re.Pattern[str],
    policy_re: re.Pattern[str],
) -> bool:
    """Tell whether one money amount reads as a personal holding."""
    start, end = amount.span()
    if _LIMIT_BEFORE.search(cell[max(0, start - 12) : start]):
        return False
    if _RATE_AFTER.match(cell, end) or _LIMIT_AFTER.match(cell, end):
        return False
    left = _BREAK.split(cell[max(0, start - _WINDOW) : start])[-1]
    right = _BREAK.split(cell[end : end + _WINDOW])[0]
    tight = left[-_TIGHT:] + amount.group() + right[:_TIGHT]
    if holding_re.search(tight):
        return not (policy_re.search(left) or policy_re.search(tight))
    clause = left + amount.group() + right
    return bool(holding_re.search(f"{subject} {clause}")) and not policy_re.search(
        f"{earlier} {clause}"
    )


def _holding_amount(
    line: str,
    money_re: re.Pattern[str],
    holding_re: re.Pattern[str],
    policy_re: re.Pattern[str],
) -> bool:
    """Tell whether any money amount on the line reads as a personal holding."""
    if line.lstrip().startswith("|"):
        cells = line.strip().strip("|").split("|")
    else:
        cells = [line]
    for index, cell in enumerate(cells):
        subject = cells[0] if index else ""
        earlier = " ".join(cells[:index])
        amounts = money_re.finditer(cell)
        if any(_is_holding_amount(cell, m, subject, earlier, holding_re, policy_re) for m in amounts):
            return True
    return False


def _spoiled_digits(content: str) -> bool:
    """Tell whether spoiler content holds digits that are not a workout figure."""
    return bool(re.search(r"\d", content)) and not _SPOILER_UNIT.search(content)


def _line_kind(
    line: str,
    money_re: re.Pattern[str],
    holding_re: re.Pattern[str],
    policy_re: re.Pattern[str],
    extra_rules: list[tuple[str, re.Pattern[str]]],
) -> str | None:
    """Return the first PII pattern kind that fires on a line, if any."""
    if _SSN.search(line):
        return "tax_id"
    if _ACCOUNT.search(line):
        return "account_number"
    if any(_spoiled_digits(m.group(1)) for m in _SPOILER.finditer(line)):
        return "spoiler_digits"
    if _SHARES.search(line):
        return "share_count"
    if _EXACT_STATEMENT.search(line):
        return "exact_statement_amount"
    for kind, rx in extra_rules:
        if rx.search(line):
            return kind
    if _holding_amount(line, money_re, holding_re, policy_re):
        return "holding_amount"
    return None


def find_pii(text: str, *, local_cfg: dict[str, Any] | None = None) -> list[PiiHit]:
    """Return at most one hit per line for text that looks like financial PII."""
    money_re, holding_re, policy_re, extra_rules = _compile_overlay(local_cfg)
    hits: list[PiiHit] = []
    for number, line in enumerate(text.splitlines(), start=1):
        kind = _line_kind(line, money_re, holding_re, policy_re, extra_rules)
        if kind:
            hits.append(PiiHit(number, kind))
    return hits


def _main() -> int:
    import argparse
    import pathlib
    import subprocess
    import sys

    ap = argparse.ArgumentParser(description="Scan markdown/text files for personal financial PII.")
    ap.add_argument("--staged", action="store_true", help="Scan git staged files in current repo")
    ap.add_argument("paths", nargs="*", help="Files or directories to scan (default: current git repo)")
    args = ap.parse_args()

    local_cfg = load_local_pii_config()
    files: list[pathlib.Path] = []
    if args.staged:
        out = subprocess.check_output(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"], text=True)
        files = [pathlib.Path(p) for p in out.splitlines() if p.strip()]
    elif args.paths:
        for raw in args.paths:
            p = pathlib.Path(raw)
            files.extend(sorted(p.rglob("*")) if p.is_dir() else [p])
    else:
        out = subprocess.check_output(["git", "ls-files"], text=True)
        files = [pathlib.Path(p) for p in out.splitlines() if p.strip()]

    total = 0
    for f in files:
        if not f.is_file() or f.suffix.lower() not in {".md", ".txt", ".yaml", ".yml", ".toml", ".json"}:
            continue
        hits = find_pii(f.read_text(encoding="utf-8", errors="ignore"), local_cfg=local_cfg)
        if hits:
            total += len(hits)
            summary = ", ".join(f"L{h.line}:{h.kind}" for h in hits[:8])
            print(f"PII: {f} ({len(hits)}): {summary}", file=sys.stderr)
    if total:
        print(f"pii-scan: FAILED ({total} suspected PII hit(s))", file=sys.stderr)
        return 1
    print("pii-scan: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
