"""
Per-session and per-page user context isolation for multi-user web hosting.

Tracks the authenticated ``user_id`` via:
1. Explicit Flet ``page`` session store (`page.data["_leaksee_user"]`)
2. Active Flet ``context.page`` during UI event handlers
3. Async/thread-safe ``ContextVar`` scope (`set_current_user_id` / `session_user_scope`)
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Generator, Optional

_CURRENT_USER_ID: ContextVar[Optional[int]] = ContextVar("leaksee_current_user_id", default=None)


def is_multi_user_mode() -> bool:
    """Return True when running in multi-user cloud mode (Postgres / Render / LEAKSEE_MULTI_USER)."""
    from config.settings import IS_MULTI_USER
    return IS_MULTI_USER


def set_current_user_id(user_id: Optional[int]) -> None:
    """Bind the active authenticated user ID for the current execution context."""
    _CURRENT_USER_ID.set(int(user_id) if user_id is not None else None)


def get_current_user_id() -> Optional[int]:
    """Return the active user ID bound to the current ContextVar or Flet context page."""
    ctx_uid = _CURRENT_USER_ID.get()
    if ctx_uid is not None:
        return ctx_uid
    try:
        import flet as ft
        active_page = ft.context.page
        return get_page_user_id(active_page)
    except Exception:
        return None


@contextmanager
def session_user_scope(user_id: Optional[int]) -> Generator[None, None, None]:
    """Temporarily bind ``user_id`` within a block (restoring prior value on exit)."""
    token = _CURRENT_USER_ID.set(int(user_id) if user_id is not None else None)
    try:
        yield
    finally:
        _CURRENT_USER_ID.reset(token)


def _ensure_page_data(page: Any) -> Dict[str, Any]:
    data = getattr(page, "data", None)
    if not isinstance(data, dict):
        data = {}
        try:
            page.data = data
        except Exception:
            pass
    return data


def bind_page_user(
    page: Any,
    user_id: int,
    *,
    auth_uid: Optional[str] = None,
    email: Optional[str] = None,
) -> None:
    """Bind an authenticated application user to a specific Flet browser ``page``."""
    if page is not None:
        data = _ensure_page_data(page)
        data["_leaksee_user"] = {
            "user_id": int(user_id),
            "auth_uid": auth_uid or "",
            "email": email or "",
        }
    set_current_user_id(int(user_id))


def clear_page_user(page: Any) -> None:
    """Unbind the authenticated user from a Flet browser ``page`` (e.g. on logout)."""
    if page is not None:
        data = getattr(page, "data", None)
        if isinstance(data, dict):
            data.pop("_leaksee_user", None)
    set_current_user_id(None)


def get_page_user_id(page: Any) -> Optional[int]:
    """Return the bound ``user_id`` for a specific Flet ``page``, or None."""
    if page is None:
        return None
    data = getattr(page, "data", None)
    if isinstance(data, dict):
        info = data.get("_leaksee_user")
        if isinstance(info, dict) and info.get("user_id"):
            return int(info["user_id"])
    return None


def get_page_cookies(page: Any) -> Dict[str, str]:
    """Return HTTP cookies captured on the Flet WebSocket handshake for ``page``."""
    if page is None:
        return {}
    data = getattr(page, "data", None)
    if isinstance(data, dict):
        cookies = data.get("_leaksee_cookies")
        if isinstance(cookies, dict):
            return cookies
    return {}


def set_page_cookies(page: Any, cookies: Dict[str, str]) -> None:
    """Attach HTTP handshake cookies to ``page.data``."""
    if page is not None and isinstance(cookies, dict):
        data = _ensure_page_data(page)
        data["_leaksee_cookies"] = dict(cookies)


def get_page_origin(page: Any) -> Optional[str]:
    """Return the external HTTP(S) origin captured from the WebSocket handshake."""
    if page is None:
        return None
    data = getattr(page, "data", None)
    if isinstance(data, dict):
        origin = data.get("_leaksee_origin")
        if isinstance(origin, str) and origin.strip():
            return origin.strip().rstrip("/")
    return None


def set_page_origin(page: Any, origin: Optional[str]) -> None:
    """Attach the resolved external HTTP(S) origin to ``page.data``."""
    if page is not None and isinstance(origin, str) and origin.strip():
        data = _ensure_page_data(page)
        data["_leaksee_origin"] = origin.strip().rstrip("/")


def resolve_active_user_id(
    page: Any = None,
    *,
    explicit_user_id: Optional[int] = None,
    session_user_id: Optional[int] = None,
) -> Optional[int]:
    """
    Resolve the authenticated ``user_id`` cleanly without leaking another user's ID.
    Returns ``None`` in multi-user cloud mode if no authenticated session is bound.
    """
    for candidate in (explicit_user_id, session_user_id, get_page_user_id(page), get_current_user_id()):
        if candidate is not None:
            return int(candidate)
    if not is_multi_user_mode():
        try:
            from services.profile_service import ProfileService
            u = ProfileService().get_current_user()
            if u is not None:
                return int(u.id)
        except Exception:
            pass
    return None


def get_session_user_id(
    page: Any = None,
    cached_user: Any = None,
    *,
    require: bool = False,
) -> Optional[int]:
    """
    Safe replacement for legacy ``user.id if user else 1`` screen expressions.
    In single-user local/test mode, falls back to ``1`` when no profile exists yet.
    In multi-user mode, returns the session-bound user ID (never falls back to ``1``)
    and optionally raises ``PermissionError`` when ``require=True``.
    """
    cached_id = getattr(cached_user, "id", None)
    if cached_id is not None:
        return int(cached_id)
    uid = resolve_active_user_id(page=page)
    if uid is not None:
        return int(uid)
    if not is_multi_user_mode():
        return 1
    if require:
        raise PermissionError("Authentication required in multi-user mode.")
    return None
