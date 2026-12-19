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
import re
import shutil
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy.engine import URL, make_url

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


_VALID_PG_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}


def is_postgresql_url(url: str) -> bool:
    """Return True if the given SQLAlchemy URL targets PostgreSQL."""
    cleaned = (url or "").strip(" \t\r\n'\"").lower()
    return cleaned.startswith("postgresql") or cleaned.startswith("postgres://")


def _extract_supabase_project_ref() -> Optional[str]:
    """Extract Supabase project reference from SUPABASE_URL if configured."""
    raw = (os.getenv("SUPABASE_URL") or "").strip(" \t\r\n'\"")
    if not raw:
        return None
    m = re.match(r"^https?://([a-z0-9-]+)\.supabase\.co(?:/.*)?$", raw, re.IGNORECASE)
    if m:
        return m.group(1).lower()
    m2 = re.match(r"^https?://supabase\.com/dashboard/project/([a-z0-9-]+)(?:/.*)?$", raw, re.IGNORECASE)
    if m2:
        return m2.group(1).lower()
    return None


def _parse_pg_url_with_raw_fallback(cleaned: str) -> URL:
    """
    Parse a PostgreSQL connection URL using SQLAlchemy ``make_url``.
    If unescaped special characters in the password (such as '@', '#', '?', '/') cause
    ``make_url`` to fail or misparse the hostname, extract the components cleanly via
    ``URL.create`` without double-decoding.
    """
    m = re.match(
        r"^([a-zA-Z0-9_+.-]+)://(?:(.+)@)?([A-Za-z0-9._-]+(?::\d+)?)(?:/([^?/\s]*))?(?:\?(.*))?$",
        cleaned,
    )
    if m:
        scheme, userinfo, host_port, database, raw_query = m.groups()
        has_unescaped_userinfo = bool(userinfo and any(ch in userinfo for ch in ("@", "#", "?", "/")))
        if not has_unescaped_userinfo:
            try:
                parsed = make_url(cleaned)
                if parsed.host:
                    return parsed
            except Exception:
                pass

        query_dict = {}
        if raw_query:
            for pair in raw_query.split("&"):
                if not pair:
                    continue
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    query_dict[k.strip()] = v.strip()
                else:
                    query_dict[pair.strip()] = ""

        username: Optional[str] = None
        password: Optional[str] = None
        if userinfo is not None:
            if ":" in userinfo:
                username, password = userinfo.split(":", 1)
            else:
                username = userinfo

        host = host_port
        port: Optional[int] = None
        if ":" in host_port:
            host, port_str = host_port.rsplit(":", 1)
            if port_str.isdigit():
                port = int(port_str)

        return URL.create(
            drivername=scheme,
            username=username,
            password=password,
            host=host or None,
            port=port,
            database=database or "postgres",
            query=query_dict,
        )

    try:
        return make_url(cleaned)
    except Exception as exc:
        raise StorageError("Invalid PostgreSQL DATABASE_URL format.") from exc


def normalize_postgres_url(raw_url: str) -> str:
    """
    Normalize a PostgreSQL URL using SQLAlchemy URL utilities (avoiding manual
    split/double-encoding bugs), enforce valid ``sslmode`` for hosted DBs,
    and ensure Supabase Pooler usernames include the ``.<project_ref>`` suffix.
    """
    cleaned = (raw_url or "").strip(" \t\r\n'\"")
    if not cleaned:
        raise StorageError("PostgreSQL DATABASE_URL cannot be empty.")

    sa_url = _parse_pg_url_with_raw_fallback(cleaned)

    # Always force SQLAlchemy + psycopg 3 driver
    if sa_url.drivername in {"postgres", "postgresql", "postgresql+psycopg2", "postgresql+psycopg"}:
        sa_url = sa_url.set(drivername="postgresql+psycopg")

    host = (sa_url.host or "").lower()
    is_local = host in {"localhost", "127.0.0.1", "::1"}

    # Clean and validate query parameters (especially sslmode)
    query_items = {str(k): str(v).strip(" \t\r\n'\"") for k, v in dict(sa_url.query).items()}
    raw_sslmode = query_items.get("sslmode")
    if raw_sslmode is not None:
        normalized_ssl = raw_sslmode.lower()
        if not normalized_ssl:
            query_items.pop("sslmode", None)
        elif normalized_ssl not in _VALID_PG_SSLMODES:
            raise StorageError(
                f"Invalid sslmode value {raw_sslmode!r}. Expected one of: {', '.join(sorted(_VALID_PG_SSLMODES))}."
            )
        else:
            query_items["sslmode"] = normalized_ssl

    if not is_local and "sslmode" not in query_items:
        query_items["sslmode"] = "require"

    # Guard Supabase Supavisor Session/Transaction Pooler missing project-ref username
    if host.endswith(".pooler.supabase.com") and sa_url.username == "postgres":
        options_val = query_items.get("options", "")
        if "reference=" not in options_val:
            proj_ref = _extract_supabase_project_ref()
            if proj_ref:
                logger.warning(
                    "Supabase pooler username was bare 'postgres'; qualifying with project ref '%s'.",
                    proj_ref,
                )
                sa_url = sa_url.set(username=f"postgres.{proj_ref}")
            else:
                logger.warning(
                    "Supabase pooler host '%s' typically requires username 'postgres.<project_ref>', got 'postgres'.",
                    host,
                )

    sa_url = sa_url.set(query=query_items)
    return sa_url.render_as_string(hide_password=False)


def parse_postgres_url_safe(raw_url: str) -> URL:
    """Parse and return a normalized SQLAlchemy URL object (for safe diagnostics)."""
    return make_url(normalize_postgres_url(raw_url))


def get_database_url() -> str:
    """Return configured PostgreSQL ``DATABASE_URL`` or local SQLite fallback URL."""
    env_db_url = (os.environ.get("DATABASE_URL") or "").strip(" \t\r\n'\"")
    if env_db_url:
        if is_postgresql_url(env_db_url):
            return normalize_postgres_url(env_db_url)
        return env_db_url

    if os.environ.get("RENDER") and (os.environ.get("LEAKSEE_ALLOW_SQLITE_ON_RENDER") or "").lower() != "true":
        raise StorageError(
            "DATABASE_URL must be configured with Supabase PostgreSQL when running on Render."
        )

    db_path = get_database_path()
    _ensure_writable_directory(db_path.parent)
    return f"sqlite:///{db_path.as_posix()}"
