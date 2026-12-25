#!/usr/bin/env bash
# Install shared Agent OS git hooks (pre-commit secret + PII scan, pre-push Read-footer check)
# into the current git repository (or the path passed as $1) from scripts/git-template/hooks/.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TEMPLATE_HOOKS="${SCRIPT_DIR}/git-template/hooks"
TARGET="${1:-$(pwd)}"
HOOKS_DIR="$(git -C "${TARGET}" rev-parse --path-format=absolute --git-common-dir)/hooks"

mkdir -p "${HOOKS_DIR}"
for hook in pre-commit pre-push; do
    cp "${TEMPLATE_HOOKS}/${hook}" "${HOOKS_DIR}/${hook}"
    chmod +x "${HOOKS_DIR}/${hook}"
done
echo "Installed pre-commit (secret-scan + pii-scan) and pre-push hooks in ${HOOKS_DIR}"
