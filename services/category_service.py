"""
Spendora — Category service.

Manages category and subcategory CRUD, seeding from profession suggestions,
and the AI-suggestion acceptance flow.

Key invariant: AI suggestions and system-seeded categories are NEVER applied
automatically. The user must explicitly accept them (via the onboarding flow
or the Personalization screen).
"""

from __future__ import annotations

import calendar
import logging
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import func

from database.database import get_session
from database.models import Category, CategorySource, Subcategory, Transaction, TransactionType, User
from database.repositories.category_repository import CategoryRepository
from utils.security import assert_record_owner
from utils.validators import amount_to_paise, validate_amount_string, validate_category_name
from config.settings import PROFESSION_CATEGORY_SUGGESTIONS

logger = logging.getLogger(__name__)


class CategoryService:
    """Service for category and subcategory operations."""

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def list_categories(self, user_id: int) -> List[Category]:
        """Return all active categories for a user (with subcategories loaded)."""
        with get_session() as session:
            repo = CategoryRepository(session)
            cats = repo.list_for_user(user_id, active_only=True)
            # Expunge all to make usable outside session, filtering to active subcategories.
            for cat in cats:
                active_subs = [s for s in cat.subcategories if s.is_active]
                session.expunge(cat)
                cat.subcategories = active_subs
            return cats

    def get_user_categories(self, user_id: int) -> List[Category]:
        """Return all active categories for a user (alias for list_categories)."""
        return self.list_categories(user_id)

    def get_category(self, category_id: int, user_id: Optional[int] = None) -> Optional[Category]:
        """Return a single category by id (enforcing ownership when user_id is given)."""
        with get_session() as session:
            repo = CategoryRepository(session)
            cat = repo.get_by_id(category_id)
            if cat:
                if user_id is not None:
                    assert_record_owner(cat.user_id, user_id, resource="category")
                session.expunge(cat)
            return cat

    # ------------------------------------------------------------------
    # Suggestions
    # ------------------------------------------------------------------

    def get_suggestions_for_profession(self, profession: str) -> List[dict]:
        """
        Return the list of category suggestion dicts for a given profession.

        Returns suggestion metadata only — nothing is written to the DB here.
        The user must explicitly accept suggestions via accept_suggestions().
        """
        return PROFESSION_CATEGORY_SUGGESTIONS.get(
            profession,
            PROFESSION_CATEGORY_SUGGESTIONS.get("Other", [])
        )

    def accept_suggestions(
        self,
        user_id: int,
        accepted_suggestions: List[dict],
        source: CategorySource = CategorySource.SYSTEM,
    ) -> List[Category]:
        """
        Persist accepted category suggestions.

        Each item in accepted_suggestions should be a dict matching the
        PROFESSION_CATEGORY_SUGGESTIONS format:
            {
                "name": str,
                "icon": str,
                "color": str,
                "subcategories": List[str],
            }

        Subcategory strings that were accepted are also persisted.
        """
        if not accepted_suggestions:
            return []

        categories: List[Category] = []

        with get_session() as session:
            repo = CategoryRepository(session)

            for suggestion in accepted_suggestions:
                name = validate_category_name(suggestion.get("name", ""))

                # Avoid duplicates: skip if a category with this name already exists.
                existing = repo.get_by_name(user_id, name)
                if existing is not None:
                    logger.info("Category %r already exists for user %d — skipping.", name, user_id)
                    categories.append(existing)
                    continue

                cat = Category(
                    user_id=user_id,
                    name=name,
                    color=suggestion.get("color"),
                    icon=suggestion.get("icon"),
                    source=source,
                    is_active=True,
                )
                repo.create(cat)

                # Persist accepted subcategories.
                sub_names: List[str] = suggestion.get("subcategories", [])
                for sub_name_raw in sub_names:
                    try:
                        sub_name = validate_category_name(sub_name_raw)
                    except ValueError:
                        logger.warning("Skipping invalid subcategory name %r", sub_name_raw)
                        continue

                    sub = Subcategory(
                        category_id=cat.id,
                        name=sub_name,
                        source=source,
                        is_active=True,
                    )
                    repo.create_subcategory(sub)

                categories.append(cat)

            session.commit()

            # Expunge for use outside session.
            for cat in categories:
                try:
                    for sub in cat.subcategories:
                        session.expunge(sub)
                    session.expunge(cat)
                except Exception:
                    pass  # Already expunged (duplicate branch).

        logger.info("Accepted %d category suggestions for user %d", len(categories), user_id)
        return categories

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------

    def create_category(
        self,
        user_id: int,
        name: str,
        color: Optional[str] = None,
        icon: Optional[str] = None,
    ) -> Category:
        """Create a user-defined category."""
        clean_name = validate_category_name(name)

        with get_session() as session:
            repo = CategoryRepository(session)

            existing = repo.get_by_name(user_id, clean_name)
            if existing is not None:
                raise ValueError(f"A category named '{clean_name}' already exists.")

            cat = Category(
                user_id=user_id,
                name=clean_name,
                color=color,
                icon=icon,
                source=CategorySource.USER,
                is_active=True,
            )
            repo.create(cat)
            session.commit()
            session.refresh(cat)
            session.expunge(cat)

        return cat

    def create_subcategory(self, category_id: int, name: str, user_id: Optional[int] = None) -> Subcategory:
        """Create a user-defined subcategory under an existing category."""
        clean_name = validate_category_name(name)

        with get_session() as session:
            repo = CategoryRepository(session)

            cat = repo.get_by_id(category_id)
            if cat is None:
                raise ValueError(f"Category {category_id} not found.")
            if user_id is not None:
                assert_record_owner(cat.user_id, user_id, resource="category")

            sub = Subcategory(
                category_id=category_id,
                name=clean_name,
                source=CategorySource.USER,
                is_active=True,
            )
            repo.create_subcategory(sub)
            session.commit()
            session.refresh(sub)
            session.expunge(sub)

        return sub

    # ------------------------------------------------------------------
    # Update
    # ------------------------------------------------------------------

    def update_category(
        self,
        category_id: int,
        name: Optional[str] = None,
        color: Optional[str] = None,
        icon: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Category:
        """Update category name, color, and/or icon."""
        with get_session() as session:
            repo = CategoryRepository(session)
            cat = repo.get_by_id(category_id)
            if cat is None:
                raise ValueError(f"Category {category_id} not found.")
            if user_id is not None:
                assert_record_owner(cat.user_id, user_id, resource="category")

            if name is not None:
                clean_name = validate_category_name(name)
                existing = repo.get_by_name(cat.user_id, clean_name)
                if existing is not None and existing.id != category_id:
                    raise ValueError(f"A category named '{clean_name}' already exists.")
                cat.name = clean_name

            if color is not None:
                cat.color = color

            if icon is not None:
                cat.icon = icon

            repo.update(cat)
            session.commit()
            session.refresh(cat)
            session.expunge(cat)

        return cat

    def rename_category(self, category_id: int, new_name: str, user_id: Optional[int] = None) -> Category:
        """Rename an existing category."""
        return self.update_category(category_id, name=new_name, user_id=user_id)

    def rename_subcategory(self, subcategory_id: int, new_name: str, user_id: Optional[int] = None) -> Subcategory:
        """Rename an existing subcategory."""
        clean_name = validate_category_name(new_name)

        with get_session() as session:
            repo = CategoryRepository(session)
            sub = repo.get_subcategory_by_id(subcategory_id)
            if sub is None:
                raise ValueError(f"Subcategory {subcategory_id} not found.")
            if user_id is not None:
                parent = repo.get_by_id(sub.category_id)
                assert_record_owner(parent.user_id if parent else None, user_id, resource="subcategory")
            sub.name = clean_name
            repo.update_subcategory(sub)
            session.commit()
            session.refresh(sub)
            session.expunge(sub)

        return sub

    # ------------------------------------------------------------------
    # Monthly Budgets (Category & Subcategory)
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_budget_paise(budget_str: Optional[str], currency: str = "INR") -> Optional[int]:
        raw = (budget_str or "").strip()
        if not raw:
            return None
        cleaned = raw.replace(",", "").replace("₹", "").replace("$", "").replace("€", "").replace("£", "").strip()
        try:
            if Decimal(cleaned) == 0:
                return None
        except Exception:
            pass
        dec = validate_amount_string(cleaned, currency)
        return amount_to_paise(dec, currency)

    def set_category_budget(
        self,
        category_id: int,
        user_id: int,
        budget_str: Optional[str],
        currency: str = "INR",
    ) -> Category:
        """Set or clear a monthly spending budget (in minor units) for a category."""
        budget_paise = self._parse_budget_paise(budget_str, currency)
        with get_session() as session:
            repo = CategoryRepository(session)
            cat = repo.get_by_id(category_id)
            if cat is None:
                raise ValueError(f"Category {category_id} not found.")
            assert_record_owner(cat.user_id, user_id, resource="category")
            cat.monthly_budget_paise = budget_paise
            repo.update(cat)
            session.commit()
            session.refresh(cat)
            session.expunge(cat)
        return cat

    def set_subcategory_budget(
        self,
        subcategory_id: int,
        user_id: int,
        budget_str: Optional[str],
        currency: str = "INR",
    ) -> Subcategory:
        """Set or clear a monthly spending budget for a subcategory (verifying parent owner)."""
        budget_paise = self._parse_budget_paise(budget_str, currency)
        with get_session() as session:
            repo = CategoryRepository(session)
            sub = repo.get_subcategory_by_id(subcategory_id)
            if sub is None:
                raise ValueError(f"Subcategory {subcategory_id} not found.")
            parent = repo.get_by_id(sub.category_id)
            if parent is None:
                raise ValueError("Parent category not found.")
            assert_record_owner(parent.user_id, user_id, resource="subcategory")
            sub.monthly_budget_paise = budget_paise
            repo.update_subcategory(sub)
            session.commit()
            session.refresh(sub)
            session.expunge(sub)
        return sub

    def get_monthly_budget_summary(
        self,
        user_id: int,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Return category & subcategory monthly budget allocations vs actual expenses."""
        today_d = date.today()
        yr = year or today_d.year
        mo = month or today_d.month
        _, last_day = calendar.monthrange(yr, mo)
        start_d = date(yr, mo, 1)
        end_d = date(yr, mo, last_day)

        with get_session() as session:
            user = session.get(User, user_id)
            currency = user.currency if user else "INR"
            overall_income_paise = (user.monthly_income_paise or 0) if user else 0

            repo = CategoryRepository(session)
            cats = repo.list_for_user(user_id, active_only=True)

            cat_spent_rows = (
                session.query(Transaction.category_id, func.coalesce(func.sum(Transaction.amount_paise), 0))
                .filter(
                    Transaction.user_id == user_id,
                    Transaction.transaction_type == TransactionType.EXPENSE,
                    Transaction.transaction_date >= start_d,
                    Transaction.transaction_date <= end_d,
                )
                .group_by(Transaction.category_id)
                .all()
            )
            cat_spent_map = {cid: int(total or 0) for cid, total in cat_spent_rows if cid is not None}

            sub_spent_rows = (
                session.query(Transaction.subcategory_id, func.coalesce(func.sum(Transaction.amount_paise), 0))
                .filter(
                    Transaction.user_id == user_id,
                    Transaction.transaction_type == TransactionType.EXPENSE,
                    Transaction.transaction_date >= start_d,
                    Transaction.transaction_date <= end_d,
                    Transaction.subcategory_id.isnot(None),
                )
                .group_by(Transaction.subcategory_id)
                .all()
            )
            sub_spent_map = {sid: int(total or 0) for sid, total in sub_spent_rows if sid is not None}

            total_month_spent = sum(int(total or 0) for _, total in cat_spent_rows)

            cat_items: List[Dict[str, Any]] = []
            allocated_cat_total = 0
            allocated_sub_total = 0

            for cat in cats:
                c_budget = cat.monthly_budget_paise
                if c_budget:
                    allocated_cat_total += c_budget
                c_spent = cat_spent_map.get(cat.id, 0)
                c_rem = (c_budget - c_spent) if c_budget else None
                c_pct = round((c_spent / c_budget) * 100.0, 1) if (c_budget and c_budget > 0) else 0.0

                sub_items: List[Dict[str, Any]] = []
                cat_sub_allocated = 0
                for sub in sorted((s for s in cat.subcategories if s.is_active), key=lambda x: x.name.lower()):
                    s_budget = sub.monthly_budget_paise
                    if s_budget:
                        cat_sub_allocated += s_budget
                        allocated_sub_total += s_budget
                    s_spent = sub_spent_map.get(sub.id, 0)
                    s_rem = (s_budget - s_spent) if s_budget else None
                    s_pct = round((s_spent / s_budget) * 100.0, 1) if (s_budget and s_budget > 0) else 0.0
                    sub_items.append({
                        "id": sub.id,
                        "category_id": cat.id,
                        "name": sub.name,
                        "budget_paise": s_budget,
                        "spent_paise": s_spent,
                        "remaining_paise": s_rem,
                        "pct_used": s_pct,
                        "is_over": bool(s_budget and s_spent > s_budget),
                    })

                cat_items.append({
                    "id": cat.id,
                    "name": cat.name,
                    "color": cat.color or "#4ECDC4",
                    "icon": cat.icon or "tag",
                    "budget_paise": c_budget,
                    "spent_paise": c_spent,
                    "remaining_paise": c_rem,
                    "pct_used": c_pct,
                    "is_over": bool(c_budget and c_spent > c_budget),
                    "subcategory_budget_sum_paise": cat_sub_allocated,
                    "subcategories": sub_items,
                })

            return {
                "year": yr,
                "month": mo,
                "currency": currency,
                "overall_target_paise": overall_income_paise,
                "allocated_category_budget_paise": allocated_cat_total,
                "allocated_subcategory_budget_paise": allocated_sub_total,
                "total_spent_paise": total_month_spent,
                "categories": cat_items,
            }

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------

    def delete_category(self, category_id: int, soft: bool = True, user_id: Optional[int] = None) -> None:
        """
        Delete (or soft-delete) a category.
        Soft-delete preserves transaction history; hard-delete removes the record.
        """
        with get_session() as session:
            repo = CategoryRepository(session)
            cat = repo.get_by_id(category_id)
            if cat is None:
                raise ValueError(f"Category {category_id} not found.")
            if user_id is not None:
                assert_record_owner(cat.user_id, user_id, resource="category")
            if soft:
                repo.soft_delete(cat)
            else:
                repo.hard_delete(cat)
            session.commit()

    def delete_subcategory(self, subcategory_id: int, soft: bool = True, user_id: Optional[int] = None) -> None:
        """Delete (or soft-delete) a subcategory."""
        with get_session() as session:
            repo = CategoryRepository(session)
            sub = repo.get_subcategory_by_id(subcategory_id)
            if sub is None:
                raise ValueError(f"Subcategory {subcategory_id} not found.")
            if user_id is not None:
                parent = repo.get_by_id(sub.category_id)
                assert_record_owner(parent.user_id if parent else None, user_id, resource="subcategory")
            if soft:
                repo.soft_delete_subcategory(sub)
            else:
                repo.hard_delete_subcategory(sub)
            session.commit()

