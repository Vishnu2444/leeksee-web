"""
Leaksee — Subscriptions & Recurring Expenses Screen (Spatial Web UI).

Tracks monthly bills, EMIs, OTT plans, and rent with:
- Monthly recurring burn summary & annual projection
- All / Active / Due Soon / Paused filter chips
- One-tap Log Now into the ledger, Pause/Resume, Edit & Delete
- Add/Edit subscription modal with category, subcategory, cycle, and auto-log
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Callable, Optional

import flet as ft

from components.transaction_card import _resolve_icon
from config.settings import (
    COLOR_CORAL_ACCENT,
    COLOR_EMERALD_ACCENT,
    COLOR_ERROR,
    DEFAULT_CURRENCY,
)
from config.theme_manager import SPATIAL_ANIMATION, SPATIAL_BLUR, theme_manager
from database.models import Subscription, SubscriptionCycle, SubscriptionStatus, User
from services.category_service import CategoryService
from services.profile_service import ProfileService
from services.subscription_service import DUE_SOON_WINDOW_DAYS, SubscriptionService
from utils.formatting import format_currency
from utils.session_context import get_session_user_id

logger = logging.getLogger(__name__)


class SubscriptionsView:
    """Spatial Glass Subscriptions & Recurring Expenses tab."""

    def __init__(self, switch_to_tab: Optional[Callable[[int], None]] = None) -> None:
        self._subscription_service = SubscriptionService()
        self._profile_service = ProfileService()
        self._category_service = CategoryService()
        self._switch_to_tab = switch_to_tab
        self._page: Optional[ft.Page] = None
        self._user: Optional[User] = None
        self._active_filter: str = "ALL"

        # Dynamic controls
        self._monthly_burn_text = ft.Text("₹0", size=28, weight=ft.FontWeight.W_800, color="#FFFFFF")
        self._annual_proj_text = ft.Text("₹0 / yr", size=14, weight=ft.FontWeight.W_700, color="#FFFFFF")
        self._summary_counts_text = ft.Text("0 active • 0 due soon", size=11, color="#E2E8F0")
        self._filter_row = ft.Row(scroll=ft.ScrollMode.HIDDEN, spacing=8)
        self._cards_grid = ft.ResponsiveRow(spacing=14, run_spacing=14)

    def set_page(self, page: ft.Page) -> None:
        self._page = page

    def _show_snackbar(self, message: str, bgcolor: str = "#10B981") -> None:
        if not self._page:
            return
        sb = ft.SnackBar(ft.Text(message, color="#FFFFFF", weight=ft.FontWeight.W_600), bgcolor=bgcolor, duration=2600)
        try:
            if hasattr(self._page, "overlay"):
                self._page.overlay.append(sb)
            self._page.snack_bar = sb
            sb.open = True
            self._page.update()
        except Exception:
            pass

    def _set_filter(self, filter_key: str) -> None:
        self._active_filter = filter_key
        self.refresh()

    def _on_log_now(self, sub: Subscription) -> None:
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            return
        currency = self._user.currency if self._user and self._user.currency else DEFAULT_CURRENCY
        try:
            self._subscription_service.log_now(sub.id, user_id)
            self.refresh()
            self._show_snackbar(
                f"Logged {sub.name} ({format_currency(sub.amount_paise, currency)}) to ledger!",
                COLOR_EMERALD_ACCENT,
            )
        except Exception as exc:
            logger.error("Failed to log subscription: %s", exc, exc_info=True)
            self._show_snackbar(f"Could not log bill: {exc}", COLOR_ERROR)

    def _on_toggle_pause(self, sub: Subscription) -> None:
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            return
        try:
            updated = self._subscription_service.toggle_status(sub.id, user_id)
            self.refresh()
            state_lbl = "paused" if updated.status == SubscriptionStatus.PAUSED.value else "resumed"
            self._show_snackbar(f"{sub.name} {state_lbl}.", "#6366F1")
        except Exception as exc:
            logger.error("Failed to toggle subscription status: %s", exc, exc_info=True)
            self._show_snackbar(f"Status update failed: {exc}", COLOR_ERROR)

    def _on_delete(self, sub: Subscription) -> None:
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            return
        try:
            self._subscription_service.delete_subscription(sub.id, user_id)
            self.refresh()
            self._show_snackbar(f"Removed {sub.name}.", COLOR_CORAL_ACCENT)
        except Exception as exc:
            logger.error("Failed to delete subscription: %s", exc, exc_info=True)
            self._show_snackbar(f"Delete failed: {exc}", COLOR_ERROR)

    def _open_add_edit_dialog(self, sub: Optional[Subscription] = None) -> None:
        if not self._page:
            return
        c = theme_manager.get_colors()
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            return
        cats = self._category_service.list_categories(user_id=user_id)

        name_field = ft.TextField(
            label="Bill / Subscription Name",
            hint_text="e.g. Netflix, Home Rent, Car EMI",
            value=sub.name if sub else "",
            dense=True,
            border_radius=12,
        )
        amt_field = ft.TextField(
            label="Amount",
            hint_text="e.g. 649",
            value=f"{sub.amount_paise / 100:.2f}" if sub else "",
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
            border_radius=12,
        )
        cycle_dd = ft.Dropdown(
            label="Billing Cycle",
            value=sub.billing_cycle if sub else SubscriptionCycle.MONTHLY.value,
            options=[
                ft.dropdown.Option(SubscriptionCycle.MONTHLY.value, "Monthly"),
                ft.dropdown.Option(SubscriptionCycle.QUARTERLY.value, "Quarterly"),
                ft.dropdown.Option(SubscriptionCycle.YEARLY.value, "Yearly"),
                ft.dropdown.Option(SubscriptionCycle.WEEKLY.value, "Weekly"),
            ],
            dense=True,
            border_radius=12,
        )
        due_field = ft.TextField(
            label="Next Due Date (YYYY-MM-DD)",
            value=sub.next_due_date.isoformat() if sub else date.today().isoformat(),
            dense=True,
            border_radius=12,
        )
        cat_dd = ft.Dropdown(
            label="Category",
            value=str(sub.category_id) if sub and sub.category_id else (str(cats[0].id) if cats else None),
            options=[ft.dropdown.Option(str(cat.id), cat.name) for cat in cats],
            dense=True,
            border_radius=12,
        )
        auto_switch = ft.Switch(
            label="Auto-log on due date at startup",
            value=sub.auto_log if sub else True,
            active_color=c["primary"],
        )
        notes_field = ft.TextField(
            label="Notes (optional)",
            value=sub.notes or "" if sub else "",
            dense=True,
            border_radius=12,
        )
        err_text = ft.Text("", size=11, color=COLOR_ERROR, visible=False)

        def _close(ev=None):
            dialog.open = False
            try:
                self._page.update()
            except Exception:
                pass

        def _save(ev):
            try:
                due_parsed = datetime.strptime((due_field.value or "").strip(), "%Y-%m-%d").date()
            except ValueError:
                err_text.value = "Use YYYY-MM-DD format for Next Due Date."
                err_text.visible = True
                try:
                    err_text.update()
                except Exception:
                    pass
                return

            cat_id = int(cat_dd.value) if cat_dd.value else None
            try:
                if sub:
                    self._subscription_service.update_subscription(
                        sub_id=sub.id,
                        user_id=user_id,
                        name=name_field.value or "",
                        amount_str=amt_field.value or "",
                        billing_cycle=cycle_dd.value or SubscriptionCycle.MONTHLY.value,
                        next_due_date=due_parsed,
                        category_id=cat_id,
                        clear_category=(cat_id is None),
                        auto_log=bool(auto_switch.value),
                        notes=notes_field.value or "",
                    )
                    msg = f"Updated {name_field.value}!"
                else:
                    self._subscription_service.create_subscription(
                        user_id=user_id,
                        name=name_field.value or "",
                        amount_str=amt_field.value or "",
                        billing_cycle=cycle_dd.value or SubscriptionCycle.MONTHLY.value,
                        next_due_date=due_parsed,
                        category_id=cat_id,
                        auto_log=bool(auto_switch.value),
                        notes=notes_field.value or "",
                    )
                    msg = f"Added {name_field.value}!"
                _close()
                self.refresh()
                self._show_snackbar(msg, COLOR_EMERALD_ACCENT)
            except Exception as exc:
                err_text.value = str(exc)
                err_text.visible = True
                try:
                    err_text.update()
                except Exception:
                    pass

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Edit Subscription" if sub else "Add Recurring Bill", weight=ft.FontWeight.W_800),
            content=ft.Container(
                width=400,
                content=ft.Column(
                    tight=True,
                    spacing=10,
                    controls=[name_field, amt_field, cycle_dd, due_field, cat_dd, auto_switch, notes_field, err_text],
                ),
            ),
            actions=[
                ft.TextButton("Cancel", on_click=_close),
                ft.ElevatedButton(
                    "Save",
                    bgcolor=c["primary_container"],
                    color="#FFFFFF",
                    on_click=_save,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        try:
            self._page.update()
        except Exception:
            pass

    def build(self) -> ft.Control:
        c = theme_manager.get_colors()
        text_col = c["on_surface"]

        top_bar = ft.Container(
            bgcolor=c["glass_card"],
            blur=SPATIAL_BLUR,
            border=ft.Border.only(bottom=ft.BorderSide(1, c["glass_border_subtle"])),
            padding=ft.Padding.symmetric(horizontal=22, vertical=10),
            animate=SPATIAL_ANIMATION,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.IconButton(
                                icon=ft.Icons.CHEVRON_LEFT,
                                icon_color=text_col,
                                icon_size=24,
                                tooltip="Back to Home",
                                on_click=lambda e: self._switch_to_tab(0) if self._switch_to_tab else None,
                            ),
                            ft.Text("Subscriptions & Bills", size=18, weight=ft.FontWeight.W_800, color=text_col),
                        ],
                    ),
                    ft.Container(
                        gradient=ft.LinearGradient(colors=["#3B82F6", "#7C3AED"]),
                        border_radius=18,
                        padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                        ink=True,
                        on_click=lambda e: self._open_add_edit_dialog(None),
                        content=ft.Row(
                            spacing=6,
                            tight=True,
                            controls=[
                                ft.Icon(ft.Icons.ADD_ROUNDED, size=16, color="#FFFFFF"),
                                ft.Text("Add Bill", size=12, weight=ft.FontWeight.W_700, color="#FFFFFF"),
                            ],
                        ),
                    ),
                ],
            ),
        )

        burn_hero = ft.Container(
            border_radius=24,
            padding=ft.Padding.all(22),
            gradient=ft.LinearGradient(
                begin=ft.Alignment.TOP_LEFT,
                end=ft.Alignment.BOTTOM_RIGHT,
                colors=["#1E40AF", "#4F46E5", "#7C3AED"],
            ),
            shadow=ft.BoxShadow(
                spread_radius=0,
                blur_radius=24,
                color=ft.Colors.with_opacity(0.32, "#4F46E5"),
                offset=ft.Offset(0, 8),
            ),
            content=ft.ResponsiveRow(
                spacing=14,
                run_spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Container(
                        col={"xs": 12, "md": 7},
                        content=ft.Column(
                            spacing=4,
                            controls=[
                                ft.Text(
                                    "MONTHLY RECURRING BURN",
                                    size=10,
                                    weight=ft.FontWeight.W_800,
                                    color=ft.Colors.with_opacity(0.85, "#E0E7FF"),
                                ),
                                self._monthly_burn_text,
                                self._summary_counts_text,
                            ],
                        ),
                    ),
                    ft.Container(
                        col={"xs": 12, "md": 5},
                        bgcolor=ft.Colors.with_opacity(0.18, "#FFFFFF"),
                        border=ft.Border.all(1, ft.Colors.with_opacity(0.28, "#FFFFFF")),
                        border_radius=16,
                        padding=ft.Padding.symmetric(horizontal=14, vertical=12),
                        content=ft.Column(
                            spacing=2,
                            controls=[
                                ft.Text(
                                    "ANNUAL PROJECTION",
                                    size=10,
                                    weight=ft.FontWeight.W_700,
                                    color=ft.Colors.with_opacity(0.85, "#E0E7FF"),
                                ),
                                self._annual_proj_text,
                            ],
                        ),
                    ),
                ],
            ),
        )

        self.refresh()

        scroll_content = ft.ListView(
            expand=True,
            spacing=16,
            padding=ft.Padding.symmetric(horizontal=22, vertical=16),
            controls=[
                burn_hero,
                self._filter_row,
                self._cards_grid,
                ft.Container(height=28),
            ],
        )

        return ft.Column(
            expand=True,
            spacing=0,
            controls=[
                top_bar,
                scroll_content,
            ],
        )

    def refresh(self) -> None:
        """Reload subscriptions, burn metrics, filter counts, and cards."""
        try:
            user_id = get_session_user_id(self._page)
            if not user_id:
                return
            self._user = self._profile_service.get_user_by_id(user_id)
            currency = self._user.currency if self._user and self._user.currency else DEFAULT_CURRENCY
            today_d = date.today()

            c = theme_manager.get_colors()
            summary = self._subscription_service.get_burn_summary(user_id, today_date=today_d)
            self._monthly_burn_text.value = f"{format_currency(summary['monthly_burn_paise'], currency)} / mo"
            self._annual_proj_text.value = f"{format_currency(summary['annual_projection_paise'], currency)} / yr"
            self._summary_counts_text.value = (
                f"{summary['active_count']} active • {summary['due_soon_count']} due soon • {summary['paused_count']} paused"
            )

            # Rebuild filter chips
            filter_specs = [
                ("ALL", f"All ({summary['total_count']})"),
                ("ACTIVE", f"Active ({summary['active_count']})"),
                ("DUE_SOON", f"Due Soon ({summary['due_soon_count']})"),
                ("PAUSED", f"Paused ({summary['paused_count']})"),
            ]
            self._filter_row.controls.clear()
            for key, label in filter_specs:
                is_sel = self._active_filter == key
                self._filter_row.controls.append(
                    ft.Container(
                        bgcolor=c["primary_container"] if is_sel else c["glass_card"],
                        blur=SPATIAL_BLUR,
                        border=ft.Border.all(1, c["glass_border_active"] if is_sel else c["glass_border"]),
                        border_radius=20,
                        padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                        ink=True,
                        on_click=lambda e, k=key: self._set_filter(k),
                        content=ft.Text(
                            label,
                            size=12,
                            weight=ft.FontWeight.W_700 if is_sel else ft.FontWeight.W_500,
                            color="#FFFFFF" if is_sel else c["on_surface"],
                        ),
                    )
                )

            # Rebuild subscription cards
            subs = self._subscription_service.list_subscriptions(
                user_id, filter_status=self._active_filter, today_date=today_d
            )
            self._cards_grid.controls.clear()

            if not subs:
                self._cards_grid.controls.append(
                    ft.Container(
                        col={"xs": 12},
                        bgcolor=c["glass_card"],
                        blur=SPATIAL_BLUR,
                        border=ft.Border.all(1, c["glass_border"]),
                        border_radius=24,
                        padding=ft.Padding.symmetric(vertical=36, horizontal=20),
                        alignment=ft.Alignment.CENTER,
                        content=ft.Column(
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=10,
                            controls=[
                                ft.Icon(ft.Icons.REPEAT_ROUNDED, size=40, color=c["primary"]),
                                ft.Text(
                                    "No recurring bills in this view",
                                    size=15,
                                    weight=ft.FontWeight.W_700,
                                    color=c["on_surface"],
                                ),
                                ft.Text(
                                    "Track Netflix, rent, EMIs, internet, and utilities to forecast monthly burn.",
                                    size=12,
                                    color=c["on_surface_variant"],
                                    text_align=ft.TextAlign.CENTER,
                                ),
                                ft.ElevatedButton(
                                    "Add First Subscription",
                                    bgcolor=c["primary_container"],
                                    color="#FFFFFF",
                                    on_click=lambda e: self._open_add_edit_dialog(None),
                                ),
                            ],
                        ),
                    )
                )
            else:
                for sub in subs:
                    self._cards_grid.controls.append(self._build_subscription_card(sub, currency, today_d, c))

            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass
        except Exception as exc:
            logger.error("Error refreshing subscriptions: %s", exc, exc_info=True)

    def _build_subscription_card(self, sub: Subscription, currency: str, today_d: date, c: dict) -> ft.Container:
        is_paused = sub.status == SubscriptionStatus.PAUSED.value
        days_until = (sub.next_due_date - today_d).days

        if is_paused:
            badge_txt, badge_col = "PAUSED", c["outline"]
        elif days_until < 0:
            badge_txt, badge_col = f"OVERDUE ({abs(days_until)}D)", COLOR_CORAL_ACCENT
        elif days_until == 0:
            badge_txt, badge_col = "DUE TODAY", COLOR_CORAL_ACCENT
        elif days_until <= DUE_SOON_WINDOW_DAYS:
            badge_txt, badge_col = f"DUE IN {days_until}D", "#F59E0B"
        else:
            badge_txt, badge_col = sub.next_due_date.strftime("%d %b %Y"), COLOR_EMERALD_ACCENT

        cat_name = sub.category.name if sub.category else "Recurring"
        cat_col = (sub.category.color if sub.category and sub.category.color else c["primary"])
        icon_val = _resolve_icon(sub.category.icon if sub.category and sub.category.icon else "repeat")

        return ft.Container(
            col={"xs": 12, "lg": 6},
            bgcolor=c["glass_card"],
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, c["glass_border"]),
            border_radius=22,
            padding=ft.Padding.all(18),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(spread_radius=0, blur_radius=20, color=c["spatial_shadow"], offset=ft.Offset(0, 6)),
            content=ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Row(
                                spacing=12,
                                expand=True,
                                controls=[
                                    ft.Container(
                                        width=42,
                                        height=42,
                                        border_radius=14,
                                        bgcolor=ft.Colors.with_opacity(0.18, cat_col),
                                        alignment=ft.Alignment.CENTER,
                                        content=ft.Icon(icon_val, size=20, color=cat_col),
                                    ),
                                    ft.Column(
                                        spacing=2,
                                        expand=True,
                                        controls=[
                                            ft.Text(
                                                sub.name,
                                                size=15,
                                                weight=ft.FontWeight.W_700,
                                                color=c["on_surface"],
                                                max_lines=1,
                                                overflow=ft.TextOverflow.ELLIPSIS,
                                            ),
                                            ft.Text(
                                                f"{cat_name} • {sub.billing_cycle.title()}"
                                                + (" • Auto-Log" if sub.auto_log else ""),
                                                size=11,
                                                color=c["on_surface_variant"],
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            ft.Column(
                                horizontal_alignment=ft.CrossAxisAlignment.END,
                                spacing=3,
                                controls=[
                                    ft.Text(
                                        format_currency(sub.amount_paise, currency),
                                        size=16,
                                        weight=ft.FontWeight.W_800,
                                        color=c["on_surface"],
                                    ),
                                    ft.Container(
                                        bgcolor=ft.Colors.with_opacity(0.16, badge_col),
                                        border=ft.Border.all(1, ft.Colors.with_opacity(0.4, badge_col)),
                                        border_radius=8,
                                        padding=ft.Padding.symmetric(horizontal=7, vertical=2),
                                        content=ft.Text(badge_txt, size=9, weight=ft.FontWeight.W_800, color=badge_col),
                                    ),
                                ],
                            ),
                        ],
                    ),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Row(
                                spacing=8,
                                controls=[
                                    ft.Container(
                                        bgcolor=c["primary_container"],
                                        border_radius=12,
                                        padding=ft.Padding.symmetric(horizontal=12, vertical=7),
                                        ink=True,
                                        tooltip="Record this bill immediately into your ledger",
                                        on_click=lambda e, s=sub: self._on_log_now(s),
                                        content=ft.Row(
                                            spacing=5,
                                            tight=True,
                                            controls=[
                                                ft.Icon(ft.Icons.BOLT_ROUNDED, size=15, color="#FFFFFF"),
                                                ft.Text("Log Now", size=12, weight=ft.FontWeight.W_700, color="#FFFFFF"),
                                            ],
                                        ),
                                    ),
                                    ft.Container(
                                        bgcolor=c["glass_pill"],
                                        border=ft.Border.all(1, c["glass_border"]),
                                        border_radius=12,
                                        padding=ft.Padding.symmetric(horizontal=10, vertical=7),
                                        ink=True,
                                        on_click=lambda e, s=sub: self._on_toggle_pause(s),
                                        content=ft.Text(
                                            "Resume" if is_paused else "Pause",
                                            size=12,
                                            weight=ft.FontWeight.W_600,
                                            color=c["on_surface"],
                                        ),
                                    ),
                                ],
                            ),
                            ft.Row(
                                spacing=2,
                                tight=True,
                                controls=[
                                    ft.IconButton(
                                        icon=ft.Icons.EDIT_OUTLINED,
                                        icon_size=18,
                                        icon_color=c["on_surface_variant"],
                                        tooltip="Edit Subscription",
                                        on_click=lambda e, s=sub: self._open_add_edit_dialog(s),
                                    ),
                                    ft.IconButton(
                                        icon=ft.Icons.DELETE_OUTLINE,
                                        icon_size=18,
                                        icon_color=c["tertiary"],
                                        tooltip="Delete Subscription",
                                        on_click=lambda e, s=sub: self._on_delete(s),
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        )
