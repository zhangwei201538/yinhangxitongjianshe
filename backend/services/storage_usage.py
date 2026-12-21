"""Best-effort storage usage helpers shared by retention metrics and self-checks.

These helpers only read metadata. They never follow symlinks, never mutate files and
deliberately have no deletion capability: recordings and WORM compliance archives are
operational evidence, so automatic cleanup is not allowed for them.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Mapping

from backend.core.config import settings


def nearest_existing_directory(path: Path | str) -> Path:
    """Return *path* if it is a directory, otherwise its nearest existing ancestor."""
    candidate = Path(path).expanduser()
    try:
        candidate = candidate.resolve(strict=False)
    except OSError:
        candidate = candidate.absolute()
    while not candidate.is_dir():
        parent = candidate.parent
        if parent == candidate:
            break
        candidate = parent
    return candidate


def directory_size_bytes(path: Path | str) -> int:
    """Sum regular-file sizes below *path* without following symlinks.

    Missing directories and unreadable entries contribute zero. A symlink itself is
    not counted, and a linked directory is not traversed, which avoids cycles and
    prevents storage accounting from escaping the configured evidence directory.
    """
    root = Path(path).expanduser()
    if not root.is_dir():
        return 0
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for filename in filenames:
            candidate = os.path.join(dirpath, filename)
            try:
                info = os.lstat(candidate)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += int(info.st_size)
    return total


def disk_usage_snapshot(path: Path | str | None = None) -> dict[str, int | float | str]:
    """Return capacity statistics for the filesystem backing the upload/data root."""
    target = nearest_existing_directory(path if path is not None else settings.UPLOAD_DIR)
    usage = os.statvfs(target) if hasattr(os, "statvfs") else None
    if usage is not None:
        total = int(usage.f_blocks * usage.f_frsize)
        free = int(usage.f_bavail * usage.f_frsize)
        used = max(0, total - int(usage.f_bfree * usage.f_frsize))
    else:  # Windows
        import shutil

        usage = shutil.disk_usage(target)
        total, free, used = int(usage.total), int(usage.free), int(usage.used)
    percent = (float(used) / float(total) * 100.0) if total > 0 else 0.0
    return {
        "path": str(target),
        "total_bytes": total,
        "free_bytes": free,
        "used_bytes": used,
        "used_percent": round(percent, 4),
    }


def evidence_directory_targets() -> Mapping[str, Path]:
    """Stable metric labels for the two evidence stores (never auto-purged)."""
    return {
        "ssh_recordings": Path(settings.SSH_RECORDING_DIR),
        "compliance_archives": Path(settings.COMPLIANCE_ARCHIVE_DIR),
    }


def _label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render_storage_dir_metrics() -> list[str]:
    lines = [
        "# HELP aether_dir_bytes Regular-file bytes in an evidence directory (symlinks not followed)",
        "# TYPE aether_dir_bytes gauge",
    ]
    for label, path in evidence_directory_targets().items():
        lines.append(f'aether_dir_bytes{{dir="{_label(label)}"}} {directory_size_bytes(path)}')
    return lines
