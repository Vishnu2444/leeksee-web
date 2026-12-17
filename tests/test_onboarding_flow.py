"""
Spendora — Tests for the full onboarding UI flow and routing.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.models import Base
from services.profile_service import ProfileService
from services.category_service import CategoryService


@pytest.fixture(scope="function")
def isolated_db():
    """Isolated SQLite in-memory database for full onboarding testing."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    from contextlib import contextmanager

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

    with patch("database.database.get_session", side_effect=mock_get_session), \
         patch("services.profile_service.get_session", side_effect=mock_get_session), \
         patch("services.category_service.get_session", side_effect=mock_get_session), \
         patch("screens.onboarding.welcome_screen.ProfileService") as mock_ws_profile, \
         patch("screens.onboarding.category_setup_screen.CategoryService") as mock_cs_cat, \
         patch("screens.onboarding.category_setup_screen.ProfileService") as mock_cs_profile:

        # Wire up real service instances that point to our mock session
        real_profile = ProfileService()
        real_category = CategoryService()
        mock_ws_profile.return_value = real_profile
        mock_cs_profile.return_value = real_profile
        mock_cs_cat.return_value = real_category

        yield engine

    Base.metadata.drop_all(engine)
    engine.dispose()


def test_complete_onboarding_pipeline(isolated_db):
    profile_service = ProfileService()
    category_service = CategoryService()

    # 1. No user initially
    assert profile_service.has_user() is False
    assert profile_service.get_current_user() is None

    # 2. User fills onboarding form
    user = profile_service.create_user(
        name="Vichu",
        profession="Software Engineer",
        monthly_income_str="120000",
        fixed_expenses_str="40000",
        currency="INR",
    )
    assert user.id == 1
    assert user.is_onboarding_complete is False

    # 3. Suggestions retrieved for profession
    suggestions = category_service.get_suggestions_for_profession(user.profession)
    assert len(suggestions) > 0

    # 4. User accepts subset or all suggestions
    accepted = suggestions[:5]
    saved_cats = category_service.accept_suggestions(user.id, accepted)
    assert len(saved_cats) == 5

    # 5. Mark onboarding complete
    profile_service.mark_onboarding_complete(user.id)
    current_user = profile_service.get_current_user()
    assert current_user.is_onboarding_complete is True

    # 6. Verify stored categories
    user_cats = category_service.list_categories(user.id)
    assert len(user_cats) == 5


def test_welcome_step2_signin_register_and_settings_login(isolated_db):
    from unittest.mock import MagicMock
    from screens.onboarding.welcome_screen import WelcomeView
    from screens.personalization.personalization_screen import PersonalizationView

    on_done = MagicMock()
    welcome = WelcomeView(on_complete=on_done)
    welcome.build()

    assert welcome._step == 1
    welcome._name_field.value = "Aarav"
    welcome._select_profession("Doctor")
    welcome._on_next_step(None)

    # Profile is persisted and Step 2 renders Sign In / Register + Google OAuth
    assert welcome._step == 2
    assert welcome._created_user_id is not None
    on_done.assert_not_called()

    # Step 2 controls contain Sign In, Register, and Continue with Google
    step2_texts = []
    def _collect(ctrl):
        for attr in ("value", "label", "text", "content"):
            v = getattr(ctrl, attr, None)
            if isinstance(v, str) and v:
                step2_texts.append(v)
        ch = getattr(ctrl, "content", None)
        if ch is not None and not isinstance(ch, str):
            _collect(ch)
        lst = getattr(ctrl, "controls", None)
        if lst:
            for item in lst:
                _collect(item)

    _collect(welcome._main_container)
    joined = " | ".join(step2_texts)
    assert "STEP 2 OF 2" in joined
    assert "Sign In or Register" in joined
    assert "Sign In" in joined
    assert "Register" in joined
    assert "Continue with Google" in joined

    # Settings view displays dedicated Login option
    settings_view = PersonalizationView()
    settings_root = settings_view.build()
    settings_texts = []

    def _collect_settings(ctrl):
        for attr in ("value", "label", "text", "content"):
            v = getattr(ctrl, attr, None)
            if isinstance(v, str) and v:
                settings_texts.append(v)
        ch = getattr(ctrl, "content", None)
        if ch is not None and not isinstance(ch, str):
            _collect_settings(ch)
        lst = getattr(ctrl, "controls", None)
        if lst:
            for item in lst:
                _collect_settings(item)

    _collect_settings(settings_root)
    settings_joined = " | ".join(settings_texts)
    assert "Continue with Google" in settings_joined
    assert "Google Sign-In" in settings_joined


def test_login_page_after_welcome_dashboard(isolated_db):
    from unittest.mock import MagicMock
    from screens.auth.login_screen import LoginView
    from screens.onboarding.welcome_screen import WelcomeView

    on_entered_app = MagicMock()
    opened_login = []

    def _open_login_after_welcome():
        lv = LoginView(on_success=on_entered_app, on_back=lambda: None, allow_offline=True)
        root = lv.build()
        opened_login.append((lv, root))

    welcome = WelcomeView(on_complete=_open_login_after_welcome)
    welcome.build()
    welcome._name_field.value = "Priya"
    welcome._select_profession("Developer")
    welcome._on_submit(None)

    assert len(opened_login) == 1
    on_entered_app.assert_not_called()

    lv, root = opened_login[0]
    texts = []

    def _walk(ctrl):
        for attr in ("value", "label", "text", "hint_text", "content"):
            val = getattr(ctrl, attr, None)
            if isinstance(val, str) and val:
                texts.append(val)
        ch = getattr(ctrl, "content", None)
        if ch is not None and not isinstance(ch, str):
            _walk(ch)
        for item in getattr(ctrl, "controls", None) or []:
            _walk(item)

    _walk(root)
    joined = " | ".join(texts)
    assert "GOOGLE SIGN-IN" in joined
    assert "Continue with Google" in joined
    assert "Remember Me" in joined
    assert "Use Email & Password instead" in joined
    assert lv._show_email_form is False

    # Expand optional Email / Register section & toggle to Register mode
    lv._show_email_form = True
    lv._toggle_mode()
    texts.clear()
    _walk(lv._main_container)
    reg_joined = " | ".join(texts)
    assert "REGISTER" in reg_joined
    assert "Already have an Account?" in reg_joined
    assert "Forgot Password?" in reg_joined



