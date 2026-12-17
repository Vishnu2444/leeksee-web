"""
One-time non-destructive migration script: Local SQLite -> Supabase PostgreSQL.

Preserves all 6 relational tables (users, categories, subcategories, transactions,
user_preferences, subscriptions), foreign key relationships, exact integer paise
balances/amounts, and resets PostgreSQL ID sequences after import.

The source SQLite database is opened strictly read-only and never modified.

Usage:
    python scripts/migrate_sqlite_to_postgres.py \
        --sqlite-path data/leaksee.db \
        --auth-uid <supabase-auth-user-uuid> \
        --email you@example.com
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# Ensure project root is importable
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.models import (  # noqa: E402
    Base,
    Category,
    Subcategory,
    Subscription,
    Transaction,
    User,
    UserPreference,
)
from utils.storage import normalize_postgres_url  # noqa: E402

TABLES_IN_ORDER = (
    ("users", User),
    ("categories", Category),
    ("subcategories", Subcategory),
    ("transactions", Transaction),
    ("user_preferences", UserPreference),
    ("subscriptions", Subscription),
)


def migrate_sqlite_to_postgres(
    *,
    sqlite_path: Path,
    database_url: str,
    auth_uid: Optional[str] = None,
    email: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, int]:
    """Copy all relational records from SQLite to PostgreSQL without modifying SQLite."""
    resolved_sqlite = sqlite_path.resolve()
    if not resolved_sqlite.exists():
        raise FileNotFoundError(f"Source SQLite database not found: {resolved_sqlite}")

    pg_url = normalize_postgres_url(database_url)
    if not pg_url.startswith("postgresql"):
        raise ValueError("Target database URL must be a PostgreSQL connection string.")

    sqlite_engine = create_engine(
        f"sqlite:///{resolved_sqlite.as_posix()}?mode=ro",
        future=True,
        connect_args={"uri": True},
    )
    pg_engine = create_engine(
        pg_url,
        future=True,
        pool_pre_ping=True,
    )

    # Ensure PostgreSQL tables exist (idempotent CREATE TABLE IF NOT EXISTS)
    Base.metadata.create_all(bind=pg_engine)

    SqliteSession = sessionmaker(bind=sqlite_engine, future=True)
    PgSession = sessionmaker(bind=pg_engine, future=True)

    counts: Dict[str, int] = {}

    try:
        with SqliteSession() as src, PgSession() as dst:
            existing_users = dst.query(User).count()
            if existing_users > 0:
                raise RuntimeError(
                    f"Target PostgreSQL already contains {existing_users} user(s). "
                    "Aborting to prevent ID conflicts or overwriting live production data."
                )

            users = src.query(User).order_by(User.id.asc()).all()
            cats = src.query(Category).order_by(Category.id.asc()).all()
            subs = src.query(Subcategory).order_by(Subcategory.id.asc()).all()
            txns = src.query(Transaction).order_by(Transaction.id.asc()).all()
            prefs = src.query(UserPreference).order_by(UserPreference.id.asc()).all()
            subscriptions = src.query(Subscription).order_by(Subscription.id.asc()).all()

            counts = {
                "users": len(users),
                "categories": len(cats),
                "subcategories": len(subs),
                "transactions": len(txns),
                "user_preferences": len(prefs),
                "subscriptions": len(subscriptions),
            }

            if dry_run:
                return counts

            for idx, u in enumerate(users):
                assigned_uid = u.auth_uid
                assigned_email = u.email
                if idx == 0:
                    if auth_uid:
                        assigned_uid = auth_uid.strip()
                    if email:
                        assigned_email = email.strip().lower()
                dst.add(
                    User(
                        id=u.id,
                        auth_uid=assigned_uid,
                        email=assigned_email,
                        name=u.name,
                        profession=u.profession,
                        profession_custom=u.profession_custom,
                        monthly_income_paise=u.monthly_income_paise,
                        fixed_expenses_paise=u.fixed_expenses_paise,
                        currency=u.currency,
                        is_onboarding_complete=u.is_onboarding_complete,
                        created_at=u.created_at,
                        updated_at=u.updated_at,
                    )
                )
            dst.flush()

            for c in cats:
                dst.add(
                    Category(
                        id=c.id,
                        user_id=c.user_id,
                        name=c.name,
                        color=c.color,
                        icon=c.icon,
                        source=c.source,
                        monthly_budget_paise=c.monthly_budget_paise,
                        is_active=c.is_active,
                        created_at=c.created_at,
                        updated_at=c.updated_at,
                    )
                )
            dst.flush()

            for s in subs:
                dst.add(
                    Subcategory(
                        id=s.id,
                        category_id=s.category_id,
                        name=s.name,
                        source=s.source,
                        monthly_budget_paise=s.monthly_budget_paise,
                        is_active=s.is_active,
                        created_at=s.created_at,
                    )
                )
            dst.flush()

            for t in txns:
                dst.add(
                    Transaction(
                        id=t.id,
                        user_id=t.user_id,
                        category_id=t.category_id,
                        subcategory_id=t.subcategory_id,
                        amount_paise=t.amount_paise,
                        transaction_type=t.transaction_type,
                        description=t.description,
                        transaction_date=t.transaction_date,
                        notes=t.notes,
                        created_at=t.created_at,
                        updated_at=t.updated_at,
                    )
                )

            for p in prefs:
                dst.add(
                    UserPreference(
                        id=p.id,
                        user_id=p.user_id,
                        key=p.key,
                        value=p.value,
                        updated_at=p.updated_at,
                    )
                )

            for sub_rec in subscriptions:
                dst.add(
                    Subscription(
                        id=sub_rec.id,
                        user_id=sub_rec.user_id,
                        category_id=sub_rec.category_id,
                        subcategory_id=sub_rec.subcategory_id,
                        name=sub_rec.name,
                        amount_paise=sub_rec.amount_paise,
                        billing_cycle=sub_rec.billing_cycle,
                        next_due_date=sub_rec.next_due_date,
                        status=sub_rec.status,
                        auto_log=sub_rec.auto_log,
                        last_logged_date=sub_rec.last_logged_date,
                        notes=sub_rec.notes,
                        created_at=sub_rec.created_at,
                        updated_at=sub_rec.updated_at,
                    )
                )

            dst.commit()

        # Reset PostgreSQL sequences to max(id)
        with pg_engine.begin() as conn:
            for table_name, _ in TABLES_IN_ORDER:
                conn.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), true)"
                    )
                )
        return counts
    finally:
        sqlite_engine.dispose()
        pg_engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate Leaksee SQLite data to Supabase PostgreSQL.")
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=PROJECT_ROOT / "data" / "leaksee.db",
        help="Path to source SQLite database (default: data/leaksee.db).",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="Target PostgreSQL connection string (defaults to DATABASE_URL env var).",
    )
    parser.add_argument(
        "--auth-uid",
        default=None,
        help="Optional Supabase auth.users.id UUID to bind to the imported primary profile.",
    )
    parser.add_argument(
        "--email",
        default=None,
        help="Optional email address to bind to the imported primary profile.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect counts without writing to PostgreSQL.",
    )
    args = parser.parse_args()

    if not args.database_url:
        print("Error: --database-url or DATABASE_URL environment variable is required.", file=sys.stderr)
        return 1

    counts = migrate_sqlite_to_postgres(
        sqlite_path=args.sqlite_path,
        database_url=args.database_url,
        auth_uid=args.auth_uid,
        email=args.email,
        dry_run=args.dry_run,
    )
    action = "Dry-run verified" if args.dry_run else "Migrated"
    print(f"{action} records from {args.sqlite_path}: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
