"""
Leaksee — Frosted-Glass Login & Registration Page (Flet 1.0).

Shown right after the Welcome onboarding dashboard (and on Sign Out) before
entering the main financial workspace:
- Frosted glassmorphism card over the Spatial atmospheric background
- Email & Password login / registration mode toggle ("Don't have an Account? Register")
- Underline minimalist fields matching the Spatial glass login design
- Remember Me checkbox & Forgot Password recovery link
- Supabase Google OAuth 2.0 PKCE ("Continue with Google")
- Salted scrypt + bot-protection fallback for Email auth
"""

from __future__ import annotations

import asyncio
import logging
from typing import Callable, Optional
from urllib.parse import quote

import flet as ft

from config.settings import (
    COLOR_EMERALD_ACCENT,
    COLOR_ERROR,
    COLOR_ON_PRIMARY,
    COLOR_PRIMARY_CONTAINER,
)
from config.theme_manager import SPATIAL_ANIMATION, SPATIAL_BLUR, theme_manager
from services.cloud_service import CloudService, resolve_app_origin
from services.profile_service import ProfileService
from utils.security import bot_protection, redact_secrets
from utils.session_context import bind_page_user, resolve_active_user_id

logger = logging.getLogger(__name__)


class LoginView:
    """Dedicated frosted-glass Login / Register gate after Welcome Dashboard."""

    def __init__(
        self,
        on_success: Callable[[], None],
        on_back: Optional[Callable[[], None]] = None,
        allow_offline: bool = True,
    ) -> None:
        self._on_success = on_success
        self._on_back = on_back
        self._allow_offline = allow_offline
        self._profile_service = ProfileService()
        self._cloud_service = CloudService()
        self._page: Optional[ft.Page] = None
        self._is_register_mode: bool = False
        self._show_email_form: bool = False
        self._main_container: Optional[ft.Container] = None

        self._challenge_state = {"data": bot_protection.issue_challenge()}

        self._email_field = ft.TextField(
            hint_text="Email",
            border=ft.UnderlineInputBorder(),
            suffix_icon=ft.Icons.MAIL_OUTLINE,
            dense=True,
            on_submit=self._on_submit_form,
        )
        self._password_field = ft.TextField(
            hint_text="Password",
            border=ft.UnderlineInputBorder(),
            password=True,
            can_reveal_password=True,
            dense=True,
            on_submit=self._on_submit_form,
        )
        self._bot_field = ft.TextField(
            label=self._challenge_state["data"]["prompt"],
            hint_text="Type the answer to verify you're human",
            border=ft.UnderlineInputBorder(),
            dense=True,
            on_submit=self._on_submit_form,
        )
        self._remember_checkbox = ft.Checkbox(
            label="Remember Me",
            value=True,
        )
        self._oauth_code_field = ft.TextField(
            hint_text="Paste callback ?code=... (if redirected manually)",
            border=ft.UnderlineInputBorder(),
            dense=True,
        )
        self._show_manual_code = False

        self._status_text = ft.Text(
            "",
            size=12,
            weight=ft.FontWeight.W_600,
            visible=False,
        )
        self._google_direct_link = ft.TextButton(
            "Tap here if Google Sign-In didn't open →",
            visible=False,
        )

        theme_manager.register_listener(self._on_theme_changed)

    def set_page(self, page: ft.Page) -> None:
        self._page = page

    def _active_user_id(self) -> Optional[int]:
        return resolve_active_user_id(page=self._page)

    def _on_theme_changed(self, is_dark: bool) -> None:
        if self._main_container is not None:
            self._rebuild_ui()

    def _update_view(self) -> None:
        if self._page:
            try:
                self._page.update()
                return
            except Exception:
                pass
        if self._main_container is not None:
            try:
                self._main_container.update()
            except Exception:
                pass

    def _refresh_bot_challenge(self) -> None:
        self._challenge_state["data"] = bot_protection.issue_challenge()
        self._bot_field.label = self._challenge_state["data"]["prompt"]
        self._bot_field.value = ""

    def _set_status(self, message: str, *, is_error: bool = False, is_success: bool = False) -> None:
        c = theme_manager.get_colors()
        self._status_text.value = redact_secrets(message)
        self._status_text.visible = bool(message)
        if is_error:
            self._status_text.color = COLOR_ERROR
        elif is_success:
            self._status_text.color = COLOR_EMERALD_ACCENT
        else:
            self._status_text.color = c["primary"]
        self._update_view()

    def _toggle_mode(self, e=None) -> None:
        self._is_register_mode = not self._is_register_mode
        self._status_text.visible = False
        self._status_text.value = ""
        self._rebuild_ui()

    def _on_forgot_password(self, e=None) -> None:
        uid = self._active_user_id()
        try:
            page_url = getattr(self._page, "url", None)
            msg = self._cloud_service.send_password_reset(
                uid,
                self._email_field.value or "",
                page_url=page_url,
            )
            self._set_status(msg, is_success=True)
        except Exception as ex:
            self._set_status(str(ex), is_error=True)

    def _on_submit_form(self, e=None) -> None:
        uid = self._active_user_id()
        email = self._email_field.value or ""
        password = self._password_field.value or ""
        remember = bool(self._remember_checkbox.value)
        try:
            if uid:
                self._cloud_service.set_remember_me(uid, remember)
            if self._is_register_mode:
                res = self._cloud_service.sign_up_email(
                    uid,
                    email,
                    password,
                    bot_token=self._challenge_state["data"]["token"],
                    bot_answer=self._bot_field.value or "",
                )
                if res.get("signed_in"):
                    if res.get("user_id"):
                        bind_page_user(
                            self._page,
                            int(res["user_id"]),
                            auth_uid=res.get("cloud_user_id"),
                            email=res.get("email"),
                        )
                        self._cloud_service.set_remember_me(int(res["user_id"]), remember)
                    self._on_success()
                else:
                    self._refresh_bot_challenge()
                    self._set_status(
                        res.get("message", "Account created! Check your email to confirm, then sign in."),
                        is_success=True,
                    )
            else:
                res = self._cloud_service.sign_in_email(
                    uid,
                    email,
                    password,
                    bot_token=self._challenge_state["data"]["token"],
                    bot_answer=self._bot_field.value or "",
                )
                if res.get("user_id"):
                    bind_page_user(
                        self._page,
                        int(res["user_id"]),
                        auth_uid=res.get("cloud_user_id"),
                        email=res.get("email"),
                    )
                    self._cloud_service.set_remember_me(int(res["user_id"]), remember)
                self._on_success()
        except Exception as ex:
            self._refresh_bot_challenge()
            self._set_status(str(ex), is_error=True)

    def _on_google_signin(self, e=None) -> None:
        uid = self._active_user_id()
        try:
            if uid:
                self._cloud_service.set_remember_me(uid, bool(self._remember_checkbox.value))
            page_url = getattr(self._page, "url", None)
            prep = self._cloud_service.prepare_google_oauth_state(
                uid, page_url=page_url, page=self._page
            )
            origin = resolve_app_origin(page_url, page=self._page)
            start_url = f"{origin}/auth/google/start?sid={quote(prep['state_token'], safe='')}"
            self._google_direct_link.url = ft.Url(url=start_url, target=ft.UrlTarget.SELF)
            self._google_direct_link.visible = True
            if isinstance(self._page, ft.Page) and hasattr(self._page, "run_task"):
                async def _launch_async():
                    try:
                        launcher = ft.UrlLauncher()
                        await asyncio.sleep(0.05)
                        await launcher.launch_url(start_url, web_only_window_name="_self")
                    except Exception as launch_ex:
                        logger.warning("Login UrlLauncher failed: %s", redact_secrets(str(launch_ex)))

                self._page.run_task(_launch_async)
            self._set_status(
                "Redirecting to Google Sign-In... Complete sign-in in the browser.",
                is_success=False,
            )
        except Exception as ex:
            self._set_status(str(ex), is_error=True)

    def _on_verify_manual_code(self, e=None) -> None:
        uid = self._active_user_id()
        try:
            res = self._cloud_service.exchange_oauth_code(uid, self._oauth_code_field.value or "")
            if res.get("user_id"):
                bind_page_user(
                    self._page,
                    int(res["user_id"]),
                    auth_uid=res.get("cloud_user_id"),
                    email=res.get("email"),
                )
            self._on_success()
        except Exception as ex:
            self._set_status(str(ex), is_error=True)

    def _rebuild_ui(self) -> None:
        old = self._main_container
        rebuilt = self.build()
        if old is not None:
            old.content = rebuilt.content
            self._main_container = old
        self._update_view()

    def build(self) -> ft.Control:
        c = theme_manager.get_colors()
        text_col = c["on_surface"]
        sub_col = c["on_surface_variant"]
        primary_col = c["primary"]
        border_col = c["glass_border"]
        is_dark = c["is_dark"]

        # Style fields for light/dark contrast
        for field in (self._email_field, self._password_field, self._bot_field, self._oauth_code_field):
            field.text_style = ft.TextStyle(color=text_col, size=14, weight=ft.FontWeight.W_500)
            field.hint_style = ft.TextStyle(color=sub_col, size=13)
            field.label_style = ft.TextStyle(color=sub_col, size=12, weight=ft.FontWeight.W_600)
            field.border_color = border_col
            field.focused_border_color = primary_col
            field.cursor_color = primary_col

        self._remember_checkbox.label_style = ft.TextStyle(color=text_col, size=12, weight=ft.FontWeight.W_500)
        self._remember_checkbox.fill_color = primary_col

        primary_btn_label = "Register" if self._is_register_mode else "Sign In with Email"
        toggle_prompt = "Already have an Account?" if self._is_register_mode else "Don't have an Account?"
        toggle_cta = "Sign In" if self._is_register_mode else "Register"

        # Dedicated Hero Google Sign-In CTA (primary button on the Login page)
        google_btn = ft.Container(
            height=48,
            border_radius=12,
            ink=True,
            alignment=ft.Alignment.CENTER,
            gradient=ft.LinearGradient(
                begin=ft.Alignment.CENTER_LEFT,
                end=ft.Alignment.CENTER_RIGHT,
                colors=["#7C6CF6", "#4F6CF7"] if is_dark else ["#7698E2", "#3F6CE1"],
            ),
            shadow=ft.BoxShadow(
                spread_radius=0,
                blur_radius=16,
                color=ft.Colors.with_opacity(0.34, COLOR_PRIMARY_CONTAINER),
                offset=ft.Offset(0, 6),
            ),
            on_click=self._on_google_signin,
            content=ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=10,
                controls=[
                    ft.Container(
                        width=24,
                        height=24,
                        border_radius=12,
                        bgcolor="#FFFFFF",
                        alignment=ft.Alignment.CENTER,
                        content=ft.Text("G", size=14, weight=ft.FontWeight.W_900, color="#3F6CE1"),
                    ),
                    ft.Text(
                        "Continue with Google",
                        size=15,
                        weight=ft.FontWeight.W_700,
                        color=COLOR_ON_PRIMARY,
                    ),
                ],
            ),
        )

        primary_action_btn = ft.Container(
            height=42,
            border_radius=12,
            ink=True,
            alignment=ft.Alignment.CENTER,
            bgcolor=c["glass_pill"],
            border=ft.Border.all(1, border_col),
            on_click=self._on_submit_form,
            content=ft.Text(
                primary_btn_label,
                size=13,
                weight=ft.FontWeight.W_700,
                color=text_col,
            ),
        )

        manual_code_row = ft.Row(
            visible=self._show_manual_code,
            spacing=6,
            controls=[
                ft.Container(expand=True, content=self._oauth_code_field),
                ft.TextButton("Verify", on_click=self._on_verify_manual_code),
            ],
        )

        def _toggle_email_section(ev=None):
            self._show_email_form = not self._show_email_form
            self._rebuild_ui()

        email_section = ft.Column(
            visible=self._show_email_form,
            spacing=10,
            controls=[
                self._email_field,
                self._password_field,
                ft.Row(
                    alignment=ft.MainAxisAlignment.END,
                    controls=[
                        ft.GestureDetector(
                            on_tap=self._on_forgot_password,
                            content=ft.Text(
                                "Forgot Password?",
                                size=11,
                                weight=ft.FontWeight.W_700,
                                color=primary_col,
                            ),
                        ),
                    ],
                ),
                self._bot_field,
                primary_action_btn,
                ft.Row(
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=6,
                    controls=[
                        ft.Text(toggle_prompt, size=12, color=sub_col),
                        ft.GestureDetector(
                            on_tap=self._toggle_mode,
                            content=ft.Text(
                                toggle_cta,
                                size=12,
                                weight=ft.FontWeight.W_800,
                                color=text_col,
                            ),
                        ),
                    ],
                ),
            ],
        )

        card_controls: list[ft.Control] = [
            ft.Column(
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=6,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=8,
                        controls=[
                            ft.Image(src="icon.png", width=28, height=28, fit="contain"),
                            ft.Text("LEAKSEE", size=13, weight=ft.FontWeight.W_800, color=primary_col),
                        ],
                    ),
                    ft.Text(
                        "GOOGLE SIGN-IN" if not self._show_email_form else ("REGISTER" if self._is_register_mode else "SIGN IN"),
                        size=22,
                        weight=ft.FontWeight.W_800,
                        color=text_col,
                    ),
                    ft.Text(
                        "Sign in securely with your Google account before entering your financial workspace.",
                        size=12,
                        color=sub_col,
                        text_align=ft.TextAlign.CENTER,
                    ),
                ],
            ),
            self._status_text,
            google_btn,
            self._google_direct_link,
            manual_code_row,
            ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                controls=[self._remember_checkbox],
            ),
            ft.Row(
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=10,
                controls=[
                    ft.Container(expand=True, height=1, bgcolor=border_col),
                    ft.TextButton(
                        "Hide Email Options" if self._show_email_form else "Use Email & Password instead",
                        on_click=_toggle_email_section,
                    ),
                    ft.Container(expand=True, height=1, bgcolor=border_col),
                ],
            ),
            email_section,
        ]

        footer_nav: list[ft.Control] = []
        if self._on_back:
            footer_nav.append(
                ft.TextButton("← Back to Welcome", on_click=lambda e: self._on_back())
            )
        if self._allow_offline:
            footer_nav.append(
                ft.TextButton(
                    "Continue Offline →",
                    on_click=lambda e: self._on_success(),
                )
            )
        if footer_nav:
            card_controls.append(
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN if len(footer_nav) == 2 else ft.MainAxisAlignment.CENTER,
                    controls=footer_nav,
                )
            )

        frosted_card = ft.Container(
            width=420,
            bgcolor=c["glass_card"],
            blur=SPATIAL_BLUR,
            border=ft.Border.all(1.2, border_col),
            border_radius=24,
            padding=ft.Padding.symmetric(horizontal=28, vertical=26),
            animate=SPATIAL_ANIMATION,
            shadow=ft.BoxShadow(
                spread_radius=0,
                blur_radius=32,
                color=c["spatial_shadow"],
                offset=ft.Offset(0, 12),
            ),
            content=ft.Column(
                spacing=12,
                tight=True,
                controls=card_controls,
            ),
        )

        centered_layout = ft.ListView(
            expand=True,
            padding=ft.Padding.symmetric(horizontal=18, vertical=28),
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=[frosted_card],
                ),
            ],
        )

        self._main_container = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER,
            bgcolor="transparent",
            content=centered_layout,
        )
        return self._main_container
