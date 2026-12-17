"""
Leaksee — Smooth Liquid Dark Mode Toggle Component.

Provides an animated spatial-glass pill toggle with a gliding luminous orb
that smoothly transitions between Light and Dark Spatial UI modes.
"""

from __future__ import annotations

from typing import Optional

import flet as ft

from config.theme_manager import SPATIAL_ANIMATION, theme_manager


class LiquidThemeToggle(ft.Container):
    """Animated liquid pill toggle for smooth Light/Dark Spatial mode switching."""

    def __init__(self, page: Optional[ft.Page] = None, compact: bool = False) -> None:
        self._page_ref = page
        self._compact = compact
        w = 60 if compact else 68
        h = 30 if compact else 34
        orb_size = 22 if compact else 26
        self._light_left = 4
        self._dark_left = w - orb_size - 4

        is_dark = theme_manager.is_dark(self._page_ref)

        self._sun_hint = ft.Icon(
            ft.Icons.LIGHT_MODE,
            size=13 if compact else 14,
            color="#94A3B8" if is_dark else "#F59E0B",
        )
        self._moon_hint = ft.Icon(
            ft.Icons.DARK_MODE,
            size=13 if compact else 14,
            color="#93B4FF" if is_dark else "#64748B",
        )
        self._orb_icon = ft.Icon(
            ft.Icons.DARK_MODE if is_dark else ft.Icons.LIGHT_MODE,
            size=13 if compact else 15,
            color="#FFFFFF",
        )
        self._orb = ft.Container(
            width=orb_size,
            height=orb_size,
            border_radius=orb_size / 2,
            top=(h - orb_size) / 2,
            left=self._dark_left if is_dark else self._light_left,
            alignment=ft.Alignment.CENTER,
            gradient=self._orb_gradient(is_dark),
            shadow=self._orb_shadow(is_dark),
            animate_position=ft.Animation(420, ft.AnimationCurve.EASE_OUT_BACK),
            animate=SPATIAL_ANIMATION,
            content=self._orb_icon,
        )

        track_row = ft.Container(
            width=w,
            height=h,
            padding=ft.Padding.symmetric(horizontal=7),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[self._sun_hint, self._moon_hint],
            ),
        )

        super().__init__(
            width=w,
            height=h,
            border_radius=h / 2,
            bgcolor=self._track_bg(is_dark),
            border=ft.Border.all(1, self._track_border(is_dark)),
            blur=ft.Blur(14, 14),
            ink=True,
            tooltip="Switch Light / Dark Spatial Mode",
            animate=SPATIAL_ANIMATION,
            on_click=self._on_toggle,
            content=ft.Stack(
                width=w,
                height=h,
                controls=[track_row, self._orb],
            ),
        )

    @staticmethod
    def _track_bg(is_dark: bool) -> str:
        return (
            ft.Colors.with_opacity(0.78, "#1E293B")
            if is_dark
            else ft.Colors.with_opacity(0.78, "#FFFFFF")
        )

    @staticmethod
    def _track_border(is_dark: bool) -> str:
        return (
            ft.Colors.with_opacity(0.30, "#93B4FF")
            if is_dark
            else ft.Colors.with_opacity(0.35, "#94A3B8")
        )

    @staticmethod
    def _orb_gradient(is_dark: bool) -> ft.LinearGradient:
        if is_dark:
            return ft.LinearGradient(
                begin=ft.Alignment.TOP_LEFT,
                end=ft.Alignment.BOTTOM_RIGHT,
                colors=["#6366F1", "#8B5CF6"],
            )
        return ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
            colors=["#F59E0B", "#EA580C"],
        )

    @staticmethod
    def _orb_shadow(is_dark: bool) -> ft.BoxShadow:
        return ft.BoxShadow(
            spread_radius=1,
            blur_radius=12,
            color=(
                ft.Colors.with_opacity(0.5, "#6366F1")
                if is_dark
                else ft.Colors.with_opacity(0.4, "#F59E0B")
            ),
            offset=ft.Offset(0, 2),
        )

    def set_page(self, page: ft.Page) -> None:
        self._page_ref = page

    def sync(self, is_dark: Optional[bool] = None) -> None:
        """Animate the liquid toggle orb and track to match the current theme."""
        dark = theme_manager.is_dark(self._page_ref) if is_dark is None else is_dark
        self.bgcolor = self._track_bg(dark)
        self.border = ft.Border.all(1, self._track_border(dark))
        self._orb.left = self._dark_left if dark else self._light_left
        self._orb.gradient = self._orb_gradient(dark)
        self._orb.shadow = self._orb_shadow(dark)
        self._orb_icon.name = ft.Icons.DARK_MODE if dark else ft.Icons.LIGHT_MODE
        self._sun_hint.color = "#94A3B8" if dark else "#F59E0B"
        self._moon_hint.color = "#93B4FF" if dark else "#64748B"
        try:
            self.update()
        except Exception:
            pass

    def _on_toggle(self, e) -> None:
        theme_manager.toggle(self._page_ref)
