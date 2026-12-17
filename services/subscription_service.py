"""
Leaksee — Subscriptions & Recurring Expenses Service.

Manages recurring bills, EMIs, OTT plans, and rent with:
- Monthly recurring burn & annual projection in deterministic integer paise math
- Filtering by All / Active / Due Soon / Paused
- One-tap Log Now into the main transaction ledger
- Automatic due-date transaction logging on app startup
"""

from __future__ import annotations

import calendar
import logging
from datetime import date, timedelta
from typing import Dict, List, Optional

from sqlalchemy.orm import joinedload

from database.database import get_session
from database.models import (
    Category,
    Subcategory,
    Subscription,
    SubscriptionCycle,
    SubscriptionStatus,
    Transaction,
    TransactionType,
)
from utils.validators import validate_amount_string, amount_to_paise

logger = logging.getLogger(__name__)

VALID_CYCLES = {c.value for c in SubscriptionCycle}
VALID_STATUSES = {s.value for s in SubscriptionStatus}
DUE_SOON_WINDOW_DAYS = 7


def _add_months(src: date, months: int) -> date:
    """Advance ``src`` by ``months`` calendar months, clamping to month-end."""
    total_months = (src.year * 12 + (src.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    max_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(src.day, max_day))


def advance_due_date(current_due: date, billing_cycle: str) -> date:
    """Return the next billing due date for the given cycle."""
    cycle = (billing_cycle or SubscriptionCycle.MONTHLY.value).upper()
    if cycle == SubscriptionCycle.WEEKLY.value:
        return current_due + timedelta(days=7)
    if cycle == SubscriptionCycle.QUARTERLY.value:
        return _add_months(current_due, 3)
    if cycle == SubscriptionCycle.YEARLY.value:
        return _add_months(current_due, 12)
    return _add_months(current_due, 1)


def _monthly_equivalent_paise(amount_paise: int, billing_cycle: str) -> int:
    """Normalize any billing cycle amount to an integer monthly burn in paise."""
    cycle = (billing_cycle or SubscriptionCycle.MONTHLY.value).upper()
    if cycle == SubscriptionCycle.WEEKLY.value:
        return round(amount_paise * 52 / 12)
    if cycle == SubscriptionCycle.QUARTERLY.value:
        return round(amount_paise / 3)
    if cycle == SubscriptionCycle.YEARLY.value:
        return round(amount_paise / 12)
    return amount_paise


def _annual_equivalent_paise(amount_paise: int, billing_cycle: str) -> int:
    """Normalize any billing cycle amount to an integer annual projection in paise."""
    cycle = (billing_cycle or SubscriptionCycle.MONTHLY.value).upper()
    if cycle == SubscriptionCycle.WEEKLY.value:
        return amount_paise * 52
    if cycle == SubscriptionCycle.QUARTERLY.value:
        return amount_paise * 4
    if cycle == SubscriptionCycle.YEARLY.value:
        return amount_paise
    return amount_paise * 12


class SubscriptionService:
    """Business logic for recurring subscriptions and automated due-date logging."""

    @staticmethod
    def _validate_name(name: str) -> str:
        cleaned = " ".join((name or "").strip().split())
        if not cleaned:
            raise ValueError("Subscription name cannot be empty.")
        if len(cleaned) > 120:
            raise ValueError("Subscription name must be 120 characters or fewer.")
        return cleaned

    @staticmethod
    def _validate_cycle(cycle: str) -> str:
        norm = (cycle or SubscriptionCycle.MONTHLY.value).strip().upper()
        if norm not in VALID_CYCLES:
            raise ValueError(f"Unsupported billing cycle '{cycle}'.")
        return norm

    def create_subscription(
        self,
        user_id: int,
        name: str,
        amount_str: str,
        billing_cycle: str = SubscriptionCycle.MONTHLY.value,
        next_due_date: Optional[date] = None,
        category_id: Optional[int] = None,
        subcategory_id: Optional[int] = None,
        auto_log: bool = True,
        notes: Optional[str] = None,
        status: str = SubscriptionStatus.ACTIVE.value,
    ) -> Subscription:
        clean_name = self._validate_name(name)
        dec_amt = validate_amount_string(amount_str)
        amount_paise = amount_to_paise(dec_amt)
        cycle = self._validate_cycle(billing_cycle)
        due = next_due_date or date.today()
        norm_status = (status or SubscriptionStatus.ACTIVE.value).strip().upper()
        if norm_status not in VALID_STATUSES:
            raise ValueError(f"Unsupported subscription status '{status}'.")

        with get_session() as session:
            if category_id is not None:
                cat = session.get(Category, category_id)
                if not cat or cat.user_id != user_id:
                    raise ValueError("Selected category is invalid.")
            if subcategory_id is not None:
                sub = session.get(Subcategory, subcategory_id)
                if not sub or (category_id is not None and sub.category_id != category_id):
                    raise ValueError("Selected subcategory is invalid.")

            sub_obj = Subscription(
                user_id=user_id,
                name=clean_name,
                amount_paise=amount_paise,
                billing_cycle=cycle,
                next_due_date=due,
                category_id=category_id,
                subcategory_id=subcategory_id,
                status=norm_status,
                auto_log=bool(auto_log),
                notes=(notes or "").strip() or None,
            )
            session.add(sub_obj)
            session.commit()
            session.refresh(sub_obj)
            return self.get_subscription(sub_obj.id, user_id) or sub_obj

    def get_subscription(self, sub_id: int, user_id: int) -> Optional[Subscription]:
        with get_session() as session:
            return (
                session.query(Subscription)
                .options(joinedload(Subscription.category), joinedload(Subscription.subcategory))
                .filter(Subscription.id == sub_id, Subscription.user_id == user_id)
                .first()
            )

    def update_subscription(
        self,
        sub_id: int,
        user_id: int,
        name: Optional[str] = None,
        amount_str: Optional[str] = None,
        billing_cycle: Optional[str] = None,
        next_due_date: Optional[date] = None,
        category_id: Optional[int] = None,
        subcategory_id: Optional[int] = None,
        clear_category: bool = False,
        clear_subcategory: bool = False,
        auto_log: Optional[bool] = None,
        status: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Subscription:
        with get_session() as session:
            sub_obj = (
                session.query(Subscription)
                .filter(Subscription.id == sub_id, Subscription.user_id == user_id)
                .first()
            )
            if not sub_obj:
                raise ValueError("Subscription not found.")

            if name is not None:
                sub_obj.name = self._validate_name(name)
            if amount_str is not None:
                sub_obj.amount_paise = amount_to_paise(validate_amount_string(amount_str))
            if billing_cycle is not None:
                sub_obj.billing_cycle = self._validate_cycle(billing_cycle)
            if next_due_date is not None:
                sub_obj.next_due_date = next_due_date
            if clear_category:
                sub_obj.category_id = None
                sub_obj.subcategory_id = None
            elif category_id is not None:
                cat = session.get(Category, category_id)
                if not cat or cat.user_id != user_id:
                    raise ValueError("Selected category is invalid.")
                sub_obj.category_id = category_id
            if clear_subcategory:
                sub_obj.subcategory_id = None
            elif subcategory_id is not None:
                sub = session.get(Subcategory, subcategory_id)
                if not sub:
                    raise ValueError("Selected subcategory is invalid.")
                sub_obj.subcategory_id = subcategory_id
            if auto_log is not None:
                sub_obj.auto_log = bool(auto_log)
            if status is not None:
                norm_status = status.strip().upper()
                if norm_status not in VALID_STATUSES:
                    raise ValueError(f"Unsupported subscription status '{status}'.")
                sub_obj.status = norm_status
            if notes is not None:
                sub_obj.notes = notes.strip() or None

            session.commit()
            return self.get_subscription(sub_id, user_id) or sub_obj

    def toggle_status(self, sub_id: int, user_id: int) -> Subscription:
        with get_session() as session:
            sub_obj = (
                session.query(Subscription)
                .filter(Subscription.id == sub_id, Subscription.user_id == user_id)
                .first()
            )
            if not sub_obj:
                raise ValueError("Subscription not found.")
            sub_obj.status = (
                SubscriptionStatus.PAUSED.value
                if sub_obj.status == SubscriptionStatus.ACTIVE.value
                else SubscriptionStatus.ACTIVE.value
            )
            session.commit()
            return self.get_subscription(sub_id, user_id) or sub_obj

    def delete_subscription(self, sub_id: int, user_id: int) -> bool:
        with get_session() as session:
            sub_obj = (
                session.query(Subscription)
                .filter(Subscription.id == sub_id, Subscription.user_id == user_id)
                .first()
            )
            if not sub_obj:
                return False
            session.delete(sub_obj)
            session.commit()
            return True

    def list_subscriptions(
        self,
        user_id: int,
        filter_status: str = "ALL",
        today_date: Optional[date] = None,
    ) -> List[Subscription]:
        ref_today = today_date or date.today()
        due_cutoff = ref_today + timedelta(days=DUE_SOON_WINDOW_DAYS)
        f_key = (filter_status or "ALL").strip().upper()

        with get_session() as session:
            items = (
                session.query(Subscription)
                .options(joinedload(Subscription.category), joinedload(Subscription.subcategory))
                .filter(Subscription.user_id == user_id)
                .order_by(Subscription.next_due_date.asc(), Subscription.id.asc())
                .all()
            )

        if f_key == "ACTIVE":
            return [s for s in items if s.status == SubscriptionStatus.ACTIVE.value]
        if f_key == "PAUSED":
            return [s for s in items if s.status == SubscriptionStatus.PAUSED.value]
        if f_key == "DUE_SOON":
            return [
                s
                for s in items
                if s.status == SubscriptionStatus.ACTIVE.value and s.next_due_date <= due_cutoff
            ]
        return items

    def get_burn_summary(
        self,
        user_id: int,
        today_date: Optional[date] = None,
    ) -> Dict[str, int]:
        ref_today = today_date or date.today()
        due_cutoff = ref_today + timedelta(days=DUE_SOON_WINDOW_DAYS)
        all_subs = self.list_subscriptions(user_id, "ALL", today_date=ref_today)

        monthly_burn_paise = 0
        annual_projection_paise = 0
        active_count = 0
        due_soon_count = 0
        paused_count = 0

        for sub in all_subs:
            if sub.status == SubscriptionStatus.ACTIVE.value:
                active_count += 1
                monthly_burn_paise += _monthly_equivalent_paise(sub.amount_paise, sub.billing_cycle)
                annual_projection_paise += _annual_equivalent_paise(sub.amount_paise, sub.billing_cycle)
                if sub.next_due_date <= due_cutoff:
                    due_soon_count += 1
            else:
                paused_count += 1

        return {
            "monthly_burn_paise": monthly_burn_paise,
            "annual_projection_paise": annual_projection_paise,
            "active_count": active_count,
            "due_soon_count": due_soon_count,
            "paused_count": paused_count,
            "total_count": len(all_subs),
        }

    def log_now(
        self,
        sub_id: int,
        user_id: int,
        log_date: Optional[date] = None,
    ) -> Transaction:
        """
        Immediately log one expense transaction for the subscription into the ledger
        and advance ``next_due_date`` to the following cycle.
        """
        tx_date = log_date or date.today()
        with get_session() as session:
            sub_obj = (
                session.query(Subscription)
                .filter(Subscription.id == sub_id, Subscription.user_id == user_id)
                .first()
            )
            if not sub_obj:
                raise ValueError("Subscription not found.")

            txn = Transaction(
                user_id=user_id,
                category_id=sub_obj.category_id,
                subcategory_id=sub_obj.subcategory_id,
                amount_paise=sub_obj.amount_paise,
                transaction_type=TransactionType.EXPENSE,
                description=sub_obj.name,
                transaction_date=tx_date,
                notes=f"Recurring ({sub_obj.billing_cycle.title()}){': ' + sub_obj.notes if sub_obj.notes else ''}",
            )
            session.add(txn)

            base_due = sub_obj.next_due_date if sub_obj.next_due_date > tx_date else max(sub_obj.next_due_date, tx_date)
            # Advance past the logged cycle cleanly
            next_due = advance_due_date(sub_obj.next_due_date, sub_obj.billing_cycle)
            if next_due <= tx_date:
                next_due = advance_due_date(tx_date, sub_obj.billing_cycle)
            sub_obj.last_logged_date = tx_date
            sub_obj.next_due_date = next_due

            session.commit()
            session.refresh(txn)
            return txn

    def process_due_subscriptions(
        self,
        user_id: int,
        today_date: Optional[date] = None,
        max_catchup_cycles: int = 12,
    ) -> List[Transaction]:
        """
        Automatically log transactions for active subscriptions whose ``next_due_date``
        is on or before ``today_date`` when ``auto_log`` is enabled.
        """
        ref_today = today_date or date.today()
        logged: List[Transaction] = []

        with get_session() as session:
            due_subs = (
                session.query(Subscription)
                .filter(
                    Subscription.user_id == user_id,
                    Subscription.status == SubscriptionStatus.ACTIVE.value,
                    Subscription.auto_log == True,  # noqa: E712
                    Subscription.next_due_date <= ref_today,
                )
                .order_by(Subscription.next_due_date.asc(), Subscription.id.asc())
                .all()
            )

            for sub_obj in due_subs:
                cycles = 0
                while sub_obj.next_due_date <= ref_today and cycles < max_catchup_cycles:
                    due_dt = sub_obj.next_due_date
                    if sub_obj.last_logged_date == due_dt:
                        sub_obj.next_due_date = advance_due_date(due_dt, sub_obj.billing_cycle)
                        cycles += 1
                        continue

                    txn = Transaction(
                        user_id=user_id,
                        category_id=sub_obj.category_id,
                        subcategory_id=sub_obj.subcategory_id,
                        amount_paise=sub_obj.amount_paise,
                        transaction_type=TransactionType.EXPENSE,
                        description=sub_obj.name,
                        transaction_date=due_dt,
                        notes=f"Auto-logged recurring ({sub_obj.billing_cycle.title()})",
                    )
                    session.add(txn)
                    logged.append(txn)
                    sub_obj.last_logged_date = due_dt
                    sub_obj.next_due_date = advance_due_date(due_dt, sub_obj.billing_cycle)
                    cycles += 1

            if logged:
                session.commit()
                for txn in logged:
                    session.refresh(txn)

        return logged
