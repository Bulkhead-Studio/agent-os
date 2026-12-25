#!/usr/bin/env bash
# Scan git changes for secrets and sensitive paths before commit.
# Usage:
#   secret-scan.sh [--root <dir>]              # working tree + untracked paths
#   secret-scan.sh [--root <dir>] --staged     # pre-commit hook mode (staged only)
#   secret-scan.sh [--root <dir>] --history    # scan all commits' diffs (slow, run before push)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd -P)"
STAGED_ONLY=0
HISTORY=0
CLI_ROOT=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --staged) STAGED_ONLY=1; shift ;;
    --history) HISTORY=1; shift ;;
    --root)
      [[ $# -ge 2 ]] || { echo "secret-scan: --root requires a directory argument" >&2; exit 2; }
      CLI_ROOT="$2"
      shift 2
      ;;
    *) echo "secret-scan: unknown argument '$1'" >&2; exit 2 ;;
  esac
done

if [[ -n "${CLI_ROOT}" ]]; then
  REPO_ROOT="$(cd "${CLI_ROOT}" && pwd)"
else
  REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
fi
cd "${REPO_ROOT}"

failures=0

report() {
  echo "secret-scan: $*" >&2
  failures=$((failures + 1))
}

# Generic paths that must never be committed (basename or path fragment match).
# Extra private path fragments may be configured via ~/.agents/local/guard.json (`blocked_path_patterns`).
blocked_path_patterns=(
  '/.env'
  '/secrets.env'
  '/secrets.yaml'
  '/secrets.yml'
  '/auth.json'
  '/ai-auth.json'
  '/.credentials.json'
  '/.storage/'
  '/id_rsa'
  '/id_ed25519'
  '/id_ecdsa'
)

if command -v python3 >/dev/null 2>&1; then
  while IFS= read -r extra_pat; do
    [[ -n "${extra_pat}" ]] && blocked_path_patterns+=("${extra_pat}")
  done < <(
    SCRIPT_DIR="${SCRIPT_DIR}" python3 - <<'PY'
import json, os
from pathlib import Path

env_override = os.environ.get("AGENT_OS_LOCAL_GUARD_JSON")
if env_override is not None:
    if not env_override.strip():
        raise SystemExit(0)
    p = Path(env_override).expanduser()
else:
    p = Path(os.environ["SCRIPT_DIR"]).parent / "local" / "guard.json"
if not p.is_file():
    raise SystemExit(0)
try:
    data = json.loads(p.read_text(encoding="utf-8"))
except (OSError, ValueError):
    raise SystemExit(0)
if isinstance(data, dict) and isinstance(data.get("blocked_path_patterns"), list):
    for item in data["blocked_path_patterns"]:
        if isinstance(item, str) and item.strip():
            print(item.strip())
PY
  )
fi

is_blocked_path() {
  local path="$1"
  if [[ "${path}" == *.example ]]; then
    return 1
  fi
  if [[ "${path}" == */.env.example || "${path}" == */.env.*.example ]]; then
    return 1
  fi
  # Root-level .env and credential files have no leading slash, so normalize with a leading '/'.
  local norm="/${path#/}"
  local pattern
  for pattern in "${blocked_path_patterns[@]}"; do
    if [[ "${norm}" == *"${pattern}"* ]]; then
      return 0
    fi
  done
  if [[ "${norm}" == */.env || "${norm}" == */.env.* ]]; then
    return 0
  fi
  case "${norm}" in
    *.pem|*.key|*.p12|*.p8|*.mobileprovision)
      return 0
      ;;
  esac
  return 1
}

collect_paths() {
  if [[ "${STAGED_ONLY}" -eq 1 ]]; then
    git diff --cached --name-only --diff-filter=ACMR
    return
  fi
  {
    git diff --name-only --diff-filter=ACMR
    git diff --cached --name-only --diff-filter=ACMR
    git ls-files --others --exclude-standard
  } | sort -u
}

is_noisy_line() {
  local line="$1"
  [[ "${#line}" -gt 400 ]] && return 0
  [[ "${line}" == *'https://'* ]] && return 0
  [[ "${line}" == *'http://'* ]] && return 0
  [[ "${line}" == *'sdist ='* || "${line}" == *'files.pythonhosted.org'* ]] && return 0
  [[ "${line}" == *'function('* || "${line}" == *'packages/'* ]] && return 0
  return 1
}

is_allowed_secret_line() {
  local line="$1"
  is_noisy_line "${line}" && return 0
  [[ "${line}" == *'sk-no-key-required'* ]] && return 0
  [[ "${line}" == *'your_'* || "${line}" == *'example'* ]] && return 0
  [[ "${line}" == *'tskey-api-...'* || "${line}" == *'tskey-api-xxxxx'* ]] && return 0
  [[ "${line}" == *'${'* ]] && return 0
  return 1
}

secret_regex='(api[_-]?key|apiSecret|password|secret|token|private[_-]?key)[[:space:]]*[:=][[:space:]]*['\''\"][^'\''\"${}]{8,}'
tskey_regex='tskey-[a-z]+-[A-Za-z0-9_-]{10,}'
wireguard_regex='[A-Za-z0-9+/]{42,44}={0,2}'

# A Go h1 checksum and a WireGuard key both encode 32 bytes of data.
# Only a complete checksum record in go.sum identifies the digest unambiguously.
go_sum_record='^[+][[:alnum:]_.~/-]+ v[0-9]+[.][0-9]+[.][0-9]+([-+][[:alnum:].+-]+)?(/go[.]mod)? h1:[A-Za-z0-9+/]{43}=$'

scan_added_lines() {
  local line path=""
  while IFS= read -r line; do
    if [[ "${line}" == '+++ '* ]]; then
      path="${line#+++ }"
      path="${path%$'\t'}"
      continue
    fi
    is_allowed_secret_line "${line}" && continue
    if [[ "${line}" =~ ${secret_regex} ]] || [[ "${line}" =~ ${tskey_regex} ]]; then
      report "possible hardcoded secret in ${path:-diff}"
    fi
    if [[ "${line}" =~ (WIREGUARD|wireguard|PrivateKey) ]] && [[ "${line}" =~ ${wireguard_regex} ]]; then
      if [[ "${path}" == */go.sum && "${line}" =~ ${go_sum_record} ]]; then
        continue
      fi
      report "possible WireGuard private key in ${path:-diff}"
    fi
  done
}

scan_diff_mode() {
  local -a diff_cmd=(git -c core.quotePath=false "$@")
  scan_added_lines < <("${diff_cmd[@]}" --no-color --dst-prefix=b/ 2>/dev/null | grep -E '^([+][+][+] |[+][^+])' || true)
}

scan_history() {
  echo "secret-scan: scanning git history (added lines in all commits)..." >&2
  scan_diff_mode log -p --all -U0
}

while IFS= read -r path; do
  [[ -z "${path}" ]] && continue
  [[ "${path}" == */uv.lock || "${path}" == */package-lock.json ]] && continue
  if is_blocked_path "${path}"; then
    report "blocked path would be committed: ${path}"
  fi
done < <(collect_paths)

if [[ "${HISTORY}" -eq 1 ]]; then
  scan_history
elif [[ "${STAGED_ONLY}" -eq 1 ]]; then
  scan_diff_mode diff --cached -U0
else
  scan_diff_mode diff -U0
  scan_diff_mode diff --cached -U0
fi

if [[ "${failures}" -gt 0 ]]; then
  echo "secret-scan: ${failures} issue(s). Remove secrets, gitignore sensitive paths, or use *.example templates." >&2
  exit 1
fi

echo "secret-scan: OK"
