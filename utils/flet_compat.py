"""
Spendora (Trackz) — Flet 1.0 Compatibility Layer.

Ensures seamless interoperability between Material Design 3 and Flet 1.0
control specifications:
- Maps Padding, BorderRadius, Border, Alignment
- Patches TextButton, ElevatedButton, and OutlinedButton to support both
  content, text, and border_radius keyword arguments.
- Patches Row and Column to accept main_axis_alignment.
"""

from __future__ import annotations

import flet as ft

# 1. Structural styling compatibility
import sys

ft.padding = ft.Padding
ft.border_radius = ft.BorderRadius
ft.border = ft.Border
ft.alignment = ft.Alignment
ft.alignment.center = ft.Alignment.CENTER
ft.alignment.bottom_center = ft.Alignment.BOTTOM_CENTER
ft.alignment.top_center = ft.Alignment.TOP_CENTER
ft.alignment.top_left = ft.Alignment.TOP_LEFT
ft.alignment.bottom_left = ft.Alignment.BOTTOM_LEFT
ft.alignment.center_left = ft.Alignment.CENTER_LEFT
ft.alignment.center_right = ft.Alignment.CENTER_RIGHT

try:
    import flet.controls.border as _b_mod
    _b_mod.all = ft.Border.all
    _b_mod.only = ft.Border.only
    _b_mod.symmetric = ft.Border.symmetric
except Exception:
    pass

try:
    import flet.controls.padding as _p_mod
    _p_mod.all = ft.Padding.all
    _p_mod.only = ft.Padding.only
    _p_mod.symmetric = ft.Padding.symmetric
except Exception:
    pass

try:
    import flet.controls.border_radius as _br_mod
    _br_mod.all = ft.BorderRadius.all
    _br_mod.only = ft.BorderRadius.only
    _br_mod.horizontal = ft.BorderRadius.horizontal
    _br_mod.vertical = ft.BorderRadius.vertical
except Exception:
    pass

try:
    import flet.controls.alignment as _a_mod
    _a_mod.center = ft.Alignment.CENTER
    _a_mod.top_center = ft.Alignment.TOP_CENTER
    _a_mod.bottom_center = ft.Alignment.BOTTOM_CENTER
    _a_mod.top_left = ft.Alignment.TOP_LEFT
    _a_mod.bottom_left = ft.Alignment.BOTTOM_LEFT
    _a_mod.center_left = ft.Alignment.CENTER_LEFT
    _a_mod.center_right = ft.Alignment.CENTER_RIGHT
except Exception:
    pass



def _apply_border_radius(kwargs: dict) -> None:
    br = kwargs.pop("border_radius", None)
    if br is not None:
        style = kwargs.get("style") or ft.ButtonStyle()
        style.shape = ft.RoundedRectangleBorder(radius=br)
        kwargs["style"] = style


# 2. Button class compatibility
class CompatibleElevatedButton(ft.FilledButton):
    def __init__(self, text=None, *args, **kwargs):
        content = kwargs.pop("content", text)
        _apply_border_radius(kwargs)
        super().__init__(content, *args, **kwargs)


class CompatibleTextButton(ft.TextButton):
    def __init__(self, text=None, *args, **kwargs):
        content = kwargs.pop("content", text)
        _apply_border_radius(kwargs)
        super().__init__(content, *args, **kwargs)


class CompatibleOutlinedButton(ft.OutlinedButton):
    def __init__(self, text=None, *args, **kwargs):
        content = kwargs.pop("content", text)
        _apply_border_radius(kwargs)
        super().__init__(content, *args, **kwargs)


# 3. Row & Column layout compatibility
_orig_row = ft.Row


class CompatibleRow(_orig_row):
    def __init__(self, *args, **kwargs):
        if "main_axis_alignment" in kwargs:
            kwargs["alignment"] = kwargs.pop("main_axis_alignment")
        super().__init__(*args, **kwargs)


_orig_col = ft.Column


class CompatibleColumn(_orig_col):
    def __init__(self, *args, **kwargs):
        if "main_axis_alignment" in kwargs:
            kwargs["alignment"] = kwargs.pop("main_axis_alignment")
        super().__init__(*args, **kwargs)


ft.ElevatedButton = CompatibleElevatedButton
ft.TextButton = CompatibleTextButton
ft.OutlinedButton = CompatibleOutlinedButton
ft.Row = CompatibleRow
ft.Column = CompatibleColumn

if hasattr(ft, "NavigationBarDestination"):
    ft.NavigationDestination = ft.NavigationBarDestination

if not hasattr(ft, "app") and hasattr(ft, "run"):
    def _compat_app(target=None, *args, **kwargs):
        if target:
            return ft.run(target, *args, **kwargs)
        return ft.run(*args, **kwargs)
    ft.app = _compat_app


# 4. FastAPI >= 0.160 compatibility + Web Security Hardening for flet-web 1.0.3
#    Injects Security Headers (Item 18), HTTPS Redirect (Item 19),
#    Secure Session Cookies (Item 9), Upload Size Limits (Item 16),
#    and Server Header Trimming (Item 17).
try:
    import inspect
    import logging
    import os
    from urllib.parse import urlparse
    import fastapi
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse, RedirectResponse
    from utils.security import harden_set_cookie_header

    _oauth_log = logging.getLogger("leaksee.oauth")

    _LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}

    def _is_truthy(val: str | None) -> bool:
        return (val or "").strip().lower() in {"1", "true", "yes", "on"}

    class LeakseeSecurityMiddleware(BaseHTTPMiddleware):
        """HTTP security headers, optional HTTPS redirect, secure cookies & upload cap."""

        def __init__(
            self,
            app,
            *,
            force_https: bool | None = None,
            max_upload_bytes: int | None = None,
        ) -> None:
            super().__init__(app)
            self._force_https_override = force_https
            self._max_upload_bytes = max_upload_bytes or int(
                os.getenv("LEAKSEE_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))
            )

        def _force_https(self) -> bool:
            if self._force_https_override is not None:
                return self._force_https_override
            return _is_truthy(os.getenv("LEAKSEE_FORCE_HTTPS"))

        async def dispatch(self, request, call_next):
            proto = (
                request.headers.get("x-forwarded-proto")
                or request.url.scheme
                or "http"
            ).split(",")[0].strip().lower()
            host = (request.headers.get("host") or request.url.hostname or "").split(":")[0].lower()
            req_path = request.url.path or "/"

            # Never redirect health-check probes so Render readiness passes
            is_health = req_path in {"/healthz", "/health"}

            # Force HTTPS in production or when explicitly requested (Item 19)
            if (not is_health) and self._force_https() and proto != "https" and (
                self._force_https_override is True or host not in _LOCAL_HOSTS
            ):
                https_url = str(request.url.replace(scheme="https"))
                return RedirectResponse(url=https_url, status_code=308)

            # Enforce upload / request body size limits (Item 16)
            if request.method in {"POST", "PUT", "PATCH"}:
                content_len = request.headers.get("content-length")
                if content_len:
                    try:
                        if int(content_len) > self._max_upload_bytes:
                            return JSONResponse(
                                {"detail": "Payload too large."},
                                status_code=413,
                            )
                    except ValueError:
                        return JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)

            response = await call_next(request)

            # Security headers (Item 18)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self' https: wss: ws: data: blob: 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval'; "
                "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self';",
            )
            if proto == "https" or self._force_https():
                response.headers.setdefault(
                    "Strict-Transport-Security",
                    "max-age=31536000; includeSubDomains",
                )

            # Harden all Set-Cookie response headers (Item 9)
            raw_cookies = response.headers.getlist("set-cookie")
            if raw_cookies:
                del response.headers["set-cookie"]
                for cookie_val in raw_cookies:
                    response.headers.append(
                        "set-cookie",
                        harden_set_cookie_header(
                            cookie_val,
                            force_secure=(proto == "https" or self._force_https()),
                        ),
                    )

            # Trim leaky server banners (Item 17)
            for leaky_header in ("server", "x-powered-by"):
                if leaky_header in response.headers:
                    del response.headers[leaky_header]

            return response

    def install_security_middleware(
        app: fastapi.FastAPI,
        *,
        force_https: bool | None = None,
        max_upload_bytes: int | None = None,
    ) -> fastapi.FastAPI:
        """Attach LeakseeSecurityMiddleware once per FastAPI instance."""
        if not getattr(app, "_leaksee_security_installed", False):
            app.add_middleware(
                LeakseeSecurityMiddleware,
                force_https=force_https,
                max_upload_bytes=max_upload_bytes,
            )
            app._leaksee_security_installed = True  # type: ignore[attr-defined]
        return app

    _orig_fastapi_init = fastapi.FastAPI.__init__
    _fastapi_params = inspect.signature(_orig_fastapi_init).parameters
    if not getattr(_orig_fastapi_init, "_leaksee_patched", False):
        def _compat_fastapi_init(self, *args, **kwargs):
            if "openapi_prefix" not in _fastapi_params:
                kwargs.pop("openapi_prefix", None)
            _orig_fastapi_init(self, *args, **kwargs)
            install_security_middleware(self)

        _compat_fastapi_init._leaksee_patched = True  # type: ignore[attr-defined]
        fastapi.FastAPI.__init__ = _compat_fastapi_init  # type: ignore[method-assign]

    # 5. Mount HTTP Health Check, Server-Side Google OAuth PKCE Routes & WebSocket Cookie Capture
    import flet_web.fastapi as _fw
    import flet_web.fastapi.flet_app as _fa

    def _is_https_request(request: fastapi.Request) -> bool:
        proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip().lower()
        return proto == "https"

    def install_leaksee_web_routes(web_app: fastapi.FastAPI) -> fastapi.FastAPI:
        """
        Register ``/healthz``, ``/auth/google/start``, ``/auth/callback``, and ``/auth/logout``
        ahead of FletStaticFiles catch-all mount.
        """
        if getattr(web_app, "_leaksee_routes_installed", False):
            return web_app

        from utils.security import (
            build_secure_cookie_kwargs,
            redact_secrets,
            sign_session_token,
            verify_session_token,
        )

        # Preserve order ahead of mount('/')
        new_routes = []

        router = fastapi.APIRouter()

        @router.get("/healthz")
        async def healthz(check_db: bool = False):
            """
            Lightweight application availability check for Render probes.
            Avoids opening a new DB connection on every poll unless ``check_db=true``.
            """
            from database.database import diagnose_database_connection, get_db_status

            status_info = get_db_status()
            if check_db:
                diag = diagnose_database_connection(ping=True)
                status_code = 200 if diag["connected"] else 503
                return JSONResponse(
                    {
                        "status": "ok" if diag["connected"] else "degraded",
                        "service": "leaksee",
                        "dialect": diag["dialect"],
                        "driver": diag["driver"],
                        "host": diag["host"],
                        "port": diag["port"],
                        "username": diag["username_masked"],
                        "sslmode": diag["sslmode"],
                        "db_initialized": diag["initialized"],
                        "db_connected": diag["connected"],
                        "error": diag["error"],
                    },
                    status_code=status_code,
                )

            return JSONResponse(
                {
                    "status": "ok",
                    "service": "leaksee",
                    "dialect": status_info["dialect"],
                    "db_initialized": status_info["initialized"],
                },
                status_code=200,
            )

        @router.get("/healthz/db")
        async def healthz_db():
            """Sanitized PostgreSQL / SQLite connection diagnostic endpoint."""
            return await healthz(check_db=True)

        @router.get("/auth/google/start")
        async def auth_google_start(request: fastapi.Request, sid: str = ""):
            from services.cloud_service import CloudService
            https_flag = _is_https_request(request)
            try:
                cloud = CloudService()
                auth_url = cloud.get_oauth_authorize_url_for_state(sid)
                resp = RedirectResponse(url=auth_url, status_code=302)
                pkce_cookie = sign_session_token({"sid": sid}, ttl_seconds=900)
                cookie_kw = build_secure_cookie_kwargs(is_https=https_flag, max_age=900)
                resp.set_cookie("leaksee_pkce", pkce_cookie, **cookie_kw)
                resp.delete_cookie("leaksee_auth_err", path="/")
                _oauth_log.info(
                    "oauth.redirect.initiated route=/auth/google/start sid_prefix=%s target_host=%s",
                    (sid or "")[:8],
                    urlparse(auth_url).netloc,
                )
                return resp
            except Exception as exc:
                safe_msg = redact_secrets(str(exc))[:220]
                _oauth_log.warning(
                    "oauth.redirect.failed stage=google_start route=/auth/google/start exc_type=%s err=%s",
                    type(exc).__name__,
                    safe_msg,
                )
                err_cookie = sign_session_token({"msg": safe_msg}, ttl_seconds=120)
                resp = RedirectResponse(url="/", status_code=302)
                resp.set_cookie(
                    "leaksee_auth_err",
                    err_cookie,
                    **build_secure_cookie_kwargs(is_https=https_flag, max_age=120),
                )
                return resp

        @router.get("/auth/callback")
        async def auth_callback(
            request: fastapi.Request,
            code: str = "",
            error: str = "",
            error_description: str = "",
        ):
            from services.cloud_service import CloudService
            https_flag = _is_https_request(request)
            raw_pkce = request.cookies.get("leaksee_pkce")
            pkce_claims = verify_session_token(raw_pkce)
            _oauth_log.info(
                "oauth.callback.received route=/auth/callback has_code=%s has_error=%s has_pkce_cookie=%s pkce_valid=%s",
                bool(code),
                bool(error or error_description),
                bool(raw_pkce),
                bool(pkce_claims and pkce_claims.get("sid")),
            )

            def _err_redirect(msg: str, *, stage: str, exc_type: str = "OAuthError") -> RedirectResponse:
                safe_msg = redact_secrets(msg)[:220]
                _oauth_log.warning(
                    "oauth.callback.failed stage=%s route=/auth/callback exc_type=%s err=%s",
                    stage,
                    exc_type,
                    safe_msg,
                )
                err_tok = sign_session_token({"msg": safe_msg}, ttl_seconds=120)
                r = RedirectResponse(url="/", status_code=302)
                r.delete_cookie("leaksee_pkce", path="/")
                r.set_cookie(
                    "leaksee_auth_err",
                    err_tok,
                    **build_secure_cookie_kwargs(is_https=https_flag, max_age=120),
                )
                return r

            if error or error_description:
                return _err_redirect(error_description or error, stage="provider_error")

            if code and pkce_claims and pkce_claims.get("sid"):
                try:
                    cloud = CloudService()
                    res = cloud.exchange_oauth_code_by_state(str(pkce_claims["sid"]), code)
                    sess_tok = sign_session_token(
                        {
                            "uid": res["user_id"],
                            "auth_uid": res.get("cloud_user_id", ""),
                            "email": res.get("email", ""),
                        },
                        ttl_seconds=60 * 60 * 24 * 7,
                    )
                    resp = RedirectResponse(url="/", status_code=302)
                    resp.delete_cookie("leaksee_pkce", path="/")
                    resp.delete_cookie("leaksee_auth_err", path="/")
                    resp.set_cookie(
                        "leaksee_session",
                        sess_tok,
                        **build_secure_cookie_kwargs(is_https=https_flag, max_age=60 * 60 * 24 * 7),
                    )
                    _oauth_log.info(
                        "oauth.session.established route=/auth/callback app_user_id=%s cookie_set=True redirect=/",
                        res["user_id"],
                    )
                    return resp
                except Exception as exc:
                    return _err_redirect(
                        f"Google Sign-In failed: {exc}",
                        stage="pkce_exchange",
                        exc_type=type(exc).__name__,
                    )

            if code:
                return _err_redirect(
                    "Google Sign-In session cookie missing or expired. Please click Continue with Google again.",
                    stage="pkce_cookie_missing",
                )

            # Non-code / stray callback visit
            resp = RedirectResponse(url="/", status_code=302)
            resp.delete_cookie("leaksee_pkce", path="/")
            return resp

        @router.get("/auth/email/session")
        async def auth_email_session(request: fastapi.Request, tok: str = ""):
            https_flag = _is_https_request(request)
            claims = verify_session_token(tok)
            resp = RedirectResponse(url="/", status_code=302)
            if claims and claims.get("purpose") == "email_login" and claims.get("uid"):
                sess_tok = sign_session_token(
                    {
                        "uid": int(claims["uid"]),
                        "auth_uid": str(claims.get("auth_uid") or ""),
                        "email": str(claims.get("email") or ""),
                    },
                    ttl_seconds=60 * 60 * 24 * 7,
                )
                resp.delete_cookie("leaksee_auth_err", path="/")
                resp.set_cookie(
                    "leaksee_session",
                    sess_tok,
                    **build_secure_cookie_kwargs(is_https=https_flag, max_age=60 * 60 * 24 * 7),
                )
            return resp

        @router.get("/auth/logout")
        async def auth_logout(request: fastapi.Request):
            from services.cloud_service import CloudService
            sess_claims = verify_session_token(request.cookies.get("leaksee_session"))
            if sess_claims and sess_claims.get("uid"):
                try:
                    CloudService().sign_out(int(sess_claims["uid"]))
                except Exception:
                    pass
            resp = RedirectResponse(url="/", status_code=302)
            for cname in ("leaksee_session", "leaksee_pkce", "leaksee_auth_err"):
                resp.delete_cookie(cname, path="/")
            return resp

        # Prepend API routes ahead of FletStaticFiles catch-all Mount (path "" or "/")
        from starlette.routing import Mount
        web_app.include_router(router)
        catchall_mounts = [
            r for r in web_app.router.routes
            if isinstance(r, Mount) and getattr(r, "path", None) in ("", "/")
        ]
        other_routes = [r for r in web_app.router.routes if r not in catchall_mounts]
        web_app.router.routes[:] = other_routes + catchall_mounts
        web_app._leaksee_routes_installed = True  # type: ignore[attr-defined]
        return web_app

    # Capture WebSocket handshake cookies and forwarded external origin into Page.data
    _orig_fletapp_handle = _fa.FletApp.handle
    if not getattr(_orig_fletapp_handle, "_leaksee_patched", False):
        async def _compat_fletapp_handle(self, websocket):
            try:
                setattr(self, "_leaksee_ws_cookies", dict(websocket.cookies))
            except Exception:
                setattr(self, "_leaksee_ws_cookies", {})
            try:
                proto = (
                    websocket.headers.get("x-forwarded-proto")
                    or ("https" if getattr(websocket.url, "scheme", "") == "wss" else "http")
                ).split(",")[0].strip().lower()
                if proto in {"ws", "wss"}:
                    proto = "https" if proto == "wss" else "http"
                host = (
                    websocket.headers.get("x-forwarded-host")
                    or websocket.headers.get("host")
                    or getattr(websocket.url, "netloc", "")
                ).split(",")[0].strip()
                if host:
                    hostname = host.split(":")[0].lower()
                    if hostname not in {"localhost", "127.0.0.1", "::1"} and (
                        os.getenv("RENDER") or hostname.endswith(".onrender.com")
                    ):
                        proto = "https"
                    setattr(self, "_leaksee_ws_origin", f"{proto}://{host}")
            except Exception:
                pass
            return await _orig_fletapp_handle(self, websocket)

        _compat_fletapp_handle._leaksee_patched = True  # type: ignore[attr-defined]
        _fa.FletApp.handle = _compat_fletapp_handle  # type: ignore[method-assign]

    _orig_flet_app_factory = _fw.app
    if not getattr(_orig_flet_app_factory, "_leaksee_patched", False):
        def _compat_flet_app(main, before_main=None, **kwargs):
            from utils.session_context import set_page_cookies, set_page_origin

            async def _leaksee_before_main(page):
                # Pull cookies & origin captured on FletApp WebSocket handshake onto page.data
                try:
                    sess = getattr(page, "session", None)
                    conn = getattr(sess, "connection", None) if sess is not None else None
                    ws_cookies = getattr(conn, "_leaksee_ws_cookies", None) if conn is not None else None
                    if isinstance(ws_cookies, dict):
                        set_page_cookies(page, ws_cookies)
                    ws_origin = getattr(conn, "_leaksee_ws_origin", None) if conn is not None else None
                    if isinstance(ws_origin, str) and ws_origin:
                        set_page_origin(page, ws_origin)
                except Exception:
                    pass
                if before_main is not None:
                    res = before_main(page)
                    if inspect.isawaitable(res):
                        await res

            fastapi_app = _orig_flet_app_factory(main, before_main=_leaksee_before_main, **kwargs)
            return install_leaksee_web_routes(fastapi_app)

        _compat_flet_app._leaksee_patched = True  # type: ignore[attr-defined]
        _fw.app = _compat_flet_app  # type: ignore[assignment]
        try:
            import flet_web.fastapi.serve_fastapi_web_app as _sfw
            _sfw.flet_fastapi.app = _compat_flet_app  # type: ignore[attr-defined]
        except Exception:
            pass
except Exception:
    pass



