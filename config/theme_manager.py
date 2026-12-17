"""
Leaksee — Central Spatial UI Theme & Liquid Dark Mode Manager.

Handles dynamic Light / Dark / System theme switching, state persistence,
spatial glassmorphism palette token resolution, and reactive listener callbacks.
"""

from __future__ import annotations

import logging
from typing import Callable, List, Optional

import flet as ft

from config.settings import (
    COLOR_BACKGROUND,
    COLOR_CORAL_ACCENT,
    COLOR_EMERALD_ACCENT,
    COLOR_ERROR,
    COLOR_ON_PRIMARY,
    COLOR_ON_SECONDARY,
    COLOR_ON_SURFACE,
    COLOR_ON_SURFACE_VARIANT,
    COLOR_OUTLINE,
    COLOR_OUTLINE_VARIANT,
    COLOR_PRIMARY,
    COLOR_PRIMARY_CONTAINER,
    COLOR_PRIMARY_FIXED,
    COLOR_SECONDARY,
    COLOR_SECONDARY_CONTAINER,
    COLOR_SECONDARY_FIXED,
    COLOR_SURFACE_CARD,
    COLOR_SURFACE_CONTAINER,
    COLOR_SURFACE_LOW,
    COLOR_TERTIARY_CONTAINER,
)

logger = logging.getLogger(__name__)

# Spatial Dark Mode Palette Tokens (high-contrast legible obsidian glass)
COLOR_BACKGROUND_DARK = "#090E1A"
COLOR_SURFACE_CARD_DARK = "#11192C"
COLOR_SURFACE_LOW_DARK = "#0D1424"
COLOR_SURFACE_CONTAINER_DARK = "#1B253E"
COLOR_SURFACE_HIGH_DARK = "#243152"
COLOR_ON_SURFACE_DARK = "#F8FAFC"
COLOR_ON_SURFACE_VARIANT_DARK = "#CBD5E1"
COLOR_OUTLINE_DARK = "#94A3B8"
COLOR_OUTLINE_VARIANT_DARK = "#334155"
COLOR_PRIMARY_DARK = "#93B4FF"
COLOR_PRIMARY_CONTAINER_DARK = "#6384FF"
COLOR_SECONDARY_DARK = "#4EDEA3"
COLOR_SECONDARY_CONTAINER_DARK = "#00A572"
COLOR_TERTIARY_DARK = "#FDA4AF"
COLOR_TERTIARY_CONTAINER_DARK = "#F43F5E"

# Shared Spatial UI Motion & Blur Constants
SPATIAL_BLUR = ft.Blur(22, 22)
SPATIAL_SCRIM_BLUR = ft.Blur(10, 10)
SPATIAL_ANIMATION = ft.Animation(420, ft.AnimationCurve.EASE_IN_OUT_CUBIC)


class ThemeMode:
    LIGHT = "LIGHT"
    DARK = "DARK"
    SYSTEM = "SYSTEM"


class ThemeManager:
    """Session-aware Theme Manager for reactive liquid dark mode toggling."""

    def __init__(self) -> None:
        self._mode: str = ThemeMode.DARK  # Default to Spatial Dark mode
        self._listeners: List[Callable] = []
        self._page: Optional[ft.Page] = None

    def _resolve_page(self, page: Optional[ft.Page] = None) -> Optional[ft.Page]:
        if page is not None:
            return page
        try:
            ctx_page = ft.context.page
            if ctx_page is not None:
                return ctx_page
        except Exception:
            pass
        return self._page

    def set_page(self, page: ft.Page) -> None:
        from utils.session_context import is_multi_user_mode
        if not is_multi_user_mode():
            self._page = page

    def register_listener(self, listener: Callable, page: Optional[ft.Page] = None) -> None:
        """Register callback to be invoked when theme changes."""
        from utils.session_context import is_multi_user_mode
        p = self._resolve_page(page)
        if is_multi_user_mode() and p is not None:
            data = p.data if isinstance(getattr(p, "data", None), dict) else {}
            p.data = data
            listeners = data.setdefault("_leaksee_theme_listeners", [])
            if listener not in listeners:
                listeners.append(listener)
            return
        if listener not in self._listeners:
            self._listeners.append(listener)

    add_listener = register_listener

    def unregister_listener(self, listener: Callable, page: Optional[ft.Page] = None) -> None:
        from utils.session_context import is_multi_user_mode
        p = self._resolve_page(page)
        if is_multi_user_mode() and p is not None and isinstance(getattr(p, "data", None), dict):
            listeners = p.data.get("_leaksee_theme_listeners")
            if isinstance(listeners, list) and listener in listeners:
                listeners.remove(listener)
            return
        if listener in self._listeners:
            self._listeners.remove(listener)

    remove_listener = unregister_listener

    @property
    def mode(self) -> str:
        p = self._resolve_page()
        if p is not None and isinstance(getattr(p, "data", None), dict):
            page_mode = p.data.get("_leaksee_theme_mode")
            if isinstance(page_mode, str) and page_mode:
                return page_mode
        return self._mode

    def is_dark(self, page: Optional[ft.Page] = None) -> bool:
        p = self._resolve_page(page)
        active_mode = self.mode if p is None else (
            p.data.get("_leaksee_theme_mode", self._mode)
            if isinstance(getattr(p, "data", None), dict)
            else self._mode
        )
        if active_mode == "DARK":
            return True
        elif active_mode == "SYSTEM" and p:
            return p.platform_brightness == ft.Brightness.DARK
        return False

    def toggle(self, page: Optional[ft.Page] = None) -> None:
        """Toggle between LIGHT and DARK mode."""
        p = self._resolve_page(page)
        new_mode = "LIGHT" if self.is_dark(p) else "DARK"
        self.set_theme(new_mode, p)

    def load_saved_preference(self, page: Optional[ft.Page] = None) -> None:
        """Load stored theme preference from database for the active session user."""
        p = self._resolve_page(page)
        try:
            from utils.session_context import resolve_active_user_id
            from database.database import get_session
            uid = resolve_active_user_id(page=p)
            if uid is not None:
                with get_session() as session:
                    from database.models import UserPreference
                    pref = session.query(UserPreference).filter(
                        UserPreference.user_id == int(uid),
                        UserPreference.key == "theme_mode",
                    ).first()
                    if pref and pref.value:
                        self.set_theme(pref.value, p, persist=False)
                        return
        except Exception as ex:
            logger.debug("Could not load theme preference: %s", ex)
        if p:
            self.set_theme(self._mode, p, persist=False)

    def set_theme(self, mode: str, page: Optional[ft.Page] = None, *, persist: bool = True) -> None:
        """Set theme mode: LIGHT, DARK, or SYSTEM."""
        from utils.session_context import is_multi_user_mode, resolve_active_user_id
        normalized = mode.upper()
        p = self._resolve_page(page)

        if p is not None:
            data = p.data if isinstance(getattr(p, "data", None), dict) else {}
            p.data = data
            data["_leaksee_theme_mode"] = normalized
        if not is_multi_user_mode():
            self._mode = normalized
            if p is not None:
                self._page = p
        elif p is None:
            self._mode = normalized

        is_dark_now = self.is_dark(p)

        if p:
            if normalized == "DARK":
                p.theme_mode = ft.ThemeMode.DARK
                p.bgcolor = COLOR_BACKGROUND_DARK
            elif normalized == "LIGHT":
                p.theme_mode = ft.ThemeMode.LIGHT
                p.bgcolor = COLOR_BACKGROUND
            else:
                p.theme_mode = ft.ThemeMode.SYSTEM
                p.bgcolor = COLOR_BACKGROUND_DARK if is_dark_now else COLOR_BACKGROUND

        # Persist theme preference in UserPreferences for active user only
        if persist:
            try:
                from database.database import get_session
                uid = resolve_active_user_id(page=p)
                if uid is not None:
                    with get_session() as session:
                        from database.models import UserPreference
                        pref = session.query(UserPreference).filter(
                            UserPreference.user_id == int(uid),
                            UserPreference.key == "theme_mode",
                        ).first()
                        if pref:
                            pref.value = normalized
                        else:
                            pref = UserPreference(user_id=int(uid), key="theme_mode", value=normalized)
                            session.add(pref)
                        session.commit()
            except Exception as ex:
                logger.debug("Could not persist theme preference: %s", ex)

        # Notify active listeners (page-scoped in multi-user mode)
        if is_multi_user_mode() and p is not None and isinstance(getattr(p, "data", None), dict):
            listeners = list(p.data.get("_leaksee_theme_listeners", []))
        else:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                try:
                    listener(is_dark_now)
                except TypeError:
                    listener()
            except Exception as ex:
                logger.debug("Listener theme update error: %s", ex)

        if p:
            try:
                p.update()
            except Exception:
                pass

    def get_colors(self) -> dict:
        """Return active Spatial UI theme palette dictionary using unambiguous Flet opacity strings."""
        dark = self.is_dark()
        return {
            "is_dark": dark,
            "background": COLOR_BACKGROUND_DARK if dark else COLOR_BACKGROUND,
            "surface_card": COLOR_SURFACE_CARD_DARK if dark else COLOR_SURFACE_CARD,
            "surface_low": COLOR_SURFACE_LOW_DARK if dark else COLOR_SURFACE_LOW,
            "surface_container": COLOR_SURFACE_CONTAINER_DARK if dark else COLOR_SURFACE_CONTAINER,
            "on_surface": COLOR_ON_SURFACE_DARK if dark else COLOR_ON_SURFACE,
            "on_surface_variant": COLOR_ON_SURFACE_VARIANT_DARK if dark else COLOR_ON_SURFACE_VARIANT,
            "outline": COLOR_OUTLINE_DARK if dark else COLOR_OUTLINE,
            "outline_variant": COLOR_OUTLINE_VARIANT_DARK if dark else COLOR_OUTLINE_VARIANT,
            "primary": COLOR_PRIMARY_DARK if dark else COLOR_PRIMARY,
            "primary_container": COLOR_PRIMARY_CONTAINER_DARK if dark else COLOR_PRIMARY_CONTAINER,
            "secondary": COLOR_SECONDARY_DARK if dark else COLOR_SECONDARY,
            "tertiary": COLOR_TERTIARY_DARK if dark else COLOR_TERTIARY_CONTAINER,
            "tertiary_container": COLOR_TERTIARY_CONTAINER_DARK if dark else COLOR_TERTIARY_CONTAINER,
            # Spatial Glassmorphism Tokens (using ft.Colors.with_opacity so alpha is never misparsed)
            "glass_shell": (
                ft.Colors.with_opacity(0.62, "#090E1A")
                if dark
                else ft.Colors.with_opacity(0.42, "#EEF4FF")
            ),
            "glass_rail": (
                ft.Colors.with_opacity(0.76, "#0F172A")
                if dark
                else ft.Colors.with_opacity(0.74, "#FFFFFF")
            ),
            "glass_card": (
                ft.Colors.with_opacity(0.78, "#111A2E")
                if dark
                else ft.Colors.with_opacity(0.74, "#FFFFFF")
            ),
            "glass_card_elevated": (
                ft.Colors.with_opacity(0.88, "#17223B")
                if dark
                else ft.Colors.with_opacity(0.88, "#FFFFFF")
            ),
            "glass_pill": (
                ft.Colors.with_opacity(0.66, "#1E2942")
                if dark
                else ft.Colors.with_opacity(0.64, "#EDF2FF")
            ),
            "glass_border": (
                ft.Colors.with_opacity(0.16, "#FFFFFF")
                if dark
                else ft.Colors.with_opacity(0.78, "#FFFFFF")
            ),
            "glass_border_subtle": (
                ft.Colors.with_opacity(0.12, "#CBD5E1")
                if dark
                else ft.Colors.with_opacity(0.22, "#64748B")
            ),
            "glass_border_active": (
                ft.Colors.with_opacity(0.45, "#93B4FF")
                if dark
                else ft.Colors.with_opacity(0.42, "#2A5BFF")
            ),
            "scrim_colors": (
                [
                    ft.Colors.with_opacity(0.74, "#060A13"),
                    ft.Colors.with_opacity(0.62, "#0D1528"),
                    ft.Colors.with_opacity(0.78, "#060A13"),
                ]
                if dark
                else [
                    ft.Colors.with_opacity(0.56, "#F1F5FF"),
                    ft.Colors.with_opacity(0.44, "#E2ECFF"),
                    ft.Colors.with_opacity(0.60, "#F8FAFF"),
                ]
            ),
            "spatial_shadow": (
                ft.Colors.with_opacity(0.38, "#000000")
                if dark
                else ft.Colors.with_opacity(0.10, "#0F172A")
            ),
            "spatial_glow": (
                ft.Colors.with_opacity(0.24, "#6384FF")
                if dark
                else ft.Colors.with_opacity(0.16, "#2A5BFF")
            ),
        }


# Global singleton instance
theme_manager = ThemeManager()
