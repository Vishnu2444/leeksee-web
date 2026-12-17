"""
Tests for Subscriptions & Recurring Expenses service and UI.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.models import Base, SubscriptionCycle, SubscriptionStatus
from screens.subscriptions.subscriptions_screen import SubscriptionsView
from services.category_service import CategoryService
from services.profile_service import ProfileService
from services.subscription_service import SubscriptionService, advance_due_date
from services.transaction_service import TransactionService


@pytest.fixture(scope="function")
def sub_db(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def mock_get_session():
        session = Session()
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setattr("services.subscription_service.get_session", mock_get_session)
    monkeypatch.setattr("services.profile_service.get_session", mock_get_session)
    monkeypatch.setattr("services.category_service.get_session", mock_get_session)
    monkeypatch.setattr("services.transaction_service.get_session", mock_get_session)
    monkeypatch.setattr("database.database.get_session", mock_get_session)

    yield Session

    Base.metadata.drop_all(engine)
    engine.dispose()


def test_advance_due_date_calendar_clamping():
    assert advance_due_date(date(2026, 1, 31), SubscriptionCycle.MONTHLY.value) == date(2026, 2, 28)
    assert advance_due_date(date(2026, 1, 15), SubscriptionCycle.QUARTERLY.value) == date(2026, 4, 15)
    assert advance_due_date(date(2024, 2, 29), SubscriptionCycle.YEARLY.value) == date(2025, 2, 28)
    assert advance_due_date(date(2026, 5, 1), SubscriptionCycle.WEEKLY.value) == date(2026, 5, 8)


def test_subscription_burn_summary_and_filters(sub_db):
    prof = ProfileService()
    cats = CategoryService()
    subs = SubscriptionService()

    user = prof.create_user(name="Vichu", profession="Software Engineer")
    cat = cats.create_category(user.id, "Bills")
    today_d = date(2026, 12, 16)

    s1 = subs.create_subscription(
        user.id, "Netflix", "500", SubscriptionCycle.MONTHLY.value, today_d + timedelta(days=2), category_id=cat.id
    )
    s2 = subs.create_subscription(
        user.id, "Cloud Domain", "1200", SubscriptionCycle.YEARLY.value, today_d + timedelta(days=20), category_id=cat.id
    )
    s3 = subs.create_subscription(
        user.id, "Gym", "1000", SubscriptionCycle.MONTHLY.value, today_d + timedelta(days=1), status=SubscriptionStatus.PAUSED.value
    )

    summary = subs.get_burn_summary(user.id, today_date=today_d)
    # Monthly burn: 500 + (1200 / 12 = 100) = 600 INR = 60000 paise (paused Gym excluded)
    assert summary["monthly_burn_paise"] == 60000
    # Annual projection: (500*12) + 1200 = 7200 INR = 720000 paise
    assert summary["annual_projection_paise"] == 720000
    assert summary["active_count"] == 2
    assert summary["due_soon_count"] == 1
    assert summary["paused_count"] == 1

    assert len(subs.list_subscriptions(user.id, "ALL", today_date=today_d)) == 3
    assert len(subs.list_subscriptions(user.id, "ACTIVE", today_date=today_d)) == 2
    assert [s.id for s in subs.list_subscriptions(user.id, "DUE_SOON", today_date=today_d)] == [s1.id]
    assert [s.id for s in subs.list_subscriptions(user.id, "PAUSED", today_date=today_d)] == [s3.id]

    toggled = subs.toggle_status(s2.id, user.id)
    assert toggled.status == SubscriptionStatus.PAUSED.value


def test_subscription_log_now_and_startup_auto_log(sub_db):
    prof = ProfileService()
    cats = CategoryService()
    subs = SubscriptionService()
    txns = TransactionService()

    user = prof.create_user(name="Vichu", profession="Software Engineer")
    cat = cats.create_category(user.id, "Rent")
    today_d = date(2026, 12, 16)

    sub_due = subs.create_subscription(
        user.id, "Apartment Rent", "15000", SubscriptionCycle.MONTHLY.value, date(2026, 12, 15), category_id=cat.id, auto_log=True
    )
    sub_manual = subs.create_subscription(
        user.id, "OTT Pack", "299", SubscriptionCycle.MONTHLY.value, date(2026, 12, 25), category_id=cat.id, auto_log=False
    )

    # Startup auto-log should log sub_due once and advance due date to Jan 15, 2027
    logged = subs.process_due_subscriptions(user.id, today_date=today_d)
    assert len(logged) == 1
    assert logged[0].description == "Apartment Rent"
    assert logged[0].amount_paise == 1500000

    updated_due = subs.get_subscription(sub_due.id, user.id)
    assert updated_due.next_due_date == date(2027, 1, 15)
    assert updated_due.last_logged_date == date(2026, 12, 15)

    # Re-running startup auto-log on same date must not create duplicates
    assert subs.process_due_subscriptions(user.id, today_date=today_d) == []

    # One-tap Log Now on manual subscription
    manual_txn = subs.log_now(sub_manual.id, user.id, log_date=today_d)
    assert manual_txn.amount_paise == 29900
    assert len(txns.list_transactions(user_id=user.id)) == 2


def test_subscriptions_view_build_and_filters(sub_db):
    prof = ProfileService()
    subs = SubscriptionService()
    user = prof.create_user(name="Vichu", profession="Developer")
    subs.create_subscription(user.id, "Broadband", "799", SubscriptionCycle.MONTHLY.value, date.today())

    page = MagicMock()
    page.overlay = []
    view = SubscriptionsView()
    view.set_page(page)
    ctrl = view.build()
    assert ctrl is not None
    assert "799" in view._monthly_burn_text.value

    view._set_filter("DUE_SOON")
    assert view._active_filter == "DUE_SOON"
    assert len(view._cards_grid.controls) == 1
