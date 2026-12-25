#!/usr/bin/env bash
# Pre-push gate: refuse pushes whose tree holds a paginated Read-view footer,
# the mark of an agent saving a truncated Read-tool view over a file.
# Git feeds "<local ref> <local sha> <remote ref> <remote sha>" lines on stdin.
set -euo pipefail

FOOTER='^\[Showing lines [0-9]+-[0-9]+ of [0-9]+'
failures=0

while read -r _local_ref local_sha _remote_ref _remote_sha; do
  [[ "${local_sha}" =~ ^0+$ ]] && continue # branch deletion
  if git grep -I -n -E "${FOOTER}" "${local_sha}" --; then
    echo "pre-push: ${local_sha:0:7} contains a truncated Read-view footer (above)." >&2
    echo "pre-push: restore the file from git history, then push again." >&2
    failures=$((failures + 1))
  fi
done

if ((failures > 0)); then
  exit 1
fi
