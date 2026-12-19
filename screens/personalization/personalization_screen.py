"""
Leaksee — Settings Screen (Flet).

Matches Settings screen:
- Header: Back button, "Settings" + PRO badge, "LEAKSEE Pro", Theme toggle, Notifications
- 1. User Profile Card:
    - Gradient avatar with user initials and verified badge
    - User name + PRO MEMBER badge
    - Profession • Location & User Email
    - Quick metrics ribbon: Monthly Budget (editable) & Tracked Since
- 2. AI & Automation:
    - Smart Categorization switch (persistent)
    - Data Privacy & Storage disclosure dialog
- 3. Preferences & Region:
    - Primary Currency selector dialog
    - Categories & Subcategories manager
    - Financial Month Cycle selector dialog
    - Daily Expense Check reminder dialog
- 4. Security & Cloud Ledger:
    - Cloud Account (Email & Google OAuth PKCE)
    - Cloud Backup & Sync action with genuine upload & sync timestamp
    - Export Financial Ledger dialog (CSV, PDF, Excel .xlsx, Audit .txt, Snapshot & Import)
- 5. Theme & Display:
    - Segmented buttons: Light, Dark, System
- 6. Account Actions:
    - Help & AI Financial Concierge
    - Log Out from LEAKSEE
"""

from __future__ import annotations

import asyncio
import csv
import logging
import os
from pathlib import Path
import re
import shutil
from datetime import date, datetime, time
from typing import Callable, Optional, Union
from urllib.parse import quote

import flet as ft

from config.settings import (
    APP_VERSION,
    COLOR_CORAL_ACCENT,
    COLOR_EMERALD_ACCENT,
    COLOR_ERROR,
    COLOR_ON_PRIMARY,
    COLOR_ON_SURFACE,
    COLOR_ON_SURFACE_VARIANT,
    COLOR_OUTLINE,
    COLOR_OUTLINE_VARIANT,
    COLOR_PRIMARY,
    COLOR_PRIMARY_CONTAINER,
    COLOR_SECONDARY,
    COLOR_SECONDARY_CONTAINER,
    COLOR_SURFACE_CARD,
    COLOR_SURFACE_CONTAINER,
    COLOR_SURFACE_LOW,
    CURRENCY_SYMBOLS,
    DATABASE_PATH,
    DEFAULT_CURRENCY,
    IS_POSTGRES,
)
from config.theme_manager import SPATIAL_ANIMATION, SPATIAL_BLUR, ThemeMode, theme_manager
from database.models import Category, TransactionType, User
from services.calculation_service import CalculationService
from services.category_service import CategoryService
from services.clock_service import clock_service
from services.cloud_service import CloudService, resolve_app_origin
from services.profile_service import ProfileService
from services.transaction_service import TransactionService
from services.update_service import UpdateService
from utils.pdf_export import generate_audit_pdf_bytes
from utils.security import (
    bot_protection,
    mask_secret,
    redact_secrets,
    resolve_safe_export_path,
    validate_upload_file,
)
from utils.session_context import get_session_user_id
from utils.xlsx_export import generate_ledger_xlsx_bytes

logger = logging.getLogger(__name__)


class PersonalizationView:
    """Settings view matching Leaksee Settings design with fully functional options."""

    def __init__(
        self,
        switch_to_tab: Optional[Callable[[int], None]] = None,
        on_logout: Optional[Callable[[], None]] = None,
    ) -> None:
        self._profile_service = ProfileService()
        self._category_service = CategoryService()
        self._transaction_service = TransactionService()
        self._calculation_service = CalculationService()
        self._cloud_service = CloudService()
        self._update_service = UpdateService()
        self._user: Optional[User] = None
        self._page: Optional[ft.Page] = None
        self._switch_to_tab = switch_to_tab
        self._on_logout = on_logout

        # Profile details
        self._avatar_text = ft.Text("U", size=18, weight=ft.FontWeight.W_800, color=COLOR_ON_PRIMARY)
        self._name_text = ft.Text("", size=18, weight=ft.FontWeight.W_800, color=COLOR_ON_SURFACE)
        self._prof_text = ft.Text("", size=12, color=COLOR_ON_SURFACE_VARIANT)
        self._email_text = ft.Text("", size=11, color=COLOR_OUTLINE)
        self._budget_text = ft.Text("₹0", size=14, weight=ft.FontWeight.W_700, color=COLOR_ON_SURFACE)
        self._tracked_since_text = ft.Text("Jan 2026", size=14, weight=ft.FontWeight.W_700, color=COLOR_ON_SURFACE)

        # Region & Preferences controls
        self._currency_text = ft.Text("INR (₹)", size=11, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._cycle_text = ft.Text("1st of month", size=11, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._cycle_subtitle_text = ft.Text("Starts 1st of each month", size=11, color=COLOR_OUTLINE)
        self._daily_check_text = ft.Text("8:00 PM", size=11, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._daily_check_subtitle_text = ft.Text("Smart evening notification", size=11, color=COLOR_OUTLINE)
        self._cloud_sync_time_text = ft.Text("Not synced yet", size=11, color=COLOR_OUTLINE)
        self._sync_in_progress: bool = False
        self._sync_spinner = ft.ProgressRing(width=13, height=13, stroke_width=2, visible=False)
        self._sync_btn_label = ft.Text("Sync", size=12, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._sync_btn = ft.Container(
            bgcolor=COLOR_SURFACE_CONTAINER,
            border=ft.Border.all(1, COLOR_OUTLINE_VARIANT),
            border_radius=14,
            padding=ft.Padding.symmetric(horizontal=14, vertical=6),
            ink=True,
            on_click=self._on_cloud_sync_click,
            content=ft.Row(
                tight=True,
                spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[self._sync_spinner, self._sync_btn_label],
            ),
        )
        self._cloud_account_subtitle = ft.Text("Continue with Google to sync", size=11, color=COLOR_OUTLINE)
        self._cloud_account_pill = ft.Text("Google Sign-In", size=11, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._login_action_title = ft.Text("Continue with Google", size=14, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._login_action_icon = ft.Icon(ft.Icons.ACCOUNT_CIRCLE, color=COLOR_PRIMARY, size=18)
        self._storage_opt_subtitle = ft.Text("Offload old entries & reclaim DB storage", size=11, color=COLOR_OUTLINE)
        self._storage_opt_pill = ft.Text("0 KB", size=11, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._ota_subtitle = ft.Text(f"Current version v{APP_VERSION}", size=11, color=COLOR_OUTLINE)
        self._ota_pill = ft.Text("Check", size=11, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._export_path_pill_text = ft.Text("data/", size=11, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY)
        self._export_path_subtitle_text = ft.Text("Saved to project data/ folder", size=11, color=COLOR_OUTLINE)

        # Switches for AI & Automation
        self._smart_cat_switch = ft.Switch(
            value=True,
            active_color=COLOR_PRIMARY,
            on_change=lambda e: self._on_switch_toggle("smart_categorization_enabled", "Smart Categorization", e),
        )

        # Dialog inputs
        self._cat_name_input = ft.TextField(label="Category Name", dense=True)

        # Live Time & Date Indicator
        self._live_time_text = ft.Text(
            clock_service.format_short_status(),
            size=10,
            color=COLOR_OUTLINE,
            weight=ft.FontWeight.W_500,
        )
        clock_service.subscribe(self._on_clock_tick)

        # Theme icon & buttons
        self._theme_icon = ft.IconButton(
            icon=ft.Icons.LIGHT_MODE if theme_manager.is_dark() else ft.Icons.DARK_MODE,
            icon_color=COLOR_ON_SURFACE,
            icon_size=20,
            tooltip="Toggle Dark/Light Mode",
            on_click=self._on_toggle_theme,
        )

        self._theme_buttons_row = ft.Row(spacing=6)
        self._update_theme_buttons()
        theme_manager.add_listener(self._on_theme_changed)

    def set_page(self, page: ft.Page) -> None:
        self._page = page

    def _on_clock_tick(self, now: datetime) -> None:
        """Handle real-time 1-second clock ticks."""
        if hasattr(self, "_live_time_text") and self._live_time_text:
            new_val = clock_service.format_short_status(now)
            if self._live_time_text.value != new_val:
                self._live_time_text.value = new_val
            if clock_service.is_control_attached(self._live_time_text):
                try:
                    self._live_time_text.update()
                except Exception:
                    pass

    def _on_toggle_theme(self, e) -> None:
        theme_manager.toggle(self._page)

    def _set_theme(self, mode: ThemeMode) -> None:
        theme_manager.set_theme(mode, self._page)
        self._update_theme_buttons()
        try:
            self._theme_buttons_row.update()
        except Exception:
            pass

    def _update_theme_buttons(self) -> None:
        current_mode = theme_manager.mode
        is_dark = theme_manager.is_dark()

        def _theme_btn(label: str, icon: str, mode: ThemeMode) -> ft.Container:
            is_active = (current_mode == mode)
            active_bg = "#262A35" if is_dark else COLOR_SURFACE_CARD
            inactive_bg = "#171B26" if is_dark else COLOR_SURFACE_LOW
            active_col = "#C0C1FF" if is_dark else COLOR_PRIMARY
            inactive_col = "#908FA0" if is_dark else COLOR_OUTLINE
            return ft.Container(
                expand=True,
                bgcolor=active_bg if is_active else inactive_bg,
                border_radius=12,
                padding=ft.Padding.symmetric(vertical=10),
                alignment=ft.Alignment.CENTER,
                shadow=ft.BoxShadow(spread_radius=1, blur_radius=8, color="#00000040" if is_dark else f"{COLOR_ON_SURFACE}08") if is_active else None,
                ink=True,
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=6,
                    controls=[
                        ft.Icon(icon, size=16, color=active_col if is_active else inactive_col),
                        ft.Text(label, size=12, weight=ft.FontWeight.W_700 if is_active else ft.FontWeight.W_500, color=active_col if is_active else inactive_col),
                    ],
                ),
                on_click=lambda e, m=mode: self._set_theme(m),
            )

        self._theme_buttons_row.controls = [
            _theme_btn("Light", ft.Icons.LIGHT_MODE, ThemeMode.LIGHT),
            _theme_btn("Dark", ft.Icons.DARK_MODE, ThemeMode.DARK),
            _theme_btn("System", ft.Icons.SETTINGS_BRIGHTNESS, ThemeMode.SYSTEM),
        ]

    def _on_theme_changed(self) -> None:
        self._theme_icon.icon = ft.Icons.LIGHT_MODE if theme_manager.is_dark() else ft.Icons.DARK_MODE
        self._update_theme_buttons()
        if hasattr(self, "_live_time_text") and self._live_time_text:
            self._live_time_text.color = "#908FA0" if theme_manager.is_dark() else COLOR_OUTLINE
            try:
                self._live_time_text.update()
            except Exception:
                pass
        if self._page:
            try:
                self._theme_icon.update()
                self._theme_buttons_row.update()
            except Exception:
                pass

    def _show_snackbar(self, message: str, color: str = COLOR_PRIMARY) -> None:
        if self._page:
            sb = ft.SnackBar(
                content=ft.Text(message, color=COLOR_ON_PRIMARY, weight=ft.FontWeight.W_600),
                bgcolor=color,
                duration=2500,
            )
            self._page.overlay.append(sb)
            sb.open = True
            try:
                self._page.update()
            except Exception:
                pass

    def _on_switch_toggle(self, pref_key: str, label: str, e) -> None:
        val = e.control.value
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            return
        try:
            self._profile_service.set_preference(user_id, pref_key, "true" if val else "false")
            status = "enabled" if val else "disabled"
            self._show_snackbar(f"{label} {status}", COLOR_EMERALD_ACCENT if val else COLOR_PRIMARY)
        except Exception as ex:
            logger.error("Failed to save preference %s: %s", pref_key, ex)
            self._show_snackbar(f"Failed to update setting: {ex}", COLOR_ERROR)

    def _open_notifications_sheet(self, e=None) -> None:
        from components.notifications_sheet import show_notifications_dialog
        if self._page:
            show_notifications_dialog(self._page)

    def _open_category_management(self, e=None) -> None:
        from components.category_management_dialog import show_category_management_dialog
        if self._page:
            show_category_management_dialog(self._page, on_change=self.refresh)

    def _open_edit_profile_dialog(self, e=None) -> None:
        if not self._page:
            return

        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            return
        cur = self._user.currency if (self._user and self._user.currency) else DEFAULT_CURRENCY
        sym = CURRENCY_SYMBOLS.get(cur, "₹")

        name_input = ft.TextField(
            label="Your Name",
            value=self._user.name if self._user else "",
            dense=True,
        )
        profession_input = ft.TextField(
            label="Profession",
            value=self._user.profession if (self._user and self._user.profession) else "",
            dense=True,
        )
        current_loc = self._profile_service.get_preference(user_id, "user_location") or ""
        location_input = ft.TextField(
            label="Location (City, Country)",
            value=current_loc,
            dense=True,
        )
        current_email = self._profile_service.get_preference(user_id, "user_email")
        if not current_email:
            clean_name = self._user.name.lower().replace(" ", "") if (self._user and self._user.name) else "user"
            current_email = f"{clean_name}@leaksee.app"

        email_input = ft.TextField(
            label="Email Address",
            value=current_email,
            dense=True,
        )
        current_budget = str(self._user.monthly_income_paise // 100) if (self._user and self._user.monthly_income_paise) else "0"
        budget_input = ft.TextField(
            label=f"Monthly Budget ({sym})",
            value=current_budget,
            keyboard_type=ft.KeyboardType.NUMBER,
            dense=True,
        )

        def _save_profile(ev):
            try:
                new_name = name_input.value.strip() if name_input.value else ""
                new_prof = profession_input.value.strip() if profession_input.value else ""
                new_loc = location_input.value.strip() if location_input.value else ""
                new_email = email_input.value.strip() if email_input.value else ""
                new_budget = budget_input.value.strip() if budget_input.value else "0"
                if self._user:
                    self._profile_service.update_profile(
                        self._user.id,
                        name=new_name,
                        profession=new_prof,
                        monthly_income_str=new_budget,
                    )
                    if new_email:
                        self._profile_service.set_preference(self._user.id, "user_email", new_email)
                    self._profile_service.set_preference(self._user.id, "user_location", new_loc)
                self.refresh()
                dialog.open = False
                self._page.update()
                self._show_snackbar("Profile updated successfully!", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                self._show_snackbar(f"Failed to update profile: {ex}", COLOR_ERROR)

        def _cancel(ev):
            dialog.open = False
            self._page.update()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Edit Profile", weight=ft.FontWeight.W_700),
            content=ft.Column(
                spacing=12,
                tight=True,
                controls=[
                    name_input,
                    profession_input,
                    location_input,
                    email_input,
                    budget_input,
                ],
            ),
            actions=[
                ft.TextButton("Cancel", on_click=_cancel),
                ft.ElevatedButton("Save", bgcolor=COLOR_PRIMARY, color=COLOR_ON_PRIMARY, on_click=_save_profile),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        self._page.update()

    def _open_privacy_disclosure_dialog(self, e=None) -> None:
        if not self._page:
            return

        def _close(ev):
            dialog.open = False
            self._page.update()

        is_dark = theme_manager.is_dark()
        dlg_bg = "#151D30" if is_dark else COLOR_SURFACE_CARD
        dlg_text = "#FFFFFF" if is_dark else COLOR_ON_SURFACE

        dialog = ft.AlertDialog(
            modal=True,
            bgcolor=dlg_bg,
            title=ft.Row(
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.SHIELD_OUTLINED, color=COLOR_PRIMARY, size=22),
                    ft.Text("Privacy & Storage Disclosure", weight=ft.FontWeight.W_700, size=16, color=dlg_text),
                ],
            ),
            content=ft.Container(
                width=360,
                content=ft.Column(
                    spacing=12,
                    tight=True,
                    scroll=ft.ScrollMode.ADAPTIVE,
                    controls=[
                        ft.Text(
                            "Leaksee is engineered with privacy-first and deterministic local computing principles:",
                            size=12,
                            color=dlg_text,
                        ),
                        ft.Container(
                            bgcolor=f"{COLOR_PRIMARY}12",
                            border=ft.Border.all(1, f"{COLOR_PRIMARY}33"),
                            border_radius=10,
                            padding=ft.Padding.all(10),
                            content=ft.Column(
                                spacing=6,
                                controls=[
                                    ft.Text("💾 On-Device SQLite Storage", size=12, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY),
                                    ft.Text(
                                        "All your transactions, categories, budgets, and profile records are stored exclusively in a secure, sandboxed on-device database.",
                                        size=11,
                                        color=dlg_text,
                                    ),
                                ],
                            ),
                        ),
                        ft.Container(
                            bgcolor=f"{COLOR_EMERALD_ACCENT}12",
                            border=ft.Border.all(1, f"{COLOR_EMERALD_ACCENT}33"),
                            border_radius=10,
                            padding=ft.Padding.all(10),
                            content=ft.Column(
                                spacing=6,
                                controls=[
                                    ft.Text("🧮 100% Deterministic Integer Math", size=12, weight=ft.FontWeight.W_700, color=COLOR_EMERALD_ACCENT),
                                    ft.Text(
                                        "All balances, surplus, 50-30-20 splits, and burn calculations run locally using integer minor units. No cloud service is ever needed for your financial figures.",
                                        size=11,
                                        color=dlg_text,
                                    ),
                                ],
                            ),
                        ),
                        ft.Container(
                            bgcolor=f"{COLOR_SECONDARY}12",
                            border=ft.Border.all(1, f"{COLOR_SECONDARY}33"),
                            border_radius=10,
                            padding=ft.Padding.all(10),
                            content=ft.Column(
                                spacing=6,
                                controls=[
                                    ft.Text("🔒 Local Offline Engine", size=12, weight=ft.FontWeight.W_700, color=COLOR_SECONDARY),
                                    ft.Text(
                                        "Leaksee runs its financial assistant locally using an offline rule engine with zero external network traffic.",
                                        size=11,
                                        color=dlg_text,
                                    ),
                                ],
                            ),
                        ),
                    ],
                ),
            ),
            actions=[
                ft.ElevatedButton("Got It", bgcolor=COLOR_PRIMARY, color=COLOR_ON_PRIMARY, on_click=_close),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        self._page.update()

    def _open_currency_dialog(self, e=None) -> None:
        if not self._page or not self._user:
            return

        currencies = [
            ("INR", "Indian Rupee (₹)", "₹"),
            ("USD", "US Dollar ($)", "$"),
            ("EUR", "Euro (€)", "€"),
            ("GBP", "British Pound (£)", "£"),
            ("JPY", "Japanese Yen (¥)", "¥"),
            ("CAD", "Canadian Dollar ($)", "$"),
            ("AUD", "Australian Dollar ($)", "$"),
        ]

        def _select_currency(code: str, sym: str):
            try:
                self._profile_service.update_profile(self._user.id, currency=code)
                self._currency_text.value = f"{code} ({sym})"
                self.refresh()
                dialog.open = False
                self._page.update()
                self._show_snackbar(f"Primary currency set to {code} ({sym})", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                self._show_snackbar(f"Failed to change currency: {ex}", COLOR_ERROR)

        def _cancel(ev):
            dialog.open = False
            self._page.update()

        currency_rows = [
            ft.ListTile(
                leading=ft.Text(sym, size=18, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY),
                title=ft.Text(label, size=14, weight=ft.FontWeight.W_600),
                on_click=lambda ev, c=code, s=sym: _select_currency(c, s),
            )
            for code, label, sym in currencies
        ]

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Select Primary Currency", weight=ft.FontWeight.W_700),
            content=ft.Column(tight=True, spacing=4, controls=currency_rows),
            actions=[ft.TextButton("Cancel", on_click=_cancel)],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        self._page.update()

    def _open_cycle_dialog(self, e=None) -> None:
        """Opens dialog to set the billing cycle start day."""
        if not self._page or not self._user:
            return

        cycles = [
            ("1", "1st of month (Calendar start)"),
            ("5", "5th of month (Post-salary)"),
            ("10", "10th of month"),
            ("15", "15th of month (Mid-month)"),
            ("25", "25th of month (Salary week)"),
            ("last", "Last day of month"),
        ]

        def _select_cycle(key: str, label_text: str):
            try:
                self._profile_service.set_preference(self._user.id, "financial_cycle_start_day", key)
                if key == "last":
                    display_label = "Last day"
                    subtitle = "Starts on the last day of each month"
                elif key == "1":
                    display_label = "1st of month"
                    subtitle = "Starts 1st of each month"
                else:
                    display_label = f"{key}th of month"
                    subtitle = f"Starts {key}th of each month"
                self._cycle_text.value = display_label
                self._cycle_subtitle_text.value = subtitle
                dialog.open = False
                self._page.update()
                self._show_snackbar(f"Financial Month Cycle set to start on {display_label}", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                self._show_snackbar(f"Failed to update cycle: {ex}", COLOR_ERROR)

        def _cancel(ev):
            dialog.open = False
            self._page.update()

        cycle_controls = [
            ft.ListTile(
                leading=ft.Icon(ft.Icons.EVENT_REPEAT, color=COLOR_PRIMARY, size=20),
                title=ft.Text(label, size=13, weight=ft.FontWeight.W_600),
                on_click=lambda ev, k=k, l=label: _select_cycle(k, l),
            )
            for k, label in cycles
        ]

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Financial Month Cycle", weight=ft.FontWeight.W_700),
            content=ft.Column(tight=True, spacing=4, controls=cycle_controls),
            actions=[ft.TextButton("Cancel", on_click=_cancel)],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        self._page.update()

    @staticmethod
    def _parse_and_format_time(time_str: str) -> Optional[str]:
        """Parses and formats user input time string into standard 'H:MM AM/PM'."""
        if not time_str or not time_str.strip():
            return None
        s = time_str.strip().upper()
        s = re.sub(r"(\d+)\s*(AM|PM)", r"\1 \2", s)

        # Check if user entered something like '8:30' or '8' without AM/PM
        if not ("AM" in s or "PM" in s):
            try:
                parts = s.split(":")
                h = int(parts[0])
                m = int(parts[1]) if len(parts) > 1 else 0
                if 0 <= h <= 23 and 0 <= m <= 59:
                    if 1 <= h <= 11:
                        return f"{h}:{m:02d} PM"
                    elif h == 0:
                        return f"12:{m:02d} AM"
                    elif h == 12:
                        return f"12:{m:02d} PM"
                    else:
                        return f"{h - 12}:{m:02d} PM"
            except Exception:
                pass

        formats = [
            "%I:%M %p",
            "%I:%M%p",
            "%I %p",
            "%I%p",
            "%H:%M",
            "%H:%M:%S",
        ]
        for fmt in formats:
            try:
                dt = datetime.strptime(s, fmt)
                hour = dt.hour % 12 or 12
                minute = dt.minute
                ampm = "AM" if dt.hour < 12 else "PM"
                return f"{hour}:{minute:02d} {ampm}"
            except ValueError:
                pass
        return None

    def _open_daily_check_dialog(self, e=None) -> None:
        """Opens dialog to set the daily expense check reminder time."""
        if not self._page or not self._user:
            return

        current_val = self._daily_check_text.value or "8:00 PM"
        is_custom = current_val not in ("7:00 PM", "8:00 PM", "9:00 PM", "10:00 PM", "Off")
        custom_label = f"Custom Time ({current_val})" if is_custom else "Custom Time..."

        times = [
            ("7:00 PM", "7:00 PM (Early Evening)"),
            ("8:00 PM", "8:00 PM (Recommended)"),
            ("9:00 PM", "9:00 PM (Late Evening)"),
            ("10:00 PM", "10:00 PM (Night Review)"),
            ("Custom", custom_label),
            ("Off", "Disabled (No notifications)"),
        ]

        def _select_time(val: str, label_text: str):
            if val == "Custom":
                dialog.open = False
                if self._page:
                    try:
                        self._page.update()
                    except Exception:
                        pass
                self._open_custom_daily_check_dialog()
                return

            try:
                self._profile_service.set_preference(self._user.id, "daily_expense_check_time", val)
                self._daily_check_text.value = val
                self._daily_check_subtitle_text.value = "Reminders disabled" if val == "Off" else f"Smart reminder at {val}"
                dialog.open = False
                if self._page:
                    try:
                        self._page.update()
                    except Exception:
                        pass
                if val == "Off":
                    self._show_snackbar("Daily expense check reminders turned off")
                else:
                    self._show_snackbar(f"Daily check reminder scheduled for {val}", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                self._show_snackbar(f"Failed to update daily check: {ex}", COLOR_ERROR)

        def _cancel(ev):
            dialog.open = False
            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass

        time_controls = [
            ft.ListTile(
                leading=ft.Icon(
                    ft.Icons.SCHEDULE if v != "Off" and v != "Custom" else (ft.Icons.ACCESS_TIME_FILLED if v == "Custom" else ft.Icons.NOTIFICATIONS_OFF_OUTLINED),
                    color=COLOR_PRIMARY if v != "Off" else COLOR_OUTLINE,
                    size=20,
                ),
                title=ft.Text(label, size=13, weight=ft.FontWeight.W_600),
                on_click=lambda ev, v=v, l=label: _select_time(v, l),
            )
            for v, label in times
        ]

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Daily Expense Check Time", weight=ft.FontWeight.W_700),
            content=ft.Column(tight=True, spacing=4, controls=time_controls),
            actions=[ft.TextButton("Cancel", on_click=_cancel)],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        if self._page:
            try:
                self._page.update()
            except Exception:
                pass

    def _open_custom_daily_check_dialog(self, e=None) -> None:
        """Opens dialog to pick or enter a custom daily expense check reminder time."""
        if not self._page or not self._user:
            return

        current_val = self._daily_check_text.value or "8:00 PM"
        initial_val = current_val if current_val != "Off" else "8:30 PM"

        time_field = ft.TextField(
            value=initial_val,
            label="Custom Time",
            hint_text="e.g. 6:30 PM or 20:30",
            border_radius=12,
            border_color=COLOR_OUTLINE_VARIANT,
            focused_border_color=COLOR_PRIMARY,
            text_size=15,
            prefix_icon=ft.Icons.SCHEDULE,
            autofocus=True,
        )
        error_text = ft.Text("", color=COLOR_ERROR, size=12, visible=False)

        def _set_field_time(t_str: str):
            time_field.value = t_str
            error_text.visible = False
            try:
                time_field.update()
                error_text.update()
            except Exception:
                pass

        def _on_tp_change(ev):
            if tp.value:
                picked = tp.value
                hour = picked.hour % 12 or 12
                ampm = "AM" if picked.hour < 12 else "PM"
                formatted = f"{hour}:{picked.minute:02d} {ampm}"
                _set_field_time(formatted)

        tp = ft.TimePicker(
            confirm_text="Set Time",
            cancel_text="Cancel",
            help_text="Select Daily Check Time",
            on_change=_on_tp_change,
        )

        def _open_clock(ev):
            if self._page:
                self._page.overlay.append(tp)
                tp.open = True
                try:
                    self._page.update()
                except Exception:
                    pass

        def _confirm_custom(ev):
            raw = (time_field.value or "").strip()
            formatted = self._parse_and_format_time(raw)
            if not formatted:
                error_text.value = "Please enter a valid time (e.g. 6:30 PM or 20:30)."
                error_text.visible = True
                try:
                    error_text.update()
                except Exception:
                    pass
                return

            try:
                self._profile_service.set_preference(self._user.id, "daily_expense_check_time", formatted)
                self._daily_check_text.value = formatted
                self._daily_check_subtitle_text.value = f"Smart reminder at {formatted}"
                custom_dialog.open = False
                if self._page:
                    try:
                        self._page.update()
                    except Exception:
                        pass
                self._show_snackbar(f"Daily check reminder scheduled for {formatted}", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                self._show_snackbar(f"Failed to update daily check: {ex}", COLOR_ERROR)

        def _cancel_custom(ev):
            custom_dialog.open = False
            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass

        quick_times = ["6:00 PM", "6:30 PM", "7:30 PM", "8:30 PM", "9:30 PM", "10:30 PM"]
        chips_row = ft.Row(
            wrap=True,
            spacing=6,
            run_spacing=6,
            controls=[
                ft.Chip(
                    label=ft.Text(qt, size=12),
                    on_click=lambda ev, t=qt: _set_field_time(t),
                )
                for qt in quick_times
            ],
        )

        custom_dialog = ft.AlertDialog(
            modal=True,
            title=ft.Row(
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(ft.Icons.ACCESS_TIME_FILLED, color=COLOR_PRIMARY, size=22),
                    ft.Text("Custom Reminder Time", weight=ft.FontWeight.W_700),
                ],
            ),
            content=ft.Column(
                tight=True,
                spacing=12,
                controls=[
                    ft.Text(
                        "Set any specific time for your daily evening expense check notification:",
                        size=12,
                        color=COLOR_ON_SURFACE_VARIANT,
                    ),
                    time_field,
                    error_text,
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text("Quick select:", size=11, weight=ft.FontWeight.W_600, color=COLOR_ON_SURFACE_VARIANT),
                            ft.TextButton(
                                "Pick from Clock",
                                icon=ft.Icons.WATCH_LATER_OUTLINED,
                                on_click=_open_clock,
                            ),
                        ],
                    ),
                    chips_row,
                ],
            ),
            actions=[
                ft.TextButton("Cancel", on_click=_cancel_custom),
                ft.ElevatedButton(
                    "Save Time",
                    bgcolor=COLOR_PRIMARY_CONTAINER,
                    color=COLOR_ON_PRIMARY,
                    on_click=_confirm_custom,
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(custom_dialog)
        custom_dialog.open = True
        if self._page:
            try:
                self._page.update()
            except Exception:
                pass

    def _set_sync_loading(self, loading: bool) -> None:
        self._sync_in_progress = loading
        self._sync_spinner.visible = loading
        self._sync_btn_label.value = "Syncing..." if loading else "Sync"
        self._sync_btn.disabled = loading
        try:
            self._sync_btn.update()
        except Exception:
            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass

    def _on_cloud_sync_click(self, e=None) -> None:
        """Perform genuine Supabase Cloud backup sync with loading lock and error handling."""
        if self._sync_in_progress:
            return
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            self._show_snackbar("Please sign in first before syncing.", COLOR_ERROR)
            return

        sess = self._cloud_service.get_session_info(user_id)
        if not (sess["configured"] and sess["signed_in"]):
            self._show_snackbar(
                "Sign in with Google or Email in Cloud Account to sync backups to Supabase.",
                COLOR_PRIMARY,
            )
            self._open_cloud_account_dialog()
            return

        def _apply_sync_result(res: dict) -> None:
            synced_at = res.get("synced_at") or datetime.now().strftime("today, %I:%M %p").replace(" 0", " ")
            self._cloud_sync_time_text.value = f"Last synced {synced_at}"
            try:
                self._cloud_sync_time_text.update()
            except Exception:
                pass
            if not IS_POSTGRES and DATABASE_PATH.exists():
                try:
                    os.makedirs("data", exist_ok=True)
                    backup_path = os.path.abspath(os.path.join("data", "leaksee_cloud_sync_backup.db"))
                    shutil.copy2(DATABASE_PATH, backup_path)
                except Exception:
                    pass
            self._show_snackbar(
                f"Synced to Supabase Cloud ({res['transactions']} txns, "
                f"{res['subscriptions']} subs, {res['categories']} categories)!",
                COLOR_EMERALD_ACCENT,
            )

        if isinstance(self._page, ft.Page) and hasattr(self._page, "run_task"):
            self._set_sync_loading(True)

            async def _sync_async():
                try:
                    res = await asyncio.to_thread(self._cloud_service.backup_to_cloud, user_id)
                    _apply_sync_result(res)
                except Exception as ex:
                    safe_err = redact_secrets(str(ex))
                    logger.warning("Cloud sync failed for user_id=%s: %s", user_id, safe_err)
                    self._show_snackbar(f"Sync failed: {safe_err}", COLOR_ERROR)
                finally:
                    self._set_sync_loading(False)

            self._page.run_task(_sync_async)
            return

        # Synchronous fallback when called outside live Flet event loop (e.g. unit checks)
        self._set_sync_loading(True)
        try:
            res = self._cloud_service.backup_to_cloud(user_id)
            _apply_sync_result(res)
        except Exception as ex:
            safe_err = redact_secrets(str(ex))
            logger.warning("Cloud sync failed for user_id=%s: %s", user_id, safe_err)
            self._show_snackbar(f"Sync failed: {safe_err}", COLOR_ERROR)
        finally:
            self._set_sync_loading(False)

    def _open_cloud_account_dialog(self, e=None) -> None:
        """Open Cloud Account (Email & Google OAuth PKCE) + Cloud Backup/Restore dialog."""
        if not self._page:
            return
        c = theme_manager.get_colors()
        user_id = get_session_user_id(self._page, self._user)
        sess = self._cloud_service.get_session_info(user_id)
        supa_url, supa_key = self._cloud_service.get_supabase_config(user_id)

        email_field = ft.TextField(label="Email", value=sess.get("email") or "", dense=True, border_radius=12)
        pass_field = ft.TextField(label="Password", password=True, can_reveal_password=True, dense=True, border_radius=12)
        oauth_code_field = ft.TextField(
            label="OAuth Code (if redirected manually)",
            hint_text="Paste ?code=... from callback URL",
            dense=True,
            border_radius=12,
        )
        challenge_state = {"data": bot_protection.issue_challenge()}
        bot_answer_field = ft.TextField(
            label=challenge_state["data"]["prompt"],
            hint_text="Human verification answer",
            dense=True,
            border_radius=12,
        )

        def _refresh_bot_challenge() -> None:
            challenge_state["data"] = bot_protection.issue_challenge()
            bot_answer_field.label = challenge_state["data"]["prompt"]
            bot_answer_field.value = ""

        url_field = ft.TextField(label="Supabase URL", value=supa_url, dense=True, border_radius=12)
        key_field = ft.TextField(
            label="Supabase Public Anon Key",
            value=supa_key,
            hint_text=mask_secret(supa_key) if supa_key else "sb_publishable_... / anon JWT",
            password=True,
            can_reveal_password=False,
            dense=True,
            border_radius=12,
        )
        google_cid_existing, _ = self._cloud_service.get_google_oauth_client(user_id)
        google_cid_field = ft.TextField(
            label="Google OAuth Client ID (optional, if not using Supabase)",
            hint_text="...apps.googleusercontent.com",
            value=google_cid_existing,
            dense=True,
            border_radius=12,
        )
        status_txt = ft.Text(
            f"Signed in as {sess['email']} ({sess['provider']})" if sess["signed_in"] else "Not signed in — Register or Sign In with Email/Google",
            size=12,
            weight=ft.FontWeight.W_600,
            color=COLOR_EMERALD_ACCENT if sess["signed_in"] else c["on_surface_variant"],
        )

        cloud_cfg_box = ft.Column(
            spacing=8,
            visible=False,
            controls=[
                ft.Text("Cloud / Google Setup (add Supabase OR Google Client ID)", size=11, weight=ft.FontWeight.W_700, color=c["on_surface_variant"]),
                url_field,
                key_field,
                google_cid_field,
            ],
        )

        def _toggle_cloud_cfg(ev=None):
            cloud_cfg_box.visible = not cloud_cfg_box.visible
            try:
                dialog.update()
            except Exception:
                pass

        def _close(ev=None):
            dialog.open = False
            try:
                self._page.update()
            except Exception:
                pass

        def _save_optional_cloud_fields() -> None:
            raw_url = (url_field.value or "").strip()
            raw_key = (key_field.value or "").strip()
            raw_gcid = (google_cid_field.value or "").strip()
            if raw_url or raw_key:
                self._cloud_service.save_supabase_config(user_id, raw_url, raw_key)
            if raw_gcid:
                self._cloud_service.save_google_oauth_client(user_id, raw_gcid)

        def _apply_supabase_fields_if_provided() -> None:
            _save_optional_cloud_fields()

        def _save_cfg(ev):
            try:
                _save_optional_cloud_fields()
                status_txt.value = "Cloud configuration saved."
                status_txt.color = COLOR_EMERALD_ACCENT
                self.refresh()
                try:
                    dialog.update()
                except Exception:
                    pass
            except Exception as ex:
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                try:
                    status_txt.update()
                except Exception:
                    pass

        def _email_signin(ev):
            try:
                _save_optional_cloud_fields()
                res = self._cloud_service.sign_in_email(
                    user_id,
                    email_field.value or "",
                    pass_field.value or "",
                    bot_token=challenge_state["data"]["token"],
                    bot_answer=bot_answer_field.value or "",
                )
                _close()
                self.refresh()
                self._show_snackbar(f"Signed in as {res['email']}", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                _refresh_bot_challenge()
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                try:
                    dialog.update()
                except Exception:
                    pass

        def _email_signup(ev):
            try:
                _save_optional_cloud_fields()
                res = self._cloud_service.sign_up_email(
                    user_id,
                    email_field.value or "",
                    pass_field.value or "",
                    bot_token=challenge_state["data"]["token"],
                    bot_answer=bot_answer_field.value or "",
                )
                if res.get("signed_in"):
                    _close()
                    self.refresh()
                    self._show_snackbar(f"Account created & signed in as {res['email']}", COLOR_EMERALD_ACCENT)
                else:
                    _refresh_bot_challenge()
                    status_txt.value = res.get("message", "Confirmation required.")
                    status_txt.color = c["primary"]
                    try:
                        dialog.update()
                    except Exception:
                        pass
            except Exception as ex:
                _refresh_bot_challenge()
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                try:
                    dialog.update()
                except Exception:
                    pass

        def _launch_external_url(target_url: str) -> None:
            if not isinstance(self._page, ft.Page) or not hasattr(self._page, "run_task"):
                return

            async def _launch_async():
                try:
                    launcher = ft.UrlLauncher()
                    await asyncio.sleep(0.05)
                    await launcher.launch_url(target_url, web_only_window_name="_self")
                except Exception as launch_ex:
                    logger.warning("UrlLauncher failed: %s", redact_secrets(str(launch_ex)))

            self._page.run_task(_launch_async)

        def _google_oauth(ev):
            try:
                _save_optional_cloud_fields()
                page_url = getattr(self._page, "url", None)
                prep = self._cloud_service.prepare_google_oauth_state(
                    user_id, page_url=page_url, page=self._page
                )
                origin = resolve_app_origin(page_url, page=self._page)
                start_url = f"{origin}/auth/google/start?sid={quote(prep['state_token'], safe='')}"
                _launch_external_url(start_url)
                status_txt.value = (
                    "Redirecting to Google Sign-In... If your browser stays here, "
                    "complete sign-in or paste the ?code= / callback URL below."
                )
                status_txt.color = c["primary"]
                try:
                    status_txt.update()
                except Exception:
                    pass
            except Exception as ex:
                cloud_cfg_box.visible = True
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                try:
                    dialog.update()
                except Exception:
                    pass

        def _exchange_code(ev):
            try:
                _apply_supabase_fields_if_provided()
                res = self._cloud_service.exchange_oauth_code(user_id, oauth_code_field.value or "")
                _close()
                self.refresh()
                self._show_snackbar(f"Google account connected: {res['email']}", COLOR_EMERALD_ACCENT)
            except Exception as ex:
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                try:
                    status_txt.update()
                except Exception:
                    pass

        def _cloud_restore(ev):
            try:
                counts = self._cloud_service.restore_from_cloud(user_id)
                _close()
                self.refresh()
                self._show_snackbar(
                    f"Restored {counts['transactions']} txns, {counts['subscriptions']} subs, {counts['categories']} categories!",
                    COLOR_EMERALD_ACCENT,
                )
            except Exception as ex:
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                try:
                    status_txt.update()
                except Exception:
                    pass

        def _cloud_signout(ev):
            self._cloud_service.sign_out(user_id)
            _close()
            self.refresh()
            self._show_snackbar("Signed out of Cloud Account.", c["primary"])

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Cloud Account & Sync", weight=ft.FontWeight.W_800),
            content=ft.Container(
                width=430,
                content=ft.Column(
                    tight=True,
                    scroll=ft.ScrollMode.AUTO,
                    spacing=10,
                    controls=[
                        status_txt,
                        email_field,
                        pass_field,
                        bot_answer_field,
                        ft.Row(
                            spacing=8,
                            controls=[
                                ft.ElevatedButton("Sign In", expand=True, bgcolor=c["primary_container"], color="#FFFFFF", on_click=_email_signin),
                                ft.OutlinedButton("Register", expand=True, on_click=_email_signup),
                            ],
                        ),
                        ft.ElevatedButton(
                            "Continue with Google (OAuth PKCE)",
                            icon=ft.Icons.LOGIN,
                            bgcolor=c["glass_pill"],
                            color=c["on_surface"],
                            on_click=_google_oauth,
                        ),
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.TextButton("Cloud / Google Setup", icon=ft.Icons.SETTINGS_OUTLINED, on_click=_toggle_cloud_cfg),
                                ft.TextButton("Sign Out", on_click=_cloud_signout) if sess["signed_in"] else ft.Container(),
                            ],
                        ),
                        cloud_cfg_box,
                        ft.Row(
                            spacing=6,
                            controls=[
                                ft.Container(expand=True, content=oauth_code_field),
                                ft.TextButton("Verify Code", on_click=_exchange_code),
                            ],
                        ),
                        ft.Divider(height=8),
                        ft.Text("Cloud Backup & Restore", size=12, weight=ft.FontWeight.W_700),
                        ft.Row(
                            spacing=8,
                            controls=[
                                ft.ElevatedButton("Backup Now", expand=True, on_click=lambda ev: (self._on_cloud_sync_click(), _close())),
                                ft.OutlinedButton("Restore Cloud", expand=True, on_click=_cloud_restore),
                            ],
                        ),
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Save Setup", on_click=_save_cfg),
                ft.TextButton("Close", on_click=_close),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        try:
            self._page.update()
        except Exception:
            pass

    def _open_storage_optimization_dialog(self, e=None) -> None:
        """Open Local Storage Optimization dialog (offload old transactions & restore on demand)."""
        if not self._page:
            return
        c = theme_manager.get_colors()
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            return
        days_dd = ft.Dropdown(
            label="Offload transactions older than",
            value="90",
            options=[
                ft.dropdown.Option("90", "90 Days"),
                ft.dropdown.Option("180", "180 Days"),
                ft.dropdown.Option("365", "365 Days"),
            ],
            dense=True,
            border_radius=12,
        )
        stats_text = ft.Text("", size=12, color=c["on_surface"])

        def _refresh_stats():
            days = int(days_dd.value or "90")
            st = self._cloud_service.get_storage_stats(user_id, older_than_days=days)
            kb = st["db_size_bytes"] / 1024.0
            stats_text.value = (
                f"Local DB Size: {kb:.1f} KB\n"
                f"Local Transactions: {st['total_local_transactions']}\n"
                f"Eligible to Offload (> {days}d): {st['offloadable_count']}\n"
                f"Archived / Offloaded: {st['archived_count']}"
            )
            try:
                stats_text.update()
            except Exception:
                pass

        days_dd.on_change = lambda ev: _refresh_stats()
        _refresh_stats()

        def _close(ev=None):
            dialog.open = False
            try:
                self._page.update()
            except Exception:
                pass

        def _offload(ev):
            try:
                days = int(days_dd.value or "90")
                res = self._cloud_service.offload_old_transactions(user_id, older_than_days=days)
                _refresh_stats()
                self.refresh()
                self._show_snackbar(
                    f"Offloaded {res['offloaded_count']} older transaction(s) ({res['mode']}).",
                    COLOR_EMERALD_ACCENT,
                )
            except Exception as ex:
                self._show_snackbar(f"Offload failed: {ex}", COLOR_ERROR)

        def _restore(ev):
            try:
                res = self._cloud_service.restore_offloaded_transactions(user_id)
                _refresh_stats()
                self.refresh()
                self._show_snackbar(
                    f"Restored {res['restored_count']} archived transaction(s) to local ledger.",
                    COLOR_EMERALD_ACCENT,
                )
            except Exception as ex:
                self._show_snackbar(f"Restore failed: {ex}", COLOR_ERROR)

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Local Storage Optimization", weight=ft.FontWeight.W_800),
            content=ft.Container(
                width=400,
                content=ft.Column(
                    tight=True,
                    spacing=12,
                    controls=[
                        ft.Text(
                            "Archive older historical transactions to reclaim SQLite storage while keeping them restorable on demand.",
                            size=12,
                            color=c["on_surface_variant"],
                        ),
                        days_dd,
                        ft.Container(
                            bgcolor=c["glass_pill"],
                            border=ft.Border.all(1, c["glass_border"]),
                            border_radius=14,
                            padding=ft.Padding.all(12),
                            content=stats_text,
                        ),
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Restore Archived", on_click=_restore),
                ft.ElevatedButton("Offload Now", bgcolor=c["primary_container"], color="#FFFFFF", on_click=_offload),
                ft.TextButton("Close", on_click=_close),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        try:
            self._page.update()
        except Exception:
            pass

    def _open_ota_updates_dialog(self, e=None) -> None:
        """Open App Updates (OTA) checker dialog against GitHub Releases."""
        if not self._page:
            return
        c = theme_manager.get_colors()
        info = self._update_service.check_for_updates()
        self._ota_subtitle.value = (
            f"Update available: v{info.latest_version}"
            if info.update_available
            else f"v{info.current_version} • Checked {info.checked_at}"
        )
        self._ota_pill.value = f"v{info.latest_version}" if info.update_available else "Up to date"

        progress_bar = ft.ProgressBar(value=0.0, visible=False, color=c["primary_container"])
        status_lbl = ft.Text(
            (
                f"New release available: v{info.latest_version} ({info.release_name})"
                if info.update_available
                else (info.error or f"You are running the latest version (v{info.current_version}).")
            ),
            size=13,
            weight=ft.FontWeight.W_600,
            color=COLOR_EMERALD_ACCENT if info.update_available else c["on_surface"],
        )
        notes_lbl = ft.Text(
            info.release_notes or "No release notes available.",
            size=11,
            color=c["on_surface_variant"],
        )

        def _close(ev=None):
            dialog.open = False
            try:
                self._page.update()
            except Exception:
                pass

        def _open_release(ev):
            if info.html_url and hasattr(self._page, "launch_url"):
                self._page.launch_url(info.html_url)

        def _download_asset(ev):
            if not info.assets:
                _open_release(ev)
                return
            asset = info.assets[0]
            progress_bar.visible = True
            try:
                progress_bar.update()
            except Exception:
                pass
            try:
                dest = os.path.join(self._get_export_directory(), asset["name"] or f"leaksee_v{info.latest_version}.zip")
                self._update_service.download_release_asset(
                    asset["download_url"],
                    Path(dest),
                    progress_cb=lambda val: setattr(progress_bar, "value", val),
                )
                status_lbl.value = f"Downloaded release package to {dest}"
                status_lbl.color = COLOR_EMERALD_ACCENT
                self._page.update()
            except Exception as ex:
                status_lbl.value = f"Download failed: {ex}"
                status_lbl.color = COLOR_ERROR
                try:
                    self._page.update()
                except Exception:
                    pass

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("App Updates (OTA)", weight=ft.FontWeight.W_800),
            content=ft.Container(
                width=410,
                content=ft.Column(
                    tight=True,
                    spacing=10,
                    controls=[
                        ft.Text(f"Installed Version: v{info.current_version}", size=12, color=c["on_surface_variant"]),
                        status_lbl,
                        progress_bar,
                        ft.Container(
                            bgcolor=c["glass_pill"],
                            border=ft.Border.all(1, c["glass_border"]),
                            border_radius=12,
                            padding=ft.Padding.all(10),
                            content=notes_lbl,
                        ),
                    ],
                ),
            ),
            actions=[
                ft.TextButton("View on GitHub", on_click=_open_release),
                ft.ElevatedButton(
                    "Download Release" if info.assets else "Open Releases",
                    bgcolor=c["primary_container"],
                    color="#FFFFFF",
                    on_click=_download_asset if info.assets else _open_release,
                ),
                ft.TextButton("Close", on_click=_close),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        try:
            self._page.update()
        except Exception:
            pass

    def _get_export_directory(self) -> str:
        """Returns the configured download directory for exports, defaulting to 'data'."""
        user_id = get_session_user_id(self._page, self._user)
        pref_path = self._profile_service.get_preference(user_id, "export_download_path") if user_id else None
        if pref_path and pref_path.strip():
            target_path = os.path.expanduser(pref_path.strip())
            return os.path.abspath(target_path)
        return "data"

    def _set_export_directory(self, path_str: str) -> bool:
        """Validates and updates the export download directory preference."""
        raw_path = (path_str or "").strip()
        if not raw_path or raw_path.lower() in ("data", "data/", "data\\"):
            target_path = "data"
        else:
            target_path = os.path.abspath(os.path.expanduser(raw_path))

        try:
            os.makedirs(target_path, exist_ok=True)
            user_id = get_session_user_id(self._page, self._user)
            if user_id:
                self._profile_service.set_preference(user_id, "export_download_path", target_path)

            if target_path == "data":
                self._export_path_pill_text.value = "data/"
                self._export_path_subtitle_text.value = "Saved to project data/ folder"
            else:
                dir_name = os.path.basename(os.path.normpath(target_path)) or target_path
                self._export_path_pill_text.value = dir_name[:14]
                self._export_path_subtitle_text.value = f"Saved to {target_path}"

            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass
            return True
        except Exception as ex:
            logger.error("Failed to set export download directory: %s", ex)
            return False

    def _open_change_download_path_dialog(
        self,
        e=None,
        on_success: Optional[Callable[[str], None]] = None,
    ) -> None:
        """Opens dialog allowing the user to select or paste a custom download directory."""
        if not self._page or not self._user:
            return

        current_path = self._get_export_directory()
        downloads_dir = str(Path.home() / "Downloads")
        documents_dir = str(Path.home() / "Documents")
        desktop_dir = str(Path.home() / "Desktop")
        project_data_dir = "data"

        path_input = ft.TextField(
            label="Download Folder Path",
            value=current_path,
            hint_text="e.g. C:/Users/.../Downloads or data",
            dense=True,
            prefix_icon=ft.Icons.FOLDER_OUTLINED,
            autofocus=True,
        )

        def _set_path_value(p: str):
            path_input.value = p
            try:
                path_input.update()
            except Exception:
                pass

        def _on_browse(ev):
            if getattr(self._page, "web", False):
                self._show_snackbar(
                    "Browser security manages export locations automatically via browser Downloads / Save As.",
                    COLOR_PRIMARY,
                )
                return

            if not isinstance(self._page, ft.Page) or not hasattr(self._page, "run_task"):
                return

            init_dir = path_input.value if (path_input.value and os.path.exists(path_input.value)) else downloads_dir

            async def _browse_async():
                try:
                    picker = ft.FilePicker()
                    await asyncio.sleep(0.05)
                    picked_dir = await picker.get_directory_path(
                        dialog_title="Select Export Download Folder",
                        initial_directory=init_dir,
                    )
                    if picked_dir:
                        _set_path_value(picked_dir)
                except Exception as ex:
                    logger.warning("Directory picker unavailable: %s", ex)
                    self._show_snackbar(
                        "Folder browser unavailable; choose a preset or enter a destination path.",
                        COLOR_PRIMARY,
                    )

            self._page.run_task(_browse_async)

        def _save(ev):
            target = (path_input.value or "").strip()
            if not target:
                target = "data"
            success = self._set_export_directory(target)
            if success:
                dialog.open = False
                self._page.update()
                display_dest = self._get_export_directory()
                self._show_snackbar(f"Download path updated: {display_dest}", COLOR_EMERALD_ACCENT)
                if on_success:
                    on_success(display_dest)
            else:
                self._show_snackbar("Invalid directory path or permission denied.", COLOR_ERROR)

        def _cancel(ev):
            dialog.open = False
            self._page.update()

        preset_chips = ft.Row(
            wrap=True,
            spacing=6,
            controls=[
                ft.Chip(
                    label=ft.Text("Downloads", size=11),
                    leading=ft.Icon(ft.Icons.DOWNLOAD, size=14),
                    on_click=lambda ev: _set_path_value(downloads_dir),
                ),
                ft.Chip(
                    label=ft.Text("Documents", size=11),
                    leading=ft.Icon(ft.Icons.DESCRIPTION, size=14),
                    on_click=lambda ev: _set_path_value(documents_dir),
                ),
                ft.Chip(
                    label=ft.Text("Desktop", size=11),
                    leading=ft.Icon(ft.Icons.DESKTOP_WINDOWS, size=14),
                    on_click=lambda ev: _set_path_value(desktop_dir),
                ),
                ft.Chip(
                    label=ft.Text("Project data/", size=11),
                    leading=ft.Icon(ft.Icons.FOLDER_ZIP, size=14),
                    on_click=lambda ev: _set_path_value(project_data_dir),
                ),
            ],
        )

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Row(
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.DRIVE_FILE_MOVE, color=COLOR_PRIMARY, size=22),
                    ft.Text("Change Download Path", weight=ft.FontWeight.W_700, size=16),
                ],
            ),
            content=ft.Container(
                width=380,
                content=ft.Column(
                    tight=True,
                    spacing=12,
                    controls=[
                        ft.Text(
                            "Choose where your financial audit statements, CSV sheets, and backups are saved:",
                            size=12,
                            color=COLOR_ON_SURFACE,
                        ),
                        ft.Row(
                            spacing=6,
                            controls=[
                                ft.Container(content=path_input, expand=True),
                                ft.IconButton(
                                    icon=ft.Icons.FOLDER_OPEN,
                                    tooltip="Browse Folder...",
                                    icon_color=COLOR_PRIMARY,
                                    on_click=_on_browse,
                                ),
                            ],
                        ),
                        ft.Text("Quick Presets:", size=11, weight=ft.FontWeight.W_600, color=COLOR_OUTLINE),
                        preset_chips,
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Cancel", on_click=_cancel),
                ft.ElevatedButton("Save Path", bgcolor=COLOR_PRIMARY, color=COLOR_ON_PRIMARY, on_click=_save),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        self._page.update()

    def _open_export_dialog(self, e=None) -> None:
        """Opens interactive export options dialog supporting CSV, PDF, Excel (.xlsx), TXT & Snapshot."""
        if not self._page or not self._user:
            return

        is_web = bool(getattr(self._page, "web", False))

        def _export_csv_action(ev):
            dialog.open = False
            self._page.update()
            self._export_ledger_csv()

        def _export_pdf_action(ev):
            dialog.open = False
            self._page.update()
            self._export_ledger_pdf()

        def _export_xlsx_action(ev):
            dialog.open = False
            self._page.update()
            self._export_ledger_xlsx()

        def _export_audit_action(ev):
            dialog.open = False
            self._page.update()
            self._export_audit_report()

        def _backup_db_action(ev):
            dialog.open = False
            self._page.update()
            self._backup_database()

        def _import_snapshot_action(ev):
            dialog.open = False
            self._page.update()
            self._import_backup_snapshot()

        def _change_path_action(ev):
            dialog.open = False
            self._page.update()
            self._open_change_download_path_dialog(on_success=lambda p: self._open_export_dialog())

        def _cancel(ev):
            dialog.open = False
            self._page.update()

        curr_dir = self._get_export_directory()
        curr_dir_display = (
            "Browser Save As / Downloads"
            if is_web
            else (curr_dir if len(curr_dir) <= 36 else ("..." + curr_dir[-33:]))
        )

        path_card = ft.Container(
            bgcolor=f"{COLOR_PRIMARY}12",
            border=ft.Border.all(1, f"{COLOR_PRIMARY}33"),
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.FOLDER_OPEN, color=COLOR_PRIMARY, size=20),
                            ft.Column(
                                spacing=1,
                                controls=[
                                    ft.Text("Save Destination", size=10, weight=ft.FontWeight.W_700, color=COLOR_PRIMARY),
                                    ft.Text(curr_dir_display, size=11, color=COLOR_ON_SURFACE, weight=ft.FontWeight.W_500),
                                ],
                            ),
                        ],
                    ),
                    ft.TextButton(
                        "Browser Managed" if is_web else "Choose Folder",
                        icon=ft.Icons.INFO_OUTLINE if is_web else ft.Icons.EDIT_OUTLINED,
                        style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=8, vertical=4)),
                        on_click=_change_path_action if not is_web else None,
                        disabled=is_web,
                    ),
                ],
            ),
        )

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Row(
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.FILE_DOWNLOAD, color=COLOR_PRIMARY, size=22),
                    ft.Text("Export Financial Ledger", weight=ft.FontWeight.W_700, size=16),
                ],
            ),
            content=ft.Container(
                width=420,
                content=ft.Column(
                    tight=True,
                    scroll=ft.ScrollMode.AUTO,
                    spacing=6,
                    controls=[
                        path_card,
                        ft.ListTile(
                            leading=ft.Container(
                                width=36,
                                height=36,
                                border_radius=10,
                                bgcolor=f"{COLOR_PRIMARY}18",
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(ft.Icons.TABLE_CHART, color=COLOR_PRIMARY, size=20),
                            ),
                            title=ft.Text("CSV Spreadsheet (.csv)", weight=ft.FontWeight.W_600, size=14),
                            subtitle=ft.Text("Itemized transactions with running balance", size=11),
                            on_click=_export_csv_action,
                        ),
                        ft.ListTile(
                            leading=ft.Container(
                                width=36,
                                height=36,
                                border_radius=10,
                                bgcolor=f"{COLOR_CORAL_ACCENT}18",
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(ft.Icons.PICTURE_AS_PDF, color=COLOR_CORAL_ACCENT, size=20),
                            ),
                            title=ft.Text("Financial Audit PDF (.pdf)", weight=ft.FontWeight.W_600, size=14),
                            subtitle=ft.Text("Formatted PDF statement with credits, debits & closing balance", size=11),
                            on_click=_export_pdf_action,
                        ),
                        ft.ListTile(
                            leading=ft.Container(
                                width=36,
                                height=36,
                                border_radius=10,
                                bgcolor=f"{COLOR_EMERALD_ACCENT}18",
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(ft.Icons.GRID_ON, color=COLOR_EMERALD_ACCENT, size=20),
                            ),
                            title=ft.Text("Excel Workbook (.xlsx)", weight=ft.FontWeight.W_600, size=14),
                            subtitle=ft.Text("Multi-sheet Excel ledger (Summary + Itemized Ledger)", size=11),
                            on_click=_export_xlsx_action,
                        ),
                        ft.ListTile(
                            leading=ft.Container(
                                width=36,
                                height=36,
                                border_radius=10,
                                bgcolor=f"{COLOR_PRIMARY}12",
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(ft.Icons.DESCRIPTION, color=COLOR_PRIMARY, size=20),
                            ),
                            title=ft.Text("Audit Summary Report (.txt)", weight=ft.FontWeight.W_600, size=14),
                            subtitle=ft.Text("Plain-text accounting summary", size=11),
                            on_click=_export_audit_action,
                        ),
                        ft.ListTile(
                            leading=ft.Container(
                                width=36,
                                height=36,
                                border_radius=10,
                                bgcolor=f"{COLOR_SECONDARY}18",
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(ft.Icons.STORAGE, color=COLOR_SECONDARY, size=20),
                            ),
                            title=ft.Text("Personal JSON Snapshot (.json)" if IS_POSTGRES else "Full SQLite Backup (.db)", weight=ft.FontWeight.W_600, size=14),
                            subtitle=ft.Text(
                                "Portable backup of your categories, budgets, transactions & subscriptions"
                                if IS_POSTGRES
                                else "Portable snapshot of your local database for safekeeping",
                                size=11,
                            ),
                            on_click=_backup_db_action,
                        ),
                        ft.ListTile(
                            leading=ft.Container(
                                width=36,
                                height=36,
                                border_radius=10,
                                bgcolor=f"{COLOR_PRIMARY}10",
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(ft.Icons.UPLOAD_FILE, color=COLOR_PRIMARY, size=20),
                            ),
                            title=ft.Text("Import / Restore Backup (.json)", weight=ft.FontWeight.W_600, size=14),
                            subtitle=ft.Text("Pick a previously exported .json snapshot to merge into your account", size=11),
                            on_click=_import_snapshot_action,
                        ),
                    ],
                ),
            ),
            actions=[
                ft.TextButton("Cancel", on_click=_cancel),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        self._page.update()

    def _save_export_with_picker(
        self,
        filename: str,
        data_bytes: bytes,
        ext: str,
        *,
        label: str = "Export",
    ) -> str:
        """
        Save exported bytes cleanly across Desktop (native Save As dialog) and Web
        (browser download / Save As), handling cancellations without false success messages.
        """
        if not data_bytes:
            self._show_snackbar(f"{label} aborted: generated file was empty.", COLOR_ERROR)
            return ""

        if not isinstance(self._page, ft.Page) or not hasattr(self._page, "run_task"):
            export_dir = self._get_export_directory()
            os.makedirs(export_dir, exist_ok=True)
            out_path = str(
                resolve_safe_export_path(
                    Path(export_dir),
                    filename,
                    allowed_extensions={f".{ext.lower()}"},
                )
            )
            with open(out_path, "wb") as f:
                f.write(data_bytes)
            self._show_snackbar(f"{label} saved to {out_path}!", COLOR_EMERALD_ACCENT)
            return out_path

        is_web = bool(getattr(self._page, "web", False))
        init_dir = None
        if not is_web:
            cand = self._get_export_directory()
            if cand and os.path.isdir(cand):
                init_dir = cand
            else:
                dl_dir = str(Path.home() / "Downloads")
                init_dir = dl_dir if os.path.isdir(dl_dir) else None

        async def _save_async():
            try:
                picker = ft.FilePicker()
                await asyncio.sleep(0.05)
                picked_path = await picker.save_file(
                    dialog_title=f"Save {label} ({ext.upper()})",
                    file_name=filename,
                    initial_directory=init_dir,
                    file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=[ext.lower()],
                    src_bytes=data_bytes,
                )
                if is_web:
                    self._show_snackbar(
                        f"Download started: {filename} ({len(data_bytes):,} bytes)",
                        COLOR_EMERALD_ACCENT,
                    )
                elif picked_path:
                    if not os.path.exists(picked_path) or os.path.getsize(picked_path) == 0:
                        with open(picked_path, "wb") as f:
                            f.write(data_bytes)
                    parent_dir = os.path.dirname(os.path.abspath(picked_path))
                    if parent_dir:
                        self._set_export_directory(parent_dir)
                    self._show_snackbar(
                        f"Saved {os.path.basename(picked_path)} to {picked_path}",
                        COLOR_EMERALD_ACCENT,
                    )
                else:
                    self._show_snackbar("Export cancelled — no file was saved.", COLOR_OUTLINE)
            except Exception as ex:
                logger.warning("File save picker failed: %s", ex)
                self._show_snackbar(f"{label} failed: {ex}", COLOR_ERROR)

        try:
            self._page.run_task(_save_async)
        except Exception as ex:
            logger.warning("Could not schedule save picker task: %s", ex)
            self._show_snackbar(f"Could not open save dialog: {ex}", COLOR_ERROR)
        return filename

    def _import_backup_snapshot(self, e=None) -> None:
        """Open FilePicker to choose a JSON snapshot and restore it idempotently for the active user."""
        user_id = get_session_user_id(self._page, self._user)
        if not user_id:
            self._show_snackbar("Please sign in before restoring a backup.", COLOR_ERROR)
            return
        if not isinstance(self._page, ft.Page) or not hasattr(self._page, "run_task"):
            return

        async def _pick_and_restore():
            try:
                picker = ft.FilePicker()
                await asyncio.sleep(0.05)
                picked_files = await picker.pick_files(
                    dialog_title="Select Leaksee JSON Backup",
                    file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=["json"],
                    allow_multiple=False,
                    with_data=True,
                )
                if not picked_files:
                    self._show_snackbar("Import cancelled — no file was selected.", COLOR_OUTLINE)
                    return

                picked = picked_files[0]
                raw_bytes = getattr(picked, "bytes", None)
                if not raw_bytes and getattr(picked, "path", None) and os.path.exists(picked.path):
                    with open(picked.path, "rb") as f:
                        raw_bytes = f.read()
                if not raw_bytes:
                    self._show_snackbar("Selected file was empty or unreadable.", COLOR_ERROR)
                    return

                safe_name = validate_upload_file(
                    getattr(picked, "name", None) or "backup.json",
                    bytes(raw_bytes),
                    allowed_extensions={".json"},
                )
                import json
                snapshot = json.loads(bytes(raw_bytes).decode("utf-8"))
                counts = await asyncio.to_thread(
                    self._cloud_service.restore_from_cloud,
                    user_id,
                    snapshot,
                )
                self.refresh()
                self._show_snackbar(
                    f"Imported {safe_name}: {counts['transactions']} txns, "
                    f"{counts['subscriptions']} subs, {counts['categories']} categories!",
                    COLOR_EMERALD_ACCENT,
                )
            except Exception as ex:
                logger.warning("Snapshot import failed: %s", redact_secrets(str(ex)))
                self._show_snackbar(f"Import failed: {redact_secrets(str(ex))}", COLOR_ERROR)

        self._page.run_task(_pick_and_restore)

    def _build_chrono_ledger(self, user_id: int) -> tuple[list, int, int, int]:
        txns = self._transaction_service.list_transactions(user_id=user_id)
        chrono_txns = sorted(txns, key=lambda t: (t.transaction_date, t.id))
        running_bal = 0
        total_income = 0
        total_expense = 0
        journal: list = []
        for t in chrono_txns:
            if t.transaction_type == TransactionType.INCOME:
                running_bal += t.amount_paise
                total_income += t.amount_paise
            else:
                running_bal -= t.amount_paise
                total_expense += t.amount_paise
            journal.append((t, running_bal))
        return journal, total_income, total_expense, running_bal

    def _export_ledger_csv(self) -> str:
        """Export itemized transactions to CSV via native Save As / browser download."""
        try:
            import io
            user_id = get_session_user_id(self._page, self._user)
            if not user_id:
                return ""
            cur = self._user.currency if (self._user and self._user.currency) else DEFAULT_CURRENCY
            journal, _, _, _ = self._build_chrono_ledger(user_id)
            date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"leaksee_ledger_{date_str}.csv"

            def _csv_safe(val: str) -> str:
                if val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
                    return "'" + val
                return val

            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow([
                "Transaction_ID",
                "Date",
                "Type",
                "Description",
                "Category",
                f"Debit_{cur}",
                f"Credit_{cur}",
                f"Running_Balance_{cur}",
                "Notes",
            ])
            for t, running_bal in journal:
                amt = t.amount_paise / 100
                if t.transaction_type == TransactionType.INCOME:
                    debit = ""
                    credit = f"{amt:.2f}"
                else:
                    debit = f"{amt:.2f}"
                    credit = ""
                cat_name = t.category.name if t.category else "General"
                writer.writerow([
                    t.id,
                    t.transaction_date.strftime("%Y-%m-%d"),
                    t.transaction_type.value,
                    _csv_safe(t.description or ""),
                    _csv_safe(cat_name),
                    debit,
                    credit,
                    f"{running_bal / 100:.2f}",
                    _csv_safe(t.notes or ""),
                ])

            csv_bytes = buf.getvalue().encode("utf-8")
            return self._save_export_with_picker(filename, csv_bytes, "csv", label="CSV Export")
        except Exception as ex:
            logger.error("Failed to export CSV: %s", ex, exc_info=True)
            self._show_snackbar(f"CSV export failed: {ex}", COLOR_ERROR)
            return ""

    def _export_ledger_pdf(self) -> str:
        """Export formatted Audit PDF via native Save As / browser download."""
        try:
            user_id = get_session_user_id(self._page, self._user)
            if not user_id:
                return ""
            cur = self._user.currency if (self._user and self._user.currency) else DEFAULT_CURRENCY
            journal, total_income, total_expense, closing_bal = self._build_chrono_ledger(user_id)
            pdf_bytes = generate_audit_pdf_bytes(
                user_name=self._user.name if self._user else "User",
                profession=self._user.profession if self._user else "Individual",
                currency=cur,
                start_date=None,
                end_date=None,
                opening_balance_paise=0,
                total_credits_paise=total_income,
                total_debits_paise=total_expense,
                closing_balance_paise=closing_bal,
                entries=list(reversed(journal)),
            )
            date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            return self._save_export_with_picker(
                f"leaksee_audit_{date_str}.pdf",
                pdf_bytes,
                "pdf",
                label="PDF Export",
            )
        except Exception as ex:
            logger.error("Failed to export PDF: %s", ex, exc_info=True)
            self._show_snackbar(f"PDF export failed: {ex}", COLOR_ERROR)
            return ""

    def _export_ledger_xlsx(self) -> str:
        """Export 2-sheet Excel (.xlsx) workbook via native Save As / browser download."""
        try:
            user_id = get_session_user_id(self._page, self._user)
            if not user_id:
                return ""
            cur = self._user.currency if (self._user and self._user.currency) else DEFAULT_CURRENCY
            journal, total_income, total_expense, closing_bal = self._build_chrono_ledger(user_id)
            xlsx_bytes = generate_ledger_xlsx_bytes(
                user_name=self._user.name if self._user else "User",
                currency=cur,
                entries=journal,
                total_income_paise=total_income,
                total_expense_paise=total_expense,
                closing_balance_paise=closing_bal,
            )
            date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            return self._save_export_with_picker(
                f"leaksee_ledger_{date_str}.xlsx",
                xlsx_bytes,
                "xlsx",
                label="Excel Export",
            )
        except Exception as ex:
            logger.error("Failed to export Excel XLSX: %s", ex, exc_info=True)
            self._show_snackbar(f"Excel export failed: {ex}", COLOR_ERROR)
            return ""

    def _export_audit_report(self) -> str:
        """Export formatted text audit summary via native Save As / browser download."""
        try:
            user_id = get_session_user_id(self._page, self._user)
            if not user_id:
                return ""
            cur = self._user.currency if (self._user and self._user.currency) else DEFAULT_CURRENCY
            date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"leaksee_audit_report_{date_str}.txt"

            txns = self._transaction_service.list_transactions(user_id=user_id)
            total_income = sum(t.amount_paise for t in txns if t.transaction_type == TransactionType.INCOME)
            total_expense = sum(t.amount_paise for t in txns if t.transaction_type == TransactionType.EXPENSE)
            net_surplus = total_income - total_expense

            lines = [
                "============================================================",
                "               LEAKSEE FINANCIAL AUDIT REPORT               ",
                "============================================================",
                f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"Account: {self._user.name if self._user else 'User'} ({self._user.profession if self._user else 'Individual'})",
                f"Currency: {cur}",
                "------------------------------------------------------------",
                "FINANCIAL POSITION SUMMARY:",
                f"  Total Inflow / Income : {cur} {total_income / 100:,.2f}",
                f"  Total Outflow / Spend : {cur} {total_expense / 100:,.2f}",
                f"  Net Period Balance    : {cur} {net_surplus / 100:,.2f}",
                f"  Total Ledger Records  : {len(txns)} transactions",
                "------------------------------------------------------------",
                "ITEMIZED RECORD SAMPLE:",
            ]
            for t in sorted(txns, key=lambda x: x.transaction_date, reverse=True)[:50]:
                cat = t.category.name if t.category else "General"
                sign = "+" if t.transaction_type == TransactionType.INCOME else "-"
                lines.append(f"  {t.transaction_date} | {t.transaction_type.value:<7} | {cur} {sign}{t.amount_paise/100:8.2f} | {cat:<15} | {t.description or ''}")

            lines.append("============================================================")
            lines.append("End of Audit Report — Verified by Leaksee Ledger Engine")

            report_bytes = "\n".join(lines).encode("utf-8")
            return self._save_export_with_picker(filename, report_bytes, "txt", label="Audit Report")
        except Exception as ex:
            logger.error("Failed to generate audit report: %s", ex, exc_info=True)
            self._show_snackbar(f"Audit generation failed: {ex}", COLOR_ERROR)
            return ""

    def _backup_database(self) -> str:
        """Export personal JSON snapshot (PostgreSQL) or SQLite backup via Save As / browser download."""
        try:
            user_id = get_session_user_id(self._page, self._user)
            if not user_id:
                return ""
            date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            if IS_POSTGRES:
                import json
                payload = self._cloud_service.build_backup_payload(user_id)
                body_bytes = json.dumps(payload, indent=2).encode("utf-8")
                return self._save_export_with_picker(
                    f"leaksee_snapshot_{date_str}.json",
                    body_bytes,
                    "json",
                    label="JSON Snapshot",
                )
            if DATABASE_PATH.exists():
                with open(DATABASE_PATH, "rb") as f:
                    db_bytes = f.read()
                return self._save_export_with_picker(
                    f"leaksee_backup_{date_str}.db",
                    db_bytes,
                    "db",
                    label="Database Backup",
                )
            self._show_snackbar("Database file is initialized in-memory or empty.", COLOR_PRIMARY)
            return ""
        except Exception as ex:
            logger.error("Failed to backup database: %s", ex, exc_info=True)
            self._show_snackbar(f"Backup failed: {ex}", COLOR_ERROR)
            return ""

    def _open_logout_dialog(self, e=None) -> None:
        if not self._page:
            return

        def _confirm_logout(ev):
            dialog.open = False
            self._page.update()
            if self._on_logout:
                self._on_logout()
            else:
                self._show_snackbar("Logged out from LEAKSEE session.", COLOR_ERROR)

        def _cancel(ev):
            dialog.open = False
            self._page.update()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Log Out", weight=ft.FontWeight.W_700),
            content=ft.Text("Are you sure you want to log out from LEAKSEE? Your data remains securely encrypted on this device."),
            actions=[
                ft.TextButton("Cancel", on_click=_cancel),
                ft.ElevatedButton("Log Out", bgcolor=COLOR_ERROR, color=COLOR_ON_PRIMARY, on_click=_confirm_logout),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._page.overlay.append(dialog)
        dialog.open = True
        self._page.update()

    def build(self) -> ft.Control:
        c = theme_manager.get_colors()
        is_dark = c["is_dark"]
        card_bg = c["glass_card"]
        border_col = c["glass_border"]
        text_col = c["on_surface"]
        sub_col = c["on_surface_variant"]
        input_bg = c["glass_pill"]
        primary_col = c["primary"]
        secondary_col = c["secondary"]

        # Top App Bar (clean single-line Spatial Glass header; liquid toggle lives in top bar)
        top_bar = ft.Container(
            bgcolor=card_bg,
            blur=SPATIAL_BLUR,
            border=ft.Border.only(bottom=ft.BorderSide(1, c["glass_border_subtle"])),
            padding=ft.Padding.symmetric(horizontal=22, vertical=10),
            animate=SPATIAL_ANIMATION,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Row(
                        spacing=10,
                        controls=[
                            ft.IconButton(
                                icon=ft.Icons.ARROW_BACK,
                                icon_color=text_col,
                                icon_size=20,
                                tooltip="Back to Dashboard",
                                on_click=lambda e: self._switch_to_tab(0) if self._switch_to_tab else None,
                            ),
                            ft.Row(
                                spacing=8,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.Text("Settings", size=18, weight=ft.FontWeight.W_800, color=text_col),
                                    ft.Container(
                                        bgcolor=ft.Colors.with_opacity(0.18, primary_col),
                                        border=ft.Border.all(1, ft.Colors.with_opacity(0.4, primary_col)),
                                        border_radius=10,
                                        padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                        content=ft.Text("PRO", size=10, weight=ft.FontWeight.W_800, color=primary_col),
                                    ),
                                ],
                            ),
                        ],
                    ),
                    ft.IconButton(
                        icon=ft.Icons.NOTIFICATIONS_OUTLINED,
                        icon_color=text_col,
                        icon_size=20,
                        tooltip="Notifications & Activity",
                        on_click=self._open_notifications_sheet,
                    ),
                ],
            ),
        )

        # 1. User Profile Card
        profile_card = ft.Container(
            bgcolor=card_bg,
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, border_col),
            border_radius=24,
            padding=ft.Padding.all(20),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(spread_radius=0, blur_radius=24, color=c["spatial_shadow"], offset=ft.Offset(0, 6)),
            content=ft.Column(
                spacing=14,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=12,
                                controls=[
                                    ft.Stack(
                                        controls=[
                                            ft.Container(
                                                width=52,
                                                height=52,
                                                border_radius=16,
                                                gradient=ft.LinearGradient(
                                                    begin=ft.Alignment.TOP_LEFT,
                                                    end=ft.Alignment.BOTTOM_RIGHT,
                                                    colors=[COLOR_PRIMARY, COLOR_SECONDARY, COLOR_SECONDARY_CONTAINER],
                                                ),
                                                alignment=ft.Alignment.CENTER,
                                                content=self._avatar_text,
                                            ),
                                            ft.Container(
                                                width=16,
                                                height=16,
                                                border_radius=8,
                                                bgcolor=COLOR_PRIMARY,
                                                border=ft.Border.all(2, card_bg),
                                                alignment=ft.Alignment.CENTER,
                                                right=-2,
                                                bottom=-2,
                                                content=ft.Icon(ft.Icons.VERIFIED, color=COLOR_ON_PRIMARY, size=11),
                                            ),
                                        ],
                                    ),
                                    ft.Column(
                                        spacing=2,
                                        controls=[
                                            ft.Row(
                                                spacing=6,
                                                controls=[
                                                    self._name_text,
                                                    ft.Container(
                                                        bgcolor=ft.Colors.with_opacity(0.20, secondary_col),
                                                        border_radius=8,
                                                        padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                                        content=ft.Text("PRO MEMBER", size=9, weight=ft.FontWeight.W_800, color=secondary_col),
                                                    ),
                                                ],
                                            ),
                                            self._prof_text,
                                            self._email_text,
                                        ],
                                    ),
                                ],
                            ),
                            ft.IconButton(
                                icon=ft.Icons.EDIT,
                                icon_color=primary_col,
                                bgcolor=input_bg,
                                icon_size=18,
                                tooltip="Edit Profile",
                                on_click=self._open_edit_profile_dialog,
                            ),
                        ],
                    ),
                    # Quick Metrics Ribbon
                    ft.Row(
                        spacing=10,
                        controls=[
                            ft.Container(
                                expand=True,
                                bgcolor=input_bg,
                                border=ft.Border.all(1, border_col),
                                border_radius=14,
                                padding=ft.Padding.all(10),
                                ink=True,
                                tooltip="Tap to edit monthly budget",
                                on_click=self._open_edit_profile_dialog,
                                content=ft.Row(
                                    spacing=8,
                                    controls=[
                                        ft.Container(
                                            width=32,
                                            height=32,
                                            border_radius=8,
                                            bgcolor=ft.Colors.with_opacity(0.18, primary_col),
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.ACCOUNT_BALANCE_WALLET, color=primary_col, size=16),
                                        ),
                                        ft.Column(
                                            spacing=1,
                                            controls=[
                                                ft.Text("Monthly Budget", size=9, weight=ft.FontWeight.W_700, color=sub_col),
                                                self._budget_text,
                                            ],
                                        ),
                                    ],
                                ),
                            ),
                            ft.Container(
                                expand=True,
                                bgcolor=input_bg,
                                border=ft.Border.all(1, border_col),
                                border_radius=14,
                                padding=ft.Padding.all(10),
                                ink=True,
                                tooltip="Active tracking period",
                                on_click=lambda e: self._show_snackbar(f"Tracking financial records since {self._tracked_since_text.value}.", primary_col),
                                content=ft.Row(
                                    spacing=8,
                                    controls=[
                                        ft.Container(
                                            width=32,
                                            height=32,
                                            border_radius=8,
                                            bgcolor=ft.Colors.with_opacity(0.18, secondary_col),
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.CALENDAR_MONTH, color=secondary_col, size=16),
                                        ),
                                        ft.Column(
                                            spacing=1,
                                            controls=[
                                                ft.Text("Tracked Since", size=9, weight=ft.FontWeight.W_700, color=sub_col),
                                                self._tracked_since_text,
                                            ],
                                        ),
                                    ],
                                ),
                            ),
                        ],
                    ),
                ],
            ),
        )

        # 2. AI & Automation Features Card
        def _switch_item_row(title: str, subtitle: str, icon: str, icon_col: str, switch_ctrl: ft.Switch) -> ft.Container:
            return ft.Container(
                padding=ft.Padding.symmetric(vertical=8),
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Row(
                            spacing=12,
                            controls=[
                                ft.Container(
                                    width=38,
                                    height=38,
                                    border_radius=12,
                                    bgcolor=f"{icon_col}18",
                                    alignment=ft.Alignment.CENTER,
                                    content=ft.Icon(icon, color=icon_col, size=18),
                                ),
                                ft.Column(
                                    spacing=2,
                                    controls=[
                                        ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=text_col),
                                        ft.Text(subtitle, size=11, color=sub_col),
                                    ],
                                ),
                            ],
                        ),
                        switch_ctrl,
                    ],
                ),
            )

        def _privacy_row() -> ft.Container:
            return ft.Container(
                padding=ft.Padding.symmetric(vertical=8),
                ink=True,
                on_click=self._open_privacy_disclosure_dialog,
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Row(
                            spacing=12,
                            controls=[
                                ft.Container(
                                    width=38,
                                    height=38,
                                    border_radius=12,
                                    bgcolor=f"{COLOR_EMERALD_ACCENT}18",
                                    alignment=ft.Alignment.CENTER,
                                    content=ft.Icon(ft.Icons.SECURITY, color=COLOR_EMERALD_ACCENT, size=18),
                                ),
                                ft.Column(
                                    spacing=2,
                                    controls=[
                                        ft.Text("Data Privacy & Storage", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                        ft.Text("On-device database & offline math guarantee", size=11, color=sub_col),
                                    ],
                                ),
                            ],
                        ),
                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=sub_col, size=16),
                    ],
                ),
            )

        ai_automation_card = ft.Container(
            bgcolor=card_bg,
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, border_col),
            border_radius=24,
            padding=ft.Padding.all(20),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(spread_radius=0, blur_radius=24, color=c["spatial_shadow"], offset=ft.Offset(0, 6)),
            content=ft.Column(
                spacing=4,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Row(
                                spacing=6,
                                controls=[
                                    ft.Container(width=8, height=8, border_radius=4, bgcolor=primary_col),
                                    ft.Text("AI & Automation", size=15, weight=ft.FontWeight.W_700, color=text_col),
                                ],
                            ),
                            ft.Text("ACTIVE", size=10, weight=ft.FontWeight.W_800, color=primary_col),
                        ],
                    ),
                    ft.Divider(color=c["glass_border_subtle"], height=12),
                    _switch_item_row(
                        "Smart Categorization",
                        "Auto-detect merchant & tax deductions",
                        ft.Icons.CATEGORY,
                        secondary_col,
                        self._smart_cat_switch,
                    ),
                    _privacy_row(),
                ],
            ),
        )

        # 3. Preferences & Region Card
        def _pref_nav_row(title: str, subtitle: Union[ft.Control, str], value_control: Union[ft.Control, str], icon: str, on_tap=None) -> ft.Container:
            val_ctrl = value_control if isinstance(value_control, ft.Control) else ft.Text(str(value_control), size=11, weight=ft.FontWeight.W_700, color=primary_col)
            sub_ctrl = subtitle if isinstance(subtitle, ft.Control) else ft.Text(str(subtitle), size=11, color=sub_col)
            return ft.Container(
                padding=ft.Padding.symmetric(vertical=8),
                ink=True if on_tap else False,
                on_click=on_tap,
                content=ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Row(
                            spacing=12,
                            controls=[
                                ft.Container(
                                    width=38,
                                    height=38,
                                    border_radius=12,
                                    bgcolor=input_bg,
                                    alignment=ft.Alignment.CENTER,
                                    content=ft.Icon(icon, color=text_col, size=18),
                                ),
                                ft.Column(
                                    spacing=2,
                                    controls=[
                                        ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=text_col),
                                        sub_ctrl,
                                    ],
                                ),
                            ],
                        ),
                        ft.Row(
                            spacing=4,
                            controls=[
                                ft.Container(
                                    bgcolor=input_bg,
                                    border=ft.Border.all(1, border_col),
                                    border_radius=8,
                                    padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                                    content=val_ctrl,
                                ),
                                ft.Icon(ft.Icons.CHEVRON_RIGHT, color=sub_col, size=16),
                            ],
                        ),
                    ],
                ),
            )

        pref_card = ft.Container(
            bgcolor=card_bg,
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, border_col),
            border_radius=24,
            padding=ft.Padding.all(20),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(spread_radius=0, blur_radius=24, color=c["spatial_shadow"], offset=ft.Offset(0, 6)),
            content=ft.Column(
                spacing=4,
                controls=[
                    ft.Text("Preferences & Region", size=15, weight=ft.FontWeight.W_700, color=text_col),
                    ft.Divider(color=c["glass_border_subtle"], height=12),
                    _pref_nav_row("Primary Currency", "Tap to change active currency", self._currency_text, ft.Icons.CURRENCY_RUPEE, on_tap=self._open_currency_dialog),
                    _pref_nav_row("Categories & Subcategories", "Create new categories & manage labels", ft.Text("Manage", size=11, weight=ft.FontWeight.W_700, color=primary_col), ft.Icons.CATEGORY, on_tap=self._open_category_management),
                    _pref_nav_row("Financial Month Cycle", self._cycle_subtitle_text, self._cycle_text, ft.Icons.EVENT_REPEAT, on_tap=self._open_cycle_dialog),
                    _pref_nav_row("Daily Expense Check", self._daily_check_subtitle_text, self._daily_check_text, ft.Icons.SCHEDULE, on_tap=self._open_daily_check_dialog),
                ],
            ),
        )

        # 4. Security & Cloud Ledger Card
        security_card = ft.Container(
            bgcolor=card_bg,
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, border_col),
            border_radius=24,
            padding=ft.Padding.all(20),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(spread_radius=0, blur_radius=24, color=c["spatial_shadow"], offset=ft.Offset(0, 6)),
            content=ft.Column(
                spacing=4,
                controls=[
                    ft.Text("Security & Cloud Ledger", size=15, weight=ft.FontWeight.W_700, color=text_col),
                    ft.Divider(color=c["glass_border_subtle"], height=12),
                    # Cloud Account (Email & Google OAuth) Row
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=8),
                        ink=True,
                        on_click=self._open_cloud_account_dialog,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Row(
                                    spacing=12,
                                    controls=[
                                        ft.Container(
                                            width=38,
                                            height=38,
                                            border_radius=12,
                                            bgcolor=ft.Colors.with_opacity(0.18, primary_col),
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.ACCOUNT_CIRCLE_OUTLINED, color=primary_col, size=18),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            controls=[
                                                ft.Text("Cloud Account (Email / Google)", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                                self._cloud_account_subtitle,
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Row(
                                    spacing=6,
                                    controls=[
                                        ft.Container(
                                            padding=ft.Padding.symmetric(horizontal=10, vertical=5),
                                            border_radius=10,
                                            bgcolor=input_bg,
                                            border=ft.Border.all(1, border_col),
                                            content=self._cloud_account_pill,
                                        ),
                                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=sub_col, size=16),
                                    ],
                                ),
                            ],
                        ),
                    ),
                    # Cloud Backup Row
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=8),
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Row(
                                    spacing=12,
                                    controls=[
                                        ft.Container(
                                            width=38,
                                            height=38,
                                            border_radius=12,
                                            bgcolor=ft.Colors.with_opacity(0.18, secondary_col),
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.CLOUD_SYNC, color=secondary_col, size=18),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            controls=[
                                                ft.Text("Cloud Backup & Sync", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                                self._cloud_sync_time_text,
                                            ],
                                        ),
                                    ],
                                ),
                                self._sync_btn,
                            ],
                        ),
                    ),
                    # Local Storage Optimization Row
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=8),
                        ink=True,
                        on_click=self._open_storage_optimization_dialog,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Row(
                                    spacing=12,
                                    controls=[
                                        ft.Container(
                                            width=38,
                                            height=38,
                                            border_radius=12,
                                            bgcolor=input_bg,
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.STORAGE_ROUNDED, color=text_col, size=18),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            controls=[
                                                ft.Text("Local Storage Optimization", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                                self._storage_opt_subtitle,
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Row(
                                    spacing=6,
                                    controls=[
                                        self._storage_opt_pill,
                                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=sub_col, size=16),
                                    ],
                                ),
                            ],
                        ),
                    ),
                    # App Updates (OTA) Row
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=8),
                        ink=True,
                        on_click=self._open_ota_updates_dialog,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Row(
                                    spacing=12,
                                    controls=[
                                        ft.Container(
                                            width=38,
                                            height=38,
                                            border_radius=12,
                                            bgcolor=ft.Colors.with_opacity(0.18, primary_col),
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED, color=primary_col, size=18),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            controls=[
                                                ft.Text("App Updates (OTA)", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                                self._ota_subtitle,
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Row(
                                    spacing=6,
                                    controls=[
                                        self._ota_pill,
                                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=sub_col, size=16),
                                    ],
                                ),
                            ],
                        ),
                    ),
                    # Export Financial Ledger Row
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=8),
                        ink=True,
                        on_click=self._open_export_dialog,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Row(
                                    spacing=12,
                                    controls=[
                                        ft.Container(
                                            width=38,
                                            height=38,
                                            border_radius=12,
                                            bgcolor=input_bg,
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.FILE_DOWNLOAD, color=text_col, size=18),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            controls=[
                                                ft.Text("Export Financial Ledger", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                                ft.Text("Download audit files (CSV, PDF, Excel)", size=11, color=sub_col),
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Icon(ft.Icons.ARROW_FORWARD, color=sub_col, size=16),
                            ],
                        ),
                    ),
                    # Change Download Path Row
                    ft.Container(
                        padding=ft.Padding.symmetric(vertical=8),
                        ink=True,
                        on_click=self._open_change_download_path_dialog,
                        content=ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Row(
                                    spacing=12,
                                    controls=[
                                        ft.Container(
                                            width=38,
                                            height=38,
                                            border_radius=12,
                                            bgcolor=input_bg,
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Icon(ft.Icons.DRIVE_FILE_MOVE_OUTLINED, color=text_col, size=18),
                                        ),
                                        ft.Column(
                                            spacing=2,
                                            controls=[
                                                ft.Text("Export Download Path", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                                self._export_path_subtitle_text,
                                            ],
                                        ),
                                    ],
                                ),
                                ft.Row(
                                    spacing=6,
                                    controls=[
                                        self._export_path_pill_text,
                                        ft.Icon(ft.Icons.ARROW_FORWARD, color=sub_col, size=16),
                                    ],
                                ),
                            ],
                        ),
                    ),
                ],
            ),
        )

        # 5. Appearance Theme Segmented Buttons Card
        self._update_theme_buttons()
        theme_card = ft.Container(
            bgcolor=card_bg,
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, border_col),
            border_radius=24,
            padding=ft.Padding.all(20),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(spread_radius=0, blur_radius=24, color=c["spatial_shadow"], offset=ft.Offset(0, 6)),
            content=ft.Column(
                spacing=10,
                controls=[
                    ft.Text("Theme & Display", size=15, weight=ft.FontWeight.W_700, color=text_col),
                    ft.Container(
                        bgcolor=input_bg,
                        border=ft.Border.all(1, border_col),
                        border_radius=14,
                        padding=ft.Padding.all(4),
                        content=self._theme_buttons_row,
                    ),
                ],
            ),
        )

        # 6. Account Actions
        help_btn = ft.Container(
            bgcolor=card_bg,
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, border_col),
            border_radius=16,
            padding=ft.Padding.symmetric(horizontal=16, vertical=14),
            animate=SPATIAL_ANIMATION,
            ink=True,
            on_click=lambda e: self._switch_to_tab(5) if self._switch_to_tab else None,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Row(
                        spacing=12,
                        controls=[
                            ft.Icon(ft.Icons.HELP_CENTER, color=primary_col, size=20),
                            ft.Text("Help & AI Financial Concierge", size=14, weight=ft.FontWeight.W_600, color=text_col),
                        ],
                    ),
                    ft.Icon(ft.Icons.CHEVRON_RIGHT, color=sub_col, size=18),
                ],
            ),
        )

        def _on_google_login_action(ev=None):
            user_id = get_session_user_id(self._page, self._user)
            sess = self._cloud_service.get_session_info(user_id)
            if sess["signed_in"]:
                self._open_cloud_account_dialog(ev)
                return
            try:
                page_url = getattr(self._page, "url", None) if self._page else None
                prep = self._cloud_service.prepare_google_oauth_state(
                    user_id, page_url=page_url, page=self._page
                )
                start_url = (
                    f"{resolve_app_origin(page_url, page=self._page)}"
                    f"/auth/google/start?sid={quote(prep['state_token'], safe='')}"
                )
                if isinstance(self._page, ft.Page) and hasattr(self._page, "run_task"):
                    async def _launch_async():
                        try:
                            launcher = ft.UrlLauncher()
                            await asyncio.sleep(0.05)
                            await launcher.launch_url(start_url, web_only_window_name="_self")
                        except Exception as launch_ex:
                            logger.warning("Settings Google UrlLauncher failed: %s", redact_secrets(str(launch_ex)))
                    self._page.run_task(_launch_async)
                self._show_snackbar("Redirecting to Google Sign-In...", c["primary"])
            except Exception as ex:
                self._open_cloud_account_dialog(ev)

        login_btn = ft.Container(
            bgcolor=ft.Colors.with_opacity(0.14, primary_col),
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.38, primary_col)),
            border_radius=16,
            padding=ft.Padding.symmetric(horizontal=16, vertical=14),
            animate=SPATIAL_ANIMATION,
            alignment=ft.Alignment.CENTER,
            ink=True,
            on_click=_on_google_login_action,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=8,
                controls=[
                    self._login_action_icon,
                    self._login_action_title,
                ],
            ),
        )

        logout_btn = ft.Container(
            bgcolor=ft.Colors.with_opacity(0.14, COLOR_ERROR),
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.38, COLOR_ERROR)),
            border_radius=16,
            padding=ft.Padding.symmetric(horizontal=16, vertical=14),
            animate=SPATIAL_ANIMATION,
            alignment=ft.Alignment.CENTER,
            ink=True,
            on_click=self._open_logout_dialog,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=8,
                controls=[
                    ft.Icon(ft.Icons.LOGOUT, color=c["tertiary"], size=18),
                    ft.Text("Log Out from LEAKSEE", size=14, weight=ft.FontWeight.W_700, color=c["tertiary"]),
                ],
            ),
        )

        scroll_content = ft.ListView(
            expand=True,
            spacing=16,
            padding=ft.Padding.symmetric(horizontal=22, vertical=16),
            controls=[
                ft.ResponsiveRow(
                    spacing=16,
                    run_spacing=16,
                    controls=[
                        ft.Container(col={"xs": 12, "lg": 6}, content=profile_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=ai_automation_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=pref_card),
                        ft.Container(col={"xs": 12, "lg": 6}, content=security_card),
                    ],
                ),
                theme_card,
                ft.ResponsiveRow(
                    spacing=16,
                    run_spacing=16,
                    controls=[
                        ft.Container(col={"xs": 12, "md": 4}, content=login_btn),
                        ft.Container(col={"xs": 12, "md": 4}, content=help_btn),
                        ft.Container(col={"xs": 12, "md": 4}, content=logout_btn),
                    ],
                ),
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
        """Fetch user data and preferences from DB."""
        try:
            user_id = get_session_user_id(self._page)
            if not user_id:
                return
            self._user = self._profile_service.get_user_by_id(user_id)
            c = theme_manager.get_colors()
            is_dark = c["is_dark"]
            text_col = c["on_surface"]
            sub_col = c["on_surface_variant"]
            primary_col = c["primary"]

            if hasattr(self, "_live_time_text") and self._live_time_text:
                self._live_time_text.value = clock_service.format_short_status()

            self._name_text.color = text_col
            self._prof_text.color = sub_col
            self._email_text.color = sub_col
            self._budget_text.color = text_col
            self._tracked_since_text.color = text_col
            self._currency_text.color = primary_col
            self._cycle_text.color = primary_col
            self._cycle_subtitle_text.color = sub_col
            self._daily_check_text.color = primary_col
            self._daily_check_subtitle_text.color = sub_col
            self._cloud_sync_time_text.color = sub_col
            self._cloud_account_subtitle.color = sub_col
            self._cloud_account_pill.color = primary_col
            self._storage_opt_subtitle.color = sub_col
            self._storage_opt_pill.color = primary_col
            self._ota_subtitle.color = sub_col
            self._ota_pill.color = primary_col
            self._export_path_pill_text.color = primary_col
            self._export_path_subtitle_text.color = sub_col

            if self._user:
                self._name_text.value = self._user.name
                initials = "".join([part[0] for part in self._user.name.split() if part])[:2].upper() if self._user.name else "U"
                self._avatar_text.value = initials

                prof = self._user.profession or ""
                location = self._profile_service.get_preference(user_id, "user_location") or ""
                if prof and location:
                    self._prof_text.value = f"{prof} • {location}"
                elif prof:
                    self._prof_text.value = prof
                else:
                    self._prof_text.value = ""

                email_pref = self._profile_service.get_preference(user_id, "user_email")
                if not email_pref:
                    clean_name = self._user.name.lower().replace(" ", "") if self._user.name else "user"
                    email_pref = f"{clean_name}@leaksee.app"
                self._email_text.value = email_pref

                cur = self._user.currency or DEFAULT_CURRENCY
                sym = CURRENCY_SYMBOLS.get(cur, "₹")
                self._currency_text.value = f"{cur} ({sym})"

                if self._user.monthly_income_paise:
                    self._budget_text.value = f"{sym}{self._user.monthly_income_paise // 100:,}"
                else:
                    self._budget_text.value = f"{sym}0"

                if hasattr(self._user, "created_at") and self._user.created_at:
                    self._tracked_since_text.value = self._user.created_at.strftime("%b %Y")
                else:
                    self._tracked_since_text.value = "Jan 2026"

            # Sync Switches with persisted preferences
            self._smart_cat_switch.value = (self._profile_service.get_preference(user_id, "smart_categorization_enabled", "true") or "").lower() == "true"

            # Style sync button with active theme
            self._sync_btn.bgcolor = c["glass_pill"]
            self._sync_btn.border = ft.Border.all(1, c["glass_border_subtle"])
            self._sync_btn_label.color = primary_col

            # Sync preference pills and dynamic subtitles
            cycle_pref = self._profile_service.get_preference(user_id, "financial_cycle_start_day", "1")
            if cycle_pref == "last":
                self._cycle_text.value = "Last day"
                self._cycle_subtitle_text.value = "Starts on the last day of each month"
            elif cycle_pref == "1":
                self._cycle_text.value = "1st of month"
                self._cycle_subtitle_text.value = "Starts 1st of each month"
            else:
                self._cycle_text.value = f"{cycle_pref}th of month"
                self._cycle_subtitle_text.value = f"Starts {cycle_pref}th of each month"

            daily_check_val = self._profile_service.get_preference(user_id, "daily_expense_check_time", "8:00 PM")
            self._daily_check_text.value = daily_check_val
            self._daily_check_subtitle_text.value = "Reminders disabled" if daily_check_val == "Off" else f"Smart reminder at {daily_check_val}"

            last_sync = self._profile_service.get_preference(user_id, "last_cloud_sync_timestamp", "")
            if last_sync:
                self._cloud_sync_time_text.value = f"Last synced {last_sync}"
            elif IS_POSTGRES:
                self._cloud_sync_time_text.value = "PostgreSQL live • Tap Sync for snapshot"
            else:
                self._cloud_sync_time_text.value = "Not synced yet"

            # Sync Cloud Account & Storage Optimization status
            try:
                sess = self._cloud_service.get_session_info(user_id)
                if sess["signed_in"]:
                    self._cloud_account_subtitle.value = f"{sess['email']} ({sess['provider'].title()})"
                    self._cloud_account_pill.value = "Connected"
                    self._cloud_account_pill.color = COLOR_EMERALD_ACCENT
                    self._login_action_title.value = f"Account: {sess['email']}"
                    self._login_action_title.color = COLOR_EMERALD_ACCENT
                    self._login_action_icon.name = ft.Icons.VERIFIED_USER
                    self._login_action_icon.color = COLOR_EMERALD_ACCENT
                elif sess["configured"]:
                    self._cloud_account_subtitle.value = "Sign in with Google to sync"
                    self._cloud_account_pill.value = "Google Sign-In"
                    self._cloud_account_pill.color = primary_col
                    self._login_action_title.value = "Continue with Google"
                    self._login_action_title.color = primary_col
                    self._login_action_icon.name = ft.Icons.ACCOUNT_CIRCLE
                    self._login_action_icon.color = primary_col
                else:
                    self._cloud_account_subtitle.value = "Connect Google / Supabase to sync"
                    self._cloud_account_pill.value = "Google Sign-In"
                    self._cloud_account_pill.color = primary_col
                    self._login_action_title.value = "Continue with Google"
                    self._login_action_title.color = primary_col
                    self._login_action_icon.name = ft.Icons.ACCOUNT_CIRCLE
                    self._login_action_icon.color = primary_col

                st = self._cloud_service.get_storage_stats(user_id)
                kb = st["db_size_bytes"] / 1024.0
                self._storage_opt_pill.value = f"{kb:.0f} KB"
                self._storage_opt_subtitle.value = (
                    f"{st['total_local_transactions']} local • {st['archived_count']} archived"
                )
            except Exception:
                pass

            if getattr(self._page, "web", False):
                self._export_path_pill_text.value = "Browser"
                self._export_path_subtitle_text.value = "Browser manages save location / Downloads"
            else:
                export_pref = self._profile_service.get_preference(user_id, "export_download_path", "")
                if export_pref and export_pref.strip():
                    dir_name = os.path.basename(os.path.normpath(export_pref)) or export_pref
                    self._export_path_pill_text.value = dir_name[:14]
                    self._export_path_subtitle_text.value = f"Saved to {export_pref}"
                else:
                    self._export_path_pill_text.value = "data/"
                    self._export_path_subtitle_text.value = "Saved to project data/ folder"

            self._update_theme_buttons()
            if self._page:
                try:
                    self._page.update()
                except Exception:
                    pass
        except Exception as ex:
            logger.error("Error refreshing settings: %s", ex, exc_info=True)
