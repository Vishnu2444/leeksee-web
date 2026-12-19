"""
Leaksee — Cloud Account, Backup & Local Storage Optimization Service.

Supports:
- Email & Password sign-in/registration via Supabase Auth
- Google OAuth 2.0 PKCE sign-in with web redirect callback
- Full snapshot backup & idempotent restore (profile, categories,
  subcategories, transactions, recurring subscriptions, preferences)
- Local storage optimization by offloading older historical transactions
  to cloud storage with SQLite VACUUM and on-demand restore
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from sqlalchemy import text

from config.settings import APP_BASE_URL, SUPABASE_ANON_KEY, SUPABASE_URL
from database.database import get_engine, get_session
from database.models import (
    Category,
    CategorySource,
    OAuthPKCEState,
    Subcategory,
    Subscription,
    Transaction,
    TransactionType,
    User,
    UserPreference,
    utcnow,
)
from utils.security import (
    assert_record_owner,
    bot_protection,
    decode_jwt_payload_unverified,
    decrypt_sensitive,
    encrypt_sensitive,
    hash_password,
    login_rate_limiter,
    redact_secrets,
    sanitize_update_payload,
    sanitize_user_text,
    trim_sensitive_dict,
    validate_email,
    validate_https_url,
    validate_password_strength,
    validate_public_supabase_key,
    verify_password,
    verify_supabase_jwt_claims,
)
from utils.storage import get_data_dir, get_database_path

logger = logging.getLogger(__name__)

_SECRET_PREF_KEYS = {
    "cloud_access_token",
    "cloud_refresh_token",
    "oauth_pkce_verifier",
    "app_lock_pin_hash",
    "local_auth_accounts",
    "google_client_secret",
}

_ALLOWED_PROFILE_RESTORE_FIELDS = {
    "name",
    "profession",
    "profession_custom",
    "monthly_income_paise",
    "fixed_expenses_paise",
    "currency",
    "is_onboarding_complete",
}


class CloudServiceError(RuntimeError):
    """Raised when a cloud authentication, backup, or storage operation fails."""


def generate_pkce_pair() -> Tuple[str, str]:
    """Generate a cryptographically random PKCE ``(verifier, challenge)`` pair (S256)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def extract_oauth_code(raw: Optional[str]) -> str:
    """
    Extract an OAuth authorization code whether given the bare code,
    a query string (`code=...`), or a full redirect callback URL.
    """
    cleaned = (raw or "").strip()
    if not cleaned:
        return ""
    if "://" in cleaned or "?" in cleaned or cleaned.startswith("/"):
        parsed = urlparse(cleaned)
        qs = parse_qs(parsed.query)
        if not qs.get("code") and parsed.fragment and "?" in parsed.fragment:
            frag_query = parsed.fragment.split("?", 1)[1]
            qs = parse_qs(frag_query)
        code = (qs.get("code") or [""])[0].strip()
        if code:
            return code
    if cleaned.startswith("code="):
        qs = parse_qs(cleaned)
        code = (qs.get("code") or [""])[0].strip()
        if code:
            return code
    return cleaned


def normalize_supabase_url(raw_url: Optional[str]) -> str:
    """
    Normalize a Supabase URL, converting Dashboard URLs such as
    ``https://supabase.com/dashboard/project/<ref>`` into the Project API URL
    ``https://<ref>.supabase.co``.
    """
    cleaned = (raw_url or "").strip().rstrip("/")
    m = re.match(r"^https?://supabase\.com/dashboard/project/([a-z0-9-]+)(?:/.*)?$", cleaned, re.IGNORECASE)
    if m:
        return f"https://{m.group(1)}.supabase.co"
    return cleaned


def resolve_oauth_redirect_url(page_url: Optional[str] = None, *, page: Any = None) -> str:
    """
    Determine the safest OAuth callback URL matching the active browser origin
    unless explicitly pinned via `LEAKSEE_APP_URL` or `RENDER_EXTERNAL_URL`.
    Handles both `http(s)://` URLs and Flet WebSocket `ws(s)://` page URLs.
    """
    return f"{resolve_app_origin(page_url, page=page)}/auth/callback"


def resolve_app_origin(page_url: Optional[str] = None, *, page: Any = None) -> str:
    """
    Return canonical HTTP(S) origin for redirects.

    Priority:
    1. Explicit `LEAKSEE_APP_URL`
    2. Render-provided `RENDER_EXTERNAL_URL`
    3. External proxy origin captured from WebSocket handshake on `page`
    4. `page_url` (converting `ws`/`wss` -> `http`/`https`, upgrading non-local Render hosts to `https`)
    5. `APP_BASE_URL`
    """
    explicit = os.getenv("LEAKSEE_APP_URL", "").strip().rstrip("/")
    if explicit:
        return explicit

    render_ext = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if render_ext:
        return render_ext

    if page is not None:
        try:
            from utils.session_context import get_page_origin
            ws_origin = get_page_origin(page)
            if ws_origin:
                return ws_origin
        except Exception:
            pass

    if page_url:
        parsed = urlparse(page_url.strip())
        scheme_map = {"http": "http", "https": "https", "ws": "http", "wss": "https"}
        mapped_scheme = scheme_map.get(parsed.scheme.lower())
        if mapped_scheme and parsed.netloc:
            host = (parsed.hostname or "").lower()
            is_local = host in {"localhost", "127.0.0.1", "::1"}
            if not is_local and (os.getenv("RENDER") or host.endswith(".onrender.com")):
                mapped_scheme = "https"
            return f"{mapped_scheme}://{parsed.netloc}"
    return APP_BASE_URL.rstrip("/")


class CloudService:
    """Supabase Auth (Email + Google OAuth PKCE), Cloud Backup, and Storage Offload."""

    def _get_pref(self, user_id: Optional[int], key: str, default: Optional[str] = None) -> Optional[str]:
        if not user_id:
            return default
        with get_session() as session:
            pref = (
                session.query(UserPreference)
                .filter(UserPreference.user_id == int(user_id), UserPreference.key == key)
                .first()
            )
            if not pref or pref.value is None:
                return default
            if key in _SECRET_PREF_KEYS:
                try:
                    return decrypt_sensitive(pref.value)
                except ValueError:
                    return default
            return pref.value

    def _set_pref(self, user_id: Optional[int], key: str, value: Optional[str]) -> None:
        if not user_id:
            return
        stored_value = (
            encrypt_sensitive(str(value))
            if (value is not None and key in _SECRET_PREF_KEYS)
            else (str(value) if value is not None else None)
        )
        with get_session() as session:
            pref = (
                session.query(UserPreference)
                .filter(UserPreference.user_id == int(user_id), UserPreference.key == key)
                .first()
            )
            if stored_value is None:
                if pref:
                    session.delete(pref)
            elif pref:
                pref.value = stored_value
            else:
                session.add(UserPreference(user_id=int(user_id), key=key, value=stored_value))
            session.commit()

    def get_supabase_config(self, user_id: Optional[int] = None) -> Tuple[str, str]:
        """Return ``(supabase_url, supabase_anon_key)`` from env or saved preferences."""
        url = normalize_supabase_url(SUPABASE_URL or (self._get_pref(user_id, "supabase_url", "") or ""))
        key = (SUPABASE_ANON_KEY or (self._get_pref(user_id, "supabase_anon_key", "") or "")).strip()
        if key:
            key = validate_public_supabase_key(key)
        return url, key

    def save_supabase_config(self, user_id: Optional[int], url: str, anon_key: str) -> None:
        normalized = normalize_supabase_url(url)
        clean_url = validate_https_url(normalized, allow_localhost=True).rstrip("/")
        clean_key = validate_public_supabase_key(anon_key)
        if user_id:
            self._set_pref(user_id, "supabase_url", clean_url)
            self._set_pref(user_id, "supabase_anon_key", clean_key)

    def is_configured(self, user_id: Optional[int] = None) -> bool:
        url, key = self.get_supabase_config(user_id)
        return bool(url and key)

    def get_session_info(self, user_id: Optional[int]) -> Dict[str, Any]:
        if not user_id:
            return {
                "configured": self.is_configured(None),
                "signed_in": False,
                "email": "",
                "cloud_user_id": "",
                "provider": "email",
            }
        token = self._get_pref(user_id, "cloud_access_token")
        email = self._get_pref(user_id, "cloud_user_email")
        cloud_uid = self._get_pref(user_id, "cloud_user_id")
        provider = self._get_pref(user_id, "cloud_auth_provider", "email")
        return {
            "configured": self.is_configured(user_id),
            "signed_in": bool(token and cloud_uid),
            "email": email or "",
            "cloud_user_id": cloud_uid or "",
            "provider": provider or "email",
        }

    def _headers(self, anon_key: str, access_token: Optional[str] = None) -> Dict[str, str]:
        h = {
            "apikey": anon_key,
            "Content-Type": "application/json",
        }
        if access_token:
            h["Authorization"] = f"Bearer {access_token}"
        return h

    def refresh_access_token(self, user_id: int) -> Dict[str, Any]:
        """Refresh the stored Supabase access token using the encrypted refresh token."""
        url, key = self.get_supabase_config(user_id)
        refresh_tok = self._get_pref(user_id, "cloud_refresh_token") or ""
        provider = self._get_pref(user_id, "cloud_auth_provider", "email") or "email"
        if not url or not key or not refresh_tok:
            raise CloudServiceError("No refresh token available. Please sign in again.")

        resp = httpx.post(
            f"{url}/auth/v1/token?grant_type=refresh_token",
            headers=self._headers(key),
            json={"refresh_token": refresh_tok},
            timeout=12.0,
        )
        if resp.status_code >= 400:
            raise CloudServiceError(f"Session refresh failed: {self._extract_error(resp)}")
        return self._persist_auth_session(user_id, resp.json(), provider)

    def _require_verified_cloud_session(self, user_id: int) -> Tuple[str, str, str, str]:
        """Verify server-side cloud authentication and refresh JWT proactively if expiring."""
        session_info = self.get_session_info(user_id)
        if not session_info["configured"] or not session_info["signed_in"]:
            raise CloudServiceError("Sign in to your Cloud Account to access cloud records.")
        url, key = self.get_supabase_config(user_id)
        token = self._get_pref(user_id, "cloud_access_token") or ""
        cloud_uid = session_info["cloud_user_id"]
        if not token or not cloud_uid:
            raise CloudServiceError("Authentication required.")

        if token.count(".") == 2:
            claims = decode_jwt_payload_unverified(token)
            exp = claims.get("exp")
            needs_refresh = False
            if exp is not None:
                try:
                    if float(exp) - 60.0 <= datetime.now(timezone.utc).timestamp():
                        needs_refresh = True
                except (TypeError, ValueError):
                    pass
            if needs_refresh and self._get_pref(user_id, "cloud_refresh_token"):
                try:
                    self.refresh_access_token(user_id)
                    token = self._get_pref(user_id, "cloud_access_token") or token
                except CloudServiceError:
                    pass
            claims = verify_supabase_jwt_claims(token)
            if str(claims.get("sub", "")) != cloud_uid:
                raise CloudServiceError("Access denied: authenticated token subject mismatch.")
        return url, key, token, cloud_uid

    def set_local_passcode(self, user_id: int, passcode: str) -> None:
        """Hash and store a local app-lock passcode/PIN using salted scrypt."""
        if not passcode or len(passcode.strip()) < 4:
            raise CloudServiceError("Passcode must be at least 4 characters.")
        self._set_pref(user_id, "app_lock_pin_hash", hash_password(passcode.strip()))

    def verify_local_passcode(self, user_id: int, passcode: str) -> bool:
        """Verify local passcode with rate limiting and constant-time scrypt check."""
        actor = f"pin:{user_id}"
        login_rate_limiter.check_allowed(actor)
        stored = self._get_pref(user_id, "app_lock_pin_hash")
        if not stored:
            return False
        if verify_password(passcode.strip(), stored):
            login_rate_limiter.record_success(actor)
            return True
        login_rate_limiter.record_failure(actor)
        return False

    def _persist_auth_session(
        self,
        user_id: Optional[int],
        data: Dict[str, Any],
        provider: str,
        *,
        map_user_profile: bool = True,
    ) -> Dict[str, Any]:
        session_obj = data.get("session") if isinstance(data.get("session"), dict) else {}
        access_token = data.get("access_token") or session_obj.get("access_token") or ""
        refresh_token = data.get("refresh_token") or session_obj.get("refresh_token") or ""
        user_obj = data.get("user") or session_obj.get("user") or {}
        email = user_obj.get("email") or ""
        cloud_uid = user_obj.get("id") or ""
        if not access_token or not cloud_uid:
            raise CloudServiceError("Authentication succeeded, but session tokens were missing. Please verify your email if confirmation is required.")
        if access_token.count(".") == 2:
            verify_supabase_jwt_claims(access_token)

        resolved_user_id = user_id
        if map_user_profile and provider != "local":
            from services.profile_service import ProfileService
            meta = user_obj.get("user_metadata") if isinstance(user_obj.get("user_metadata"), dict) else {}
            display_name = meta.get("full_name") or meta.get("name")
            mapped_user = ProfileService().get_or_create_oauth_user(
                auth_uid=cloud_uid,
                email=email,
                display_name=display_name,
                link_user_id=user_id,
            )
            resolved_user_id = mapped_user.id

        if resolved_user_id:
            self._set_pref(resolved_user_id, "cloud_access_token", access_token)
            self._set_pref(resolved_user_id, "cloud_refresh_token", refresh_token)
            self._set_pref(resolved_user_id, "cloud_user_email", email)
            self._set_pref(resolved_user_id, "cloud_user_id", cloud_uid)
            self._set_pref(resolved_user_id, "cloud_auth_provider", provider)
            self._set_pref(resolved_user_id, "auth_gate_pending", "false")
            if email:
                self._set_pref(resolved_user_id, "user_email", email)

        logger.info(
            "oauth.user.identified provider=%s app_user_id=%s has_auth_uid=%s",
            provider,
            resolved_user_id,
            bool(cloud_uid),
        )

        return trim_sensitive_dict(
            {
                "signed_in": True,
                "user_id": resolved_user_id,
                "email": email,
                "cloud_user_id": cloud_uid,
                "provider": provider,
            }
        )

    def _load_local_accounts(self, user_id: int) -> Dict[str, Dict[str, str]]:
        raw = self._get_pref(user_id, "local_auth_accounts", "")
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    def _save_local_accounts(self, user_id: int, accounts: Dict[str, Dict[str, str]]) -> None:
        self._set_pref(user_id, "local_auth_accounts", json.dumps(accounts))

    def save_google_oauth_client(self, user_id: int, client_id: str, client_secret: str = "") -> None:
        clean_id = (client_id or "").strip()
        if clean_id and len(clean_id) < 12:
            raise ValueError("Invalid Google OAuth Client ID.")
        self._set_pref(user_id, "google_client_id", clean_id or None)
        if client_secret and client_secret.strip():
            self._set_pref(user_id, "google_client_secret", client_secret.strip())

    def get_google_oauth_client(self, user_id: int) -> Tuple[str, str]:
        cid = (os.getenv("GOOGLE_CLIENT_ID") or self._get_pref(user_id, "google_client_id", "") or "").strip()
        csec = (os.getenv("GOOGLE_CLIENT_SECRET") or self._get_pref(user_id, "google_client_secret", "") or "").strip()
        return cid, csec

    def _sign_up_local(self, user_id: int, clean_email: str, password: str) -> Dict[str, Any]:
        accounts = self._load_local_accounts(user_id)
        if clean_email in accounts:
            raise CloudServiceError("An account with this email already exists. Click Sign In instead.")
        local_uid = f"local-{hashlib.sha256(clean_email.encode('utf-8')).hexdigest()[:16]}"
        accounts[clean_email] = {
            "uid": local_uid,
            "password_hash": hash_password(password),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save_local_accounts(user_id, accounts)
        self._set_pref(user_id, "user_email", clean_email)
        return self._persist_auth_session(
            user_id,
            {
                "access_token": f"local-session-{secrets.token_urlsafe(24)}",
                "refresh_token": "",
                "user": {"id": local_uid, "email": clean_email},
            },
            "local",
        )

    def _sign_in_local(self, user_id: int, clean_email: str, password: str, rate_key: str) -> Dict[str, Any]:
        accounts = self._load_local_accounts(user_id)
        acct = accounts.get(clean_email)
        if not acct or not verify_password(password, acct.get("password_hash")):
            login_rate_limiter.record_failure(rate_key)
            raise CloudServiceError("Invalid email or password (register first if this is a new account).")
        login_rate_limiter.record_success(rate_key)
        self._set_pref(user_id, "user_email", clean_email)
        return self._persist_auth_session(
            user_id,
            {
                "access_token": f"local-session-{secrets.token_urlsafe(24)}",
                "refresh_token": "",
                "user": {"id": acct["uid"], "email": clean_email},
            },
            "local",
        )

    def sign_up_email(
        self,
        user_id: int,
        email: str,
        password: str,
        *,
        bot_token: Optional[str] = None,
        bot_answer: Optional[str] = None,
        honeypot: str = "",
    ) -> Dict[str, Any]:
        try:
            clean_email = validate_email(email)
            validate_password_strength(password, min_length=8)
        except ValueError as exc:
            raise CloudServiceError(str(exc)) from exc

        rate_key = f"signup:{user_id}:{clean_email}"
        try:
            login_rate_limiter.check_allowed(rate_key)
        except ValueError as exc:
            raise CloudServiceError(str(exc)) from exc

        if bot_token is not None:
            try:
                bot_protection.verify_submission(
                    token=bot_token,
                    answer=bot_answer or "",
                    honeypot=honeypot,
                )
            except ValueError as exc:
                login_rate_limiter.record_failure(rate_key)
                raise CloudServiceError(str(exc)) from exc

        url, key = self.get_supabase_config(user_id)
        if not url or not key:
            login_rate_limiter.record_success(rate_key)
            return self._sign_up_local(user_id, clean_email, password)

        resp = httpx.post(
            f"{url}/auth/v1/signup",
            headers=self._headers(key),
            json={"email": clean_email, "password": password},
            timeout=12.0,
        )
        if resp.status_code >= 400:
            login_rate_limiter.record_failure(rate_key)
            detail = self._extract_error(resp)
            raise CloudServiceError(f"Sign up failed: {detail}")
        login_rate_limiter.record_success(rate_key)
        self._set_pref(user_id, "user_email", clean_email)
        payload = resp.json()
        if payload.get("access_token") or (isinstance(payload.get("session"), dict) and payload["session"].get("access_token")):
            return self._persist_auth_session(user_id, payload, "email")
        return {
            "signed_in": False,
            "confirmation_required": True,
            "email": clean_email,
            "message": "Account created! Check your inbox to confirm your email, then sign in.",
        }

    def sign_in_email(
        self,
        user_id: int,
        email: str,
        password: str,
        *,
        bot_token: Optional[str] = None,
        bot_answer: Optional[str] = None,
        honeypot: str = "",
    ) -> Dict[str, Any]:
        try:
            clean_email = validate_email(email)
        except ValueError as exc:
            raise CloudServiceError(str(exc)) from exc
        if not password:
            raise CloudServiceError("Email and password are required.")

        rate_key = f"signin:{user_id}:{clean_email}"
        try:
            login_rate_limiter.check_allowed(rate_key)
        except ValueError as exc:
            raise CloudServiceError(str(exc)) from exc

        if bot_token is not None:
            try:
                bot_protection.verify_submission(
                    token=bot_token,
                    answer=bot_answer or "",
                    honeypot=honeypot,
                )
            except ValueError as exc:
                login_rate_limiter.record_failure(rate_key)
                raise CloudServiceError(str(exc)) from exc

        url, key = self.get_supabase_config(user_id)
        if not url or not key:
            return self._sign_in_local(user_id, clean_email, password, rate_key)

        resp = httpx.post(
            f"{url}/auth/v1/token?grant_type=password",
            headers=self._headers(key),
            json={"email": clean_email, "password": password},
            timeout=12.0,
        )
        if resp.status_code >= 400:
            login_rate_limiter.record_failure(rate_key)
            raise CloudServiceError(f"Sign in failed: {self._extract_error(resp)}")
        login_rate_limiter.record_success(rate_key)
        self._set_pref(user_id, "user_email", clean_email)
        return self._persist_auth_session(user_id, resp.json(), "email")

    def _build_google_authorize_url(
        self,
        *,
        user_id: Optional[int],
        cb_url: str,
        challenge: str,
    ) -> Tuple[str, str]:
        """Build OAuth provider authorize URL + mode ('supabase' or 'google_direct')."""
        url, key = self.get_supabase_config(user_id)
        google_cid, _ = self.get_google_oauth_client(user_id)

        if url and key:
            query = urlencode(
                {
                    "provider": "google",
                    "redirect_to": cb_url,
                    "code_challenge": challenge,
                    "code_challenge_method": "s256",
                }
            )
            return f"{url}/auth/v1/authorize?{query}", "supabase"

        if google_cid:
            query = urlencode(
                {
                    "client_id": google_cid,
                    "redirect_uri": cb_url,
                    "response_type": "code",
                    "scope": "openid email profile",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "access_type": "offline",
                    "prompt": "select_account",
                }
            )
            return f"https://accounts.google.com/o/oauth2/v2/auth?{query}", "google_direct"

        raise CloudServiceError(
            "Google Sign-In needs either a Supabase URL + Anon Key OR a Google OAuth Client ID. "
            "Open 'Cloud / Google Setup' below to add yours."
        )

    def prepare_google_oauth_state(
        self,
        user_id: Optional[int] = None,
        redirect_url: Optional[str] = None,
        page_url: Optional[str] = None,
        page: Any = None,
        ttl_seconds: int = 900,
    ) -> Dict[str, str]:
        """Create persistent encrypted one-time PKCE state in DB and return metadata."""
        logger.info("oauth.initiate.started has_uid=%s", bool(user_id))
        raw_redirect = redirect_url.strip() if redirect_url else resolve_oauth_redirect_url(page_url, page=page)
        cb_url = validate_https_url(raw_redirect, allow_localhost=True)
        verifier, challenge = generate_pkce_pair()
        auth_url, mode = self._build_google_authorize_url(
            user_id=user_id,
            cb_url=cb_url,
            challenge=challenge,
        )
        state_token = secrets.token_urlsafe(32)
        now_dt = utcnow()
        exp_dt = now_dt + timedelta(seconds=max(60, ttl_seconds))

        valid_uid: Optional[int] = None
        with get_session() as session:
            session.query(OAuthPKCEState).filter(OAuthPKCEState.expires_at < now_dt).delete()
            if user_id:
                u = session.get(User, int(user_id))
                if u is not None:
                    valid_uid = u.id
            session.add(
                OAuthPKCEState(
                    state_token=state_token,
                    code_verifier=encrypt_sensitive(verifier),
                    provider=mode,
                    redirect_uri=cb_url,
                    user_id=valid_uid,
                    created_at=now_dt,
                    expires_at=exp_dt,
                )
            )
            session.commit()

        if valid_uid:
            self._set_pref(valid_uid, "oauth_pkce_verifier", verifier)
            self._set_pref(valid_uid, "oauth_redirect_uri", cb_url)
            self._set_pref(valid_uid, "oauth_pkce_mode", mode)

        logger.info(
            "oauth.authorize_url.generated sid_prefix=%s mode=%s redirect_uri=%s",
            state_token[:8],
            mode,
            cb_url,
        )

        return {
            "state_token": state_token,
            "authorize_url": auth_url,
            "redirect_uri": cb_url,
            "mode": mode,
        }

    def get_oauth_authorize_url_for_state(self, state_token: str) -> str:
        """Reconstruct Google OAuth authorize URL for a pending ``state_token``."""
        clean_state = (state_token or "").strip()
        if not clean_state:
            logger.warning("oauth.pkce_state.lookup sid_prefix=missing found=False")
            raise CloudServiceError("Missing OAuth state token.")
        with get_session() as session:
            rec = session.get(OAuthPKCEState, clean_state)
            is_expired = bool(rec is not None and rec.expires_at < utcnow())
            logger.info(
                "oauth.pkce_state.lookup sid_prefix=%s found=%s expired=%s",
                clean_state[:8],
                rec is not None,
                is_expired,
            )
            if rec is None or is_expired:
                raise CloudServiceError("OAuth session expired. Please try Google Sign-In again.")
            verifier = decrypt_sensitive(rec.code_verifier)
            digest = hashlib.sha256(verifier.encode("ascii")).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
            cb_url = rec.redirect_uri or f"{APP_BASE_URL}/auth/callback"
            uid = rec.user_id
        auth_url, _ = self._build_google_authorize_url(user_id=uid, cb_url=cb_url, challenge=challenge)
        return auth_url

    def start_google_oauth(
        self,
        user_id: Optional[int],
        redirect_url: Optional[str] = None,
        page_url: Optional[str] = None,
    ) -> str:
        """Build Google OAuth PKCE authorization URL and persist the code verifier."""
        prepared = self.prepare_google_oauth_state(
            user_id=user_id,
            redirect_url=redirect_url,
            page_url=page_url,
        )
        return prepared["authorize_url"]

    def _complete_pkce_exchange(
        self,
        *,
        auth_code: str,
        verifier: str,
        mode: str,
        redirect_uri: Optional[str],
        user_id: Optional[int],
    ) -> Dict[str, Any]:
        clean_code = extract_oauth_code(auth_code)
        if not clean_code:
            logger.warning("oauth.token_exchange.failed stage=validate_code reason=missing_code")
            raise CloudServiceError("Authorization code is missing.")

        url, key = self.get_supabase_config(user_id)
        logger.info(
            "oauth.token_exchange.started mode=%s has_verifier=%s",
            mode,
            bool(verifier),
        )

        if mode == "google_direct" or not (url and key):
            google_cid, google_secret = self.get_google_oauth_client(user_id)
            if not google_cid:
                logger.warning("oauth.token_exchange.failed stage=config mode=google_direct reason=missing_client_id")
                raise CloudServiceError("Google OAuth Client ID or Supabase config is missing.")
            cb_url = redirect_uri or f"{APP_BASE_URL}/auth/callback"
            token_data: Dict[str, str] = {
                "client_id": google_cid,
                "code": clean_code,
                "code_verifier": verifier,
                "redirect_uri": cb_url,
                "grant_type": "authorization_code",
            }
            if google_secret:
                token_data["client_secret"] = google_secret
            resp = httpx.post("https://oauth2.googleapis.com/token", data=token_data, timeout=12.0)
            if resp.status_code >= 400:
                err_msg = self._extract_error(resp)
                logger.warning(
                    "oauth.token_exchange.failed stage=google_token mode=google_direct status=%s err=%s",
                    resp.status_code,
                    err_msg,
                )
                raise CloudServiceError(f"Google OAuth exchange failed: {err_msg}")
            logger.info("oauth.token_exchange.succeeded mode=google_direct status=%s", resp.status_code)
            tok_json = resp.json()
            access_tok = tok_json.get("access_token") or ""
            info_resp = httpx.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_tok}"},
                timeout=12.0,
            )
            if info_resp.status_code >= 400:
                logger.warning("oauth.token_exchange.failed stage=google_userinfo status=%s", info_resp.status_code)
                raise CloudServiceError("Could not fetch Google user profile.")
            uinfo = info_resp.json()
            email = uinfo.get("email") or ""
            return self._persist_auth_session(
                user_id,
                {
                    "access_token": access_tok,
                    "refresh_token": tok_json.get("refresh_token", ""),
                    "user": {"id": uinfo.get("id") or f"google-{email}", "email": email},
                },
                "google",
            )

        resp = httpx.post(
            f"{url}/auth/v1/token?grant_type=pkce",
            headers=self._headers(key),
            json={"auth_code": clean_code, "code_verifier": verifier},
            timeout=12.0,
        )
        if resp.status_code >= 400:
            err_msg = self._extract_error(resp)
            logger.warning(
                "oauth.token_exchange.failed stage=supabase_token mode=supabase status=%s err=%s",
                resp.status_code,
                err_msg,
            )
            raise CloudServiceError(f"Google OAuth exchange failed: {err_msg}")
        logger.info("oauth.token_exchange.succeeded mode=supabase status=%s", resp.status_code)
        return self._persist_auth_session(user_id, resp.json(), "google")

    def exchange_oauth_code_by_state(self, state_token: str, auth_code: str) -> Dict[str, Any]:
        """Consume a one-time persistent PKCE ``state_token`` and exchange ``auth_code``."""
        clean_state = (state_token or "").strip()
        if not clean_state:
            logger.warning("oauth.pkce_verifier.missing reason=empty_state_token")
            raise CloudServiceError("OAuth state token is missing.")
        now_dt = utcnow()
        with get_session() as session:
            rec = session.get(OAuthPKCEState, clean_state)
            if rec is None:
                logger.warning("oauth.pkce_verifier.missing sid_prefix=%s reason=state_not_found", clean_state[:8])
                raise CloudServiceError("OAuth session expired or already used. Please start Google Sign-In again.")
            verifier = decrypt_sensitive(rec.code_verifier)
            mode = rec.provider or "supabase"
            cb_url = rec.redirect_uri
            uid = rec.user_id
            expired = rec.expires_at < now_dt
            session.delete(rec)
            session.commit()
        if expired:
            logger.warning("oauth.pkce_verifier.missing sid_prefix=%s reason=state_expired", clean_state[:8])
            raise CloudServiceError("OAuth session expired. Please start Google Sign-In again.")
        logger.info("oauth.pkce_verifier.found sid_prefix=%s mode=%s", clean_state[:8], mode)
        if uid:
            self._set_pref(uid, "oauth_pkce_verifier", None)
        return self._complete_pkce_exchange(
            auth_code=auth_code,
            verifier=verifier,
            mode=mode,
            redirect_uri=cb_url,
            user_id=uid,
        )

    def exchange_oauth_code(self, user_id: int, auth_code: str) -> Dict[str, Any]:
        """Complete PKCE OAuth flow by exchanging ``auth_code`` for Supabase tokens."""
        verifier = self._get_pref(user_id, "oauth_pkce_verifier")
        if not verifier:
            raise CloudServiceError("OAuth session expired or not initiated. Please start Google Sign-In again.")

        mode = self._get_pref(user_id, "oauth_pkce_mode", "supabase") or "supabase"
        cb_url = self._get_pref(user_id, "oauth_redirect_uri", f"{APP_BASE_URL}/auth/callback")
        self._set_pref(user_id, "oauth_pkce_verifier", None)
        return self._complete_pkce_exchange(
            auth_code=auth_code,
            verifier=verifier,
            mode=mode,
            redirect_uri=cb_url,
            user_id=user_id,
        )

    def send_password_reset(self, user_id: int, email: str, page_url: Optional[str] = None) -> str:
        """Request a Supabase password reset email (or report local-only status)."""
        try:
            clean_email = validate_email(email)
        except ValueError as exc:
            raise CloudServiceError(str(exc)) from exc

        rate_key = f"reset:{user_id}:{clean_email}"
        try:
            login_rate_limiter.check_allowed(rate_key)
        except ValueError as exc:
            raise CloudServiceError(str(exc)) from exc

        url, key = self.get_supabase_config(user_id)
        if not url or not key:
            raise CloudServiceError(
                "Local accounts are stored encrypted on this device; register a new local account or connect Supabase to use email password reset."
            )

        redirect_to = resolve_oauth_redirect_url(page_url)
        resp = httpx.post(
            f"{url}/auth/v1/recover",
            headers=self._headers(key),
            json={"email": clean_email},
            params={"redirect_to": redirect_to},
            timeout=12.0,
        )
        if resp.status_code >= 400:
            login_rate_limiter.record_failure(rate_key)
            raise CloudServiceError(f"Password reset failed: {self._extract_error(resp)}")
        login_rate_limiter.record_success(rate_key)
        return f"Password reset email sent to {clean_email}."

    def set_remember_me(self, user_id: int, remember: bool) -> None:
        self._set_pref(user_id, "auth_remember_me", "true" if remember else "false")

    def get_remember_me(self, user_id: int) -> bool:
        return (self._get_pref(user_id, "auth_remember_me", "true") or "true").lower() == "true"

    def sign_out(self, user_id: int) -> None:
        for k in (
            "cloud_access_token",
            "cloud_refresh_token",
            "cloud_user_email",
            "cloud_user_id",
            "cloud_auth_provider",
            "oauth_pkce_verifier",
        ):
            self._set_pref(user_id, k, None)

    # ------------------------------------------------------------------
    # Full Cloud Backup & Idempotent Restore
    # ------------------------------------------------------------------

    def build_backup_payload(self, user_id: int) -> Dict[str, Any]:
        """Serialize user profile, categories, subcategories, transactions, subscriptions, and preferences."""
        with get_session() as session:
            user = session.get(User, user_id)
            if not user:
                raise CloudServiceError("User profile not found.")

            categories = session.query(Category).filter(Category.user_id == user_id).all()
            cat_ids = [c.id for c in categories]
            subcategories = (
                session.query(Subcategory).filter(Subcategory.category_id.in_(cat_ids)).all()
                if cat_ids
                else []
            )
            transactions = session.query(Transaction).filter(Transaction.user_id == user_id).all()
            subscriptions = session.query(Subscription).filter(Subscription.user_id == user_id).all()
            preferences = (
                session.query(UserPreference)
                .filter(UserPreference.user_id == user_id)
                .all()
            )

            cat_name_by_id = {c.id: c.name for c in categories}
            sub_name_by_id = {s.id: s.name for s in subcategories}

            return {
                "schema_version": 2,
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "profile": {
                    "name": user.name,
                    "profession": user.profession,
                    "profession_custom": user.profession_custom,
                    "monthly_income_paise": user.monthly_income_paise,
                    "fixed_expenses_paise": user.fixed_expenses_paise,
                    "currency": user.currency,
                    "is_onboarding_complete": user.is_onboarding_complete,
                },
                "categories": [
                    {
                        "name": c.name,
                        "color": c.color,
                        "icon": c.icon,
                        "source": c.source.value if hasattr(c.source, "value") else str(c.source),
                        "monthly_budget_paise": c.monthly_budget_paise,
                        "is_active": c.is_active,
                    }
                    for c in categories
                ],
                "subcategories": [
                    {
                        "category_name": cat_name_by_id.get(s.category_id, ""),
                        "name": s.name,
                        "source": s.source.value if hasattr(s.source, "value") else str(s.source),
                        "monthly_budget_paise": s.monthly_budget_paise,
                        "is_active": s.is_active,
                    }
                    for s in subcategories
                ],
                "transactions": [
                    {
                        "category_name": cat_name_by_id.get(t.category_id) if t.category_id else None,
                        "subcategory_name": sub_name_by_id.get(t.subcategory_id) if t.subcategory_id else None,
                        "amount_paise": t.amount_paise,
                        "transaction_type": (
                            t.transaction_type.value
                            if hasattr(t.transaction_type, "value")
                            else str(t.transaction_type)
                        ),
                        "description": t.description,
                        "transaction_date": t.transaction_date.isoformat(),
                        "notes": t.notes,
                    }
                    for t in transactions
                ],
                "subscriptions": [
                    {
                        "name": s.name,
                        "amount_paise": s.amount_paise,
                        "billing_cycle": s.billing_cycle,
                        "next_due_date": s.next_due_date.isoformat(),
                        "category_name": cat_name_by_id.get(s.category_id) if s.category_id else None,
                        "subcategory_name": sub_name_by_id.get(s.subcategory_id) if s.subcategory_id else None,
                        "status": s.status,
                        "auto_log": s.auto_log,
                        "last_logged_date": s.last_logged_date.isoformat() if s.last_logged_date else None,
                        "notes": s.notes,
                    }
                    for s in subscriptions
                ],
                "preferences": [
                    {"key": p.key, "value": p.value}
                    for p in preferences
                    if p.key not in _SECRET_PREF_KEYS
                ],
            }

    def backup_to_cloud(self, user_id: int) -> Dict[str, Any]:
        """Upload full snapshot to Supabase Cloud (requiring an active verified cloud session)."""
        url, key, token, cloud_uid = self._require_verified_cloud_session(user_id)
        session_info = self.get_session_info(user_id)
        payload = self.build_backup_payload(user_id)

        headers = self._headers(key, token)
        headers["Prefer"] = "resolution=merge-duplicates,return=representation"
        body = {
            "user_uid": cloud_uid,
            "email": session_info["email"],
            "payload": payload,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

        resp = None
        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                resp = httpx.post(
                    f"{url}/rest/v1/leaksee_backups",
                    params={"on_conflict": "user_uid"},
                    headers=headers,
                    json=body,
                    timeout=15.0,
                )
                if resp.status_code >= 500 and attempt == 0:
                    continue
                break
            except httpx.RequestError as exc:
                last_exc = exc
                if attempt == 0:
                    continue
                raise CloudServiceError(f"Network error during cloud sync: {exc}") from exc

        if resp is None:
            raise CloudServiceError(f"Cloud sync failed: {last_exc or 'No response'}")

        if resp.status_code >= 400:
            err_detail = self._extract_error(resp)
            if resp.status_code == 404 or "PGRST205" in err_detail or "leaksee_backups" in err_detail.lower():
                raise CloudServiceError(
                    "Supabase 'leaksee_backups' table is missing. Run supabase/migrations/001_rls_security.sql in Supabase SQL Editor."
                )
            raise CloudServiceError(f"Cloud backup upload failed: {err_detail}")

        now_lbl = datetime.now().strftime("today, %I:%M %p").replace(" 0", " ")
        self._set_pref(user_id, "last_cloud_sync_timestamp", now_lbl)
        return {
            "synced_at": now_lbl,
            "categories": len(payload["categories"]),
            "subcategories": len(payload["subcategories"]),
            "transactions": len(payload["transactions"]),
            "subscriptions": len(payload["subscriptions"]),
        }

    def restore_from_cloud(self, user_id: int, snapshot: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
        """Fetch latest Supabase backup (or use ``snapshot``) and restore data idempotently."""
        if snapshot is None:
            url, key, token, cloud_uid = self._require_verified_cloud_session(user_id)

            resp = httpx.get(
                f"{url}/rest/v1/leaksee_backups",
                params={
                    "user_uid": f"eq.{cloud_uid}",
                    "select": "payload",
                    "order": "updated_at.desc",
                    "limit": "1",
                },
                headers=self._headers(key, token),
                timeout=15.0,
            )
            if resp.status_code >= 400:
                raise CloudServiceError(f"Cloud restore fetch failed: {self._extract_error(resp)}")
            rows = resp.json()
            if not rows:
                raise CloudServiceError("No cloud backup snapshot found for this account.")
            snapshot = rows[0].get("payload") or {}

        restored_counts = {"categories": 0, "subcategories": 0, "transactions": 0, "subscriptions": 0, "preferences": 0}
        with get_session() as session:
            user = session.get(User, user_id)
            if not user:
                raise CloudServiceError("Local user profile not found.")
            assert_record_owner(user.id, user_id, resource="user profile")

            prof = snapshot.get("profile") or {}
            if prof:
                # Filter through field allowlist so immutable keys (id, role, etc.) cannot tamper
                safe_prof = sanitize_update_payload(
                    {k: v for k, v in prof.items() if k in _ALLOWED_PROFILE_RESTORE_FIELDS},
                    allowed_fields=_ALLOWED_PROFILE_RESTORE_FIELDS,
                )
                user.name = sanitize_user_text(safe_prof.get("name"), max_length=100, field="Name") or user.name
                user.profession = sanitize_user_text(safe_prof.get("profession"), max_length=100, field="Profession") or user.profession
                user.profession_custom = safe_prof.get("profession_custom")
                user.monthly_income_paise = safe_prof.get("monthly_income_paise")
                user.fixed_expenses_paise = safe_prof.get("fixed_expenses_paise")
                user.currency = safe_prof.get("currency") or user.currency
                user.is_onboarding_complete = bool(safe_prof.get("is_onboarding_complete", user.is_onboarding_complete))

            # Categories
            existing_cats = {
                c.name.lower(): c
                for c in session.query(Category).filter(Category.user_id == user_id).all()
            }
            for item in snapshot.get("categories", []):
                cname = (item.get("name") or "").strip()
                if not cname:
                    continue
                if cname.lower() not in existing_cats:
                    src_val = item.get("source") or CategorySource.USER.value
                    try:
                        src_enum = CategorySource(src_val)
                    except ValueError:
                        src_enum = CategorySource.USER
                    cat_obj = Category(
                        user_id=user_id,
                        name=cname,
                        color=item.get("color"),
                        icon=item.get("icon"),
                        source=src_enum,
                        monthly_budget_paise=item.get("monthly_budget_paise"),
                        is_active=bool(item.get("is_active", True)),
                    )
                    session.add(cat_obj)
                    session.flush()
                    existing_cats[cname.lower()] = cat_obj
                    restored_counts["categories"] += 1

            # Subcategories
            existing_subs: Dict[Tuple[int, str], Subcategory] = {}
            cat_ids = [c.id for c in existing_cats.values()]
            if cat_ids:
                for sc in session.query(Subcategory).filter(Subcategory.category_id.in_(cat_ids)).all():
                    existing_subs[(sc.category_id, sc.name.lower())] = sc

            for item in snapshot.get("subcategories", []):
                cat_obj = existing_cats.get((item.get("category_name") or "").lower())
                sname = (item.get("name") or "").strip()
                if not cat_obj or not sname:
                    continue
                if (cat_obj.id, sname.lower()) not in existing_subs:
                    sc_obj = Subcategory(
                        category_id=cat_obj.id,
                        name=sname,
                        monthly_budget_paise=item.get("monthly_budget_paise"),
                        is_active=bool(item.get("is_active", True)),
                    )
                    session.add(sc_obj)
                    session.flush()
                    existing_subs[(cat_obj.id, sname.lower())] = sc_obj
                    restored_counts["subcategories"] += 1

            # Transactions (deduplicated by signature)
            existing_txns = {
                (
                    t.transaction_date.isoformat(),
                    t.transaction_type.value if hasattr(t.transaction_type, "value") else str(t.transaction_type),
                    t.amount_paise,
                    t.description or "",
                )
                for t in session.query(Transaction).filter(Transaction.user_id == user_id).all()
            }
            for item in snapshot.get("transactions", []):
                t_date_str = item.get("transaction_date")
                if not t_date_str:
                    continue
                t_type_str = item.get("transaction_type", "EXPENSE")
                amt = int(item.get("amount_paise") or 0)
                desc = item.get("description") or ""
                sig = (t_date_str, t_type_str, amt, desc)
                if sig in existing_txns or amt <= 0:
                    continue
                cat_obj = existing_cats.get((item.get("category_name") or "").lower())
                sub_obj = (
                    existing_subs.get((cat_obj.id, (item.get("subcategory_name") or "").lower()))
                    if cat_obj
                    else None
                )
                session.add(
                    Transaction(
                        user_id=user_id,
                        category_id=cat_obj.id if cat_obj else None,
                        subcategory_id=sub_obj.id if sub_obj else None,
                        amount_paise=amt,
                        transaction_type=TransactionType(t_type_str),
                        description=desc or None,
                        transaction_date=date.fromisoformat(t_date_str),
                        notes=item.get("notes"),
                    )
                )
                existing_txns.add(sig)
                restored_counts["transactions"] += 1

            # Subscriptions (deduplicated by name+cycle+amount)
            existing_sub_sigs = {
                (s.name.lower(), s.billing_cycle, s.amount_paise)
                for s in session.query(Subscription).filter(Subscription.user_id == user_id).all()
            }
            for item in snapshot.get("subscriptions", []):
                sname = (item.get("name") or "").strip()
                cycle = item.get("billing_cycle") or "MONTHLY"
                amt = int(item.get("amount_paise") or 0)
                if not sname or amt <= 0 or (sname.lower(), cycle, amt) in existing_sub_sigs:
                    continue
                cat_obj = existing_cats.get((item.get("category_name") or "").lower())
                sub_obj = (
                    existing_subs.get((cat_obj.id, (item.get("subcategory_name") or "").lower()))
                    if cat_obj
                    else None
                )
                last_log = item.get("last_logged_date")
                session.add(
                    Subscription(
                        user_id=user_id,
                        name=sname,
                        amount_paise=amt,
                        billing_cycle=cycle,
                        next_due_date=date.fromisoformat(item["next_due_date"]),
                        category_id=cat_obj.id if cat_obj else None,
                        subcategory_id=sub_obj.id if sub_obj else None,
                        status=item.get("status", "ACTIVE"),
                        auto_log=bool(item.get("auto_log", True)),
                        last_logged_date=date.fromisoformat(last_log) if last_log else None,
                        notes=item.get("notes"),
                    )
                )
                existing_sub_sigs.add((sname.lower(), cycle, amt))
                restored_counts["subscriptions"] += 1

            # Preferences
            for item in snapshot.get("preferences", []):
                pkey = item.get("key")
                if not pkey or pkey in _SECRET_PREF_KEYS:
                    continue
                pval = item.get("value")
                pref = (
                    session.query(UserPreference)
                    .filter(UserPreference.user_id == user_id, UserPreference.key == pkey)
                    .first()
                )
                if pref:
                    pref.value = pval
                else:
                    session.add(UserPreference(user_id=user_id, key=pkey, value=pval))
                restored_counts["preferences"] += 1

            session.commit()
        return restored_counts

    # ------------------------------------------------------------------
    # Local Storage Optimization (Offload Historical Transactions & Restore)
    # ------------------------------------------------------------------

    def _archive_file_path(self) -> Path:
        return get_data_dir() / "leaksee_offloaded_archive.json"

    def get_storage_stats(self, user_id: int, older_than_days: int = 90) -> Dict[str, Any]:
        cutoff = date.today() - timedelta(days=older_than_days)
        db_bytes = 0
        if get_engine().dialect.name == "sqlite":
            db_path = get_database_path()
            db_bytes = db_path.stat().st_size if db_path.exists() else 0

        with get_session() as session:
            txns = session.query(Transaction).filter(Transaction.user_id == user_id).all()
            total_local = len(txns)
            offloadable = sum(1 for t in txns if t.transaction_date < cutoff)
            oldest = min((t.transaction_date for t in txns), default=None)

        archived_count = int(self._get_pref(user_id, "cloud_archived_txn_count", "0") or 0)
        return {
            "db_size_bytes": db_bytes,
            "total_local_transactions": total_local,
            "offloadable_count": offloadable,
            "archived_count": archived_count,
            "cutoff_date": cutoff.isoformat(),
            "oldest_local_date": oldest.isoformat() if oldest else None,
        }

    def offload_old_transactions(
        self,
        user_id: int,
        older_than_days: int = 90,
        allow_local_archive: bool = True,
    ) -> Dict[str, Any]:
        """
        Archive transactions older than ``older_than_days`` to Supabase Cloud
        (or local cold archive JSON when offline/unconfigured and ``allow_local_archive=True``),
        then delete them from SQLite and VACUUM to reclaim disk space.
        """
        cutoff = date.today() - timedelta(days=older_than_days)
        session_info = self.get_session_info(user_id)
        use_cloud = session_info["configured"] and session_info["signed_in"]

        if not use_cloud and not allow_local_archive:
            raise CloudServiceError("Sign in to your Cloud Account before offloading historical transactions.")

        with get_session() as session:
            old_txns = (
                session.query(Transaction)
                .filter(Transaction.user_id == user_id, Transaction.transaction_date < cutoff)
                .order_by(Transaction.transaction_date.asc(), Transaction.id.asc())
                .all()
            )
            if not old_txns:
                return {"offloaded_count": 0, "cutoff_date": cutoff.isoformat(), "mode": "none"}

            cats = {c.id: c.name for c in session.query(Category).filter(Category.user_id == user_id).all()}
            cat_ids = list(cats.keys())
            subs = (
                {s.id: s.name for s in session.query(Subcategory).filter(Subcategory.category_id.in_(cat_ids)).all()}
                if cat_ids
                else {}
            )

            batch = [
                {
                    "category_name": cats.get(t.category_id) if t.category_id else None,
                    "subcategory_name": subs.get(t.subcategory_id) if t.subcategory_id else None,
                    "amount_paise": t.amount_paise,
                    "transaction_type": (
                        t.transaction_type.value
                        if hasattr(t.transaction_type, "value")
                        else str(t.transaction_type)
                    ),
                    "description": t.description,
                    "transaction_date": t.transaction_date.isoformat(),
                    "notes": t.notes,
                }
                for t in old_txns
            ]

            if use_cloud:
                url, key, token, cloud_uid = self._require_verified_cloud_session(user_id)
                resp = httpx.post(
                    f"{url}/rest/v1/leaksee_archived_transactions",
                    headers=self._headers(key, token),
                    json={
                        "user_uid": cloud_uid,
                        "cutoff_date": cutoff.isoformat(),
                        "transactions": batch,
                        "archived_at": datetime.now(timezone.utc).isoformat(),
                    },
                    timeout=15.0,
                )
                if resp.status_code >= 400:
                    raise CloudServiceError(f"Cloud archive upload failed: {self._extract_error(resp)}")
                mode = "supabase"
            else:
                archive_path = self._archive_file_path()
                existing_archive: List[Dict[str, Any]] = []
                if archive_path.exists():
                    try:
                        raw_archive = decrypt_sensitive(archive_path.read_text(encoding="utf-8"))
                        existing_archive = json.loads(raw_archive)
                    except Exception:
                        existing_archive = []
                existing_sigs = {
                    (x.get("transaction_date"), x.get("transaction_type"), x.get("amount_paise"), x.get("description") or "")
                    for x in existing_archive
                }
                for item in batch:
                    sig = (
                        item.get("transaction_date"),
                        item.get("transaction_type"),
                        item.get("amount_paise"),
                        item.get("description") or "",
                    )
                    if sig not in existing_sigs:
                        existing_archive.append(item)
                        existing_sigs.add(sig)
                encrypted_archive = encrypt_sensitive(json.dumps(existing_archive, indent=2))
                archive_path.write_text(encrypted_archive, encoding="utf-8")
                mode = "local_archive"

            for t in old_txns:
                session.delete(t)
            session.commit()

        # Reclaim SQLite space (PostgreSQL handles vacuuming automatically)
        if get_engine().dialect.name == "sqlite":
            try:
                with get_engine().connect() as conn:
                    conn.execute(text("VACUUM"))
            except Exception as exc:
                logger.debug("SQLite VACUUM skipped: %s", exc)

        prev_archived = int(self._get_pref(user_id, "cloud_archived_txn_count", "0") or 0)
        self._set_pref(user_id, "cloud_archived_txn_count", str(prev_archived + len(batch)))
        self._set_pref(user_id, "cloud_archived_cutoff_date", cutoff.isoformat())
        return {"offloaded_count": len(batch), "cutoff_date": cutoff.isoformat(), "mode": mode}

    def restore_offloaded_transactions(self, user_id: int) -> Dict[str, int]:
        """Restore previously offloaded transactions from Supabase Cloud or local archive."""
        session_info = self.get_session_info(user_id)
        use_cloud = session_info["configured"] and session_info["signed_in"]
        archived_rows: List[Dict[str, Any]] = []

        if use_cloud:
            url, key, token, cloud_uid = self._require_verified_cloud_session(user_id)
            resp = httpx.get(
                f"{url}/rest/v1/leaksee_archived_transactions",
                params={"user_uid": f"eq.{cloud_uid}", "select": "transactions"},
                headers=self._headers(key, token),
                timeout=15.0,
            )
            if resp.status_code >= 400:
                raise CloudServiceError(f"Failed to fetch cloud archive: {self._extract_error(resp)}")
            for record in resp.json():
                archived_rows.extend(record.get("transactions") or [])
        else:
            archive_path = self._archive_file_path()
            if archive_path.exists():
                decrypted = decrypt_sensitive(archive_path.read_text(encoding="utf-8"))
                archived_rows = json.loads(decrypted)

        if not archived_rows:
            return {"restored_count": 0}

        res = self.restore_from_cloud(user_id, snapshot={"transactions": archived_rows})
        if not use_cloud and self._archive_file_path().exists():
            self._archive_file_path().unlink(missing_ok=True)
        self._set_pref(user_id, "cloud_archived_txn_count", "0")
        return {"restored_count": res["transactions"]}

    @staticmethod
    def _extract_error(resp: httpx.Response) -> str:
        try:
            body = resp.json()
            msg = body.get("error_description") or body.get("msg") or body.get("message") or resp.text
            return redact_secrets(str(msg))
        except Exception:
            return redact_secrets(resp.text or f"HTTP {resp.status_code}")
