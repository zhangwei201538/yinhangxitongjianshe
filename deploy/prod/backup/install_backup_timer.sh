#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Installs host-level systemd units.  It installs timers only; it never starts a
# backup, creates a database, changes .env, or contacts the production database.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
LIB_DIR="${BACKUP_INSTALL_LIB_DIR:-/usr/local/lib/aether-backup}"
UNIT_DIR="${BACKUP_INSTALL_UNIT_DIR:-/etc/systemd/system}"
ENV_DIR="${BACKUP_INSTALL_ENV_DIR:-/etc/aether}"
ENV_FILE="${BACKUP_ENV_FILE:-$ENV_DIR/backup.env}"
DRY_RUN=0
ENABLE_TIMERS=1

usage() {
    cat <<'EOF'
Usage: sudo ./install_backup_timer.sh [--dry-run] [--no-enable]

Environment overrides (mainly for packaging/tests):
  BACKUP_INSTALL_LIB_DIR   default /usr/local/lib/aether-backup
  BACKUP_INSTALL_UNIT_DIR  default /etc/systemd/system
  BACKUP_INSTALL_ENV_DIR   default /etc/aether
  BACKUP_ENV_FILE          default $BACKUP_INSTALL_ENV_DIR/backup.env
EOF
}

while (($#)); do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --no-enable) ENABLE_TIMERS=0 ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 64 ;;
    esac
    shift
done

required_sources=(
    backup_lib.py nightly_backup.py restore_drill.py
    nightly_backup.sh weekly_restore_drill.sh
    aether-backup.service aether-backup.timer
    aether-restore-drill.service aether-restore-drill.timer
    aether-backup-failure@.service
)
for name in "${required_sources[@]}"; do
    if [[ ! -f "$SCRIPT_DIR/$name" ]]; then
        printf 'Missing backup asset: %s\n' "$SCRIPT_DIR/$name" >&2
        exit 66
    fi
done

if ((DRY_RUN)); then
    printf 'DRY-RUN: install runtime files to %s\n' "$LIB_DIR"
    printf 'DRY-RUN: install systemd unit templates to %s\n' "$UNIT_DIR"
    printf 'DRY-RUN: create %s with mode 0600 only if absent\n' "$ENV_FILE"
    if ((ENABLE_TIMERS)); then
        printf 'DRY-RUN: systemctl daemon-reload && systemctl enable --now aether-backup.timer aether-restore-drill.timer\n'
    else
        printf 'DRY-RUN: systemctl daemon-reload (timers left disabled)\n'
    fi
    exit 0
fi

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    printf 'install_backup_timer.sh must run as root.\n' >&2
    exit 77
fi
for command_name in install systemctl; do
    if ! command -v -- "$command_name" >/dev/null 2>&1; then
        printf 'Required command not found: %s\n' "$command_name" >&2
        exit 69
    fi
done

install -d -m 0755 -- "$LIB_DIR"
install -d -m 0755 -- "$UNIT_DIR"
install -d -m 0700 -- "$ENV_DIR"
for name in backup_lib.py nightly_backup.py restore_drill.py; do
    install -m 0644 -- "$SCRIPT_DIR/$name" "$LIB_DIR/$name"
done
for name in nightly_backup.sh weekly_restore_drill.sh; do
    install -m 0755 -- "$SCRIPT_DIR/$name" "$LIB_DIR/$name"
done
for name in aether-backup.service aether-backup.timer aether-restore-drill.service \
    aether-restore-drill.timer aether-backup-failure@.service; do
    install -m 0644 -- "$SCRIPT_DIR/$name" "$UNIT_DIR/$name"
done

if [[ ! -e "$ENV_FILE" ]]; then
    env_dir="$(dirname -- "$ENV_FILE")"
    install -d -m 0700 -- "$env_dir"
    temporary_env="${ENV_FILE}.tmp.$$"
    trap 'rm -f -- "$temporary_env"' EXIT
    cat >"$temporary_env" <<'EOF'
# Root-only host settings for aether-backup.service and aether-restore-drill.timer.
# No database password is stored here: backup/restore run through Docker and the
# containers' own environment; pg_dump receives PGPASSWORD only inside aether-db.
BACKUP_ROOT=/var/backups/aether-ops
BACKUP_KEEP=14
BACKUP_STAGING_MAX_AGE_SECONDS=86400

# Optional overrides when Docker cannot resolve the mount / names are customized:
# BACKUP_UPLOADS_ROOT=/var/lib/docker/volumes/aether-ops_uploads/_data
# BACKUP_DB_CONTAINER=aether-db
# BACKUP_API_CONTAINER=aether-api
# BACKUP_DOCKER=/usr/bin/docker
# BACKUP_RESTORE_TIMEOUT_SECONDS=21600
EOF
    chmod 0600 -- "$temporary_env"
    mv -- "$temporary_env" "$ENV_FILE"
    trap - EXIT
fi

systemctl daemon-reload
if ((ENABLE_TIMERS)); then
    systemctl enable --now aether-backup.timer aether-restore-drill.timer
else
    printf 'Timers installed but not enabled (--no-enable).\n'
fi
printf 'Installed backup automation. Check: systemctl list-timers --all aether-backup.timer aether-restore-drill.timer\n'
