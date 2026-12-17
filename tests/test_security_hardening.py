"""
Comprehensive security hardening & Gemini model upgrade test suite (Items 1-21).
"""

from __future__ import annotations

import base64
import json
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import fastapi
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.database import _checkpoint_wal, _safe_sql_identifier
from database.models import Base, Category, Transaction, TransactionType, User, UserPreference
from database.repositories.transaction_repository import TransactionRepository
from services.ai_service import AIService, GEMINI_FALLBACK_MODELS, GEMINI_MODEL
from services.cloud_service import CloudService, CloudServiceError
from services.profile_service import ProfileService
from services.transaction_service import TransactionService
from utils.flet_compat import install_security_middleware
from utils.security import (
    BotProtection,
    LoginRateLimiter,
    assert_record_owner,
    build_secure_cookie_kwargs,
    decrypt_sensitive,
    encrypt_sensitive,
    escape_user_content,
    harden_set_cookie_header,
    hash_password,
    is_encrypted_value,
    is_service_role_key,
    mask_secret,
    redact_secrets,
    reset_encryption_cache,
    resolve_safe_export_path,
    sanitize_update_payload,
    sanitize_user_text,
    trim_sensitive_dict,
    validate_email,
    validate_https_url,
    validate_password_strength,
    validate_public_supabase_key,
    validate_upload_file,
    verify_password,
    verify_supabase_jwt_claims,
)


def _make_fake_jwt(payload: dict) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode("ascii")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{header}.{body}.fakesig"


@pytest.fixture()
def sec_db(tmp_path, monkeypatch):
    db_file = tmp_path / "sec_test.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def mock_get_session():
        session = Session()
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setenv("LEAKSEE_DATA_DIR", str(tmp_path))
    reset_encryption_cache()
    monkeypatch.setattr("services.cloud_service.get_session", mock_get_session)
    monkeypatch.setattr("services.cloud_service.get_engine", lambda: engine)
    monkeypatch.setattr("services.profile_service.get_session", mock_get_session)
    monkeypatch.setattr("services.category_service.get_session", mock_get_session)
    monkeypatch.setattr("services.transaction_service.get_session", mock_get_session)
    monkeypatch.setattr("database.database.get_session", mock_get_session)

    yield Session

    Base.metadata.drop_all(engine)
    engine.dispose()
    reset_encryption_cache()


# ---------------------------------------------------------------------------
# Items 1 & 2: Hide API Keys + No Exposed Git Secrets + Scanner Clean
# ---------------------------------------------------------------------------

def test_secret_redaction_and_masking():
    leaked = "Error connecting with AIzaSyDummyTestKey1234567890abcd and AQ.Ab8RN6DummyTokenValue12345"
    clean = redact_secrets(leaked)
    assert "AIza" not in clean
    assert "AQ." not in clean
    assert "[REDACTED]" in clean
    assert mask_secret("AIzaSyDummyKeyValue9999") == "AIza...9999"


def test_security_scan_script_reports_no_leaked_secrets():
    from scripts.security_scan import audit_dependencies, scan_git_history_secrets, scan_workspace_secrets

    assert scan_workspace_secrets() == []
    assert scan_git_history_secrets() == []
    dep_issues, versions = audit_dependencies()
    assert dep_issues == []
    assert "cryptography" in versions


# ---------------------------------------------------------------------------
# Items 3 & 4: Public Anon DB Key Enforcement & Supabase RLS Migration
# ---------------------------------------------------------------------------

def test_public_db_key_rejects_service_role_and_accepts_anon():
    anon_jwt = _make_fake_jwt({"role": "anon", "sub": "anon"})
    service_jwt = _make_fake_jwt({"role": "service_role", "sub": "admin"})
    assert is_service_role_key(service_jwt) is True
    assert is_service_role_key("sb_secret_abcdef1234567890") is True
    assert validate_public_supabase_key(anon_jwt) == anon_jwt
    assert validate_public_supabase_key("sb_publishable_demo_12345") == "sb_publishable_demo_12345"
    with pytest.raises(ValueError, match="service_role"):
        validate_public_supabase_key(service_jwt)


def test_supabase_rls_migration_file_contains_row_level_security():
    sql_path = Path(__file__).resolve().parent.parent / "supabase" / "migrations" / "001_rls_security.sql"
    sql = sql_path.read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "auth.uid() = user_uid" in sql
    assert "REVOKE ALL ON TABLE public.leaksee_backups FROM anon" in sql


# ---------------------------------------------------------------------------
# Items 5, 6, 7, 8: Encrypt Data, Server Auth, Record Locks, Tampering Blocks
# ---------------------------------------------------------------------------

def test_encryption_at_rest_for_tokens_and_local_archive(sec_db, tmp_path):
    prof = ProfileService()
    user = prof.create_user(name="Vichu", profession="Software Engineer")
    cloud = CloudService()
    cloud.save_supabase_config(user.id, "https://demo.supabase.co", "sb_publishable_anon123")

    valid_jwt = _make_fake_jwt({"sub": "supa-uid-1", "role": "authenticated", "exp": int(time.time()) + 3600})
    cloud._persist_auth_session(
        user.id,
        {"access_token": valid_jwt, "refresh_token": "ref_secret_999", "user": {"id": "supa-uid-1", "email": "v@example.com"}},
        "email",
    )

    with sec_db() as s:
        raw_pref = (
            s.query(UserPreference)
            .filter(UserPreference.user_id == user.id, UserPreference.key == "cloud_access_token")
            .first()
        )
        assert raw_pref is not None
        assert is_encrypted_value(raw_pref.value)
        assert valid_jwt not in raw_pref.value

    assert cloud._get_pref(user.id, "cloud_access_token") == valid_jwt

    # Archive offload also encrypts local JSON on disk
    txns = TransactionService()
    txns.create_transaction(
        user_id=user.id,
        transaction_type="EXPENSE",
        amount_str="120.00",
        transaction_date=date.today() - timedelta(days=120),
        description="Old taxi",
    )
    cloud.sign_out(user.id)
    res = cloud.offload_old_transactions(user.id, older_than_days=90, allow_local_archive=True)
    assert res["offloaded_count"] == 1
    archive_raw = (tmp_path / "leaksee_offloaded_archive.json").read_text(encoding="utf-8")
    assert is_encrypted_value(archive_raw)
    assert "Old taxi" not in archive_raw
    assert decrypt_sensitive(archive_raw).find("Old taxi") != -1


def test_server_auth_jwt_claims_record_ownership_and_tampering_blocks(sec_db):
    expired_jwt = _make_fake_jwt({"sub": "u1", "role": "authenticated", "exp": 100})
    with pytest.raises(PermissionError, match="expired"):
        verify_supabase_jwt_claims(expired_jwt)

    srv_jwt = _make_fake_jwt({"sub": "u1", "role": "service_role", "exp": int(time.time()) + 600})
    with pytest.raises(PermissionError, match="service_role"):
        verify_supabase_jwt_claims(srv_jwt)

    assert_record_owner(5, 5, resource="transaction")
    with pytest.raises(PermissionError, match="Access denied"):
        assert_record_owner(5, 9, resource="transaction")

    with pytest.raises(ValueError, match="protected field"):
        sanitize_update_payload({"name": "Alice", "role": "admin"}, allowed_fields={"name"})

    # Repository & service record ownership enforcement
    prof = ProfileService()
    u1 = prof.create_user(name="User One", profession="Software Engineer")
    u2 = prof.create_user(name="User Two", profession="Software Engineer")
    tx_svc = TransactionService()
    t1 = tx_svc.create_transaction(user_id=u1.id, transaction_type="EXPENSE", amount_str="50.00", transaction_date=date.today())

    with sec_db() as s:
        repo = TransactionRepository(s)
        assert repo.get_by_id_for_user(t1.id, u1.id) is not None
        assert repo.get_by_id_for_user(t1.id, u2.id) is None

    with pytest.raises(ValueError, match="another user"):
        tx_svc.update_transaction(t1.id, u2.id, amount_str="99.00")


# ---------------------------------------------------------------------------
# Items 9, 10, 11, 12: Cookies, Hashing, Rate Limit, Bot Protection
# ---------------------------------------------------------------------------

def test_password_hashing_rate_limit_and_bot_protection(sec_db):
    hashed = hash_password("SecretPin#2026")
    assert hashed.startswith("scrypt$")
    assert verify_password("SecretPin#2026", hashed) is True
    assert verify_password("WrongPin", hashed) is False

    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60, lockout_base_seconds=5)
    assert limiter.record_failure("user@example.com") == 2
    assert limiter.record_failure("user@example.com") == 1
    assert limiter.record_failure("user@example.com") == 0
    with pytest.raises(ValueError, match="Too many attempts"):
        limiter.check_allowed("user@example.com")
    limiter.record_success("user@example.com")
    limiter.check_allowed("user@example.com")

    bp = BotProtection(min_human_seconds=0.8)
    ch = bp.issue_challenge()
    with pytest.raises(ValueError, match="too fast"):
        bp.verify_submission(token=ch["token"], answer=ch["expected_answer"], elapsed_seconds=0.1)
    with pytest.raises(ValueError, match="Bot check failed"):
        bp.verify_submission(token=ch["token"], answer=ch["expected_answer"], honeypot="spam", elapsed_seconds=2.0)
    bp.verify_submission(
        token=ch["token"],
        answer=ch["expected_answer"],
        elapsed_seconds=1.5,
        user_agent="Mozilla/5.0",
    )
    # Replay protection
    with pytest.raises(ValueError, match="already consumed"):
        bp.verify_submission(token=ch["token"], answer=ch["expected_answer"], elapsed_seconds=2.0)


def test_secure_cookie_helpers():
    kw = build_secure_cookie_kwargs(is_https=True, max_age=1800)
    assert kw["httponly"] is True
    assert kw["secure"] is True
    assert kw["samesite"] == "lax"

    hdr = harden_set_cookie_header("session=abc123; Path=/", force_secure=True)
    assert "HttpOnly" in hdr
    assert "SameSite=Lax" in hdr
    assert "Secure" in hdr


# ---------------------------------------------------------------------------
# Items 13, 14, 15, 16, 17: Parameterized SQL, Validation, Escaping, Uploads, Trim
# ---------------------------------------------------------------------------

def test_sql_guard_validation_escaping_uploads_and_trimming(tmp_path):
    assert _safe_sql_identifier("transactions") == "transactions"
    with pytest.raises(ValueError):
        _safe_sql_identifier("transactions; DROP TABLE users;--")
    # Invalid WAL checkpoint mode safely falls back to fixed PASSIVE literal
    _checkpoint_wal("PASSIVE; DROP TABLE users")

    assert validate_email("  Alice@Example.com ") == "alice@example.com"
    with pytest.raises(ValueError):
        validate_email("not-an-email")
    with pytest.raises(ValueError):
        validate_password_strength("short")
    with pytest.raises(ValueError):
        validate_https_url("http://evil.example.com/hook")
    assert validate_https_url("https://demo.supabase.co") == "https://demo.supabase.co"

    with pytest.raises(ValueError, match="unsafe script"):
        sanitize_user_text("<script>alert(1)</script>")
    escaped = escape_user_content('Hello <img onerror=x> "World"')
    assert "<" not in escaped and "&lt;" in escaped

    # Upload restrictions
    assert validate_upload_file("report.pdf", b"%PDF-1.7 sample") == "report.pdf"
    with pytest.raises(ValueError, match="path traversal"):
        validate_upload_file("../../etc/passwd.csv", b"a,b\n1,2")
    with pytest.raises(ValueError, match="Unsupported file type"):
        validate_upload_file("payload.exe", b"MZ...")
    with pytest.raises(ValueError, match="does not match"):
        validate_upload_file("fake.pdf", b"not actually a pdf")
    with pytest.raises(ValueError, match="Unsafe export filename"):
        resolve_safe_export_path(tmp_path, "../evil.csv", allowed_extensions={".csv"})

    trimmed = trim_sensitive_dict(
        {
            "email": "u@example.com",
            "access_token": "secret-tok",
            "nested": {"refresh_token": "r123", "msg": "key=AIzaSyDummyKey1234567890abcd"},
        }
    )
    assert "access_token" not in trimmed
    assert "refresh_token" not in trimmed["nested"]
    assert "AIza" not in trimmed["nested"]["msg"]


# ---------------------------------------------------------------------------
# Items 18 & 19: FastAPI Security Headers & Force HTTPS Redirect
# ---------------------------------------------------------------------------

def test_fastapi_security_headers_and_force_https():
    app = fastapi.FastAPI()

    @app.get("/health")
    def health(response: fastapi.Response):
        response.set_cookie("leaksee_sid", "val123")
        return {"status": "ok"}

    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "Content-Security-Policy" in resp.headers
    assert "HttpOnly" in resp.headers["set-cookie"]

    # Force HTTPS redirect check
    https_app = fastapi.FastAPI()
    install_security_middleware(https_app)

    @https_app.get("/ping")
    def ping():
        return {"ok": True}

    from starlette.middleware.base import BaseHTTPMiddleware
    from utils.flet_compat import LeakseeSecurityMiddleware

    strict_app = fastapi.FastAPI()
    strict_app.user_middleware = [m for m in strict_app.user_middleware if m.cls is not LeakseeSecurityMiddleware]
    strict_app.add_middleware(LeakseeSecurityMiddleware, force_https=True)

    @strict_app.get("/ping")
    def strict_ping():
        return {"ok": True}

    strict_client = TestClient(strict_app, base_url="http://example.com")
    redir = strict_client.get("/ping", follow_redirects=False)
    assert redir.status_code == 308
    assert redir.headers["location"].startswith("https://")


# ---------------------------------------------------------------------------
# Item 21: Best Gemini Model Enabled (gemini-4-carbon + fallback)
# ---------------------------------------------------------------------------

def test_gemini_best_model_configured_and_fallback_works(sec_db):
    assert GEMINI_MODEL == "gemini-4-carbon"
    assert GEMINI_FALLBACK_MODELS[1] == "gemini-4-carbon"
    assert "gemini-4-neon" in GEMINI_FALLBACK_MODELS

    svc = AIService(api_key="dummy-key-for-mock")
    calls = []

    class _FakeModels:
        def generate_content(self, *, model, contents, config):
            calls.append(model)
            if model == "gemini-4-carbon":
                raise RuntimeError("tier fallback test")
            return MagicMock(text="Grounded Gemini 4 reply")

    svc._client = MagicMock(models=_FakeModels())
    resp = svc._generate_with_best_model("hello", config={})
    assert resp.text == "Grounded Gemini 4 reply"
    assert calls[:2] == ["gemini-4-carbon", "gemini-4-neon"]
