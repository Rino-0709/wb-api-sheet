"""Exclusive external bootstrap backups for the local refresh command."""

import os
from pathlib import Path

from presentation_api.models import canonical_json

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def validate_backup_path(file):
    if not file:
        raise ValueError("An external backup file is required")
    path = Path(file).absolute()
    resolved = path.resolve()
    if path.is_relative_to(REPOSITORY_ROOT) or resolved.is_relative_to(REPOSITORY_ROOT):
        raise ValueError("Backup file must be outside the repository")
    if os.path.lexists(path):
        raise FileExistsError("Backup path already exists")
    if not resolved.parent.is_dir():
        raise ValueError("Backup parent directory must already exist")
    return resolved


def write_bootstrap_backup(file, snapshot):
    path = validate_backup_path(file)
    # O_EXCL closes the existence-check race; never truncate an earlier backup.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as destination:
        destination.write(canonical_json(snapshot) + "\n")
        destination.flush()
        os.fsync(destination.fileno())
