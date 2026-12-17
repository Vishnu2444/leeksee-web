"""
Leaksee — Welcome Onboarding Screen (Flet).

Matches "LEAKSEE · STEP 1 OF 2":
- Step tracker pill & 50% progress bar
- Title: "Welcome to LEAKSEE 👋"
- Full Name with verified badge
- Profession selector chips (Software Engineer, Freelancer, Business Owner, etc.)
- 2-Column Age & Monthly Income
- City / Location
- Currency selector chips (₹ INR, $ USD, € EUR, £ GBP)
- 256-bit AES protection security badge
- "Continue to Dashboard" primary action
"""

from __future__ import annotations

import logging
from typing import Callable, Optional
from urllib.parse import quote

import flet as ft

from config.settings import (
    COLOR_BACKGROUND,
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
    COLOR_PRIMARY_FIXED,
    COLOR_SECONDARY,
    COLOR_SURFACE_CARD,
    COLOR_SURFACE_CONTAINER,
    COLOR_SURFACE_LOW,
    CURRENCY_SYMBOLS,
    DEFAULT_CURRENCY,
    PROFESSIONS,
)
from config.theme_manager import SPATIAL_ANIMATION, SPATIAL_BLUR, theme_manager
from services.cloud_service import CloudService, resolve_app_origin
from services.profile_service import ProfileService
from utils.security import bot_protection, redact_secrets
from utils.session_context import bind_page_user, resolve_active_user_id

logger = logging.getLogger(__name__)


class WelcomeView:
    """Two-step onboarding (Step 1: Profile, Step 2: Sign In / Register)."""

    def __init__(self, on_complete: Callable[[], None]) -> None:
        self._profile_service = ProfileService()
        self._cloud_service = CloudService()
        self._on_complete = on_complete
        self._page: Optional[ft.Page] = None
        self._step: int = 1
        self._created_user_id: Optional[int] = None

        # Form values
        self._selected_profession = None
        self._selected_currency = "INR"

        # Theme toggle icon
        self._theme_icon = ft.IconButton(
            icon=ft.Icons.LIGHT_MODE if theme_manager.is_dark() else ft.Icons.DARK_MODE,
            icon_color=COLOR_ON_SURFACE,
            icon_size=20,
            tooltip="Toggle Dark Mode",
            on_click=lambda e: theme_manager.toggle(self._page),
        )
        theme_manager.register_listener(self._on_theme_changed)

        # Controls
        self._name_field = ft.TextField(
            value="",
            hint_text="Enter your full name",
            border_color=COLOR_OUTLINE_VARIANT,
            focused_border_color=COLOR_PRIMARY,
            border_radius=16,
            bgcolor=COLOR_SURFACE_CARD,
            text_style=ft.TextStyle(color=COLOR_ON_SURFACE, size=15, weight=ft.FontWeight.W_500),
        )

        self._age_field = ft.TextField(
            value="",
            hint_text="e.g. 26",
            border_color=COLOR_OUTLINE_VARIANT,
            focused_border_color=COLOR_PRIMARY,
            border_radius=16,
            bgcolor=COLOR_SURFACE_CARD,
            text_style=ft.TextStyle(color=COLOR_ON_SURFACE, size=14),
            suffix_icon=ft.Icons.CALENDAR_MONTH,
        )

        self._income_field = ft.TextField(
            value="",
            hint_text="₹ Amount",
            border_color=COLOR_OUTLINE_VARIANT,
            focused_border_color=COLOR_PRIMARY,
            border_radius=16,
            bgcolor=COLOR_SURFACE_CARD,
            text_style=ft.TextStyle(color=COLOR_ON_SURFACE, size=14),
            suffix_icon=ft.Icons.TRENDING_UP,
        )

        self._city_field = ft.TextField(
            value="",
            hint_text="City, Country",
            border_color=COLOR_OUTLINE_VARIANT,
            focused_border_color=COLOR_PRIMARY,
            border_radius=16,
            bgcolor=COLOR_SURFACE_CARD,
            text_style=ft.TextStyle(color=COLOR_ON_SURFACE, size=14),
            prefix_icon=ft.Icons.LOCATION_ON,
            suffix_icon=ft.Icons.MY_LOCATION,
        )

        self._error_text = ft.Text("", color=COLOR_ERROR, size=12, visible=False)
        self._prof_chips_row = ft.Row(wrap=True, spacing=8, run_spacing=8)
        self._curr_chips_row = ft.Row(spacing=8)

        self._custom_prof_field = ft.TextField(
            value="",
            hint_text="e.g. Graphic Designer, Teacher, Architect...",
            border_color=COLOR_OUTLINE_VARIANT,
            focused_border_color=COLOR_PRIMARY,
            border_radius=16,
            bgcolor=COLOR_SURFACE_CARD,
            text_style=ft.TextStyle(color=COLOR_ON_SURFACE, size=14),
            prefix_icon=ft.Icons.WORK_OUTLINE,
        )
        self._custom_prof_container = ft.Column(
            spacing=6,
            visible=False,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Text("Specify Your Profession *", size=13, weight=ft.FontWeight.W_600, color=COLOR_ON_SURFACE),
                        ft.Text("Custom", size=11, weight=ft.FontWeight.W_600, color=COLOR_PRIMARY),
                    ],
                ),
                self._custom_prof_field,
            ],
        )

    def set_page(self, page: ft.Page) -> None:
        self._page = page

    def _on_theme_changed(self, is_dark: bool) -> None:
        self._theme_icon.icon = ft.Icons.LIGHT_MODE if is_dark else ft.Icons.DARK_MODE
        self._theme_icon.icon_color = "#F8FAFC" if is_dark else COLOR_ON_SURFACE
        try:
            self._theme_icon.update()
        except Exception:
            pass

    def _select_profession(self, prof: str) -> None:
        self._selected_profession = prof
        self._build_prof_chips()
        if hasattr(self, "_custom_prof_container") and self._custom_prof_container:
            self._custom_prof_container.visible = (prof == "Others")
            try:
                self._custom_prof_container.update()
            except Exception:
                pass
        try:
            self._prof_chips_row.update()
        except Exception:
            pass

    def _build_prof_chips(self) -> None:
        self._prof_chips_row.controls.clear()
        is_dark = theme_manager.is_dark()
        card_bg = "#151D30" if is_dark else COLOR_SURFACE_CARD
        border_col = "#222E48" if is_dark else COLOR_OUTLINE_VARIANT
        text_col = "#FFFFFF" if is_dark else COLOR_ON_SURFACE
        primary_accent = "#8B5CF6" if is_dark else COLOR_PRIMARY

        options = [
            ("Software Engineer", ft.Icons.CODE),
            ("Freelancer", ft.Icons.LAPTOP_CHROMEBOOK),
            ("Business Owner", ft.Icons.STOREFRONT),
            ("Doctor", ft.Icons.MEDICAL_SERVICES),
            ("Student", ft.Icons.SCHOOL),
            ("Others", ft.Icons.MORE_HORIZ),
        ]
        for name, icon in options:
            is_sel = name == self._selected_profession
            self._prof_chips_row.controls.append(
                ft.Container(
                    bgcolor=primary_accent if is_sel else card_bg,
                    border=None if is_sel else ft.Border.all(1, border_col),
                    border_radius=20,
                    padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                    ink=True,
                    content=ft.Row(
                        spacing=6,
                        tight=True,
                        controls=[
                            ft.Icon(icon, size=16, color="#FFFFFF" if is_sel else text_col),
                            ft.Text(
                                name,
                                size=13,
                                weight=ft.FontWeight.W_600 if is_sel else ft.FontWeight.W_500,
                                color="#FFFFFF" if is_sel else text_col,
                            ),
                            *(
                                [ft.Icon(ft.Icons.CHECK, size=14, color="#FFFFFF")]
                                if is_sel
                                else []
                            ),
                        ],
                    ),
                    on_click=lambda e, n=name: self._select_profession(n),
                )
            )

    def _select_currency(self, curr: str) -> None:
        self._selected_currency = curr
        self._build_curr_chips()
        try:
            self._curr_chips_row.update()
        except Exception:
            pass

    def _build_curr_chips(self) -> None:
        self._curr_chips_row.controls.clear()
        is_dark = theme_manager.is_dark()
        card_bg = "#151D30" if is_dark else COLOR_SURFACE_CARD
        border_col = "#222E48" if is_dark else COLOR_OUTLINE_VARIANT
        text_col = "#FFFFFF" if is_dark else COLOR_ON_SURFACE
        primary_accent = "#8B5CF6" if is_dark else COLOR_PRIMARY

        currencies = [("INR", "₹"), ("USD", "$"), ("EUR", "€"), ("GBP", "£")]
        for code, sym in currencies:
            is_sel = code == self._selected_currency
            self._curr_chips_row.controls.append(
                ft.Container(
                    expand=True,
                    bgcolor=primary_accent if is_sel else card_bg,
                    border=None if is_sel else ft.Border.all(1, border_col),
                    border_radius=14,
                    padding=ft.Padding.symmetric(vertical=10),
                    alignment=ft.Alignment.CENTER,
                    ink=True,
                    content=ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=4,
                        controls=[
                            ft.Text(
                                sym,
                                size=14,
                                weight=ft.FontWeight.W_800,
                                color="#FFFFFF" if is_sel else text_col,
                            ),
                            ft.Text(
                                code,
                                size=13,
                                weight=ft.FontWeight.W_600,
                                color="#FFFFFF" if is_sel else text_col,
                            ),
                            *(
                                [ft.Icon(ft.Icons.CHECK, size=14, color="#FFFFFF")]
                                if is_sel
                                else []
                            ),
                        ],
                    ),
                    on_click=lambda e, c=code: self._select_currency(c),
                )
            )

    def build(self) -> ft.Control:
        c = theme_manager.get_colors()
        text_col = c["on_surface"]
        sub_col = c["on_surface_variant"]
        input_bg = c["glass_pill"]
        border_col = c["glass_border"]

        for field in (self._name_field, self._age_field, self._income_field, self._city_field, self._custom_prof_field):
            field.bgcolor = input_bg
            field.border_color = border_col
            field.focused_border_color = c["primary"]
            field.text_style = ft.TextStyle(color=text_col, size=14, weight=ft.FontWeight.W_500)

        self._build_prof_chips()
        self._build_curr_chips()

        # Step Indicator Header
        step_label = "LEAKSEE · STEP 2 OF 2" if self._step == 2 else "LEAKSEE · STEP 1 OF 2"
        step_pill = ft.Container(
            bgcolor=c["glass_pill"],
            border=ft.Border.all(1, border_col),
            border_radius=20,
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            content=ft.Row(
                spacing=8,
                tight=True,
                controls=[
                    ft.Container(
                        width=8,
                        height=8,
                        border_radius=4,
                        bgcolor=COLOR_EMERALD_ACCENT if self._step == 2 else COLOR_PRIMARY_CONTAINER,
                    ),
                    ft.Text(
                        step_label,
                        size=11,
                        weight=ft.FontWeight.W_700,
                        color=c["primary"],
                    ),
                ],
            ),
        )

        header_row = ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                step_pill,
            ],
        )

        progress_track = ft.ProgressBar(
            value=1.0 if self._step == 2 else 0.5,
            color=COLOR_PRIMARY_CONTAINER,
            bgcolor=COLOR_SURFACE_CONTAINER,
            bar_height=5,
            border_radius=3,
        )

        # Title section
        title_section = ft.Column(
            spacing=6,
            controls=[
                ft.Row(
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Image(
                            src="icon.png",
                            width=30,
                            height=30,
                            fit="contain",
                        ),
                        ft.Text(
                            "Welcome to LEAKSEE",
                            size=22,
                            weight=ft.FontWeight.W_800,
                            color=text_col,
                        ),
                        ft.Text("👋", size=22),
                    ],
                ),
                ft.Text(
                    "Let's set up your personalized ledger and Leaksee AI smart predictions.",
                    size=14,
                    color=sub_col,
                ),
            ],
        )

        # 2-column Age & Income
        two_col_row = ft.Row(
            spacing=12,
            controls=[
                ft.Column(
                    expand=True,
                    spacing=6,
                    controls=[
                        ft.Text("Age (optional)", size=13, weight=ft.FontWeight.W_600, color=text_col),
                        self._age_field,
                    ],
                ),
                ft.Column(
                    expand=True,
                    spacing=6,
                    controls=[
                        ft.Text("Monthly Income (opt)", size=13, weight=ft.FontWeight.W_600, color=text_col),
                        self._income_field,
                    ],
                ),
            ],
        )

        # Security Note
        security_note = ft.Container(
            bgcolor=c["glass_pill"],
            border=ft.Border.all(1, border_col),
            border_radius=16,
            padding=ft.Padding.all(12),
            content=ft.Row(
                spacing=10,
                controls=[
                    ft.Icon(ft.Icons.LOCK, color=c["primary"], size=18),
                    ft.Text(
                        "Your financial data is encrypted with 256-bit AES protection and stored locally on your device.",
                        size=11,
                        color=sub_col,
                        expand=True,
                    ),
                ],
            ),
        )

        # Main Action Button (Welcome Dashboard -> dedicated Login Page)
        continue_btn = ft.ElevatedButton(
            content=ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=8,
                controls=[
                    ft.Text("Continue to Google Sign-In", size=15, weight=ft.FontWeight.W_700),
                    ft.Icon(ft.Icons.ARROW_FORWARD, size=18),
                ],
            ),
            bgcolor=COLOR_PRIMARY_CONTAINER,
            color=COLOR_ON_PRIMARY,
            height=50,
            border_radius=14,
            on_click=self._on_submit,
        )

        skip_btn = ft.TextButton(
            content=ft.Text("I'll configure this later", color=COLOR_OUTLINE, size=13),
            on_click=self._on_skip,
        )

        form_column = ft.Column(
            spacing=16,
            controls=[
                # Full Name
                ft.Column(
                    spacing=6,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text("Full Name *", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                ft.Text("Verified", size=11, weight=ft.FontWeight.W_700, color=c["primary"]),
                            ],
                        ),
                        self._name_field,
                    ],
                ),
                # Profession
                ft.Column(
                    spacing=6,
                    controls=[
                        ft.Text("Profession *", size=13, weight=ft.FontWeight.W_600, color=text_col),
                        self._prof_chips_row,
                        self._custom_prof_container,
                    ],
                ),
                # 2-col Age & Income
                two_col_row,
                # City
                ft.Column(
                    spacing=6,
                    controls=[
                        ft.Text("City / Location (optional)", size=13, weight=ft.FontWeight.W_600, color=text_col),
                        self._city_field,
                    ],
                ),
                # Currency
                ft.Column(
                    spacing=6,
                    controls=[
                        ft.Row(
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            controls=[
                                ft.Text("Primary Currency *", size=13, weight=ft.FontWeight.W_600, color=text_col),
                                ft.Text("₹ INR AUTO-DETECTED", size=10, weight=ft.FontWeight.W_700, color=c["primary"]),
                            ],
                        ),
                        self._curr_chips_row,
                        ft.Text(
                            "Default: Indian Rupee (₹). You can change this anytime later in Settings.",
                            size=11,
                            color=sub_col,
                        ),
                    ],
                ),
                security_note,
                self._error_text,
                continue_btn,
                ft.Row(alignment=ft.MainAxisAlignment.CENTER, controls=[skip_btn]),
                ft.Container(height=12),
            ],
        )

        if self._step == 2:
            card_controls = [
                header_row,
                progress_track,
                ft.Container(height=4),
                *self._build_step2_controls(c, text_col, sub_col, input_bg, border_col),
            ]
        else:
            card_controls = [
                header_row,
                progress_track,
                ft.Container(height=4),
                title_section,
                form_column,
            ]

        self._card_column = ft.Column(spacing=14, controls=card_controls)

        spatial_card = ft.Container(
            bgcolor=c["glass_card"],
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1, border_col),
            border_radius=28,
            padding=ft.Padding.all(24),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(
                spread_radius=0, blur_radius=28, color=c["spatial_shadow"], offset=ft.Offset(0, 10)
            ),
            content=self._card_column,
        )

        scroll_view = ft.ListView(
            expand=True,
            padding=ft.Padding.symmetric(horizontal=20, vertical=24),
            controls=[
                ft.ResponsiveRow(
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=[
                        ft.Container(col={"xs": 12, "md": 9, "lg": 7, "xl": 6}, content=spatial_card),
                    ],
                ),
            ],
        )

        self._main_container = ft.Container(
            expand=True,
            bgcolor="transparent",
            content=scroll_view,
        )
        return self._main_container

    def _build_step2_controls(
        self,
        c: dict,
        text_col: str,
        sub_col: str,
        input_bg: str,
        border_col: str,
    ) -> list[ft.Control]:
        """Build Step 2 of 2 UI: Account Sign In / Register (Email & Google OAuth PKCE)."""
        uid = self._created_user_id or resolve_active_user_id(page=self._page)
        sess = self._cloud_service.get_session_info(uid)
        supa_url, supa_key = self._cloud_service.get_supabase_config(uid)
        challenge_state = {"data": bot_protection.issue_challenge()}

        email_field = ft.TextField(
            label="Email Address",
            hint_text="you@example.com",
            value=sess.get("email") or "",
            bgcolor=input_bg,
            border_color=border_col,
            focused_border_color=c["primary"],
            border_radius=14,
            dense=True,
            text_style=ft.TextStyle(color=text_col, size=14),
        )
        pass_field = ft.TextField(
            label="Password",
            hint_text="Minimum 8 chars (letters & numbers)",
            password=True,
            can_reveal_password=True,
            bgcolor=input_bg,
            border_color=border_col,
            focused_border_color=c["primary"],
            border_radius=14,
            dense=True,
            text_style=ft.TextStyle(color=text_col, size=14),
        )
        bot_field = ft.TextField(
            label=challenge_state["data"]["prompt"],
            hint_text="Human check answer",
            bgcolor=input_bg,
            border_color=border_col,
            focused_border_color=c["primary"],
            border_radius=14,
            dense=True,
            text_style=ft.TextStyle(color=text_col, size=14),
        )
        url_field = ft.TextField(
            label="Supabase URL",
            value=supa_url,
            bgcolor=input_bg,
            border_color=border_col,
            border_radius=14,
            dense=True,
            text_style=ft.TextStyle(color=text_col, size=13),
        )
        key_field = ft.TextField(
            label="Supabase Public Anon Key",
            value=supa_key,
            password=True,
            can_reveal_password=False,
            bgcolor=input_bg,
            border_color=border_col,
            border_radius=14,
            dense=True,
            text_style=ft.TextStyle(color=text_col, size=13),
        )
        oauth_code_field = ft.TextField(
            label="OAuth Code (if redirected manually)",
            hint_text="Paste ?code=... or callback URL",
            bgcolor=input_bg,
            border_color=border_col,
            border_radius=14,
            dense=True,
            text_style=ft.TextStyle(color=text_col, size=13),
        )
        status_txt = ft.Text(
            f"Signed in as {sess['email']} ({sess['provider']})" if sess["signed_in"] else "Optional: Connect Cloud Sync or skip to continue offline.",
            size=12,
            weight=ft.FontWeight.W_600,
            color=COLOR_EMERALD_ACCENT if sess["signed_in"] else sub_col,
        )

        def _refresh_bot() -> None:
            challenge_state["data"] = bot_protection.issue_challenge()
            bot_field.label = challenge_state["data"]["prompt"]
            bot_field.value = ""

        def _apply_cfg() -> None:
            u = (url_field.value or "").strip()
            k = (key_field.value or "").strip()
            if u or k:
                self._cloud_service.save_supabase_config(uid, u, k)

        def _update_view() -> None:
            if self._page:
                try:
                    self._page.update()
                    return
                except Exception:
                    pass
            try:
                self._main_container.update()
            except Exception:
                pass

        def _signin_click(ev) -> None:
            try:
                _apply_cfg()
                res = self._cloud_service.sign_in_email(
                    uid,
                    email_field.value or "",
                    pass_field.value or "",
                    bot_token=challenge_state["data"]["token"],
                    bot_answer=bot_field.value or "",
                )
                if res.get("user_id"):
                    self._created_user_id = int(res["user_id"])
                    bind_page_user(
                        self._page,
                        int(res["user_id"]),
                        auth_uid=res.get("cloud_user_id"),
                        email=res.get("email"),
                    )
                status_txt.value = f"Signed in as {res['email']}!"
                status_txt.color = COLOR_EMERALD_ACCENT
                self._on_complete()
            except Exception as ex:
                _refresh_bot()
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                _update_view()

        def _register_click(ev) -> None:
            try:
                _apply_cfg()
                res = self._cloud_service.sign_up_email(
                    uid,
                    email_field.value or "",
                    pass_field.value or "",
                    bot_token=challenge_state["data"]["token"],
                    bot_answer=bot_field.value or "",
                )
                if res.get("signed_in"):
                    if res.get("user_id"):
                        self._created_user_id = int(res["user_id"])
                        bind_page_user(
                            self._page,
                            int(res["user_id"]),
                            auth_uid=res.get("cloud_user_id"),
                            email=res.get("email"),
                        )
                    self._on_complete()
                else:
                    _refresh_bot()
                    status_txt.value = res.get("message", "Confirmation required. Check your inbox.")
                    status_txt.color = c["primary"]
                    _update_view()
            except Exception as ex:
                _refresh_bot()
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                _update_view()

        def _google_click(ev) -> None:
            try:
                _apply_cfg()
                page_url = getattr(self._page, "url", None)
                prep = self._cloud_service.prepare_google_oauth_state(uid, page_url=page_url)
                origin = resolve_app_origin(page_url)
                start_url = f"{origin}/auth/google/start?sid={quote(prep['state_token'], safe='')}"
                if isinstance(self._page, ft.Page) and hasattr(self._page, "run_task"):
                    async def _launch_async():
                        try:
                            launcher = ft.UrlLauncher()
                            if hasattr(self._page, "services") and launcher not in self._page.services:
                                self._page.services.append(launcher)
                                self._page.update()
                            await launcher.launch_url(start_url, web_only_window_name="_self")
                        except Exception as lx:
                            logger.warning("Onboarding UrlLauncher failed: %s", redact_secrets(str(lx)))
                    self._page.run_task(_launch_async)
                status_txt.value = "Redirecting to Google Sign-In... Complete OAuth or paste ?code= below."
                status_txt.color = c["primary"]
                _update_view()
            except Exception as ex:
                cfg_column.visible = True
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                _update_view()

        def _verify_code_click(ev) -> None:
            try:
                _apply_cfg()
                res = self._cloud_service.exchange_oauth_code(uid, oauth_code_field.value or "")
                if res.get("user_id"):
                    self._created_user_id = int(res["user_id"])
                    bind_page_user(
                        self._page,
                        int(res["user_id"]),
                        auth_uid=res.get("cloud_user_id"),
                        email=res.get("email"),
                    )
                status_txt.value = f"Google connected: {res['email']}"
                status_txt.color = COLOR_EMERALD_ACCENT
                self._on_complete()
            except Exception as ex:
                status_txt.value = redact_secrets(str(ex))
                status_txt.color = COLOR_ERROR
                _update_view()

        def _back_click(ev) -> None:
            self._step = 1
            self._rebuild_card()

        cfg_column = ft.Column(
            spacing=8,
            visible=False,
            controls=[
                ft.Text("Cloud Endpoint Setup (Supabase Public Anon Key)", size=11, weight=ft.FontWeight.W_600, color=sub_col),
                url_field,
                key_field,
            ],
        )

        def _toggle_cfg(ev) -> None:
            cfg_column.visible = not cfg_column.visible
            _update_view()

        return [
            ft.Column(
                spacing=6,
                controls=[
                    ft.Text("Sign In or Register", size=22, weight=ft.FontWeight.W_800, color=text_col),
                    ft.Text(
                        "Connect Email or Google to sync backups and restore across sessions, or skip to stay 100% local.",
                        size=13,
                        color=sub_col,
                    ),
                ],
            ),
            status_txt,
            email_field,
            pass_field,
            bot_field,
            ft.Row(
                spacing=10,
                controls=[
                    ft.ElevatedButton(
                        "Sign In",
                        expand=True,
                        height=46,
                        bgcolor=COLOR_PRIMARY_CONTAINER,
                        color=COLOR_ON_PRIMARY,
                        on_click=_signin_click,
                    ),
                    ft.OutlinedButton(
                        "Register",
                        expand=True,
                        height=46,
                        on_click=_register_click,
                    ),
                ],
            ),
            ft.ElevatedButton(
                "Continue with Google (OAuth PKCE)",
                icon=ft.Icons.LOGIN,
                height=46,
                bgcolor=input_bg,
                color=text_col,
                on_click=_google_click,
            ),
            ft.Row(
                spacing=6,
                controls=[
                    ft.Container(expand=True, content=oauth_code_field),
                    ft.TextButton("Verify Code", on_click=_verify_code_click),
                ],
            ),
            ft.TextButton("Configure Supabase URL & Key", on_click=_toggle_cfg),
            cfg_column,
            ft.Divider(height=8),
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.TextButton("← Back", on_click=_back_click),
                    ft.ElevatedButton(
                        content=ft.Row(
                            spacing=6,
                            tight=True,
                            controls=[
                                ft.Text("Continue to Dashboard", size=14, weight=ft.FontWeight.W_700),
                                ft.Icon(ft.Icons.ARROW_FORWARD, size=16),
                            ],
                        ),
                        bgcolor=COLOR_EMERALD_ACCENT,
                        color="#FFFFFF",
                        height=44,
                        on_click=lambda ev: self._on_complete(),
                    ),
                ],
            ),
        ]

    def _rebuild_card(self) -> None:
        """Rebuild the welcome card when switching between Step 1 and Step 2."""
        old_container = getattr(self, "_main_container", None)
        rebuilt = self.build()
        if old_container is not None:
            old_container.content = rebuilt.content
            self._main_container = old_container
        if self._page:
            try:
                self._page.update()
                return
            except Exception:
                pass
        if old_container is not None:
            try:
                old_container.update()
            except Exception:
                pass

    def _validate_and_create_profile(self):
        """Validate Step 1 inputs and create (or update) the local User profile."""
        name = (self._name_field.value or "").strip()
        if not name:
            self._error_text.value = "Please enter your name to continue."
            self._error_text.visible = True
            try:
                self._error_text.update()
            except Exception:
                pass
            return None

        if not self._selected_profession:
            self._error_text.value = "Please select your profession."
            self._error_text.visible = True
            try:
                self._error_text.update()
            except Exception:
                pass
            return None

        prof = self._selected_profession
        custom_prof = None
        if prof in ("Others", "Other"):
            custom_prof = (self._custom_prof_field.value or "").strip()
            if not custom_prof:
                self._error_text.value = "Please enter your custom profession."
                self._error_text.visible = True
                try:
                    self._error_text.update()
                except Exception:
                    pass
                return None
            prof = "Other"

        self._error_text.visible = False
        if self._created_user_id:
            existing = self._profile_service.get_user_by_id(self._created_user_id)
            if existing:
                return existing

        user = self._profile_service.create_profile(
            name=name,
            profession=prof,
            profession_custom=custom_prof,
            currency=self._selected_currency or DEFAULT_CURRENCY,
            monthly_income_str=(self._income_field.value or "").strip() or None,
        )
        self._created_user_id = user.id
        bind_page_user(self._page, user.id, auth_uid=getattr(user, "auth_uid", None), email=getattr(user, "email", None))
        city_val = (self._city_field.value or "").strip()
        if city_val and hasattr(self._profile_service, "set_preference"):
            self._profile_service.set_preference(user.id, "user_location", city_val)
        age_val = (self._age_field.value or "").strip()
        if age_val and hasattr(self._profile_service, "set_preference"):
            self._profile_service.set_preference(user.id, "user_age", age_val)
        return user

    def _on_next_step(self, e) -> None:
        """Advance from Step 1 (Profile Setup) to Step 2 (Sign In / Register)."""
        try:
            user = self._validate_and_create_profile()
            if user is None:
                return
            self._step = 2
            self._rebuild_card()
        except Exception as ex:
            logger.error("Failed to create profile before Step 2: %s", ex, exc_info=True)
            self._error_text.value = f"Error: {ex}"
            self._error_text.visible = True
            try:
                self._error_text.update()
            except Exception:
                pass

    def _on_skip(self, e) -> None:
        name = (self._name_field.value or "").strip()
        if not name:
            self._error_text.value = "Please enter your name before continuing."
            self._error_text.visible = True
            try:
                self._error_text.update()
            except Exception:
                pass
            return
        try:
            if not self._profile_service.has_profile():
                prof = self._selected_profession or PROFESSIONS[0]
                custom_prof = None
                if prof in ("Others", "Other"):
                    custom_prof = (self._custom_prof_field.value or "").strip() or "General"
                    prof = "Other"
                user = self._profile_service.create_profile(
                    name=name,
                    profession=prof,
                    profession_custom=custom_prof,
                    currency=self._selected_currency or DEFAULT_CURRENCY,
                    monthly_income_str=(self._income_field.value or "").strip() or None,
                )
                self._created_user_id = user.id
                city_val = (self._city_field.value or "").strip()
                if city_val and hasattr(self._profile_service, "set_preference"):
                    self._profile_service.set_preference(user.id, "user_location", city_val)
                age_val = (self._age_field.value or "").strip()
                if age_val and hasattr(self._profile_service, "set_preference"):
                    self._profile_service.set_preference(user.id, "user_age", age_val)
        except Exception as ex:
            logger.debug("Skip fallback profile creation: %s", ex)
        self._on_complete()

    def _on_submit(self, e) -> None:
        try:
            user = self._validate_and_create_profile()
            if user is not None:
                self._on_complete()
        except Exception as ex:
            logger.error("Failed to create profile: %s", ex, exc_info=True)
            self._error_text.value = f"Error: {ex}"
            self._error_text.visible = True
            try:
                self._error_text.update()
            except Exception:
                pass