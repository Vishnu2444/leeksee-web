"""
Tests for Cloud Account (Supabase Auth + PKCE), Cloud Backup/Restore,
Local Storage Optimization, and OTA Update Checker.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.models import Base
from services.category_service import CategoryService
from services.cloud_service import (
    CloudService,
    extract_oauth_code,
    generate_pkce_pair,
    normalize_supabase_url,
    resolve_oauth_redirect_url,
)
from services.profile_service import ProfileService
from services.subscription_service import SubscriptionService
from services.transaction_service import TransactionService
from services.update_service import UpdateService, parse_version


@pytest.fixture(scope="function")
def cloud_db(tmp_path, monkeypatch):
    db_file = tmp_path / "cloud_test.db"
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
    monkeypatch.setattr("services.cloud_service.SUPABASE_URL", "")
    monkeypatch.setattr("services.cloud_service.SUPABASE_ANON_KEY", "")
    monkeypatch.setattr("services.cloud_service.get_session", mock_get_session)
    monkeypatch.setattr("services.cloud_service.get_engine", lambda: engine)
    monkeypatch.setattr("services.profile_service.get_session", mock_get_session)
    monkeypatch.setattr("services.category_service.get_session", mock_get_session)
    monkeypatch.setattr("services.transaction_service.get_session", mock_get_session)
    monkeypatch.setattr("services.subscription_service.get_session", mock_get_session)
    monkeypatch.setattr("database.database.get_session", mock_get_session)

    yield Session

    Base.metadata.drop_all(engine)
    engine.dispose()


def test_pkce_generation_and_google_oauth_flow(cloud_db):
    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 43
    assert "=" not in challenge

    prof = ProfileService()
    user = prof.create_user(name="Vichu", profession="Software Engineer")
    cloud = CloudService()
    cloud.save_supabase_config(user.id, "https://demo.supabase.co", "anon-key-123")

    auth_url = cloud.start_google_oauth(user.id, redirect_url="http://localhost:8550/auth/callback")
    assert "provider=google" in auth_url
    assert "code_challenge_method=s256" in auth_url

    mock_resp = MagicMock(
        status_code=200,
        json=lambda: {
            "access_token": "tok_abc",
            "refresh_token": "ref_xyz",
            "user": {"id": "supa-uid-1", "email": "vichu@gmail.com"},
        },
    )
    with patch("services.cloud_service.httpx.post", return_value=mock_resp) as post_mock:
        res = cloud.exchange_oauth_code(user.id, "oauth-code-999")
        assert post_mock.called
        assert res["signed_in"] is True
        assert res["email"] == "vichu@gmail.com"
        assert res["provider"] == "google"

    sess = cloud.get_session_info(user.id)
    assert sess["signed_in"] is True
    cloud.sign_out(user.id)
    assert cloud.get_session_info(user.id)["signed_in"] is False


def test_backup_payload_restore_and_storage_offload(cloud_db):
    prof = ProfileService()
    cats = CategoryService()
    txns = TransactionService()
    subs = SubscriptionService()
    cloud = CloudService()

    user = prof.create_user(name="Vichu", profession="Software Engineer")
    food = cats.create_category(user.id, "Food")
    subcat = cats.create_subcategory(food.id, "Coffee")
    subs.create_subscription(user.id, "Netflix", "649", "MONTHLY", date.today(), category_id=food.id)

    old_date = date.today() - timedelta(days=120)
    recent_date = date.today() - timedelta(days=5)
    txns.create_transaction(user.id, "EXPENSE", "250", old_date, category_id=food.id, subcategory_id=subcat.id, description="Old Cafe")
    txns.create_transaction(user.id, "EXPENSE", "120", recent_date, category_id=food.id, description="Recent Snack")

    # Build snapshot & verify contents
    snap = cloud.build_backup_payload(user.id)
    assert snap["profile"]["name"] == "Vichu"
    assert len(snap["transactions"]) == 2
    assert len(snap["subscriptions"]) == 1

    # Offload transactions older than 90 days (offline local archive mode)
    offload_res = cloud.offload_old_transactions(user.id, older_than_days=90)
    assert offload_res["offloaded_count"] == 1
    assert len(txns.list_transactions(user_id=user.id)) == 1
    assert cloud.get_storage_stats(user.id)["archived_count"] == 1

    # Restore offloaded transactions on demand
    restore_arch = cloud.restore_offloaded_transactions(user.id)
    assert restore_arch["restored_count"] == 1
    assert len(txns.list_transactions(user_id=user.id)) == 2

    # Idempotent snapshot restore should not duplicate existing transactions/subscriptions
    dup_restore = cloud.restore_from_cloud(user.id, snapshot=snap)
    assert dup_restore["transactions"] == 0
    assert dup_restore["subscriptions"] == 0


def test_ota_update_checker_and_version_comparison(tmp_path):
    assert parse_version("v1.0.2") > parse_version("1.0.1")
    assert parse_version("v1.1.0") > parse_version("1.0.9")

    upd = UpdateService()
    mock_release = MagicMock(
        status_code=200,
        json=lambda: {
            "tag_name": "v1.0.5",
            "name": "Leaksee v1.0.5",
            "body": "Spatial Web & Subscriptions",
            "html_url": "https://github.com/Vishnu2444/leeksee-web/releases/tag/v1.0.5",
            "assets": [
                {"name": "leeksee-web.zip", "size": 1024, "browser_download_url": "https://example.com/leeksee-web.zip"}
            ],
        },
    )
    with patch("services.update_service.httpx.get", return_value=mock_release):
        info = upd.check_for_updates(current_version="1.0.2", repo="Vishnu2444/leeksee-web")
        assert info.update_available is True
        assert info.latest_version == "1.0.5"
        assert len(info.assets) == 1

    # Graceful 404 handling
    mock_404 = MagicMock(status_code=404)
    with patch("services.update_service.httpx.get", return_value=mock_404):
        info_404 = upd.check_for_updates(current_version="1.0.2")
        assert info_404.update_available is False
        assert info_404.error is None


def test_google_oauth_url_extraction_origin_detection_and_url_launcher(cloud_db, monkeypatch):
    # Extract raw codes, query snippets, full URLs, and hash URLs
    assert extract_oauth_code("raw-code-123") == "raw-code-123"
    assert extract_oauth_code("code=snippet-456") == "snippet-456"
    assert extract_oauth_code("http://127.0.0.1:8550/auth/callback?code=full-789&state=xyz") == "full-789"
    assert extract_oauth_code("http://localhost:8550/#/auth/callback?code=hash-012") == "hash-012"

    # Origin detection matches live browser page_url (both http(s) and Flet ws(s))
    monkeypatch.delenv("LEAKSEE_APP_URL", raising=False)
    assert resolve_oauth_redirect_url("http://127.0.0.1:8550/") == "http://127.0.0.1:8550/auth/callback"
    assert resolve_oauth_redirect_url("ws://127.0.0.1:8550") == "http://127.0.0.1:8550/auth/callback"
    assert resolve_oauth_redirect_url("wss://leaksee.example.com") == "https://leaksee.example.com/auth/callback"
    monkeypatch.setenv("LEAKSEE_APP_URL", "https://app.leaksee.example")
    assert resolve_oauth_redirect_url("http://127.0.0.1:8550/") == "https://app.leaksee.example/auth/callback"
    monkeypatch.delenv("LEAKSEE_APP_URL", raising=False)

    prof = ProfileService()
    user = prof.create_user(name="Vichu", profession="Software Engineer")
    cloud = CloudService()
    cloud.save_supabase_config(user.id, "https://demo.supabase.co", "sb_publishable_anon123")

    auth_url = cloud.start_google_oauth(user.id, page_url="http://127.0.0.1:8550/")
    assert "provider=google" in auth_url
    assert "127.0.0.1%3A8550%2Fauth%2Fcallback" in auth_url

    # Nested session JSON + full callback URL paste both succeed
    mock_resp = MagicMock(
        status_code=200,
        json=lambda: {
            "session": {
                "access_token": "tok_nested_abc",
                "refresh_token": "ref_nested_xyz",
                "user": {"id": "supa-uid-99", "email": "vichu.google@gmail.com"},
            }
        },
    )
    with patch("services.cloud_service.httpx.post", return_value=mock_resp) as post_mock:
        res = cloud.exchange_oauth_code(
            user.id,
            "http://127.0.0.1:8550/auth/callback?code=oauth-full-url-code",
        )
        assert res["signed_in"] is True
        assert res["email"] == "vichu.google@gmail.com"
        sent_json = post_mock.call_args.kwargs["json"]
        assert sent_json["auth_code"] == "oauth-full-url-code"


def test_flet_url_launcher_and_spa_callback_route():
    import flet as ft
    from fastapi.testclient import TestClient
    import flet_web.fastapi as fw

    # Verify Flet 1.0.3 UrlLauncher exists (replaces removed Page.launch_url)
    launcher = ft.UrlLauncher()
    assert hasattr(launcher, "launch_url")

    # Verify Flet Web SPA fallback serves /auth/callback instead of 404
    web_app = fw.app(lambda page: None)
    client = TestClient(web_app)
    resp = client.get("/auth/callback?code=demo123")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")


def test_local_email_register_signin_and_direct_google_oauth_without_supabase(cloud_db):
    prof = ProfileService()
    user = prof.create_user(name="Jack", profession="Software Engineer")
    cloud = CloudService()

    # Register and Sign In via Email works locally even with no Supabase configured
    reg = cloud.sign_up_email(user.id, "jackj2444j@gmail.com", "password@123")
    assert reg["signed_in"] is True
    assert reg["provider"] == "local"
    assert reg["email"] == "jackj2444j@gmail.com"

    cloud.sign_out(user.id)
    assert cloud.get_session_info(user.id)["signed_in"] is False

    signed = cloud.sign_in_email(user.id, "jackj2444j@gmail.com", "password@123")
    assert signed["signed_in"] is True
    assert signed["provider"] == "local"

    # Wrong password rejected
    with pytest.raises(Exception, match="Invalid email or password"):
        cloud.sign_in_email(user.id, "jackj2444j@gmail.com", "wrongpass99")

    # Direct Google OAuth works when GOOGLE_CLIENT_ID is set (without Supabase)
    cloud.save_google_oauth_client(user.id, "1234567890-abc.apps.googleusercontent.com")
    g_url = cloud.start_google_oauth(user.id, page_url="http://127.0.0.1:8550/")
    assert "accounts.google.com/o/oauth2/v2/auth" in g_url
    assert "code_challenge_method=S256" in g_url

    # Dashboard URL normalizes cleanly to API URL
    assert normalize_supabase_url("https://supabase.com/dashboard/project/wmttqrfwbsrjvfuloxcr") == "https://wmttqrfwbsrjvfuloxcr.supabase.co"
    cloud.save_supabase_config(user.id, "https://supabase.com/dashboard/project/wmttqrfwbsrjvfuloxcr", "sb_publishable_demo_key_123")
    saved_url, saved_key = cloud.get_supabase_config(user.id)
    assert saved_url == "https://wmttqrfwbsrjvfuloxcr.supabase.co"
    assert saved_key == "sb_publishable_demo_key_123"


