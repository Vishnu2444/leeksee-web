"""
Tests for Leaksee Spatial Web Application entry point, background photo,
liquid dark mode toggle, and full-website responsive orientation.
"""

from __future__ import annotations

import flet as ft
from components.liquid_theme_toggle import LiquidThemeToggle
from config.theme_manager import ThemeMode, theme_manager
from main import main


class _MockWebPage:
    def __init__(self, width: float) -> None:
        self.width = width
        self.height = 900
        self.title = ""
        self.padding = 0
        self.spacing = 0
        self.bgcolor = None
        self.theme_mode = ft.ThemeMode.DARK
        self.platform_brightness = ft.Brightness.DARK
        self.controls: list[ft.Control] = []
        self.overlay: list[ft.Control] = []
        self.services: list[ft.Control] = []
        self.snack_bar = None
        self.on_resize = None

    def clean(self) -> None:
        self.controls.clear()

    def add(self, *controls: ft.Control) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        pass


def test_spatial_web_shell_and_full_website_orientation():
    page = _MockWebPage(width=1440)
    main(page)

    assert page.title == "LEAKSEE — Spatial Financial AI"
    assert len(page.controls) == 1

    shell_wrapper = page.controls[0]
    stack = shell_wrapper.content
    assert isinstance(stack, ft.Stack)

    # Layer 0: Full-bleed background photo
    bg_photo = stack.controls[0]
    assert bg_photo.image is not None
    assert bg_photo.image.src == "bg_spatial.jpg"

    # Layer 1: Frosted spatial scrim
    scrim = stack.controls[1]
    assert scrim.blur is not None
    assert scrim.gradient is not None

    # Layer 2: SafeArea -> workspace Row (sidebar + full-width main workspace)
    safe_area = stack.controls[2]
    workspace_row = safe_area.content
    sidebar_panel = workspace_row.controls[0]
    app_container = workspace_row.controls[1]

    # Layer 3: Radial dark mode transition wave overlay
    radial_wave = stack.controls[3]
    assert radial_wave.ignore_interactions is True

    # Full-website orientation on desktop: fluid expand=True workspace, visible sidebar, hidden mobile dock
    assert app_container.expand is True
    assert app_container.width is None
    assert sidebar_panel.visible is True
    assert sidebar_panel.width == 236

    # Top-right universal bar contains the floating AI bubble and Liquid Theme Toggle
    app_layout = app_container.content
    status_bar = app_layout.controls[0]
    right_cluster = status_bar.content.controls[1]
    assert len(right_cluster.controls) == 2  # AI bubble + LiquidThemeToggle

    # Center dock slot is Subscriptions
    stitch_dock = app_layout.controls[2]
    center_fab = stitch_dock.content.controls[2]
    assert "Subscriptions" in (center_fab.tooltip or "")

    # Resizing to mobile browser viewport hides sidebar and enables mobile bottom dock
    page.width = 390
    page.on_resize(None)
    assert sidebar_panel.visible is False
    assert app_container.border_radius == 0


def test_liquid_theme_toggle_smooth_sync():
    page = _MockWebPage(width=1280)
    theme_manager.set_theme(ThemeMode.DARK, page)
    toggle = LiquidThemeToggle(page=page)

    assert toggle._orb.left == toggle._dark_left
    toggle._on_toggle(None)
    toggle.sync()
    assert not theme_manager.is_dark()
    assert toggle._orb.left == toggle._light_left

    toggle._on_toggle(None)
    toggle.sync()
    assert theme_manager.is_dark()
    assert toggle._orb.left == toggle._dark_left
