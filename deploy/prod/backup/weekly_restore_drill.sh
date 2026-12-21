#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PYTHON_BIN="${BACKUP_PYTHON:-python3}"
if ! command -v -- "$PYTHON_BIN" >/dev/null 2>&1; then
    printf 'aether-restore-drill: Python executable not found: %s\n' "$PYTHON_BIN" >&2
    exit 69
fi

exec "$PYTHON_BIN" "$SCRIPT_DIR/restore_drill.py" "$@"
