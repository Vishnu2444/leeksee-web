"""
Leaksee — Spatial Web Application Entry Point (Flet 1.0).

Full-Viewport Spatial Glassmorphism Web Shell:
- Full-bleed atmospheric background photo with animated Light/Dark frosted scrim
- Radial Dark Mode Transition wave from the top-right Liquid Theme Toggle
- Quick-Access Top-Right Floating AI Financial Concierge Bubble across all screens
- Responsive Navigation:
    - Tab 0: Home (Dashboard)
    - Tab 1: History (Transactions)
    - Tab 2 (Center Dock): Subscriptions & Recurring Bills
    - Tab 3: Insights (Analytics & Audited Ledger)
    - Tab 4: Settings (Profile, Cloud Account, Storage Optimization, OTA Updates)
    - AI Concierge (Tab 5): Accessible from top-right AI bubble across every screen

Run with:
    python main.py               # Launch web app and open in browser
    python main.py --headless  # Serve web app without auto-opening browser
    flet run --web main.py     # Launch with Flet hot-reload in web mode
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import warnings
from datetime import datetime
from typing import Optional
from urllib.parse import parse_qs, quote, urlparse

# Clean console warnings for Flet 1.0
warnings.filterwarnings("ignore", category=DeprecationWarning)

import flet as ft
import utils.flet_compat  # Flet 1.0 & FastAPI compatibility layer

from components.liquid_theme_toggle import LiquidThemeToggle
from config.settings import LOG_LEVEL, validate_production_env
from config.theme_manager import (
    SPATIAL_ANIMATION,
    SPATIAL_BLUR,
    SPATIAL_SCRIM_BLUR,
    theme_manager,
)
from database.database import diagnose_database_connection, init_db
from database.models import Transaction
from screens.analytics.analytics_screen import AnalyticsView
from screens.analytics.charts_analytics_screen import ChartsAnalyticsView
from screens.assistant.assistant_screen import AssistantView
from screens.auth.login_screen import LoginView
from screens.budgets.monthly_budget_screen import MonthlyBudgetView
from screens.dashboard.dashboard_screen import DashboardView
from screens.onboarding.welcome_screen import WelcomeView
from screens.personalization.personalization_screen import PersonalizationView
from screens.subscriptions.subscriptions_screen import SubscriptionsView
from screens.transactions.add_edit_transaction_screen import AddEditTransactionView
from screens.transactions.transactions_screen import TransactionsView
from services.clock_service import clock_service
from services.cloud_service import CloudService, resolve_app_origin
from services.profile_service import ProfileService
from services.subscription_service import SubscriptionService
from services.update_service import UpdateService
from utils.security import (
    escape_user_content,
    redact_secrets,
    sign_session_token,
    verify_session_token,
)
from utils.session_context import (
    bind_page_user,
    clear_page_user,
    get_page_cookies,
    get_page_user_id,
    is_multi_user_mode,
    resolve_active_user_id,
)

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


def _render_db_unavailable_screen(page: ft.Page, error_detail: str) -> None:
    """Gracefully display a safe recovery card instead of crashing a Flet session."""
    diag = diagnose_database_connection(ping=False)
    safe_msg = redact_secrets(error_detail)

    def _retry(e):
        page.clean()
        main(page)

    page.clean()
    page.title = "LEAKSEE — Service Recovering"
    page.bgcolor = "#090E1A"
    page.add(
        ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER,
            padding=24,
            content=ft.Container(
                width=460,
                padding=28,
                border_radius=20,
                bgcolor="#111A2E",
                border=ft.Border.all(1, "#334155"),
                content=ft.Column(
                    tight=True,
                    spacing=12,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Icon(ft.Icons.CLOUD_OFF_ROUNDED, color="#F87171", size=40),
                        ft.Text(
                            "Database Connection Unavailable",
                            size=20,
                            weight=ft.FontWeight.W_800,
                            color="#FFFFFF",
                            text_align=ft.TextAlign.CENTER,
                        ),
                        ft.Text(
                            f"Dialect: {diag['dialect']} • Host: {diag['host'] or 'local'} • User: {diag['username_masked']}",
                            size=12,
                            color="#94A3B8",
                            text_align=ft.TextAlign.CENTER,
                        ),
                        ft.Text(
                            safe_msg[:360],
                            size=12,
                            color="#FCA5A5",
                            text_align=ft.TextAlign.CENTER,
                        ),
                        ft.ElevatedButton(
                            "Retry Connection",
                            bgcolor="#3B82F6",
                            color="#FFFFFF",
                            on_click=_retry,
                        ),
                    ],
                ),
            ),
        )
    )
    page.update()


def main(page: ft.Page) -> None:
    """Flet web application bootstrap with Spatial UI, Subscriptions, Cloud Sync & Radial Theme."""
    # 1. Initialize Database & Tables once per process (handle connection errors gracefully)
    try:
        init_db()
    except Exception as db_exc:
        _render_db_unavailable_screen(page, str(db_exc))
        return

    profile_service = ProfileService()
    subscription_service = SubscriptionService()
    cloud_service = CloudService()
    update_service = UpdateService()

    # Restore authenticated session from HttpOnly cookie (if present on WebSocket handshake)
    initial_oauth_error = ""
    ws_cookies = get_page_cookies(page)
    sess_tok = ws_cookies.get("leaksee_session")
    if sess_tok:
        claims = verify_session_token(sess_tok)
        if claims and claims.get("uid"):
            try:
                cookie_user = profile_service.get_user_by_id(int(claims["uid"]))
                claim_auth_uid = str(claims.get("auth_uid") or "")
                if cookie_user and (
                    not claim_auth_uid
                    or not getattr(cookie_user, "auth_uid", None)
                    or cookie_user.auth_uid == claim_auth_uid
                ):
                    bind_page_user(
                        page,
                        cookie_user.id,
                        auth_uid=getattr(cookie_user, "auth_uid", None),
                        email=getattr(cookie_user, "email", None),
                    )
            except Exception as exc:
                logger.debug("Session cookie restore skipped: %s", exc)
    err_tok = ws_cookies.get("leaksee_auth_err")
    if err_tok:
        err_claims = verify_session_token(err_tok)
        if err_claims and err_claims.get("msg"):
            initial_oauth_error = str(err_claims["msg"])

    # 2. Page Settings
    page.title = "LEAKSEE — Spatial Financial AI"
    page.padding = 0
    page.spacing = 0

    # 3. Theme Initialization (scoped to active page/session user)
    theme_manager.set_page(page)
    theme_manager.load_saved_preference(page)
    active_colors = theme_manager.get_colors()
    page.bgcolor = active_colors["background"]
    page.theme_mode = ft.ThemeMode.DARK if theme_manager.is_dark() else ft.ThemeMode.LIGHT

    # 4. Smooth Crossfade Content Switcher
    content_switcher = ft.AnimatedSwitcher(
        content=ft.Container(expand=True),
        duration=320,
        reverse_duration=220,
        switch_in_curve=ft.AnimationCurve.EASE_IN_OUT_CUBIC,
        switch_out_curve=ft.AnimationCurve.EASE_IN_OUT_CUBIC,
        transition=ft.AnimatedSwitcherTransition.FADE,
        expand=True,
    )
    content_area = ft.Container(content=content_switcher, expand=True)

    def _set_content(ctrl: ft.Control, key_tag: str) -> None:
        ctrl.key = key_tag
        content_switcher.content = ctrl

    def _is_desktop() -> bool:
        return page.width is None or page.width >= 860

    def _is_full_sidebar() -> bool:
        return page.width is None or page.width >= 1120

    # 5. Navigation State & Helpers
    current_tab = [0]
    dock_slot_controls: list[tuple[Optional[ft.Icon], Optional[ft.Container]]] = []
    sidebar_items: list[dict] = []

    def _get_dock_colors():
        c = theme_manager.get_colors()
        return c["primary"], c["outline"], c["glass_rail"], c["glass_border"]

    def _update_nav_ui() -> None:
        c = theme_manager.get_colors()
        active_col = c["primary"]
        inactive_col = c["outline"]
        cur = current_tab[0]

        # Mobile bottom dock (Slots: 0=Home, 1=History, 2=Subscriptions center, 3=Analytics, 4=Settings)
        stitch_dock.bgcolor = c["glass_rail"]
        stitch_dock.border = ft.Border.only(top=ft.BorderSide(1, c["glass_border"]))
        for entry in dock_slot_controls:
            slot_tab_idx, icon_ctrl, dot_ctrl = entry
            if icon_ctrl is not None and dot_ctrl is not None:
                is_active = slot_tab_idx == cur
                icon_ctrl.color = active_col if is_active else inactive_col
                dot_ctrl.bgcolor = active_col if is_active else "transparent"
        try:
            stitch_dock.update()
        except Exception:
            pass

        # Top-right AI bubble highlight when AI Concierge (index 5) is active
        ai_active = cur == 5
        ai_bubble.border = ft.Border.all(
            1.5 if ai_active else 1,
            "#FFFFFF" if ai_active else ft.Colors.with_opacity(0.42, "#FFFFFF"),
        )
        try:
            ai_bubble.update()
        except Exception:
            pass

        # Desktop spatial sidebar
        full_sb = _is_full_sidebar()
        sidebar_panel.width = 236 if full_sb else 82
        sidebar_panel.bgcolor = c["glass_rail"]
        sidebar_panel.border = ft.Border.all(1, c["glass_border"])
        sidebar_panel.shadow = ft.BoxShadow(
            spread_radius=0, blur_radius=26, color=c["spatial_shadow"], offset=ft.Offset(0, 8)
        )
        sidebar_brand_text_col.visible = full_sb
        sidebar_add_label.visible = full_sb

        for item in sidebar_items:
            is_active = item["idx"] == cur
            row_box: ft.Container = item["container"]
            icon_ctrl: ft.Icon = item["icon"]
            label_ctrl: ft.Text = item["label"]
            pill_dot: ft.Container = item["dot"]

            row_box.bgcolor = (
                (ft.Colors.with_opacity(0.24, "#6384FF") if c["is_dark"] else ft.Colors.with_opacity(0.14, "#2A5BFF"))
                if is_active
                else "transparent"
            )
            row_box.border = (
                ft.Border.all(1, c["glass_border_active"])
                if is_active
                else ft.Border.all(1, "transparent")
            )
            icon_ctrl.color = active_col if is_active else c["on_surface_variant"]
            label_ctrl.color = c["on_surface"] if is_active else c["on_surface_variant"]
            label_ctrl.weight = ft.FontWeight.W_700 if is_active else ft.FontWeight.W_500
            label_ctrl.visible = full_sb
            pill_dot.visible = is_active and full_sb
            pill_dot.bgcolor = active_col

        try:
            sidebar_panel.update()
        except Exception:
            pass

    def _build_dock_slot(idx: int, icon_name: str, tooltip_str: str) -> ft.Container:
        active_col, inactive_col, _, _ = _get_dock_colors()
        is_active = idx == current_tab[0]
        icon_ctrl = ft.Icon(icon_name, size=24, color=active_col if is_active else inactive_col)
        dot_ctrl = ft.Container(
            width=5,
            height=5,
            border_radius=3,
            bgcolor=active_col if is_active else "transparent",
            margin=ft.Margin(top=2, left=0, right=0, bottom=0),
        )
        dock_slot_controls.append((idx, icon_ctrl, dot_ctrl))
        return ft.Container(
            ink=True,
            border_radius=16,
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            tooltip=tooltip_str,
            on_click=lambda e, i=idx: _switch_tab(i),
            content=ft.Column(
                spacing=0,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                alignment=ft.MainAxisAlignment.CENTER,
                tight=True,
                controls=[icon_ctrl, dot_ctrl],
            ),
        )

    slot_0 = _build_dock_slot(0, ft.Icons.HOME_ROUNDED, "Home")
    slot_1 = _build_dock_slot(1, ft.Icons.RECEIPT_LONG_ROUNDED, "History")

    # Center Elevated Slot (Tab 2): Subscriptions & Recurring Expenses
    dock_slot_controls.append((2, None, None))
    slot_2_fab = ft.Container(
        margin=ft.Margin(top=-20, left=0, right=0, bottom=0),
        width=52,
        height=52,
        border_radius=26,
        gradient=ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
            colors=["#3B82F6", "#8B5CF6"],
        ),
        shadow=ft.BoxShadow(
            spread_radius=1,
            blur_radius=18,
            color=ft.Colors.with_opacity(0.4, "#712AE2"),
            offset=ft.Offset(0, 4),
        ),
        alignment=ft.Alignment.CENTER,
        ink=True,
        tooltip="Subscriptions & Recurring Bills",
        on_click=lambda e: _switch_tab(2),
        content=ft.Icon(ft.Icons.REPEAT_ROUNDED, color="#FFFFFF", size=24),
    )

    slot_3 = _build_dock_slot(6, ft.Icons.ANALYTICS_ROUNDED, "Analytics")
    slot_4 = _build_dock_slot(4, ft.Icons.SETTINGS_ROUNDED, "Settings")

    stitch_dock = ft.Container(
        bgcolor=active_colors["glass_rail"],
        blur=SPATIAL_BLUR,
        border=ft.Border.only(top=ft.BorderSide(1, active_colors["glass_border"])),
        border_radius=ft.BorderRadius(top_left=26, top_right=26, bottom_left=0, bottom_right=0),
        shadow=ft.BoxShadow(spread_radius=1, blur_radius=20, color=ft.Colors.with_opacity(0.14, "#000000"), offset=ft.Offset(0, -4)),
        padding=ft.Padding.symmetric(horizontal=16, vertical=6),
        animate=SPATIAL_ANIMATION,
        visible=not _is_desktop(),
        content=ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_AROUND,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[slot_0, slot_1, slot_2_fab, slot_3, slot_4],
        ),
    )

    # 6. Desktop Spatial Glass Sidebar
    sidebar_brand_text_col = ft.Column(
        spacing=1,
        tight=True,
        controls=[
            ft.Text("LEAKSEE", size=16, weight=ft.FontWeight.W_800, color=active_colors["on_surface"]),
            ft.Text("Spatial Finance AI", size=11, weight=ft.FontWeight.W_500, color=active_colors["primary"]),
        ],
    )
    sidebar_header = ft.Container(
        padding=ft.Padding.symmetric(horizontal=8, vertical=6),
        content=ft.Row(
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Container(
                    width=38,
                    height=38,
                    border_radius=12,
                    bgcolor=ft.Colors.with_opacity(0.18, "#6384FF"),
                    border=ft.Border.all(1, active_colors["glass_border"]),
                    alignment=ft.Alignment.CENTER,
                    content=ft.Image(src="icon.png", width=24, height=24, fit="contain"),
                ),
                sidebar_brand_text_col,
            ],
        ),
    )

    def _build_sidebar_nav_item(idx: int, icon_name: str, label: str) -> ft.Container:
        icon_ctrl = ft.Icon(icon_name, size=20, color=active_colors["on_surface_variant"])
        label_ctrl = ft.Text(label, size=14, weight=ft.FontWeight.W_600, color=active_colors["on_surface_variant"], expand=True)
        pill_dot = ft.Container(width=6, height=6, border_radius=3, bgcolor=active_colors["primary"], visible=False)
        box = ft.Container(
            border_radius=16,
            padding=ft.Padding.symmetric(horizontal=12, vertical=11),
            ink=True,
            animate=SPATIAL_ANIMATION,
            tooltip=label,
            on_click=lambda e, i=idx: _switch_tab(i),
            content=ft.Row(
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[icon_ctrl, label_ctrl, pill_dot],
            ),
        )
        sidebar_items.append({
            "idx": idx,
            "container": box,
            "icon": icon_ctrl,
            "label": label_ctrl,
            "dot": pill_dot,
        })
        return box

    sidebar_nav_col = ft.Column(
        spacing=6,
        expand=True,
        controls=[
            _build_sidebar_nav_item(0, ft.Icons.HOME_ROUNDED, "Dashboard"),
            _build_sidebar_nav_item(1, ft.Icons.RECEIPT_LONG_ROUNDED, "History"),
            _build_sidebar_nav_item(2, ft.Icons.REPEAT_ROUNDED, "Subscriptions"),
            _build_sidebar_nav_item(6, ft.Icons.ANALYTICS_ROUNDED, "Analytics"),
            _build_sidebar_nav_item(7, ft.Icons.ACCOUNT_BALANCE_WALLET_ROUNDED, "Monthly Budget"),
            _build_sidebar_nav_item(3, ft.Icons.BAR_CHART_ROUNDED, "Insights"),
            _build_sidebar_nav_item(4, ft.Icons.SETTINGS_ROUNDED, "Settings"),
        ],
    )

    sidebar_add_label = ft.Text("Add Entry", size=13, weight=ft.FontWeight.W_700, color="#FFFFFF")
    sidebar_add_btn = ft.Container(
        border_radius=16,
        padding=ft.Padding.symmetric(horizontal=14, vertical=12),
        ink=True,
        tooltip="Quick Add Expense",
        gradient=ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
            colors=["#3B82F6", "#7C3AED"],
        ),
        shadow=ft.BoxShadow(spread_radius=0, blur_radius=16, color=ft.Colors.with_opacity(0.35, "#6366F1"), offset=ft.Offset(0, 4)),
        on_click=lambda e: _navigate_to_add("EXPENSE"),
        content=ft.Row(
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=8,
            controls=[
                ft.Icon(ft.Icons.ADD_ROUNDED, size=18, color="#FFFFFF"),
                sidebar_add_label,
            ],
        ),
    )

    sidebar_panel = ft.Container(
        width=236 if _is_full_sidebar() else 82,
        bgcolor=active_colors["glass_rail"],
        blur=SPATIAL_BLUR,
        border=ft.Border.all(1, active_colors["glass_border"]),
        border_radius=24,
        margin=ft.Margin.only(left=14, top=14, bottom=14),
        padding=ft.Padding.symmetric(horizontal=12, vertical=16),
        shadow=ft.BoxShadow(spread_radius=0, blur_radius=26, color=active_colors["spatial_shadow"], offset=ft.Offset(0, 8)),
        animate=SPATIAL_ANIMATION,
        visible=_is_desktop(),
        content=ft.Column(
            spacing=18,
            expand=True,
            controls=[
                sidebar_header,
                ft.Divider(height=1, color=active_colors["glass_border_subtle"]),
                sidebar_nav_col,
                sidebar_add_btn,
            ],
        ),
    )

    # 7. Universal Single Status Bar + Top-Right Floating AI Bubble + Liquid Theme Toggle
    status_day_date_text = ft.Text(
        clock_service.format_day_and_date(),
        size=12,
        weight=ft.FontWeight.W_600,
        color=active_colors["on_surface_variant"],
    )
    status_time_text = ft.Text(
        clock_service.get_time_formatted(),
        size=12,
        weight=ft.FontWeight.W_800,
        color=active_colors["primary"],
    )
    status_live_chip = ft.Container(
        bgcolor=ft.Colors.with_opacity(0.14, "#10B981"),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.35, "#10B981")),
        border_radius=10,
        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        content=ft.Row(
            spacing=5,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Container(width=6, height=6, border_radius=3, bgcolor="#10B981"),
                ft.Text("LIVE", size=9, weight=ft.FontWeight.W_800, color="#10B981"),
            ],
        ),
    )

    # Quick-access Top-Right Floating AI Financial Concierge Bubble
    ai_bubble = ft.Container(
        border_radius=18,
        padding=ft.Padding.symmetric(horizontal=11, vertical=6),
        gradient=ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
            colors=["#3B82F6", "#8B5CF6"],
        ),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.42, "#FFFFFF")),
        shadow=ft.BoxShadow(
            spread_radius=0,
            blur_radius=14,
            color=ft.Colors.with_opacity(0.40, "#7C3AED"),
            offset=ft.Offset(0, 3),
        ),
        ink=True,
        tooltip="Open AI Financial Concierge",
        on_click=lambda e: _switch_tab(5),
        content=ft.Row(
            spacing=5,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Icon(ft.Icons.AUTO_AWESOME, size=14, color="#FFFFFF"),
                ft.Text("AI", size=11, weight=ft.FontWeight.W_800, color="#FFFFFF"),
            ],
        ),
    )

    liquid_toggle = LiquidThemeToggle(page=page, compact=True)

    universal_status_bar = ft.Container(
        bgcolor=active_colors["glass_card"],
        blur=SPATIAL_BLUR,
        border=ft.Border.only(bottom=ft.BorderSide(1, active_colors["glass_border_subtle"])),
        padding=ft.Padding.symmetric(horizontal=18, vertical=8),
        animate=SPATIAL_ANIMATION,
        content=ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Row(
                    spacing=14,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Row(
                            spacing=6,
                            tight=True,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Icon(ft.Icons.CALENDAR_MONTH_ROUNDED, size=14, color=active_colors["primary"]),
                                status_day_date_text,
                            ],
                        ),
                        ft.Row(
                            spacing=6,
                            tight=True,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Icon(ft.Icons.SCHEDULE_ROUNDED, size=14, color=active_colors["primary"]),
                                status_time_text,
                            ],
                        ),
                        status_live_chip,
                    ],
                ),
                ft.Row(
                    spacing=10,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ai_bubble,
                        liquid_toggle,
                    ],
                ),
            ],
        ),
    )

    def _on_clock_tick_global(now: datetime) -> None:
        new_date = clock_service.format_day_and_date(now)
        new_time = clock_service.get_time_formatted(now)
        updated = False
        if status_day_date_text.value != new_date:
            status_day_date_text.value = new_date
            updated = True
        if status_time_text.value != new_time:
            status_time_text.value = new_time
            updated = True
        if updated and clock_service.is_control_attached(universal_status_bar):
            try:
                status_day_date_text.update()
                status_time_text.update()
            except Exception:
                pass

    clock_service.subscribe(_on_clock_tick_global)

    app_layout = ft.Column(
        spacing=0,
        expand=True,
        controls=[
            universal_status_bar,
            content_area,
            stitch_dock,
        ],
    )

    # 8. Full-Website Workspace Container & Spatial Background Stack + Radial Theme Wave
    app_container = ft.Container(
        content=app_layout,
        expand=True,
        alignment=ft.Alignment.TOP_CENTER,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        animate=SPATIAL_ANIMATION,
    )

    workspace_row = ft.Row(
        spacing=0,
        expand=True,
        vertical_alignment=ft.CrossAxisAlignment.STRETCH,
        controls=[
            sidebar_panel,
            app_container,
        ],
    )

    bg_photo_layer = ft.Container(
        expand=True,
        image=ft.DecorationImage(
            src="bg_spatial.jpg",
            fit=ft.BoxFit.COVER,
        ),
    )

    scrim_layer = ft.Container(
        expand=True,
        blur=SPATIAL_SCRIM_BLUR,
        gradient=ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
            colors=active_colors["scrim_colors"],
        ),
        animate=SPATIAL_ANIMATION,
    )

    radial_wave_overlay = ft.Container(
        top=-1300,
        right=-1300,
        width=2600,
        height=2600,
        border_radius=1300,
        bgcolor=ft.Colors.with_opacity(0.65, active_colors["background"]),
        scale=0.0,
        opacity=0.0,
        ignore_interactions=True,
        animate_scale=ft.Animation(540, ft.AnimationCurve.EASE_OUT_CUBIC),
        animate_opacity=ft.Animation(520, ft.AnimationCurve.EASE_IN_OUT),
    )

    shell_wrapper = ft.Container(
        expand=True,
        bgcolor=active_colors["background"],
        animate=SPATIAL_ANIMATION,
        content=ft.Stack(
            expand=True,
            controls=[
                bg_photo_layer,
                scrim_layer,
                ft.SafeArea(content=workspace_row, expand=True),
                radial_wave_overlay,
            ],
        ),
    )

    def _apply_shell_frame(colors: dict) -> None:
        desktop = _is_desktop()
        sidebar_panel.visible = desktop and (app_container.content is app_layout)
        stitch_dock.visible = not desktop

        app_container.bgcolor = colors["glass_shell"]
        app_container.blur = ft.Blur(16, 16)
        app_container.border_radius = 24 if desktop else 0
        app_container.border = ft.Border.all(1, colors["glass_border"]) if desktop else None
        app_container.margin = ft.Margin.all(14) if desktop else 0
        app_container.shadow = (
            ft.BoxShadow(spread_radius=0, blur_radius=28, color=colors["spatial_shadow"], offset=ft.Offset(0, 10))
            if desktop
            else None
        )
        scrim_layer.gradient = ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
            colors=colors["scrim_colors"],
        )
        shell_wrapper.bgcolor = colors["background"]

    _apply_shell_frame(active_colors)

    def _on_page_resize(e):
        _apply_shell_frame(theme_manager.get_colors())
        _update_nav_ui()
        try:
            shell_wrapper.update()
        except Exception:
            pass

    page.on_resize = _on_page_resize

    # 9. View Navigation State & Helpers
    current_nav_state = {"view": "tab", "txn": None, "type": "EXPENSE"}
    welcome_view_ref: list[Optional[WelcomeView]] = [None]
    login_view_ref: list[Optional[LoginView]] = [None]
    stale_tabs: set[int] = set()

    def _rebuild_tab(index: int) -> ft.Control:
        nonlocal dashboard_control, transactions_control, subscriptions_control, analytics_control, personalization_control, assistant_control, charts_analytics_control, monthly_budget_control
        stale_tabs.discard(index)
        if index == 0:
            dashboard_control = dashboard_view.build()
            return dashboard_control
        if index == 1:
            transactions_control = transactions_view.build()
            return transactions_control
        if index == 2:
            subscriptions_control = subscriptions_view.build()
            return subscriptions_control
        if index == 3:
            analytics_control = analytics_view.build()
            return analytics_control
        if index == 4:
            personalization_control = personalization_view.build()
            return personalization_control
        if index == 6:
            charts_analytics_control = charts_analytics_view.build()
            return charts_analytics_control
        if index == 7:
            monthly_budget_control = monthly_budget_view.build()
            return monthly_budget_control
        assistant_control = assistant_view.build()
        return assistant_control

    def _get_tab_control(index: int) -> ft.Control:
        if index == 0:
            return dashboard_control
        if index == 1:
            return transactions_control
        if index == 2:
            return subscriptions_control
        if index == 3:
            return analytics_control
        if index == 4:
            return personalization_control
        if index == 6:
            return charts_analytics_control
        if index == 7:
            return monthly_budget_control
        return assistant_control

    def _refresh_tab(index: int) -> None:
        if index == 0:
            dashboard_view.refresh()
        elif index == 1:
            transactions_view.refresh()
        elif index == 2:
            subscriptions_view.refresh()
        elif index == 3:
            analytics_view.refresh()
        elif index == 4:
            personalization_view.refresh()
        elif index == 5:
            assistant_view.refresh()
        elif index == 6:
            charts_analytics_view.refresh()
        elif index == 7:
            monthly_budget_view.refresh()

    def _switch_tab(index: int) -> None:
        current_tab[0] = index
        current_nav_state["view"] = "tab"
        current_nav_state["txn"] = None
        _update_nav_ui()
        theme_tag = "d" if theme_manager.is_dark() else "l"
        if index in stale_tabs:
            ctrl = _rebuild_tab(index)
            if index in (0, 1, 2, 4, 5, 6, 7):
                _refresh_tab(index)
        else:
            ctrl = _get_tab_control(index)
            _refresh_tab(index)
        _set_content(ctrl, f"tab_{index}_{theme_tag}")
        try:
            page.update()
        except Exception:
            content_area.update()

    def _navigate_to_add(txn_type: str = "EXPENSE") -> None:
        current_nav_state["view"] = "add_edit"
        current_nav_state["txn"] = None
        current_nav_state["type"] = txn_type
        theme_tag = "d" if theme_manager.is_dark() else "l"
        _set_content(add_edit_view.build(None, initial_type=txn_type), f"add_{txn_type}_{theme_tag}")
        try:
            page.update()
        except Exception:
            content_area.update()

    def _navigate_to_edit(txn: Transaction) -> None:
        current_nav_state["view"] = "add_edit"
        current_nav_state["txn"] = txn
        t_type = txn.transaction_type.value if hasattr(txn.transaction_type, "value") else str(txn.transaction_type)
        current_nav_state["type"] = t_type
        theme_tag = "d" if theme_manager.is_dark() else "l"
        _set_content(add_edit_view.build(txn), f"edit_{txn.id}_{theme_tag}")
        try:
            page.update()
        except Exception:
            content_area.update()

    def _go_back() -> None:
        current_nav_state["view"] = "tab"
        current_nav_state["txn"] = None
        _switch_tab(current_tab[0])

    def _complete_login_and_enter() -> None:
        """Clear pending login gate after authentication and enter the main workspace."""
        uid = get_page_user_id(page)
        user = profile_service.get_user_by_id(uid) if uid else profile_service.get_current_user()
        if user:
            bind_page_user(page, user.id, auth_uid=getattr(user, "auth_uid", None), email=getattr(user, "email", None))
            try:
                profile_service.set_preference(user.id, "auth_gate_pending", "false")
            except Exception:
                pass
            theme_manager.load_saved_preference(page)
        stale_tabs.update({0, 1, 2, 3, 4, 5, 6, 7})

        # Persist HttpOnly session cookie in multi-user web mode when Remember Me is enabled
        page_url_str = str(getattr(page, "url", "") or "")
        is_web_http = page_url_str.startswith(("http://", "https://", "ws://", "wss://"))
        if (
            user
            and is_multi_user_mode()
            and is_web_http
            and not get_page_cookies(page).get("leaksee_session")
            and cloud_service.get_remember_me(user.id)
            and hasattr(page, "run_task")
        ):
            tok = sign_session_token(
                {
                    "uid": user.id,
                    "auth_uid": getattr(user, "auth_uid", None) or "",
                    "email": getattr(user, "email", None) or "",
                    "purpose": "email_login",
                },
                ttl_seconds=60,
            )
            commit_url = (
                f"{resolve_app_origin(page_url_str, page=page)}"
                f"/auth/email/session?tok={quote(tok, safe='')}"
            )

            async def _commit_cookie_async():
                try:
                    launcher = ft.UrlLauncher()
                    await asyncio.sleep(0.05)
                    await launcher.launch_url(commit_url, web_only_window_name="_self")
                except Exception:
                    pass

            page.run_task(_commit_cookie_async)
            return

        _start_main_app()

    def _show_login_page(allow_back_to_welcome: bool = False, initial_error: str = "") -> None:
        """Display the frosted-glass Login page before entering the website."""
        page.clean()
        current_nav_state["view"] = "login"
        login_view = LoginView(
            on_success=_complete_login_and_enter,
            on_back=_show_welcome_page if allow_back_to_welcome else None,
            allow_offline=not is_multi_user_mode(),
        )
        login_view.set_page(page)
        login_view_ref[0] = login_view
        if initial_error:
            login_view._set_status(initial_error, is_error=True)
        theme_tag = "d" if theme_manager.is_dark() else "l"
        _set_content(login_view.build(), f"login_{theme_tag}")
        app_container.content = content_area
        _apply_shell_frame(theme_manager.get_colors())
        page.add(shell_wrapper)
        page.update()

    def _after_welcome() -> None:
        """Transition right from Welcome onboarding dashboard into the Login page."""
        uid = get_page_user_id(page)
        user = profile_service.get_user_by_id(uid) if uid else profile_service.get_current_user()
        if user:
            try:
                profile_service.set_preference(user.id, "auth_gate_pending", "true")
            except Exception:
                pass
        _show_login_page(allow_back_to_welcome=True)

    def _show_welcome_page() -> None:
        """Display Welcome onboarding screen inside the Spatial shell."""
        page.clean()
        current_nav_state["view"] = "welcome"
        welcome_view = WelcomeView(on_complete=_after_welcome)
        welcome_view.set_page(page)
        welcome_view_ref[0] = welcome_view
        theme_tag = "d" if theme_manager.is_dark() else "l"
        _set_content(welcome_view.build(), f"welcome_{theme_tag}")
        app_container.content = content_area
        _apply_shell_frame(theme_manager.get_colors())
        page.add(shell_wrapper)
        page.update()

    def _on_logout() -> None:
        """Sign out active session and return to the frosted-glass Login page."""
        uid = resolve_active_user_id(page=page)
        if uid:
            try:
                cloud_service.sign_out(uid)
                profile_service.set_preference(uid, "auth_gate_pending", "true")
            except Exception:
                pass
        has_cookie = bool(get_page_cookies(page).get("leaksee_session"))
        clear_page_user(page)
        stale_tabs.update({0, 1, 2, 3, 4, 5, 6, 7})

        page_url_str = str(getattr(page, "url", "") or "")
        is_web_http = page_url_str.startswith(("http://", "https://", "ws://", "wss://"))
        if has_cookie and is_web_http and hasattr(page, "run_task"):
            logout_url = f"{resolve_app_origin(page_url_str, page=page)}/auth/logout"

            async def _logout_redirect_async():
                try:
                    launcher = ft.UrlLauncher()
                    await asyncio.sleep(0.05)
                    await launcher.launch_url(logout_url, web_only_window_name="_self")
                except Exception:
                    pass

            page.run_task(_logout_redirect_async)
            return

        _show_login_page(allow_back_to_welcome=False)

    # 10. Instantiate Views
    dashboard_view = DashboardView(
        navigate_to_add_txn=_navigate_to_add,
        navigate_to_edit_txn=_navigate_to_edit,
        switch_to_tab=_switch_tab,
    )
    dashboard_view.set_page(page)

    transactions_view = TransactionsView(
        navigate_to_add_txn=_navigate_to_add,
        navigate_to_edit_txn=_navigate_to_edit,
        switch_to_tab=_switch_tab,
    )
    transactions_view.set_page(page)

    add_edit_view = AddEditTransactionView(go_back_fn=_go_back)
    add_edit_view.set_page(page)

    subscriptions_view = SubscriptionsView(switch_to_tab=_switch_tab)
    subscriptions_view.set_page(page)

    analytics_view = AnalyticsView(switch_to_tab=_switch_tab)
    analytics_view.set_page(page)

    charts_analytics_view = ChartsAnalyticsView(switch_to_tab=_switch_tab)
    charts_analytics_view.set_page(page)

    monthly_budget_view = MonthlyBudgetView(switch_to_tab=_switch_tab)
    monthly_budget_view.set_page(page)

    assistant_view = AssistantView(switch_to_tab=_switch_tab)
    assistant_view.set_page(page)

    personalization_view = PersonalizationView(
        switch_to_tab=_switch_tab,
        on_logout=_on_logout,
    )
    personalization_view.set_page(page)

    dashboard_control = dashboard_view.build()
    transactions_control = transactions_view.build()
    subscriptions_control = subscriptions_view.build()
    add_edit_control = add_edit_view.build()
    analytics_control = analytics_view.build()
    charts_analytics_control = charts_analytics_view.build()
    monthly_budget_control = monthly_budget_view.build()
    assistant_control = assistant_view.build()
    personalization_control = personalization_view.build()

    # 11. Radial Dark Mode Transition & Liquid Theme Switching
    def _trigger_radial_wave(target_bg: str) -> None:
        if not hasattr(page, "run_task"):
            return

        async def _animate_wave():
            try:
                radial_wave_overlay.bgcolor = ft.Colors.with_opacity(0.65, target_bg)
                radial_wave_overlay.scale = 0.04
                radial_wave_overlay.opacity = 0.72
                radial_wave_overlay.update()
                await asyncio.sleep(0.02)
                radial_wave_overlay.scale = 1.25
                radial_wave_overlay.opacity = 0.0
                radial_wave_overlay.update()
            except Exception:
                pass

        try:
            page.run_task(_animate_wave)
        except Exception:
            pass

    def _on_app_theme_changed(is_dark: bool):
        c = theme_manager.get_colors()
        page.theme_mode = ft.ThemeMode.DARK if is_dark else ft.ThemeMode.LIGHT
        page.bgcolor = c["background"]
        _trigger_radial_wave(c["background"])
        _apply_shell_frame(c)
        universal_status_bar.bgcolor = c["glass_card"]
        universal_status_bar.border = ft.Border.only(bottom=ft.BorderSide(1, c["glass_border_subtle"]))
        status_day_date_text.color = c["on_surface_variant"]
        status_time_text.color = c["primary"]
        sidebar_brand_text_col.controls[0].color = c["on_surface"]
        sidebar_brand_text_col.controls[1].color = c["primary"]
        liquid_toggle.sync(is_dark)
        _update_nav_ui()

        stale_tabs.update({0, 1, 2, 3, 4, 5, 6, 7})
        theme_tag = "d" if is_dark else "l"

        if current_nav_state["view"] == "welcome" and welcome_view_ref[0]:
            _set_content(welcome_view_ref[0].build(), f"welcome_{theme_tag}")
        elif current_nav_state["view"] == "login" and login_view_ref[0]:
            _set_content(login_view_ref[0].build(), f"login_{theme_tag}")
        elif not profile_service.has_profile() and welcome_view_ref[0]:
            _set_content(welcome_view_ref[0].build(), f"welcome_{theme_tag}")
        elif current_nav_state["view"] == "add_edit":
            add_edit_ctrl = add_edit_view.build(
                current_nav_state["txn"],
                initial_type=current_nav_state["type"],
            )
            _set_content(add_edit_ctrl, f"add_edit_{theme_tag}")
        else:
            idx = current_tab[0]
            active_ctrl = _rebuild_tab(idx)
            if idx in (0, 1, 2, 4, 5, 6, 7):
                _refresh_tab(idx)
            _set_content(active_ctrl, f"tab_{idx}_{theme_tag}")

    theme_manager.register_listener(_on_app_theme_changed)

    # 12. Web OAuth PKCE Callback Route Handler (/auth/callback?code=... or /?code=...)
    _handled_oauth_codes: set[str] = set()

    def _process_oauth_callback_route(route_str: str, *, from_boot: bool = False) -> bool:
        if not route_str:
            return False
        parsed = urlparse(route_str)
        params = parse_qs(parsed.query)
        if not params and parsed.fragment and "?" in parsed.fragment:
            params = parse_qs(parsed.fragment.split("?", 1)[1])

        is_callback = "/auth/callback" in route_str or "code" in params or "error" in params
        if not is_callback:
            return False

        err_msg = (params.get("error_description") or params.get("error") or [""])[0].strip()
        if err_msg:
            safe_err = escape_user_content(redact_secrets(err_msg))
            if current_nav_state["view"] == "login" or not profile_service.has_profile():
                _show_login_page(initial_error=f"Google Sign-In failed: {safe_err}")
                return True
            sb = ft.SnackBar(
                ft.Text(f"Google Sign-In failed: {safe_err}", color="#FFFFFF"),
                bgcolor="#EF4444",
                duration=4500,
            )
            page.overlay.append(sb)
            sb.open = True
            _switch_tab(4)
            return True

        code = (params.get("code") or [""])[0].strip()
        if code and len(code) <= 512 and code not in _handled_oauth_codes:
            _handled_oauth_codes.add(code)
            uid = resolve_active_user_id(page=page)
            try:
                res = cloud_service.exchange_oauth_code(uid, code)
                resolved_uid = res.get("user_id") or uid
                user = profile_service.get_user_by_id(int(resolved_uid)) if resolved_uid else None
                if user is None:
                    raw_email = (res.get("email") or "Google User").strip()
                    display_name = raw_email.split("@")[0].replace(".", " ").strip().title() or "User"
                    user = profile_service.create_profile(name=display_name[:80], profession="Other", profession_custom="Member")
                if user:
                    bind_page_user(page, user.id, auth_uid=getattr(user, "auth_uid", None), email=getattr(user, "email", None))
                    profile_service.set_preference(user.id, "auth_gate_pending", "false")
                    theme_manager.load_saved_preference(page)
                stale_tabs.update({0, 1, 2, 3, 4, 5, 6, 7})
                safe_email = escape_user_content(res.get("email", "Google User"))
                if from_boot or current_nav_state["view"] == "login":
                    _start_main_app(skip_oauth_check=True)
                sb = ft.SnackBar(
                    ft.Text(f"Signed in as {safe_email}", color="#FFFFFF"),
                    bgcolor="#10B981",
                    duration=3500,
                )
                page.overlay.append(sb)
                sb.open = True
                if hasattr(page, "push_route"):
                    try:
                        page.push_route("/")
                    except Exception:
                        pass
                page.update()
                return True
            except Exception as exc:
                err_txt = redact_secrets(str(exc))
                logger.warning("OAuth callback exchange failed: %s", err_txt)
                if from_boot or current_nav_state["view"] == "login":
                    _show_login_page(initial_error=f"Google Sign-In failed: {err_txt}")
                    return True
                sb = ft.SnackBar(
                    ft.Text(f"Google Sign-In failed: {err_txt}", color="#FFFFFF"),
                    bgcolor="#EF4444",
                    duration=4500,
                )
                page.overlay.append(sb)
                sb.open = True
                _switch_tab(4)
                return True
        return False

    def _on_route_change(e) -> None:
        route_str = getattr(e, "route", None) or getattr(page, "route", "") or ""
        _process_oauth_callback_route(route_str)

    if hasattr(page, "on_route_change"):
        page.on_route_change = _on_route_change

    # 13. Non-blocking Startup OTA Update Check & Auto-Due Subscription Logging
    def _run_startup_background_checks() -> None:
        uid = resolve_active_user_id(page=page)
        user = profile_service.get_user_by_id(uid) if uid else None
        if user:
            try:
                logged = subscription_service.process_due_subscriptions(user.id)
                if logged:
                    dashboard_view.refresh()
                    subscriptions_view.refresh()
                    sb = ft.SnackBar(
                        ft.Text(f"Auto-logged {len(logged)} due recurring bill(s) to ledger.", color="#FFFFFF"),
                        bgcolor="#10B981",
                        duration=3200,
                    )
                    page.overlay.append(sb)
                    sb.open = True
                    page.update()
            except Exception as exc:
                logger.debug("Auto-due subscription check skipped: %s", exc)

        # Non-blocking GitHub Releases OTA check
        def _ota_worker():
            try:
                info = update_service.check_for_updates(timeout=4.0)
                if info.update_available:
                    sb = ft.SnackBar(
                        ft.Text(f"Update available: Leaksee v{info.latest_version} (Settings -> App Updates)", color="#FFFFFF"),
                        bgcolor="#3B82F6",
                        duration=4000,
                    )
                    page.overlay.append(sb)
                    sb.open = True
                    try:
                        page.update()
                    except Exception:
                        pass
            except Exception:
                pass

        if hasattr(page, "run_task"):
            threading.Thread(target=_ota_worker, daemon=True).start()

    # 14. App Router: Onboarding -> Login Gate -> Main Application
    def _start_main_app(*, skip_oauth_check: bool = False) -> None:
        page.clean()
        current_nav_state["view"] = "tab"
        current_tab[0] = 0
        theme_tag = "d" if theme_manager.is_dark() else "l"
        ctrl = _rebuild_tab(0) if 0 in stale_tabs else dashboard_control
        _set_content(ctrl, f"tab_0_{theme_tag}")
        dashboard_view.refresh()
        app_container.content = app_layout
        _apply_shell_frame(theme_manager.get_colors())
        _update_nav_ui()
        page.add(shell_wrapper)
        page.update()
        logger.info(
            "oauth.navigation.dashboard_completed multi_user=%s uid=%s",
            is_multi_user_mode(),
            resolve_active_user_id(page=page),
        )
        if not skip_oauth_check:
            boot_route = getattr(page, "route", "") or ""
            if "code=" not in boot_route and "error=" not in boot_route:
                page_url_str = getattr(page, "url", "") or ""
                if "code=" in page_url_str or "error=" in page_url_str or "/auth/callback" in page_url_str:
                    boot_route = page_url_str
            _process_oauth_callback_route(boot_route)
        _run_startup_background_checks()

    def _resolve_initial_route() -> None:
        boot_route = getattr(page, "route", "") or ""
        if "code=" not in boot_route and "error=" not in boot_route:
            page_url_str = getattr(page, "url", "") or ""
            if "code=" in page_url_str or "error=" in page_url_str or "/auth/callback" in page_url_str:
                boot_route = page_url_str
        if _process_oauth_callback_route(boot_route, from_boot=True):
            return

        if is_multi_user_mode():
            bound_uid = get_page_user_id(page)
            if not bound_uid:
                _show_login_page(allow_back_to_welcome=True, initial_error=initial_oauth_error)
                return
            gate_pending = (
                profile_service.get_preference(bound_uid, "auth_gate_pending", "false") or "false"
            ).lower() == "true"
            if gate_pending:
                _show_login_page(allow_back_to_welcome=False, initial_error=initial_oauth_error)
            else:
                _start_main_app(skip_oauth_check=True)
            return

        if not profile_service.has_profile():
            _show_welcome_page()
            return

        active_user = profile_service.get_current_user()
        uid = active_user.id if active_user else 1
        gate_pending = (
            profile_service.get_preference(uid, "auth_gate_pending", "false") or "false"
        ).lower() == "true"
        remember_me = cloud_service.get_remember_me(uid)
        signed_in = cloud_service.get_session_info(uid)["signed_in"]

        if gate_pending or (not remember_me and not signed_in):
            _show_login_page(allow_back_to_welcome=False, initial_error=initial_oauth_error)
        else:
            _start_main_app(skip_oauth_check=True)

    _resolve_initial_route()


if __name__ == "__main__":
    env_check = validate_production_env()
    for warn in env_check["warnings"]:
        logger.warning("Configuration warning: %s", warn)
    for err in env_check["errors"]:
        logger.error("Configuration error: %s", err)

    try:
        init_db()
    except Exception as exc:
        logger.error("Startup DB initialization deferred (server will still bind): %s", redact_secrets(str(exc)))

    headless = (
        "--headless" in sys.argv
        or "--server" in sys.argv
        or os.environ.get("LEAKSEE_HEADLESS") == "1"
        or bool(os.environ.get("RENDER"))
    )
    if headless:
        os.environ["FLET_FORCE_WEB_SERVER"] = "1"
    default_host = "0.0.0.0" if headless else "127.0.0.1"
    host = os.environ.get("HOST", default_host)
    port = int(os.environ.get("PORT", 8550))
    print(f"Launching LEAKSEE Spatial Web App at http://{host}:{port}")
    ft.run(main, view=ft.AppView.WEB_BROWSER, host=host, port=port, assets_dir="assets")
