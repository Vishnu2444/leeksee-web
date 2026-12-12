"""
Leaksee — Persistent Storage Abstraction for Web Deployment.

Resolves a writable server-side data directory for SQLite persistence:
- Explicit ``LEAKSEE_DATA_DIR`` / ``SPENDORA_DATA_DIR`` environment override.
- Local workspace ``./data`` directory by default.

Guarantees:
- Database path is centralized in one storage abstraction.
- Verification that storage directory exists and is writable before connecting.
- Never silently recreates an empty database when an existing database cannot be opened.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)


class StorageError(RuntimeError):
    """Raised when application storage is inaccessible or non-writable."""
    pass


def get_data_dir() -> Path:
    """
    Resolve the writable data directory for the web application.

    Priority order:
    1. Explicit ``LEAKSEE_DATA_DIR`` / ``SPENDORA_DATA_DIR`` override from environment.
    2. Local application workspace directory (``./data``).
    """
    env_dir = os.environ.get("LEAKSEE_DATA_DIR") or os.environ.get("SPENDORA_DATA_DIR")
    if env_dir:
        data_path = Path(env_dir).resolve()
        _ensure_writable_directory(data_path)
        return data_path

    base_dir = Path(__file__).resolve().parent.parent
    local_data = base_dir / "data"
    _ensure_writable_directory(local_data)
    return local_data


def _ensure_writable_directory(path: Path) -> None:
    """Verify directory exists and is writable. Raise StorageError if not."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        raise StorageError(f"Cannot create application storage directory at '{path}': {exc}") from exc

    probe_file = path / ".storage_probe"
    try:
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink(missing_ok=True)
    except Exception as exc:
        raise StorageError(f"Application storage directory at '{path}' is not writable: {exc}") from exc


def _copy_sqlite_bundle(src_db: Path, dst_db: Path) -> None:
    """Copy a SQLite database file along with any sibling WAL/SHM files."""
    shutil.copy2(src_db, dst_db)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{src_db}{suffix}")
        if sidecar.exists():
            shutil.copy2(sidecar, Path(f"{dst_db}{suffix}"))


def get_database_path() -> Path:
    """Return the absolute path to the SQLite database file."""
    data_dir = get_data_dir()
    db_file = data_dir / "leaksee.db"

    # Auto-migrate legacy spendora.db if leaksee.db does not exist yet or is empty.
    needs_migration = (not db_file.exists()) or (db_file.stat().st_size == 0)
    if needs_migration:
        legacy_file = data_dir / "spendora.db"
        if legacy_file != db_file:
            try:
                if legacy_file.exists() and legacy_file.stat().st_size > 0:
                    _copy_sqlite_bundle(legacy_file, db_file)
                    logger.info("Auto-migrated database from %s to %s.", legacy_file, db_file)
            except Exception as exc:
                logger.warning("Could not auto-migrate %s to %s: %s", legacy_file, db_file, exc)
                return legacy_file

    return db_file


def get_database_url() -> str:
    """Return SQLAlchemy SQLite database URL."""
    db_path = get_database_path()
    _ensure_writable_directory(db_path.parent)
    return f"sqlite:///{db_path.as_posix()}"
