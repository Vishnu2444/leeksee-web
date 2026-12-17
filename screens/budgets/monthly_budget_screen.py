"""
Leaksee — Monthly Budget Manager Screen (Flet 1.0).

Dedicated "Monthly Budget" sidebar tab allowing users to configure and track
monthly spending budgets across ALL categories and ALL subcategories:
- Overall monthly budget target & total allocation summary
- Per-category monthly budget editor + live spend vs budget progress bar
- Per-subcategory monthly budget editor inside every category card
"""

from __future__ import annotations

import calendar
import logging
from datetime import date
from typing import Any, Callable, Dict, List, Optional

import flet as ft

from config.settings import (
    COLOR_CORAL_ACCENT,
    COLOR_EMERALD_ACCENT,
    COLOR_ERROR,
    CURRENCY_SYMBOLS,
    DEFAULT_CURRENCY,
)
from config.theme_manager import SPATIAL_ANIMATION, SPATIAL_BLUR, theme_manager
from services.category_service import CategoryService
from services.profile_service import ProfileService
from utils.formatting import format_currency
from utils.session_context import get_session_user_id

logger = logging.getLogger(__name__)


class MonthlyBudgetView:
    """Dedicated Monthly Budget management view for all categories and subcategories."""

    def __init__(self, switch_to_tab: Optional[Callable[[int], None]] = None) -> None:
        self._switch_to_tab = switch_to_tab
        self._profile_service = ProfileService()
        self._category_service = CategoryService()
        self._page: Optional[ft.Page] = None

        self._summary_container = ft.Container()
        self._categories_budget_col = ft.Column(spacing=14)
        self._month_subtitle = ft.Text("", size=12, weight=ft.FontWeight.W_600)

    def set_page(self, page: ft.Page) -> None:
        self._page = page

    def _show_snackbar(self, msg: str, color: str) -> None:
        if not self._page:
            return
        sb = ft.SnackBar(ft.Text(msg, color="#FFFFFF"), bgcolor=color, duration=2800)
        self._page.overlay.append(sb)
        sb.open = True
        try:
            self._page.update()
        except Exception:
            pass

    def _open_budget_dialog(
        self,
        *,
        title: str,
        subtitle: str,
        current_paise: Optional[int],
        currency: str,
        on_save: Callable[[Optional[str]], None],
    ) -> None:
        if not self._page:
            return
        c = theme_manager.get_colors()
        sym = CURRENCY_SYMBOLS.get(currency, "₹")
        initial_val = f"{current_paise / 100:.2f}" if (current_paise and current_paise > 0) else ""
        if initial_val.endswith(".00"):
            initial_val = initial_val[:-3]

        amt_field = ft.TextField(
            label=f"Monthly Budget ({sym})",
            hint_text="e.g. 5000 (leave blank or 0 to clear)",
            value=initial_val,
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            border_radius=12,
            autofocus=True,
        )
        err_txt = ft.Text("", size=11, color=COLOR_ERROR, visible=False)

        def _close(ev=None):
            dialog.open = False
            try:
                self._page.update()
            except Exception:
                pass

        def _save_click(ev=None):
            try:
                on_save((amt_field.value or "").strip())
                _close()
                self.refresh()
                self._show_snackbar(f"Updated budget for {title}.", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                err_txt.value = str(ex)
                err_txt.visible = True
                try:
                    err_txt.update()
                except Exception:
                    pass

        def _clear_click(ev=None):
            try:
                on_save("")
                _close()
                self.refresh()
                self._show_snackbar(f"Cleared budget for {title}.", c["primary"])
            except Exception as ex:
                err_txt.value = str(ex)
                err_txt.visible = True
                try:
                    err_txt.update()
                except Exception:
                    pass

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Set Budget • {title}", weight=ft.FontWeight.W_800, size=16),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    tight=True,
                    spacing=10,
                    controls=[
                        ft.Text(subtitle, size=12, color=c["on_surface_variant"]),
                        amt_field,
                        err_txt,
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Clear", on_click=_clear_click),
                ft.TextButton("Cancel", on_click=_close),
                ft.ElevatedButton("Save Budget", bgcolor=c["primary_container"], color="#FFFFFF", on_click=_save_click),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        try:
            self._page.update()
        except Exception:
            pass

    @staticmethod
    def _status_color(pct: float, has_budget: bool, primary_col: str) -> str:
        if not has_budget:
            return primary_col
        if pct >= 100.0:
            return COLOR_CORAL_ACCENT
        if pct >= 75.0:
            return "#F59E0B"
        return COLOR_EMERALD_ACCENT

    def build(self) -> ft.Control:
        c = theme_manager.get_colors()
        text_col = c["on_surface"]
        sub_col = c["on_surface_variant"]
        input_bg = c["glass_pill"]
        border_col = c["glass_border"]
        primary_col = c["primary"]

        self._month_subtitle.color = primary_col

        header = ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Column(
                    spacing=2,
                    controls=[
                        ft.Row(
                            spacing=8,
                            controls=[
                                ft.Text("Monthly Budget", size=22, weight=ft.FontWeight.W_800, color=text_col),
                                self._month_subtitle,
                            ],
                        ),
                        ft.Text(
                            "Configure monthly spending limits for every category and subcategory",
                            size=12,
                            color=sub_col,
                        ),
                    ],
                ),
                ft.Container(
                    bgcolor=input_bg,
                    border=ft.Border.all(1, border_col),
                    border_radius=12,
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    ink=True,
                    on_click=lambda e: self._switch_to_tab(6) if self._switch_to_tab else None,
                    content=ft.Row(
                        spacing=6,
                        tight=True,
                        controls=[
                            ft.Icon(ft.Icons.ANALYTICS_OUTLINED, size=16, color=primary_col),
                            ft.Text("View Analytics", size=12, weight=ft.FontWeight.W_700, color=text_col),
                        ],
                    ),
                ),
            ],
        )

        return ft.ListView(
            expand=True,
            spacing=16,
            padding=ft.Padding.symmetric(horizontal=22, vertical=16),
            controls=[
                header,
                self._summary_container,
                self._categories_budget_col,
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
            card_bg = c["glass_card"]
            input_bg = c["glass_pill"]
            border_col = c["glass_border"]
            primary_col = c["primary"]

            summary = self._category_service.get_monthly_budget_summary(user_id)
            month_name = date(summary["year"], summary["month"], 1).strftime("%B %Y")
            self._month_subtitle.value = f"• {month_name}"

            overall_target = summary["overall_target_paise"]
            cat_allocated = summary["allocated_category_budget_paise"]
            sub_allocated = summary["allocated_subcategory_budget_paise"]
            total_spent = summary["total_spent_paise"]
            effective_cap = cat_allocated if cat_allocated > 0 else overall_target
            overall_pct = round((total_spent / effective_cap) * 100.0, 1) if effective_cap > 0 else 0.0
            overall_col = self._status_color(overall_pct, effective_cap > 0, primary_col)

            def _edit_overall(ev=None):
                self._open_budget_dialog(
                    title="Monthly Budget Target",
                    subtitle="Sets your overall monthly spending/budget target.",
                    current_paise=overall_target,
                    currency=currency,
                    on_save=lambda raw: self._profile_service.update_profile(
                        user_id=user_id,
                        monthly_income_str=(raw if raw else "0"),
                    ),
                )

            self._summary_container.content = ft.Container(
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
                content=ft.Column(
                    spacing=12,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Column(
                                    spacing=2,
                                    controls=[
                                        ft.Text("OVERALL BUDGET ALLOCATION", size=11, weight=ft.FontWeight.W_800, color=sub_col),
                                        ft.Text(
                                            f"{format_currency(total_spent, currency)} spent of {format_currency(effective_cap, currency)}",
                                            size=18,
                                            weight=ft.FontWeight.W_800,
                                            color=text_col,
                                        ),
                                    ],
                                ),
                                ft.OutlinedButton(
                                    "Set Monthly Target",
                                    icon=ft.Icons.EDIT_OUTLINED,
                                    on_click=_edit_overall,
                                ),
                            ],
                        ),
                        ft.ProgressBar(
                            value=min(1.0, overall_pct / 100.0) if effective_cap > 0 else 0.0,
                            color=overall_col,
                            bgcolor=input_bg,
                            bar_height=8,
                            border_radius=4,
                        ),
                        ft.ResponsiveRow(
                            spacing=10,
                            run_spacing=10,
                            controls=[
                                ft.Container(
                                    col={"xs": 6, "sm": 3},
                                    bgcolor=input_bg,
                                    border=ft.Border.all(1, border_col),
                                    border_radius=12,
                                    padding=ft.Padding.all(10),
                                    content=ft.Column(spacing=2, controls=[
                                        ft.Text("Monthly Target", size=10, color=sub_col),
                                        ft.Text(format_currency(overall_target, currency), size=13, weight=ft.FontWeight.W_700, color=text_col),
                                    ]),
                                ),
                                ft.Container(
                                    col={"xs": 6, "sm": 3},
                                    bgcolor=input_bg,
                                    border=ft.Border.all(1, border_col),
                                    border_radius=12,
                                    padding=ft.Padding.all(10),
                                    content=ft.Column(spacing=2, controls=[
                                        ft.Text("Category Budgets", size=10, color=sub_col),
                                        ft.Text(format_currency(cat_allocated, currency), size=13, weight=ft.FontWeight.W_700, color=primary_col),
                                    ]),
                                ),
                                ft.Container(
                                    col={"xs": 6, "sm": 3},
                                    bgcolor=input_bg,
                                    border=ft.Border.all(1, border_col),
                                    border_radius=12,
                                    padding=ft.Padding.all(10),
                                    content=ft.Column(spacing=2, controls=[
                                        ft.Text("Subcategory Budgets", size=10, color=sub_col),
                                        ft.Text(format_currency(sub_allocated, currency), size=13, weight=ft.FontWeight.W_700, color=COLOR_EMERALD_ACCENT),
                                    ]),
                                ),
                                ft.Container(
                                    col={"xs": 6, "sm": 3},
                                    bgcolor=input_bg,
                                    border=ft.Border.all(1, border_col),
                                    border_radius=12,
                                    padding=ft.Padding.all(10),
                                    content=ft.Column(spacing=2, controls=[
                                        ft.Text("Month Utilization", size=10, color=sub_col),
                                        ft.Text(f"{overall_pct:.1f}%", size=13, weight=ft.FontWeight.W_700, color=overall_col),
                                    ]),
                                ),
                            ],
                        ),
                    ],
                ),
            )

            self._categories_budget_col.controls.clear()
            cat_entries: List[Dict[str, Any]] = summary["categories"]

            if not cat_entries:
                self._categories_budget_col.controls.append(
                    ft.Container(
                        bgcolor=card_bg,
                        blur=SPATIAL_BLUR,
                        border=ft.Border.all(1, border_col),
                        border_radius=20,
                        padding=ft.Padding.all(24),
                        alignment=ft.Alignment.CENTER,
                        content=ft.Text("No active categories yet. Add categories in Dashboard or Settings.", color=sub_col),
                    )
                )
            else:
                for cat_info in cat_entries:
                    cid = cat_info["id"]
                    c_name = cat_info["name"]
                    c_col = cat_info["color"]
                    c_budget = cat_info["budget_paise"]
                    c_spent = cat_info["spent_paise"]
                    c_pct = cat_info["pct_used"]
                    c_has_budget = bool(c_budget and c_budget > 0)
                    c_bar_col = self._status_color(c_pct, c_has_budget, c_col)

                    c_status_str = (
                        f"{format_currency(c_spent, currency)} / {format_currency(c_budget, currency)} ({c_pct:.0f}%)"
                        if c_has_budget
                        else f"{format_currency(c_spent, currency)} spent • No budget set"
                    )

                    def _make_cat_editor(cat_id=cid, cname=c_name, cb=c_budget):
                        return lambda ev=None: self._open_budget_dialog(
                            title=cname,
                            subtitle=f"Set monthly budget for '{cname}' category.",
                            current_paise=cb,
                            currency=currency,
                            on_save=lambda raw, _cid=cat_id: self._category_service.set_category_budget(
                                _cid, user_id, raw, currency=currency
                            ),
                        )

                    sub_rows: List[ft.Control] = []
                    for sub_info in cat_info["subcategories"]:
                        sid = sub_info["id"]
                        s_name = sub_info["name"]
                        s_budget = sub_info["budget_paise"]
                        s_spent = sub_info["spent_paise"]
                        s_pct = sub_info["pct_used"]
                        s_has_budget = bool(s_budget and s_budget > 0)
                        s_bar_col = self._status_color(s_pct, s_has_budget, c_col)

                        s_status_str = (
                            f"{format_currency(s_spent, currency)} / {format_currency(s_budget, currency)} ({s_pct:.0f}%)"
                            if s_has_budget
                            else f"{format_currency(s_spent, currency)} spent • Unset"
                        )

                        def _make_sub_editor(sub_id=sid, sname=s_name, parent_name=c_name, sb=s_budget):
                            return lambda ev=None: self._open_budget_dialog(
                                title=f"{parent_name} → {sname}",
                                subtitle=f"Set monthly budget for subcategory '{sname}'.",
                                current_paise=sb,
                                currency=currency,
                                on_save=lambda raw, _sid=sub_id: self._category_service.set_subcategory_budget(
                                    _sid, user_id, raw, currency=currency
                                ),
                            )

                        sub_rows.append(
                            ft.Container(
                                bgcolor=input_bg,
                                border=ft.Border.all(1, border_col),
                                border_radius=12,
                                padding=ft.Padding.symmetric(horizontal=12, vertical=9),
                                content=ft.Column(
                                    spacing=6,
                                    controls=[
                                        ft.Row(
                                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                            controls=[
                                                ft.Row(
                                                    spacing=8,
                                                    expand=True,
                                                    controls=[
                                                        ft.Container(width=6, height=6, border_radius=3, bgcolor=s_bar_col),
                                                        ft.Text(s_name, size=12, weight=ft.FontWeight.W_600, color=text_col),
                                                    ],
                                                ),
                                                ft.Row(
                                                    spacing=8,
                                                    tight=True,
                                                    controls=[
                                                        ft.Text(s_status_str, size=11, weight=ft.FontWeight.W_600, color=sub_col),
                                                        ft.TextButton(
                                                            "Edit Budget" if s_has_budget else "Set Budget",
                                                            on_click=_make_sub_editor(),
                                                        ),
                                                    ],
                                                ),
                                            ],
                                        ),
                                        ft.ProgressBar(
                                            value=min(1.0, s_pct / 100.0) if s_has_budget else 0.0,
                                            color=s_bar_col,
                                            bgcolor=card_bg,
                                            bar_height=4,
                                            border_radius=3,
                                        ),
                                    ],
                                ),
                            )
                        )

                    card_controls: List[ft.Control] = [
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Row(
                                    spacing=10,
                                    expand=True,
                                    controls=[
                                        ft.Container(width=12, height=12, border_radius=6, bgcolor=c_col),
                                        ft.Column(
                                            spacing=1,
                                            expand=True,
                                            controls=[
                                                ft.Text(c_name, size=15, weight=ft.FontWeight.W_700, color=text_col),
                                                ft.Text(c_status_str, size=11, weight=ft.FontWeight.W_600, color=c_bar_col if c_has_budget else sub_col),
                                            ],
                                        ),
                                    ],
                                ),
                                ft.OutlinedButton(
                                    "Edit Budget" if c_has_budget else "Set Budget",
                                    icon=ft.Icons.EDIT_OUTLINED,
                                    on_click=_make_cat_editor(),
                                ),
                            ],
                        ),
                        ft.ProgressBar(
                            value=min(1.0, c_pct / 100.0) if c_has_budget else 0.0,
                            color=c_bar_col,
                            bgcolor=input_bg,
                            bar_height=7,
                            border_radius=4,
                        ),
                    ]

                    if sub_rows:
                        sub_sum = cat_info["subcategory_budget_sum_paise"]
                        sub_header_note = (
                            f"Subcategory Budgets ({len(sub_rows)}) • Allocated: {format_currency(sub_sum, currency)}"
                            if sub_sum > 0
                            else f"Subcategory Budgets ({len(sub_rows)})"
                        )
                        card_controls.append(
                            ft.Text(sub_header_note, size=11, weight=ft.FontWeight.W_700, color=sub_col)
                        )
                        card_controls.extend(sub_rows)

                    self._categories_budget_col.controls.append(
                        ft.Container(
                            bgcolor=card_bg,
                            blur=SPATIAL_BLUR,
                            border=ft.Border.all(1, border_col),
                            border_radius=22,
                            padding=ft.Padding.all(18),
                            animate=SPATIAL_ANIMATION,
                            shadow=ft.BoxShadow(
                                spread_radius=0,
                                blur_radius=22,
                                color=c["spatial_shadow"],
                                offset=ft.Offset(0, 6),
                            ),
                            content=ft.Column(spacing=10, controls=card_controls),
                        )
                    )

            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass
        except Exception as ex:
            logger.error("Error refreshing MonthlyBudgetView: %s", ex, exc_info=True)
