"""
Tests for:
1. Dedicated "Analytics" sidebar tab with all charts & analysis moved from Dashboard/Insights
2. Dedicated "Monthly Budget" sidebar tab with Category & Subcategory budget management
3. Chart hover animation & minimal hover breakdown updates
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import flet as ft
import flet_charts as fc
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from components.interactive_charts import (
    build_interactive_bar_chart,
    build_interactive_donut_chart,
    build_interactive_line_chart,
)
from database.models import Base
from main import main
from screens.analytics.charts_analytics_screen import ChartsAnalyticsView
from screens.budgets.monthly_budget_screen import MonthlyBudgetView
from screens.dashboard.dashboard_screen import DashboardView
from services.category_service import CategoryService
from services.profile_service import ProfileService
from services.transaction_service import TransactionService


@pytest.fixture()
def budget_db(monkeypatch):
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

    for target in (
        "database.database.get_session",
        "services.profile_service.get_session",
        "services.category_service.get_session",
        "services.transaction_service.get_session",
        "services.calculation_service.get_session",
        "services.analytics_service.get_session",
    ):
        monkeypatch.setattr(target, mock_get_session)

    yield Session
    Base.metadata.drop_all(engine)
    engine.dispose()


def _collect_all_text(ctrl) -> list[str]:
    out = []
    for attr in ("value", "label", "text", "tooltip", "content"):
        v = getattr(ctrl, attr, None)
        if isinstance(v, str) and v:
            out.append(v)
    ch = getattr(ctrl, "content", None)
    if ch is not None and not isinstance(ch, str):
        out.extend(_collect_all_text(ch))
    for item in getattr(ctrl, "controls", None) or []:
        out.extend(_collect_all_text(item))
    return out


def test_sidebar_contains_analytics_and_monthly_budget_tabs():
    class _Page:
        def __init__(self):
            self.width = 1440
            self.height = 900
            self.title = ""
            self.padding = 0
            self.spacing = 0
            self.bgcolor = None
            self.theme_mode = ft.ThemeMode.DARK
            self.platform_brightness = ft.Brightness.DARK
            self.controls = []
            self.overlay = []
            self.services = []
            self.on_resize = None

        def clean(self):
            self.controls.clear()

        def add(self, *c):
            self.controls.extend(c)

        def update(self):
            pass

    page = _Page()
    main(page)
    texts = _collect_all_text(page.controls[0])
    assert "Analytics" in texts
    assert "Monthly Budget" in texts


def test_category_and_subcategory_monthly_budgets(budget_db):
    prof = ProfileService()
    cats = CategoryService()
    txns = TransactionService()

    user = prof.create_user(name="BudgetUser", profession="Developer", monthly_income_str="80000")
    food = cats.create_category(user.id, "Food", color="#FF6B6B")
    cafe = cats.create_subcategory(food.id, "Cafe & Coffee")
    groceries = cats.create_subcategory(food.id, "Groceries")

    cats.set_category_budget(food.id, user.id, "10000")
    cats.set_subcategory_budget(cafe.id, user.id, "2500")
    cats.set_subcategory_budget(groceries.id, user.id, "6000")

    txns.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="1250.00",
        transaction_date=date.today(),
        category_id=food.id,
        subcategory_id=cafe.id,
        description="Espresso",
    )

    summary = cats.get_monthly_budget_summary(user.id)
    assert summary["allocated_category_budget_paise"] == 10000_00
    assert summary["allocated_subcategory_budget_paise"] == 8500_00
    assert summary["total_spent_paise"] == 1250_00

    food_entry = next(c for c in summary["categories"] if c["id"] == food.id)
    assert food_entry["budget_paise"] == 10000_00
    assert food_entry["spent_paise"] == 1250_00
    assert food_entry["subcategory_budget_sum_paise"] == 8500_00

    cafe_entry = next(s for s in food_entry["subcategories"] if s["id"] == cafe.id)
    assert cafe_entry["budget_paise"] == 2500_00
    assert cafe_entry["spent_paise"] == 1250_00
    assert cafe_entry["pct_used"] == 50.0

    # Clear subcategory budget
    cats.set_subcategory_budget(cafe.id, user.id, "0")
    summary_after = cats.get_monthly_budget_summary(user.id)
    food_after = next(c for c in summary_after["categories"] if c["id"] == food.id)
    cafe_after = next(s for s in food_after["subcategories"] if s["id"] == cafe.id)
    assert cafe_after["budget_paise"] is None

    # Render MonthlyBudgetView cleanly
    mb_view = MonthlyBudgetView()
    root = mb_view.build()
    mb_view.refresh()
    all_texts = " | ".join(_collect_all_text(root))
    assert "Monthly Budget" in all_texts
    assert "Food" in all_texts
    assert "Cafe & Coffee" in all_texts
    assert "Groceries" in all_texts


def test_interactive_charts_hover_animation_and_minimal_breakdown():
    donut = build_interactive_donut_chart(
        [
            {"name": "Food", "amount_paise": 3000_00, "percentage": 60.0, "color": "#FF6B6B"},
            {"name": "Rent", "amount_paise": 2000_00, "percentage": 40.0, "color": "#3B82F6"},
        ],
        total_paise=5000_00,
        currency="INR",
        text_col="#FFFFFF",
        sub_col="#94A3B8",
        primary_col="#6366F1",
        input_bg="#1E293B",
        border_col="#334155",
        palette=["#FF6B6B", "#3B82F6"],
    )
    pie = donut["pie_chart"]
    assert isinstance(pie, fc.PieChart)
    assert pie.animation is not None

    # Trigger slice 0 hover
    donut["apply_hover"](0)
    assert pie.sections[0].radius == 25.0
    assert pie.sections[1].radius == 16.0
    pill_txt = donut["hover_pill"].content.controls[1].value
    assert "Food" in pill_txt
    assert "60.0%" in pill_txt

    # Hover exit resets radii and label
    donut["apply_hover"](None)
    assert pie.sections[0].radius == 18.0
    assert "Hover" in donut["hover_pill"].content.controls[1].value

    # Bar chart hover
    bar = build_interactive_bar_chart(
        [
            {"label": "Nov", "inflow_paise": 50000_00, "outflow_paise": 20000_00, "surplus_paise": 30000_00},
            {"label": "Dec", "inflow_paise": 60000_00, "outflow_paise": 25000_00, "surplus_paise": 35000_00},
        ],
        currency="INR",
        primary_col="#6366F1",
        text_col="#FFFFFF",
        sub_col="#94A3B8",
        input_bg="#1E293B",
        border_col="#334155",
    )
    bar["apply_hover"](1, 0)
    assert bar["bar_chart"].groups[1].rods[0].width == 13
    assert "Dec" in bar["hover_pill"].content.value
    bar["apply_hover"](None, None)
    assert bar["bar_chart"].groups[1].rods[0].width == 9

    # Line chart hover
    line = build_interactive_line_chart(
        [
            {"x": 0, "label": "01 Dec", "value_paise": 1000_00},
            {"x": 1, "label": "10 Dec", "value_paise": 4500_00},
        ],
        currency="INR",
        primary_col="#6366F1",
        text_col="#FFFFFF",
        sub_col="#94A3B8",
        input_bg="#1E293B",
        border_col="#334155",
    )
    line["apply_hover"](1)
    assert line["line_chart"].data_series[0].points[1].selected is True
    assert "10 Dec" in line["hover_pill"].content.value
    line["apply_hover"](None)
    assert line["line_chart"].data_series[0].points[1].selected is False


def test_analytics_view_contains_all_charts_and_analysis(budget_db):
    prof = ProfileService()
    cats = CategoryService()
    txns = TransactionService()

    user = prof.create_user(name="Ana", profession="Developer")
    food = cats.create_category(user.id, "Food")
    txns.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="500.00",
        transaction_date=date.today(),
        category_id=food.id,
        description="Lunch",
    )

    dash = DashboardView()
    dash_root = dash.build()
    dash.refresh()
    dash_texts = _collect_all_text(dash_root)
    assert "Spending Breakdown" not in dash_texts

    charts_view = ChartsAnalyticsView()
    charts_root = charts_view.build()
    charts_view.refresh()
    charts_texts = " | ".join(_collect_all_text(charts_root))
    assert "Analytics & Charts" in charts_texts
    assert "Spending Breakdown" in charts_texts
    assert "Income Breakdown" in charts_texts
    assert "Cash Flow & Surplus" in charts_texts
    assert "Cumulative Surplus Trajectory" in charts_texts
    assert "50-30-20 Financial Allocation Audit" in charts_texts
    assert "Spending Analysis & Velocity" in charts_texts
