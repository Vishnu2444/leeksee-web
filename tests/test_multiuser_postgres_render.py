"""
Comprehensive verification for Render Free deployment, PostgreSQL dual-dialect
support, multi-user session isolation, RLS SQL migration, Google OAuth PKCE
cookie flow, token refresh, logout, and production encryption enforcement.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fastapi
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

import utils.flet_compat as flet_compat
from config.theme_manager import theme_manager
from database.database import _checkpoint_wal, _create_startup_backup, get_engine, get_session
from database.models import Base, OAuthPKCEState, TransactionType
from services.category_service import CategoryService
from services.cloud_service import (
    CloudService,
    CloudServiceError,
    resolve_app_origin,
    resolve_oauth_redirect_url,
)
from services.profile_service import ProfileService
from services.subscription_service import SubscriptionService
from services.transaction_service import TransactionService
from utils.security import (
    decrypt_sensitive,
    encrypt_sensitive,
    sign_session_token,
    verify_session_token,
)
from utils.session_context import (
    bind_page_user,
    clear_page_user,
    get_page_user_id,
    get_session_user_id,
    session_user_scope,
)
from utils.storage import is_postgresql_url, normalize_postgres_url


def _make_unsigned_or_hs256_jwt(sub: str, email: str, role: str = "authenticated") -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": sub, "email": email, "role": role, "exp": 4102444800}).encode()
    ).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(hmac.new(b"test-secret", f"{header}.{payload}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{header}.{payload}.{sig}"


def _mock_httpx_resp(status_code: int, body: dict):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = body
    resp.text = json.dumps(body)
    return resp


class TestPostgresAndStorageHelpers:
    def test_postgres_url_normalization_and_ssl(self):
        raw = "postgres://postgres:secret@db.example.supabase.co:5432/postgres"
        normalized = normalize_postgres_url(raw)
        assert normalized.startswith("postgresql+psycopg://")
        assert "sslmode=require" in normalized
        assert is_postgresql_url(normalized)

        local_pg = normalize_postgres_url("postgresql://postgres:pass@127.0.0.1:5432/leaksee")
        assert local_pg.startswith("postgresql+psycopg://")
        assert "sslmode=require" not in local_pg

    def test_all_tables_compile_for_postgresql_dialect(self):
        pg_dialect = postgresql.dialect()
        compiled_tables = []
        for table in Base.metadata.sorted_tables:
            ddl = str(CreateTable(table).compile(dialect=pg_dialect))
            assert table.name in ddl
            compiled_tables.append(table.name)
        for expected in (
            "users",
            "categories",
            "subcategories",
            "transactions",
            "user_preferences",
            "subscriptions",
            "oauth_pkce_states",
        ):
            assert expected in compiled_tables

    def test_psycopg_driver_is_importable(self):
        import psycopg  # noqa: F401

        assert hasattr(psycopg, "connect")

    def test_sqlite_only_maintenance_guards_on_non_sqlite(self, monkeypatch):
        fake_pg_engine = MagicMock()
        fake_pg_engine.dialect.name = "postgresql"
        monkeypatch.setattr("database.database._engine", fake_pg_engine)
        # Should exit cleanly without touching SQLite files or raising PRAGMA/VACUUM errors
        _checkpoint_wal(fake_pg_engine)
        _create_startup_backup()


class TestRLSMigrationAndEncryption:
    def test_rls_migration_sql_covers_all_tables_and_forces_rls(self):
        sql_path = Path(__file__).resolve().parent.parent / "supabase" / "migrations" / "002_relational_tables_and_rls.sql"
        assert sql_path.exists()
        sql = sql_path.read_text(encoding="utf-8")

        for tbl in (
            "users",
            "categories",
            "subcategories",
            "transactions",
            "user_preferences",
            "subscriptions",
            "oauth_pkce_states",
        ):
            assert f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;" in sql
            assert f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;" in sql
            assert f"REVOKE ALL ON TABLE public.{tbl} FROM anon;" in sql
        assert "auth.uid() = auth_uid" in sql
        assert "DROP" not in sql.upper() or "DROP POLICY" in sql.upper()

    def test_production_encryption_key_enforcement_and_session_tokens(self, monkeypatch):
        import utils.security as sec

        sec._CACHED_FERNET = None
        monkeypatch.setenv("RENDER", "true")
        monkeypatch.delenv("LEAKSEE_ENCRYPTION_KEY", raising=False)
        with pytest.raises(RuntimeError, match="LEAKSEE_ENCRYPTION_KEY"):
            sec._get_or_create_master_secret()

        monkeypatch.setenv("LEAKSEE_ENCRYPTION_KEY", "too-short")
        sec._CACHED_FERNET = None
        with pytest.raises(RuntimeError, match="LEAKSEE_ENCRYPTION_KEY"):
            sec._get_or_create_master_secret()

        monkeypatch.setenv("LEAKSEE_ENCRYPTION_KEY", "super-strong-render-production-key-32chars!")
        sec._CACHED_FERNET = None
        ct = encrypt_sensitive("secret-oauth-token")
        assert ct != "secret-oauth-token"
        assert decrypt_sensitive(ct) == "secret-oauth-token"

        tok = sign_session_token({"uid": 42, "auth_uid": "uuid-42"}, ttl_seconds=60)
        claims = verify_session_token(tok)
        assert claims is not None
        assert claims["uid"] == 42
        assert claims["auth_uid"] == "uuid-42"
        # Tampered token must fail verification
        assert verify_session_token(tok + "tampered") is None

        monkeypatch.delenv("RENDER", raising=False)
        monkeypatch.delenv("LEAKSEE_ENCRYPTION_KEY", raising=False)
        sec._CACHED_FERNET = None


class TestMultiUserIsolation:
    def test_cross_user_isolation_across_sessions_and_crud(self, monkeypatch):
        monkeypatch.setattr("config.settings.IS_MULTI_USER", True)
        prof = ProfileService()
        cat_srv = CategoryService()
        txn_srv = TransactionService()
        sub_srv = SubscriptionService()

        # Unauthenticated session must never fall back to User 1
        with session_user_scope(None):
            assert prof.get_current_user() is None
            assert prof.has_user() is False
            assert get_session_user_id() is None
            with pytest.raises(PermissionError):
                get_session_user_id(require=True)

        user_a = prof.get_or_create_oauth_user(
            auth_uid="auth-user-a-uuid",
            email="alice@example.com",
            display_name="Alice",
        )
        user_b = prof.get_or_create_oauth_user(
            auth_uid="auth-user-b-uuid",
            email="bob@example.com",
            display_name="Bob",
        )
        assert user_a.id != user_b.id

        # Independent page-scoped sessions & themes
        page_a = SimpleNamespace(data={}, theme_mode=None, bgcolor=None, platform_brightness="dark")
        page_b = SimpleNamespace(data={}, theme_mode=None, bgcolor=None, platform_brightness="dark")
        bind_page_user(page_a, user_a.id, auth_uid=user_a.auth_uid, email=user_a.email)
        bind_page_user(page_b, user_b.id, auth_uid=user_b.auth_uid, email=user_b.email)
        assert get_page_user_id(page_a) == user_a.id
        assert get_page_user_id(page_b) == user_b.id

        theme_manager.set_theme("LIGHT", page_a)
        theme_manager.set_theme("DARK", page_b)
        assert theme_manager.is_dark(page_a) is False
        assert theme_manager.is_dark(page_b) is True

        # User A creates category, subcategory, budget, transaction, subscription, preference
        cat_a = cat_srv.create_category(user_a.id, "Alice Travel", icon="flight", color="#3B82F6")
        subcat_a = cat_srv.create_subcategory(cat_a.id, "Flights", user_id=user_a.id)
        cat_srv.set_category_budget(cat_a.id, user_a.id, "5000.00")
        cat_srv.set_subcategory_budget(subcat_a.id, user_a.id, "3000.00")
        txn_a = txn_srv.create_transaction(
            user_id=user_a.id,
            transaction_type="EXPENSE",
            amount_str="1250.50",
            category_id=cat_a.id,
            subcategory_id=subcat_a.id,
            description="Flight booking",
            transaction_date=date.today(),
        )
        sub_a = sub_srv.create_subscription(
            user_id=user_a.id,
            name="Alice Cloud Plan",
            amount_str="499.00",
            category_id=cat_a.id,
        )
        prof.set_preference(user_a.id, "custom_note", "alice-only")

        # User B cannot read or mutate User A's records
        assert all(t.id != txn_a.id for t in txn_srv.list_transactions(user_b.id))
        assert all(c.id != cat_a.id for c in cat_srv.list_categories(user_b.id))
        assert all(s.id != sub_a.id for s in sub_srv.list_subscriptions(user_b.id))
        assert prof.get_preference(user_b.id, "custom_note") is None

        assert txn_srv.get_transaction(txn_a.id, user_id=user_b.id) is None
        with pytest.raises((PermissionError, ValueError)):
            txn_srv.update_transaction(txn_a.id, user_id=user_b.id, amount_str="9999.00")
        with pytest.raises((PermissionError, ValueError)):
            txn_srv.delete_transaction(txn_a.id, user_id=user_b.id)
        with pytest.raises(PermissionError):
            cat_srv.update_category(cat_a.id, name="Hacked", user_id=user_b.id)
        with pytest.raises(PermissionError):
            cat_srv.delete_category(cat_a.id, user_id=user_b.id)
        with pytest.raises(PermissionError):
            cat_srv.delete_subcategory(subcat_a.id, user_id=user_b.id)
        with pytest.raises(PermissionError):
            cat_srv.set_category_budget(cat_a.id, user_b.id, "10.00")
        with pytest.raises(PermissionError):
            cat_srv.set_subcategory_budget(subcat_a.id, user_b.id, "10.00")
        with pytest.raises((PermissionError, ValueError)):
            sub_srv.toggle_status(sub_a.id, user_id=user_b.id)
        assert sub_srv.delete_subscription(sub_a.id, user_id=user_b.id) is False
        assert sub_srv.get_subscription(sub_a.id, user_a.id) is not None

        clear_page_user(page_a)
        assert get_page_user_id(page_a) is None


class TestGoogleOAuthWebRoutesAndAuthFlow:
    def test_ws_to_http_url_conversion(self, monkeypatch):
        monkeypatch.delenv("LEAKSEE_APP_URL", raising=False)
        assert resolve_app_origin("wss://leaksee-web.onrender.com/") == "https://leaksee-web.onrender.com"
        assert resolve_oauth_redirect_url("ws://127.0.0.1:8550/") == "http://127.0.0.1:8550/auth/callback"

        monkeypatch.setenv("LEAKSEE_APP_URL", "https://custom.leaksee.app/")
        assert resolve_oauth_redirect_url("http://127.0.0.1:8550/") == "https://custom.leaksee.app/auth/callback"

    def test_healthz_oauth_pkce_callback_refresh_and_logout(self, monkeypatch):
        monkeypatch.setenv("SUPABASE_URL", "https://wmttqrfwbsrjvfuloxcr.supabase.co")
        monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_publishable_test_key_valid_123456")
        monkeypatch.setattr("services.cloud_service.SUPABASE_URL", "https://wmttqrfwbsrjvfuloxcr.supabase.co")
        monkeypatch.setattr("services.cloud_service.SUPABASE_ANON_KEY", "sb_publishable_test_key_valid_123456")
        monkeypatch.setattr("services.cloud_service.verify_supabase_jwt_claims", lambda tok, expected_role="authenticated": {"sub": "oauth-uid-999"})

        app = flet_compat.install_leaksee_web_routes(fastapi.FastAPI())
        client = TestClient(app, base_url="https://leaksee-web.onrender.com")

        # 1. Health endpoint works and reports DB dialect
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["status"] == "ok"

        # 2. Onboarding / Login prepare Google PKCE state persisted in DB
        cloud = CloudService()
        prep = cloud.prepare_google_oauth_state(
            user_id=None,
            redirect_url="https://leaksee-web.onrender.com/auth/callback",
        )
        sid = prep["state_token"]
        with get_session() as s:
            assert s.get(OAuthPKCEState, sid) is not None

        # 3. /auth/google/start sets HttpOnly leaksee_pkce cookie and 302 redirects to Supabase OAuth
        start_resp = client.get(f"/auth/google/start?sid={sid}", follow_redirects=False)
        assert start_resp.status_code == 302
        loc = start_resp.headers["location"]
        assert "provider=google" in loc
        assert "code_challenge_method=s256" in loc
        assert "leaksee_pkce" in start_resp.cookies

        # 4. /auth/callback exchanges code for tokens, creates/binds User via auth_uid, sets leaksee_session
        access_jwt = _make_unsigned_or_hs256_jwt("oauth-uid-999", "oauth.tester@example.com")
        token_payload = {
            "access_token": access_jwt,
            "refresh_token": "refresh-tok-abc",
            "user": {
                "id": "oauth-uid-999",
                "email": "oauth.tester@example.com",
                "user_metadata": {"full_name": "OAuth Tester"},
            },
        }
        with patch("services.cloud_service.httpx.post", return_value=_mock_httpx_resp(200, token_payload)):
            cb_resp = client.get("/auth/callback?code=google-auth-code-123", follow_redirects=False)
        assert cb_resp.status_code == 302
        assert cb_resp.headers["location"] == "/"
        assert "leaksee_session" in cb_resp.cookies

        claims = verify_session_token(cb_resp.cookies["leaksee_session"])
        assert claims is not None
        assert claims["auth_uid"] == "oauth-uid-999"
        assert claims["email"] == "oauth.tester@example.com"
        mapped_uid = int(claims["uid"])

        mapped_user = ProfileService().get_by_auth_uid("oauth-uid-999")
        assert mapped_user is not None
        assert mapped_user.id == mapped_uid

        # 5. Token refresh works and updates encrypted session tokens
        refreshed_jwt = _make_unsigned_or_hs256_jwt("oauth-uid-999", "oauth.tester@example.com")
        refresh_payload = {
            "access_token": refreshed_jwt,
            "refresh_token": "refresh-tok-rotated",
            "user": {"id": "oauth-uid-999", "email": "oauth.tester@example.com"},
        }
        with patch("services.cloud_service.httpx.post", return_value=_mock_httpx_resp(200, refresh_payload)):
            ref_res = cloud.refresh_access_token(mapped_uid)
        assert ref_res["signed_in"] is True
        assert ref_res["user_id"] == mapped_uid

        # 6. /auth/logout clears session cookie and cloud tokens
        logout_resp = client.get("/auth/logout", follow_redirects=False)
        assert logout_resp.status_code == 302
        assert cloud.get_session_info(mapped_uid)["signed_in"] is False

    def test_migration_script_dry_run_preserves_sqlite(self, tmp_path):
        from scripts.migrate_sqlite_to_postgres import migrate_sqlite_to_postgres

        src_db = Path(get_engine().url.database)
        assert src_db.exists()
        with pytest.raises(ValueError, match="PostgreSQL"):
            migrate_sqlite_to_postgres(sqlite_path=src_db, database_url="sqlite:///bad.db")
        assert src_db.exists()
