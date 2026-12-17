"""
Leaksee — Dedicated Analytics & Interactive Charts Screen (Flet 1.0).

Hosts all charts and financial analysis moved from Dashboard & Insights:
- Spending Breakdown & Income Breakdown interactive hover Donut charts
- Cash Flow & Surplus 6-month interactive hover Bar chart
- Cumulative Surplus Trajectory interactive hover Line chart
- 50-30-20 Allocation Health Audit
- Spending Insights & Velocity summary cards
Every chart includes smooth hover animations and a minimal hover breakdown pill.
"""

from __future__ import annotations

import calendar
import logging
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional

import flet as ft

from components.interactive_charts import (
    build_interactive_bar_chart,
    build_interactive_donut_chart,
    build_interactive_line_chart,
)
from config.settings import (
    COLOR_CORAL_ACCENT,
    COLOR_EMERALD_ACCENT,
    DEFAULT_CURRENCY,
)
from config.theme_manager import SPATIAL_ANIMATION, SPATIAL_BLUR, theme_manager
from services.analytics_service import AnalyticsService
from services.calculation_service import CalculationService
from services.profile_service import ProfileService
from utils.date_utils import date_range_last_month, date_range_this_month, today
from utils.formatting import format_currency
from utils.session_context import get_session_user_id

logger = logging.getLogger(__name__)


class ChartsAnalyticsView:
    """Dedicated Analytics tab containing all charts and analysis with hover breakdowns."""

    def __init__(self, switch_to_tab: Optional[Callable[[int], None]] = None) -> None:
        self._switch_to_tab = switch_to_tab
        self._profile_service = ProfileService()
        self._analytics_service = AnalyticsService()
        self._calculation_service = CalculationService()
        self._page: Optional[ft.Page] = None

        self._active_period = "this_month"

        # Spending & Income Breakdown Containers
        self._spending_donut_container = ft.Container(height=180, alignment=ft.Alignment.CENTER)
        self._spending_hover_holder = ft.Container()
        self._spending_legend_column = ft.Column(spacing=6)

        self._income_donut_container = ft.Container(height=180, alignment=ft.Alignment.CENTER)
        self._income_hover_holder = ft.Container()
        self._income_legend_column = ft.Column(spacing=6)

        # Cash Flow Bar Chart, Cumulative Line Chart, 50-30-20 Audit, Insights Highlights
        self._cashflow_barchart_container = ft.Container()
        self._cashflow_metrics_row = ft.Row(spacing=10)
        self._trajectory_linechart_container = ft.Container()
        self._trajectory_projection_text = ft.Text("", size=11, color=COLOR_EMERALD_ACCENT)
        self._budget_rule_gauge_container = ft.Column(spacing=10)
        self._analytics_highlights_container = ft.Container()
        self._period_chips_row = ft.Row(spacing=8, scroll=ft.ScrollMode.HIDDEN)
        self._period_badge = ft.Text("This Month", size=12, weight=ft.FontWeight.W_600)

    def set_page(self, page: ft.Page) -> None:
        self._page = page

    def _get_period_dates(self) -> tuple[date, date, str]:
        now_d = today()
        if self._active_period == "last_month":
            s_d, e_d = date_range_last_month()
            return s_d, e_d, "Last Month"
        if self._active_period == "past_3_months":
            s_d = (now_d.replace(day=1) - timedelta(days=62)).replace(day=1)
            return s_d, now_d, "Past 3 Months"
        if self._active_period == "this_year":
            return date(now_d.year, 1, 1), now_d, f"Year {now_d.year}"
        s_d, e_d = date_range_this_month()
        return s_d, e_d, "This Month"

    def _select_period(self, key: str) -> None:
        self._active_period = key
        self.refresh()

    def _build_period_chips(self) -> None:
        c = theme_manager.get_colors()
        text_col = c["on_surface"]
        input_bg = c["glass_pill"]
        border_col = c["glass_border"]
        primary_col = c["primary"]

        options = [
            ("this_month", "This Month"),
            ("last_month", "Last Month"),
            ("past_3_months", "Past 3 Months"),
            ("this_year", "This Year"),
        ]
        self._period_chips_row.controls.clear()
        for key, label in options:
            is_sel = self._active_period == key
            self._period_chips_row.controls.append(
                ft.Container(
                    bgcolor=c["primary_container"] if is_sel else input_bg,
                    border=ft.Border.all(1, primary_col if is_sel else border_col),
                    border_radius=14,
                    padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                    ink=True,
                    animate=SPATIAL_ANIMATION,
                    on_click=lambda e, k=key: self._select_period(k),
                    content=ft.Text(
                        label,
                        size=12,
                        weight=ft.FontWeight.W_700 if is_sel else ft.FontWeight.W_600,
                        color="#FFFFFF" if is_sel else text_col,
                    ),
                )
            )

    def build(self) -> ft.Control:
        c = theme_manager.get_colors()
        text_col = c["on_surface"]
        sub_col = c["on_surface_variant"]
        card_bg = c["glass_card"]
        input_bg = c["glass_pill"]
        border_col = c["glass_border"]
        primary_col = c["primary"]

        self._build_period_chips()
        self._period_badge.color = primary_col

        def _glass_card(content: ft.Control) -> ft.Container:
            return ft.Container(
                bgcolor=card_bg,
                blur=SPATIAL_BLUR,
                border=ft.Border.all(1, border_col),
                border_radius=24,
                padding=ft.Padding.all(20),
                animate=SPATIAL_ANIMATION,
                shadow=ft.BoxShadow(
                    spread_radius=0,
                    blur_radius=24,
                    color=c["spatial_shadow"],
                    offset=ft.Offset(0, 6),
                ),
                content=content,
            )

        header = ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Column(
                    spacing=2,
                    controls=[
                        ft.Text("Analytics & Charts", size=22, weight=ft.FontWeight.W_800, color=text_col),
                        ft.Text(
                            "Hover over any slice, bar, or point for live animated breakdown",
                            size=12,
                            color=sub_col,
                        ),
                    ],
                ),
                ft.Row(
                    spacing=8,
                    controls=[
                        ft.Container(
                            bgcolor=input_bg,
                            border=ft.Border.all(1, border_col),
                            border_radius=12,
                            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                            ink=True,
                            on_click=lambda e: self._switch_to_tab(7) if self._switch_to_tab else None,
                            content=ft.Row(
                                spacing=6,
                                tight=True,
                                controls=[
                                    ft.Icon(ft.Icons.ACCOUNT_BALANCE_WALLET_OUTLINED, size=16, color=primary_col),
                                    ft.Text("Monthly Budget", size=12, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                        ),
                    ],
                ),
            ],
        )

        spending_card = _glass_card(
            ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.PIE_CHART, size=18, color=primary_col),
                                    ft.Text("Spending Breakdown", size=16, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                            self._period_badge,
                        ],
                    ),
                    ft.Row(
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Container(expand=6, content=self._spending_legend_column),
                            ft.Container(expand=5, content=self._spending_donut_container),
                        ],
                    ),
                    self._spending_hover_holder,
                ],
            )
        )

        income_card = _glass_card(
            ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.DONUT_LARGE, size=18, color=COLOR_EMERALD_ACCENT),
                                    ft.Text("Income Breakdown", size=16, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                            ft.Text("Inflow", size=12, weight=ft.FontWeight.W_700, color=COLOR_EMERALD_ACCENT),
                        ],
                    ),
                    ft.Row(
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Container(expand=6, content=self._income_legend_column),
                            ft.Container(expand=5, content=self._income_donut_container),
                        ],
                    ),
                    self._income_hover_holder,
                ],
            )
        )

        cashflow_card = _glass_card(
            ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.BAR_CHART, size=18, color=primary_col),
                                    ft.Text("Cash Flow & Surplus (6M)", size=15, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                            ft.Row(
                                spacing=10,
                                controls=[
                                    ft.Row(spacing=4, tight=True, controls=[
                                        ft.Container(width=8, height=8, border_radius=4, bgcolor=COLOR_EMERALD_ACCENT),
                                        ft.Text("In", size=10, color=sub_col),
                                    ]),
                                    ft.Row(spacing=4, tight=True, controls=[
                                        ft.Container(width=8, height=8, border_radius=4, bgcolor=COLOR_CORAL_ACCENT),
                                        ft.Text("Out", size=10, color=sub_col),
                                    ]),
                                    ft.Row(spacing=4, tight=True, controls=[
                                        ft.Container(width=8, height=8, border_radius=4, bgcolor=primary_col),
                                        ft.Text("Net", size=10, color=sub_col),
                                    ]),
                                ],
                            ),
                        ],
                    ),
                    self._cashflow_barchart_container,
                    self._cashflow_metrics_row,
                ],
            )
        )

        trajectory_card = _glass_card(
            ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.SHOW_CHART, size=18, color=primary_col),
                                    ft.Text("Cumulative Surplus Trajectory", size=15, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                            ft.Text("Trend", size=11, weight=ft.FontWeight.W_600, color=sub_col),
                        ],
                    ),
                    self._trajectory_linechart_container,
                    ft.Container(
                        bgcolor=ft.Colors.with_opacity(0.08, primary_col),
                        border=ft.Border.all(1, ft.Colors.with_opacity(0.20, primary_col)),
                        border_radius=12,
                        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                        content=self._trajectory_projection_text,
                    ),
                ],
            )
        )

        audit_rule_card = _glass_card(
            ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.RULE, size=18, color=primary_col),
                                    ft.Text("50-30-20 Financial Allocation Audit", size=15, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                            ft.Text("Target Split", size=11, color=sub_col),
                        ],
                    ),
                    self._budget_rule_gauge_container,
                ],
            )
        )

        highlights_card = _glass_card(
            ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Icon(ft.Icons.AUTO_AWESOME, size=18, color=primary_col),
                                    ft.Text("Spending Analysis & Velocity", size=15, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                            ft.Text("Live", size=11, weight=ft.FontWeight.W_700, color=COLOR_EMERALD_ACCENT),
                        ],
                    ),
                    self._analytics_highlights_container,
                ],
            )
        )

        return ft.ListView(
            expand=True,
            spacing=16,
            padding=ft.Padding.symmetric(horizontal=22, vertical=16),
            controls=[
                header,
                self._period_chips_row,
                ft.ResponsiveRow(
                    spacing=16,
                    run_spacing=16,
                    controls=[
                        ft.Container(col={"xs": 12, "lg": 6}, content=spending_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=income_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=cashflow_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=trajectory_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=audit_rule_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=highlights_card),
                    ],
                ),
                ft.Container(height=28),
            ],
        )

    def refresh(self) -> None:
        try:
            user_id = get_session_user_id(self._page)
            if not user_id:
                return
            user = self._profile_service.get_user_by_id(user_id)
            currency = (user.currency if user else None) or DEFAULT_CURRENCY

            c = theme_manager.get_colors()
            text_col = c["on_surface"]
            sub_col = c["on_surface_variant"]
            input_bg = c["glass_pill"]
            border_col = c["glass_border"]
            primary_col = c["primary"]

            self._build_period_chips()
            start_d, end_d, period_label = self._get_period_dates()
            self._period_badge.value = period_label

            summary = self._calculation_service.calculate_period_summary(
                user_id=user_id, start_date=start_d, end_date=end_d
            )
            total_expense = summary.get("total_expenses_paise", 0)
            total_income = summary.get("total_income_paise", 0)

            # 1. Spending Breakdown Interactive Donut
            sp_dist = self._analytics_service.get_category_spending_distribution(user_id, start_d, end_d)
            sp_bundle = build_interactive_donut_chart(
                sp_dist,
                total_paise=total_expense,
                currency=currency,
                center_label="TOTAL SPENT",
                text_col=text_col,
                sub_col=sub_col,
                primary_col=primary_col,
                input_bg=input_bg,
                border_col=border_col,
                palette=["#3B82F6", "#FF7A5C", "#7C3AED", "#10B981", "#F59E0B", "#EC4899"],
                empty_label="No expenses yet",
            )
            self._spending_donut_container.content = sp_bundle["chart_widget"]
            self._spending_hover_holder.content = sp_bundle["hover_pill"]
            self._spending_legend_column.controls = sp_bundle["legend_rows"] or [
                ft.Text("No expenses yet", size=12, color=sub_col)
            ]

            # 2. Income Breakdown Interactive Donut
            inc_dist = self._analytics_service.get_category_income_distribution(user_id, start_d, end_d)
            inc_bundle = build_interactive_donut_chart(
                inc_dist,
                total_paise=total_income,
                currency=currency,
                center_label="TOTAL INCOME",
                text_col=text_col,
                sub_col=sub_col,
                primary_col=COLOR_EMERALD_ACCENT,
                input_bg=input_bg,
                border_col=border_col,
                palette=["#10B981", "#059669", "#3B82F6", "#14B8A6", "#8B5CF6"],
                empty_label="No income yet",
            )
            self._income_donut_container.content = inc_bundle["chart_widget"]
            self._income_hover_holder.content = inc_bundle["hover_pill"]
            self._income_legend_column.controls = inc_bundle["legend_rows"] or [
                ft.Text("No income yet", size=12, color=sub_col)
            ]

            # 3. 6-Month Interactive Cash Flow Bar Chart
            curr = today()
            monthly_series: List[Dict[str, int | str]] = []
            inflow_6m = 0
            outflow_6m = 0
            for i in range(5, -1, -1):
                mo = curr.month - i
                yr = curr.year
                while mo <= 0:
                    mo += 12
                    yr -= 1
                _, l_day = calendar.monthrange(yr, mo)
                ms = self._calculation_service.calculate_period_summary(
                    user_id=user_id,
                    start_date=date(yr, mo, 1),
                    end_date=date(yr, mo, l_day),
                )
                inc_p = int(ms.get("total_income_paise", 0))
                exp_p = int(ms.get("total_expenses_paise", 0))
                inflow_6m += inc_p
                outflow_6m += exp_p
                monthly_series.append({
                    "label": calendar.month_abbr[mo],
                    "inflow_paise": inc_p,
                    "outflow_paise": exp_p,
                    "surplus_paise": max(0, inc_p - exp_p),
                })

            bar_bundle = build_interactive_bar_chart(
                monthly_series,
                currency=currency,
                primary_col=primary_col,
                text_col=text_col,
                sub_col=sub_col,
                input_bg=input_bg,
                border_col=border_col,
            )
            self._cashflow_barchart_container.content = bar_bundle["chart_widget"]
            net_6m = inflow_6m - outflow_6m
            retention_pct = round((net_6m / inflow_6m * 100.0), 1) if inflow_6m > 0 else 0.0
            self._cashflow_metrics_row.controls = [
                ft.Container(
                    expand=True,
                    bgcolor=input_bg,
                    border=ft.Border.all(1, border_col),
                    border_radius=12,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                    content=ft.Column(spacing=2, controls=[
                        ft.Text("6M Inflow", size=10, color=sub_col),
                        ft.Text(format_currency(inflow_6m, currency), size=12, weight=ft.FontWeight.W_700, color=COLOR_EMERALD_ACCENT),
                    ]),
                ),
                ft.Container(
                    expand=True,
                    bgcolor=input_bg,
                    border=ft.Border.all(1, border_col),
                    border_radius=12,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                    content=ft.Column(spacing=2, controls=[
                        ft.Text("6M Outflow", size=10, color=sub_col),
                        ft.Text(format_currency(outflow_6m, currency), size=12, weight=ft.FontWeight.W_700, color=COLOR_CORAL_ACCENT),
                    ]),
                ),
                ft.Container(
                    expand=True,
                    bgcolor=input_bg,
                    border=ft.Border.all(1, border_col),
                    border_radius=12,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                    content=ft.Column(spacing=2, controls=[
                        ft.Text("Retention Rate", size=10, color=sub_col),
                        ft.Text(f"{retention_pct:+.1f}%", size=12, weight=ft.FontWeight.W_700, color=primary_col),
                    ]),
                ),
            ]

            # 4. Cumulative Trajectory Line Chart
            trends = self._analytics_service.get_time_series_trend(user_id=user_id, start_date=start_d, end_date=end_d)
            points_data: List[Dict[str, object]] = []
            running_cum = 0
            if trends:
                step = max(1, len(trends) // 10)
                for idx, day_info in enumerate(trends):
                    running_cum += int(day_info.get("net_paise", 0))
                    if idx % step == 0 or idx == len(trends) - 1:
                        d_obj = day_info.get("date")
                        d_lbl = d_obj.strftime("%d %b") if hasattr(d_obj, "strftime") else f"Day {idx + 1}"
                        points_data.append({"x": len(points_data), "label": d_lbl, "value_paise": running_cum})
            if not points_data:
                points_data = [
                    {"x": 0, "label": start_d.strftime("%d %b"), "value_paise": 0},
                    {"x": 1, "label": end_d.strftime("%d %b"), "value_paise": total_income - total_expense},
                ]

            line_bundle = build_interactive_line_chart(
                points_data,
                currency=currency,
                primary_col=primary_col,
                text_col=text_col,
                sub_col=sub_col,
                input_bg=input_bg,
                border_col=border_col,
            )
            self._trajectory_linechart_container.content = line_bundle["chart_widget"]
            num_days = max(1, (end_d - start_d).days + 1)
            annual_proj = int((running_cum / num_days) * 365)
            self._trajectory_projection_text.value = (
                f"{period_label} net surplus: {format_currency(running_cum, currency)}  •  "
                f"Projected annual surplus: {format_currency(annual_proj, currency)}"
            )
            self._trajectory_projection_text.color = primary_col

            # 5. 50-30-20 Financial Allocation Audit
            inc_base = total_income if total_income > 0 else (user.monthly_income_paise or 0 if user else 0)
            fix_paise = (user.fixed_expenses_paise or 0) if user else 0
            wants_paise = max(0, total_expense - fix_paise)
            save_paise = max(0, inc_base - total_expense)
            needs_pct = min(100.0, round(fix_paise / inc_base * 100.0, 1)) if inc_base > 0 else 0.0
            wants_pct = min(100.0, round(wants_paise / inc_base * 100.0, 1)) if inc_base > 0 else 0.0
            save_pct = min(100.0, round(save_paise / inc_base * 100.0, 1)) if inc_base > 0 else 0.0

            def _audit_row(lbl: str, actual: float, target: float, col_hex: str) -> ft.Column:
                return ft.Column(
                    spacing=4,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text(lbl, size=11, weight=ft.FontWeight.W_600, color=text_col),
                                ft.Text(f"{actual:.1f}% / {target:.0f}%", size=11, weight=ft.FontWeight.W_700, color=col_hex),
                            ],
                        ),
                        ft.ProgressBar(
                            value=min(1.0, actual / 100.0),
                            color=col_hex,
                            bgcolor=input_bg,
                            bar_height=6,
                            border_radius=4,
                        ),
                    ],
                )

            self._budget_rule_gauge_container.controls = [
                _audit_row("Needs / Fixed Obligations (50%)", needs_pct, 50.0, "#3B82F6"),
                _audit_row("Wants / Discretionary Spend (30%)", wants_pct, 30.0, COLOR_CORAL_ACCENT),
                _audit_row("Savings & Surplus (20%)", save_pct, 20.0, COLOR_EMERALD_ACCENT),
            ]

            # 6. Spending Insights & Velocity Highlights
            insights = self._analytics_service.get_spending_insights(user_id=user_id, start_date=start_d, end_date=end_d)
            peak_day = insights.get("peak_day")
            largest_txn = insights.get("largest_expense") or insights.get("largest_transaction") or {}
            daily_avg = insights.get("daily_average_paise", 0)
            top_cat = insights.get("top_category_name") or "None"

            peak_str = peak_day.strftime("%d %b (%a)") if peak_day else "No peak"
            largest_amt = format_currency(largest_txn.get("amount_paise", 0), currency)

            self._analytics_highlights_container.content = ft.ResponsiveRow(
                spacing=10,
                run_spacing=10,
                controls=[
                    ft.Container(
                        col={"xs": 6, "sm": 3},
                        bgcolor=input_bg,
                        border=ft.Border.all(1, border_col),
                        border_radius=14,
                        padding=ft.Padding.all(12),
                        content=ft.Column(spacing=3, controls=[
                            ft.Text("Top Category", size=10, color=sub_col),
                            ft.Text(top_cat, size=12, weight=ft.FontWeight.W_700, color=primary_col, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ]),
                    ),
                    ft.Container(
                        col={"xs": 6, "sm": 3},
                        bgcolor=input_bg,
                        border=ft.Border.all(1, border_col),
                        border_radius=14,
                        padding=ft.Padding.all(12),
                        content=ft.Column(spacing=3, controls=[
                            ft.Text("Peak Outflow Day", size=10, color=sub_col),
                            ft.Text(peak_str, size=12, weight=ft.FontWeight.W_700, color=text_col),
                        ]),
                    ),
                    ft.Container(
                        col={"xs": 6, "sm": 3},
                        bgcolor=input_bg,
                        border=ft.Border.all(1, border_col),
                        border_radius=14,
                        padding=ft.Padding.all(12),
                        content=ft.Column(spacing=3, controls=[
                            ft.Text("Largest Expense", size=10, color=sub_col),
                            ft.Text(largest_amt, size=12, weight=ft.FontWeight.W_700, color=COLOR_CORAL_ACCENT),
                        ]),
                    ),
                    ft.Container(
                        col={"xs": 6, "sm": 3},
                        bgcolor=input_bg,
                        border=ft.Border.all(1, border_col),
                        border_radius=14,
                        padding=ft.Padding.all(12),
                        content=ft.Column(spacing=3, controls=[
                            ft.Text("Daily Avg Spend", size=10, color=sub_col),
                            ft.Text(format_currency(daily_avg, currency), size=12, weight=ft.FontWeight.W_700, color=COLOR_EMERALD_ACCENT),
                        ]),
                    ),
                ],
            )

            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass
        except Exception as ex:
            logger.error("Error refreshing ChartsAnalyticsView: %s", ex, exc_info=True)
