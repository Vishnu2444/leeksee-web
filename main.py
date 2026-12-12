"""
Leaksee — Spatial Web Application Entry Point (Flet 1.0).

Full-Viewport Spatial Glassmorphism Web Shell:
- Full-bleed atmospheric background photo with animated Light/Dark frosted scrim
- Smooth Liquid Dark Mode Toggle & synchronized fluid animations
- Whole-Website Responsive Orientation:
    - Desktop / Wide Web (>= 860px): Spatial Glass Left Sidebar + Full-Width Fluid Workspace
    - Mobile / Narrow Web (< 860px): Full-bleed edge-to-edge layout + Spatial Glass Bottom Dock
- Single Universal Live Date/Time Status Bar (eliminating redundant in-view clocks)

Run with:
    python main.py               # Launch web app and open in browser
    python main.py --headless  # Serve web app without auto-opening browser
    flet run --web main.py     # Launch with Flet hot-reload in web mode
"""

from __future__ import annotations

import logging
import os
import sys
import warnings
from datetime import datetime
from typing import Optional

# Clean console warnings for Flet 1.0
warnings.filterwarnings("ignore", category=DeprecationWarning)

import flet as ft
import utils.flet_compat  # Flet 1.0 & FastAPI compatibility layer

from components.liquid_theme_toggle import LiquidThemeToggle
from config.settings import LOG_LEVEL
from config.theme_manager import (
    SPATIAL_ANIMATION,
    SPATIAL_BLUR,
    SPATIAL_SCRIM_BLUR,
    theme_manager,
)
from database.database import init_db
from database.models import Transaction
from screens.analytics.analytics_screen import AnalyticsView
from screens.assistant.assistant_screen import AssistantView
from screens.dashboard.dashboard_screen import DashboardView
from screens.onboarding.welcome_screen import WelcomeView
from screens.personalization.personalization_screen import PersonalizationView
from screens.transactions.add_edit_transaction_screen import AddEditTransactionView
from screens.transactions.transactions_screen import TransactionsView
from services.clock_service import clock_service
from services.profile_service import ProfileService

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


def main(page: ft.Page) -> None:
    """Flet web application bootstrap with Spatial UI and full-website orientation."""
    # 1. Initialize SQLite Database & Tables
    init_db()

    # 2. Page Settings
    page.title = "LEAKSEE — Spatial Financial AI"
    page.padding = 0
    page.spacing = 0

    # 3. Theme Initialization
    theme_manager.set_page(page)
    theme_manager.load_saved_preference(page)
    active_colors = theme_manager.get_colors()
    page.bgcolor = active_colors["background"]
    page.theme_mode = ft.ThemeMode.DARK if theme_manager.is_dark() else ft.ThemeMode.LIGHT

    profile_service = ProfileService()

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

    # 5. Navigation State & Helpers (forward-declared callbacks)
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

        # Mobile bottom dock
        stitch_dock.bgcolor = c["glass_rail"]
        stitch_dock.border = ft.Border.only(top=ft.BorderSide(1, c["glass_border"]))
        for idx, (icon_ctrl, dot_ctrl) in enumerate(dock_slot_controls):
            if icon_ctrl is not None and dot_ctrl is not None:
                is_active = idx == cur
                icon_ctrl.color = active_col if is_active else inactive_col
                dot_ctrl.bgcolor = active_col if is_active else "transparent"
        try:
            stitch_dock.update()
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
        dock_slot_controls.append((icon_ctrl, dot_ctrl))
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

    dock_slot_controls.append((None, None))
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
        tooltip="Leaksee AI Concierge",
        on_click=lambda e: _switch_tab(2),
        content=ft.Icon(ft.Icons.AUTO_AWESOME, color="#FFFFFF", size=24),
    )

    slot_3 = _build_dock_slot(3, ft.Icons.BAR_CHART_ROUNDED, "Insights")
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
            _build_sidebar_nav_item(2, ft.Icons.AUTO_AWESOME, "AI Concierge"),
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

    # 7. Universal Single Status Bar (Date + Live Time + Live Chip + Smooth Liquid Theme Toggle)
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
                liquid_toggle,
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

    # 8. Full-Website Workspace Container & Spatial Background Stack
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
    stale_tabs: set[int] = set()

    def _rebuild_tab(index: int) -> ft.Control:
        nonlocal dashboard_control, transactions_control, analytics_control, assistant_control, personalization_control
        stale_tabs.discard(index)
        if index == 0:
            dashboard_control = dashboard_view.build()
            return dashboard_control
        if index == 1:
            transactions_control = transactions_view.build()
            return transactions_control
        if index == 2:
            assistant_control = assistant_view.build()
            return assistant_control
        if index == 3:
            analytics_control = analytics_view.build()
            return analytics_control
        personalization_control = personalization_view.build()
        return personalization_control

    def _get_tab_control(index: int) -> ft.Control:
        if index == 0:
            return dashboard_control
        if index == 1:
            return transactions_control
        if index == 2:
            return assistant_control
        if index == 3:
            return analytics_control
        return personalization_control

    def _refresh_tab(index: int) -> None:
        if index == 0:
            dashboard_view.refresh()
        elif index == 1:
            transactions_view.refresh()
        elif index == 2:
            assistant_view.refresh()
        elif index == 3:
            analytics_view.refresh()
        elif index == 4:
            personalization_view.refresh()

    def _switch_tab(index: int) -> None:
        current_tab[0] = index
        current_nav_state["view"] = "tab"
        current_nav_state["txn"] = None
        _update_nav_ui()
        theme_tag = "d" if theme_manager.is_dark() else "l"
        if index in stale_tabs:
            ctrl = _rebuild_tab(index)
            if index in (0, 1, 2, 4):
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

    def _on_logout() -> None:
        """Reset session to welcome screen."""
        page.clean()
        welcome_view = WelcomeView(on_complete=_start_main_app)
        welcome_view.set_page(page)
        welcome_view_ref[0] = welcome_view
        _set_content(welcome_view.build(), "welcome")
        app_container.content = content_area
        _apply_shell_frame(theme_manager.get_colors())
        page.add(shell_wrapper)
        page.update()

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

    analytics_view = AnalyticsView(switch_to_tab=_switch_tab)
    analytics_view.set_page(page)

    assistant_view = AssistantView(switch_to_tab=_switch_tab)
    assistant_view.set_page(page)

    personalization_view = PersonalizationView(
        switch_to_tab=_switch_tab,
        on_logout=_on_logout,
    )
    personalization_view.set_page(page)

    dashboard_control = dashboard_view.build()
    transactions_control = transactions_view.build()
    add_edit_control = add_edit_view.build()
    analytics_control = analytics_view.build()
    assistant_control = assistant_view.build()
    personalization_control = personalization_view.build()

    # 11. Smooth Liquid Theme Switching Listener
    def _on_app_theme_changed(is_dark: bool):
        c = theme_manager.get_colors()
        page.theme_mode = ft.ThemeMode.DARK if is_dark else ft.ThemeMode.LIGHT
        page.bgcolor = c["background"]
        _apply_shell_frame(c)
        universal_status_bar.bgcolor = c["glass_card"]
        universal_status_bar.border = ft.Border.only(bottom=ft.BorderSide(1, c["glass_border_subtle"]))
        status_day_date_text.color = c["on_surface_variant"]
        status_time_text.color = c["primary"]
        sidebar_brand_text_col.controls[0].color = c["on_surface"]
        sidebar_brand_text_col.controls[1].color = c["primary"]
        liquid_toggle.sync(is_dark)
        _update_nav_ui()

        stale_tabs.update({0, 1, 2, 3, 4})
        theme_tag = "d" if is_dark else "l"

        if not profile_service.has_profile() and welcome_view_ref[0]:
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
            if idx in (0, 1, 2, 4):
                _refresh_tab(idx)
            _set_content(active_ctrl, f"tab_{idx}_{theme_tag}")

    theme_manager.register_listener(_on_app_theme_changed)

    # 12. App Router: Onboarding vs Main Application
    def _start_main_app() -> None:
        page.clean()
        theme_tag = "d" if theme_manager.is_dark() else "l"
        _set_content(dashboard_control, f"tab_0_{theme_tag}")
        dashboard_view.refresh()
        app_container.content = app_layout
        _apply_shell_frame(theme_manager.get_colors())
        _update_nav_ui()
        page.add(shell_wrapper)
        page.update()

    if not profile_service.has_profile():
        welcome_view = WelcomeView(on_complete=_start_main_app)
        welcome_view.set_page(page)
        welcome_view_ref[0] = welcome_view
        _set_content(welcome_view.build(), "welcome_init")
        app_container.content = content_area
        _apply_shell_frame(theme_manager.get_colors())
        page.add(shell_wrapper)
        page.update()
    else:
        _start_main_app()


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 8550))
    headless = "--headless" in sys.argv or "--server" in sys.argv or os.environ.get("LEAKSEE_HEADLESS") == "1"
    if headless:
        os.environ["FLET_FORCE_WEB_SERVER"] = "1"
    print(f"🚀 Launching LEAKSEE Spatial Web App at http://{host}:{port}")
    ft.run(main, view=ft.AppView.WEB_BROWSER, host=host, port=port, assets_dir="assets")
