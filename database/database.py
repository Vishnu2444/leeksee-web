"""
Spendora — Database engine and session management.

Provides a single SQLAlchemy engine + session factory, and the
create_all() helper to initialise the schema on first run.

Usage:
    from database.database import get_session

    with get_session() as session:
        # ... perform ORM operations ...
        session.commit()
"""

from __future__ import annotations

import atexit
import logging
import re
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, Generator, Optional

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from config.settings import DATABASE_PATH, DATABASE_URL, IS_POSTGRES
from database.models import Base
from utils.storage import StorageError, is_postgresql_url

logger = logging.getLogger(__name__)


class DatabaseCorruptionError(RuntimeError):
    """Raised when the database file exists but fails integrity checks."""
    pass


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

def _create_app_engine(db_url: str = DATABASE_URL) -> Engine:
    """
    Create and configure the SQLAlchemy engine for either:
    - Supabase PostgreSQL (connection pooling, pre-ping, SSL)
    - Local SQLite (check_same_thread=False, PRAGMA foreign_keys/WAL)
    """
    if is_postgresql_url(db_url):
        return create_engine(
            db_url,
            connect_args={"prepare_threshold": None, "connect_timeout": 10},
            pool_pre_ping=True,
            pool_size=3,
            max_overflow=5,
            pool_recycle=180,
            echo=False,
        )

    # SQLite: ensure parent directory exists before creating engine
    if DATABASE_PATH.parent and not DATABASE_PATH.parent.exists():
        DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(
        db_url,
        connect_args={"check_same_thread": False},
        echo=False,  # Set to True for SQL debug output (never in production).
    )

    # Enable foreign key enforcement and WAL mode for SQLite.
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")  # Write-ahead logging for better concurrency.
        cursor.close()

    return engine


_engine: Engine = _create_app_engine()
_SessionFactory: sessionmaker[Session] = sessionmaker(bind=_engine, expire_on_commit=False)
_DB_INIT_LOCK = threading.Lock()
_DB_STATUS: Dict[str, Any] = {
    "initialized": False,
    "last_error": None,
}


def _redact_username(username: Optional[str]) -> str:
    if not username:
        return "(none)"
    if "." in username:
        prefix, suffix = username.split(".", 1)
        masked_suffix = f"{suffix[:3]}***{suffix[-3:]}" if len(suffix) > 6 else "***"
        return f"{prefix}.{masked_suffix}"
    if len(username) <= 3:
        return "***"
    return f"{username[:2]}***{username[-1]}"


def get_db_status() -> Dict[str, Any]:
    """Return cached DB initialization status without opening a new connection."""
    return {
        "initialized": bool(_DB_STATUS["initialized"]),
        "dialect": _engine.dialect.name,
        "driver": _engine.dialect.driver,
        "last_error": _DB_STATUS["last_error"],
    }


def diagnose_database_connection(*, ping: bool = True) -> Dict[str, Any]:
    """
    Safely inspect the configured SQLAlchemy connection target and optional live
    connectivity without ever exposing passwords or complete DATABASE_URLs.
    """
    from utils.security import redact_secrets

    url_obj = _engine.url
    host = url_obj.host or ("localhost" if _engine.dialect.name == "sqlite" else "")
    port = url_obj.port
    database = url_obj.database or ""
    if _engine.dialect.name == "sqlite" and database:
        database = database.rsplit("/", 1)[-1]
    query_dict = dict(url_obj.query or {})
    sslmode = query_dict.get("sslmode")
    username = url_obj.username

    pooler_username_ok = True
    if host.endswith(".pooler.supabase.com"):
        pooler_username_ok = bool(username and "." in username) or ("reference=" in str(query_dict.get("options", "")))

    diag: Dict[str, Any] = {
        "dialect": _engine.dialect.name,
        "driver": _engine.dialect.driver,
        "host": host,
        "port": port,
        "database": database,
        "username_masked": _redact_username(username),
        "sslmode": sslmode,
        "pooler_username_ok": pooler_username_ok,
        "initialized": bool(_DB_STATUS["initialized"]),
        "connected": False,
        "error": None,
    }

    if not ping:
        diag["error"] = _DB_STATUS["last_error"]
        return diag

    try:
        with _engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        diag["connected"] = True
        return diag
    except Exception as exc:
        msg = redact_secrets(str(exc))
        lower_msg = msg.lower()
        if "password authentication failed" in lower_msg or "tenant or user not found" in lower_msg:
            if host.endswith(".pooler.supabase.com") and not pooler_username_ok:
                msg = (
                    f"{msg} | Hint: Supabase Session Pooler requires username "
                    "'postgres.<project_ref>' (e.g. postgres.wmttqrfwbsrjvfuloxcr)."
                )
            else:
                msg = (
                    f"{msg} | Hint: Verify your Supabase Database password in DATABASE_URL "
                    "(and URL-encode special characters like @, #, ?, /, %)."
                )
        diag["error"] = msg
        return diag


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _create_startup_backup() -> None:
    """Create a transactionally consistent SQLite backup before applying migrations."""
    if _engine.dialect.name != "sqlite":
        return
    if not DATABASE_PATH.exists() or DATABASE_PATH.stat().st_size == 0:
        return
    backup_path = DATABASE_PATH.parent / "leaksee_auto_backup.db"
    try:
        with sqlite3.connect(str(DATABASE_PATH)) as src_conn:
            with sqlite3.connect(str(backup_path)) as dst_conn:
                src_conn.backup(dst_conn)
    except Exception as exc:
        logger.warning("Could not create startup safety backup: %s", exc)


_SAFE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_WAL_CHECKPOINT_STATEMENTS = {
    "PASSIVE": "PRAGMA wal_checkpoint(PASSIVE)",
    "FULL": "PRAGMA wal_checkpoint(FULL)",
    "RESTART": "PRAGMA wal_checkpoint(RESTART)",
    "TRUNCATE": "PRAGMA wal_checkpoint(TRUNCATE)",
}


def _safe_sql_identifier(name: str) -> str:
    """Validate SQLite table/column identifiers used in schema migrations."""
    if not _SAFE_IDENTIFIER_RE.match(name or ""):
        raise ValueError(f"Unsafe SQL identifier: {name!r}")
    return name


def _ensure_schema_migrations(engine: Engine) -> None:
    """
    Idempotently add any new columns defined in ORM models to existing SQLite
    tables so app updates never lose existing user rows or fail on schema drift.
    """
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            table_name = _safe_sql_identifier(table.name)
            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            for column in table.columns:
                if column.name in existing_cols:
                    continue
                col_name = _safe_sql_identifier(column.name)
                col_type = column.type.compile(dialect=engine.dialect)
                if not re.match(r"^[A-Za-z0-9_\s(),]+$", str(col_type)):
                    raise ValueError(f"Unsafe column type during migration: {col_type!r}")
                if not column.nullable and column.default is None:
                    # SQLite requires a default when adding NOT NULL columns.
                    logger.warning(
                        "Skipping non-nullable column %s.%s without default during auto-migration",
                        table_name,
                        col_name,
                    )
                    continue
                null_sql = "NULL" if column.nullable else "NOT NULL"
                default_sql = ""
                if not column.nullable and column.default is not None and not callable(column.default.arg):
                    val = column.default.arg
                    if isinstance(val, bool):
                        if engine.dialect.name == "postgresql":
                            default_sql = f" DEFAULT {'TRUE' if val else 'FALSE'}"
                        else:
                            default_sql = f" DEFAULT {1 if val else 0}"
                    elif isinstance(val, (int, float)):
                        default_sql = f" DEFAULT {val}"
                    elif isinstance(val, str):
                        escaped = val.replace("'", "''")
                        default_sql = f" DEFAULT '{escaped}'"
                    else:
                        null_sql = "NULL"
                stmt = f'ALTER TABLE "{table_name}" ADD COLUMN "{col_name}" {col_type} {null_sql}{default_sql}'
                conn.execute(text(stmt))
                logger.info("Auto-migrated missing column %s.%s", table_name, col_name)


def _checkpoint_wal(mode: str = "PASSIVE") -> None:
    """Flush SQLite WAL frames into the main database file."""
    if _engine.dialect.name != "sqlite":
        return
    pragma_stmt = _WAL_CHECKPOINT_STATEMENTS.get(mode.upper(), _WAL_CHECKPOINT_STATEMENTS["PASSIVE"])
    try:
        if DATABASE_PATH.exists():
            with _engine.connect() as conn:
                conn.execute(text(pragma_stmt))
    except Exception:
        pass


atexit.register(_checkpoint_wal, "TRUNCATE")


def init_db(*, force: bool = False) -> None:
    """
    Create all tables if they do not already exist and run idempotent migrations.

    Thread-safe and cached per process so browser session refreshes do not
    re-run schema introspection on every WebSocket connection.
    """
    if _DB_STATUS["initialized"] and not force:
        return

    with _DB_INIT_LOCK:
        if _DB_STATUS["initialized"] and not force:
            return
        try:
            if _engine.dialect.name == "sqlite":
                # 1. Verify parent directory
                if not DATABASE_PATH.parent.exists():
                    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

                # 2. If SQLite database exists and is non-empty, verify integrity & back up
                if DATABASE_PATH.exists() and DATABASE_PATH.stat().st_size > 0:
                    with _engine.connect() as conn:
                        result = conn.execute(text("PRAGMA integrity_check")).fetchone()
                        if result and result[0] != "ok":
                            error_msg = f"Database integrity check failed: {result[0]}"
                            logger.critical(error_msg)
                            raise DatabaseCorruptionError(error_msg)
                    _checkpoint_wal("PASSIVE")
                    _create_startup_backup()
            else:
                # PostgreSQL connectivity pre-check
                with _engine.connect() as conn:
                    conn.execute(text("SELECT 1"))

            # 3. Idempotent table creation & non-destructive column migrations
            Base.metadata.create_all(_engine)
            _ensure_schema_migrations(_engine)
            _DB_STATUS["initialized"] = True
            _DB_STATUS["last_error"] = None
            diag = diagnose_database_connection(ping=False)
            logger.info(
                "Database initialised (dialect=%s, driver=%s, host=%s, port=%s, user=%s)",
                diag["dialect"],
                diag["driver"],
                diag["host"],
                diag["port"],
                diag["username_masked"],
            )
        except DatabaseCorruptionError as exc:
            _DB_STATUS["initialized"] = False
            _DB_STATUS["last_error"] = str(exc)
            raise
        except Exception as exc:
            diag = diagnose_database_connection(ping=False)
            from utils.security import redact_secrets
            safe_err = redact_secrets(str(exc))
            _DB_STATUS["initialized"] = False
            _DB_STATUS["last_error"] = safe_err
            logger.error(
                "Failed to initialise database (dialect=%s, host=%s, port=%s, user=%s): %s",
                diag["dialect"],
                diag["host"],
                diag["port"],
                diag["username_masked"],
                safe_err,
            )
            raise


@contextmanager
def get_session() -> Generator[Session, None, None]:
    """
    Context manager that yields an SQLAlchemy Session.

    Automatically rolls back on exception and closes the session when the
    with-block exits.

    Example:
        with get_session() as session:
            user = session.get(User, 1)
    """
    session: Session = _SessionFactory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_engine() -> Engine:
    """Return the shared application engine (for migrations, testing, etc.)."""
    return _engine

