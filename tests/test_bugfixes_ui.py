"""
Regression tests for user-reported UI & functionality fixes:
1. Saved transaction time shows real local save time (not 12:00 AM).
2. Subcategory dropdown/chips appear below Category in Add Expense & Add Income and persist.
3. Unused Settings options (Cloud AI, AI Peer Insights, AI Voice & Floating Bar) are removed.
4. Insights tab filter rows support horizontal scrolling.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import flet as ft
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.models import Base
from screens.analytics.analytics_screen import AnalyticsView
from screens.dashboard.dashboard_screen import DashboardView
from screens.personalization.personalization_screen import PersonalizationView
from screens.transactions.add_edit_transaction_screen import AddEditTransactionView
from screens.transactions.transactions_screen import TransactionsView
from services.category_service import CategoryService
from services.profile_service import ProfileService
from services.transaction_service import TransactionService
from utils.formatting import format_saved_time


@pytest.fixture(scope="function")
def isolated_db(monkeypatch):
    """Isolated in-memory SQLite database patched into all services."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    from contextlib import contextmanager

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

    monkeypatch.setattr("services.profile_service.get_session", mock_get_session)
    monkeypatch.setattr("services.category_service.get_session", mock_get_session)
    monkeypatch.setattr("services.transaction_service.get_session", mock_get_session)
    monkeypatch.setattr("services.calculation_service.get_session", mock_get_session)
    monkeypatch.setattr("services.analytics_service.get_session", mock_get_session)
    monkeypatch.setattr("database.database.get_session", mock_get_session)

    yield Session

    Base.metadata.drop_all(engine)
    engine.dispose()


def _collect_texts(control) -> list[str]:
    """Recursively collect all string values from ft.Text controls."""
    found: list[str] = []
    if isinstance(control, ft.Text) and control.value is not None:
        found.append(str(control.value))
    if hasattr(control, "content") and control.content is not None:
        found.extend(_collect_texts(control.content))
    if hasattr(control, "controls") and control.controls:
        for child in control.controls:
            found.extend(_collect_texts(child))
    return found


def _collect_scrollable_rows(control) -> list[ft.Row]:
    """Recursively collect ft.Row controls that have scrolling enabled."""
    found: list[ft.Row] = []
    if isinstance(control, ft.Row) and getattr(control, "scroll", None) is not None:
        found.append(control)
    if hasattr(control, "content") and control.content is not None:
        found.extend(_collect_scrollable_rows(control.content))
    if hasattr(control, "controls") and control.controls:
        for child in control.controls:
            found.extend(_collect_scrollable_rows(child))
    return found


def test_format_saved_time_converts_utc_to_local():
    utc_dt = datetime(2026, 12, 8, 9, 15, 0)
    expected = utc_dt.replace(tzinfo=timezone.utc).astimezone().strftime("%I:%M %p")
    assert format_saved_time(utc_dt) == expected
    assert format_saved_time(None, fallback_date=date(2026, 12, 8)) == "08 Dec 2026"
    assert format_saved_time(None) == "Logged"


def test_transactions_view_displays_real_saved_time(isolated_db):
    prof_service = ProfileService()
    cat_service = CategoryService()
    txn_service = TransactionService()

    user = prof_service.create_user(name="Vishnu", profession="Developer")
    cat = cat_service.create_category(user.id, "Food")
    txn = txn_service.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="250.00",
        transaction_date=date.today(),
        category_id=cat.id,
        description="Lunch",
    )

    # Set a specific non-midnight UTC created_at timestamp
    target_utc = datetime(2026, 12, 8, 9, 42, 0)
    with isolated_db() as session:
        db_txn = session.get(type(txn), txn.id)
        db_txn.created_at = target_utc
        session.commit()

    expected_time = target_utc.replace(tzinfo=timezone.utc).astimezone().strftime("%I:%M %p")

    txns_view = TransactionsView()
    txns_view.build()
    txns_view.refresh()

    rendered_texts = _collect_texts(txns_view._grouped_column)
    assert expected_time in rendered_texts


@pytest.mark.parametrize("txn_type", ["EXPENSE", "INCOME"])
def test_quick_add_modal_includes_and_saves_subcategory(isolated_db, txn_type):
    prof_service = ProfileService()
    cat_service = CategoryService()
    txn_service = TransactionService()

    user = prof_service.create_user(name="Vishnu", profession="Developer")
    cat1 = cat_service.create_category(user.id, "Entertainment")
    sub1 = cat_service.create_subcategory(cat1.id, "Movies")
    cat2 = cat_service.create_category(user.id, "Food")
    sub2 = cat_service.create_subcategory(cat2.id, "Groceries")

    page = MagicMock()
    page.overlay = []
    dash = DashboardView()
    dash.set_page(page)
    dash.build()

    dash._open_quick_add_modal(txn_type=txn_type)
    assert len(page.overlay) == 1
    dialog = page.overlay[0]
    controls = dialog.content.content.controls

    # Order: Amount, Description, Category, Subcategory, Error
    assert len(controls) == 5
    amt_input, desc_input, cat_dropdown, subcat_dropdown, _ = controls
    assert isinstance(cat_dropdown, ft.Dropdown)
    assert isinstance(subcat_dropdown, ft.Dropdown)
    assert cat_dropdown.label == "Category"
    assert "Subcategory" in (subcat_dropdown.label or "")

    # Change category to Food and ensure subcategory dropdown updates to Food's subcategories
    cat_dropdown.value = str(cat2.id)
    cat_dropdown.on_select(type("Evt", (), {"control": cat_dropdown})())
    sub_keys = {opt.key for opt in subcat_dropdown.options}
    assert str(sub2.id) in sub_keys
    assert str(sub1.id) not in sub_keys

    # Select subcategory and save
    amt_input.value = "420.00"
    desc_input.value = "Weekly groceries"
    subcat_dropdown.value = str(sub2.id)
    dialog.actions[1].on_click(None)

    assert dialog.open is False
    saved = txn_service.list_transactions(user_id=user.id)
    assert len(saved) == 1
    assert saved[0].category_id == cat2.id
    assert saved[0].subcategory_id == sub2.id


def test_add_edit_screen_supports_subcategory(isolated_db):
    prof_service = ProfileService()
    cat_service = CategoryService()
    txn_service = TransactionService()

    user = prof_service.create_user(name="Vishnu", profession="Developer")
    cat = cat_service.create_category(user.id, "Transport")
    sub = cat_service.create_subcategory(cat.id, "Bus")

    view = AddEditTransactionView(go_back_fn=lambda: None)
    view.build(initial_type="EXPENSE")
    view._select_category(cat.id)
    view._select_subcategory(sub.id)
    view._amount_str = "55.00"
    view._note_field.value = "Bus ticket"
    view._on_save_click(None)

    saved = txn_service.list_transactions(user_id=user.id)
    assert len(saved) == 1
    assert saved[0].subcategory_id == sub.id


def test_settings_removes_unused_options(isolated_db):
    prof_service = ProfileService()
    prof_service.create_user(name="Vishnu", profession="Developer")

    view = PersonalizationView()
    ctrl = view.build()
    texts = _collect_texts(ctrl)

    assert "Cloud AI (Google Gemini)" not in texts
    assert "AI Peer Insights" not in texts
    assert "AI Voice & Floating Bar" not in texts
    assert "Smart Categorization" in texts
    assert "Data Privacy & Storage" in texts


def test_insights_filters_are_horizontally_scrollable(isolated_db):
    prof_service = ProfileService()
    prof_service.create_user(name="Vishnu", profession="Developer")

    analytics = AnalyticsView()
    analytics.build()

    # Check Ledger History tab filters
    analytics._switch_segmented_tab("GAIN_LOSS")
    ledger_scroll_rows = _collect_scrollable_rows(analytics._tab_content_container.content)
    assert len(ledger_scroll_rows) >= 2
    ledger_texts = [t for r in ledger_scroll_rows for t in _collect_texts(r)]
    assert "This Month" in ledger_texts
    assert "Custom" in ledger_texts
    assert "All Entries" in ledger_texts

    # Check Calculator tab filters
    analytics._switch_segmented_tab("CALCULATOR")
    calc_scroll_rows = _collect_scrollable_rows(analytics._tab_content_container.content)
    assert len(calc_scroll_rows) >= 2


def test_dark_mode_text_visibility_in_analytics(isolated_db):
    from config.theme_manager import ThemeMode, theme_manager

    prof_service = ProfileService()
    cat_service = CategoryService()
    txn_service = TransactionService()

    user = prof_service.create_user(name="Vishnu", profession="Developer")
    cat = cat_service.create_category(user.id, "Rent")
    txn_service.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="5000.00",
        transaction_date=date(date.today().year, date.today().month, 1),
        category_id=cat.id,
        description="PG Rent",
    )

    prev_mode = theme_manager.mode
    try:
        theme_manager.set_theme(ThemeMode.DARK)
        analytics = AnalyticsView()
        analytics.build()
        analytics._switch_segmented_tab("LEDGER")

        assert analytics._ledger_opening_bal_val.color == "#FFFFFF"
        assert analytics._ledger_search_field.text_style.color == "#FFFFFF"

        analytics._switch_segmented_tab("CALCULATOR")
        # Calendar unselected day texts must be light (#FFFFFF) in dark mode
        day_texts = [
            ctrl for row in analytics._calendar_grid.controls[1:]
            for cell in row.controls
            if isinstance(cell.content, ft.Column)
            for ctrl in cell.content.controls
            if isinstance(ctrl, ft.Text) and cell.bgcolor is None
        ]
        assert len(day_texts) > 0
        assert all(t.color == "#FFFFFF" for t in day_texts)
    finally:
        theme_manager.set_theme(prev_mode)


def test_export_audit_pdf_creates_valid_pdf_file(isolated_db, tmp_path, monkeypatch):
    monkeypatch.setenv("LEAKSEE_DATA_DIR", str(tmp_path))

    prof_service = ProfileService()
    cat_service = CategoryService()
    txn_service = TransactionService()

    user = prof_service.create_user(name="Vishnu", profession="Developer")
    cat = cat_service.create_category(user.id, "Food")
    txn_service.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="180.00",
        transaction_date=date.today(),
        category_id=cat.id,
        description="Dinner",
    )

    page = MagicMock()
    page.overlay = []
    analytics = AnalyticsView()
    analytics.set_page(page)
    analytics.build()
    analytics._switch_segmented_tab("LEDGER")

    pdf_path = analytics._on_export_pdf()
    assert pdf_path.endswith(".pdf")
    with open(pdf_path, "rb") as f:
        raw = f.read()
    assert raw.startswith(b"%PDF-1.4")
    assert b"%%EOF" in raw
    assert b"LEAKSEE FINANCIAL AUDIT REPORT" in raw
    assert b"Dinner" in raw
    # Verify header and column coordinates stay within A4 printable bounds (<= 555 pt)
    import re
    text_stream = raw.decode("latin-1", errors="ignore")
    x_coords = [float(m.group(1)) for m in re.finditer(r"BT /F[12] [\d.]+ Tf ([\d.]+) [\d.]+ Td", text_stream)]
    assert x_coords and all(40.0 <= x <= 555.0 for x in x_coords)
    assert b"(BALANCE) Tj" in raw


def test_calendar_day_selection_updates_insights_and_analysis(isolated_db):
    prof_service = ProfileService()
    cat_service = CategoryService()
    txn_service = TransactionService()

    user = prof_service.create_user(name="Vishnu", profession="Developer")
    food = cat_service.create_category(user.id, "Food")
    today = date.today()
    target_day = 1 if today.day != 1 else 2
    target_date = date(today.year, today.month, target_day)

    txn_service.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="345.00",
        transaction_date=target_date,
        category_id=food.id,
        description="Biryani special",
    )

    analytics = AnalyticsView()
    analytics.build()
    analytics._select_day(target_day)

    assert analytics._calc_from_date == target_date
    assert analytics._calc_to_date == target_date
    assert analytics._calc_period_key == "SELECTED_DAY"
    texts = _collect_texts(analytics._selected_date_insights_container)
    assert any("Biryani special" in t for t in texts)
    assert any("345.00" in t for t in texts)


def test_home_income_breakdown_below_spending_breakdown(isolated_db):
    prof_service = ProfileService()
    cat_service = CategoryService()
    txn_service = TransactionService()

    user = prof_service.create_user(name="Vishnu", profession="Developer")
    salary_cat = cat_service.create_category(user.id, "Salary")
    food_cat = cat_service.create_category(user.id, "Food")

    txn_service.create_transaction(
        user_id=user.id,
        transaction_type="INCOME",
        amount_str="12000.00",
        transaction_date=date.today(),
        category_id=salary_cat.id,
        description="Monthly payout",
    )
    txn_service.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="450.00",
        transaction_date=date.today(),
        category_id=food_cat.id,
        description="Groceries",
    )

    dash = DashboardView()
    ctrl = dash.build()
    dash.refresh()
    dash_texts = _collect_texts(ctrl)
    # Charts were moved cleanly to the dedicated Analytics tab
    assert "Spending Breakdown" not in dash_texts
    assert "Income Breakdown" not in dash_texts
    assert "Recent Expenses" in dash_texts

    from screens.analytics.charts_analytics_screen import ChartsAnalyticsView

    analytics_charts = ChartsAnalyticsView()
    ac_ctrl = analytics_charts.build()
    analytics_charts.refresh()
    all_texts = _collect_texts(ac_ctrl)
    assert "Spending Breakdown" in all_texts
    assert "Income Breakdown" in all_texts

    income_legend_texts = _collect_texts(analytics_charts._income_legend_column)
    assert "Salary" in income_legend_texts
    assert any("12,000.00" in t for t in income_legend_texts)
