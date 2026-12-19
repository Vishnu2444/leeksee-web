"""
Spendora — Profile service.

Manages user profile creation, retrieval, and updates.
The service coordinates between repositories and performs validation.
All database access goes through the repository layer.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Optional

from database.database import get_session
from database.models import User
from database.repositories.user_repository import UserRepository
from utils.session_context import get_current_user_id, is_multi_user_mode
from utils.validators import (
    validate_name,
    validate_profession_text,
    validate_amount_string,
    amount_to_paise,
)
from config.settings import PROFESSIONS, DEFAULT_CURRENCY

logger = logging.getLogger(__name__)


class ProfileService:
    """
    Service for user profile operations.

    Example usage:
        service = ProfileService()
        user = service.create_user(
            name="Vichu",
            profession="Software Engineer",
        )
    """

    def get_current_user(self, user_id: Optional[int] = None) -> Optional[User]:
        """
        Return the active user, or None if not authenticated/created.

        Priority:
        1. Explicit ``user_id``
        2. Per-session ``ContextVar`` / active Flet page user ID
        3. First user fallback ONLY in single-user local mode (never in cloud multi-user mode).
        """
        target_uid = user_id if user_id is not None else get_current_user_id()
        with get_session() as session:
            repo = UserRepository(session)
            if target_uid is not None:
                user = repo.get_by_id(int(target_uid))
                if user is not None:
                    session.expunge(user)
                return user
            if is_multi_user_mode():
                return None
            user = repo.get_first_user()
            if user is not None:
                session.expunge(user)
            return user

    def get_user_by_id(self, user_id: int) -> Optional[User]:
        """Fetch an explicit user profile by primary key."""
        with get_session() as session:
            repo = UserRepository(session)
            user = repo.get_by_id(int(user_id))
            if user is not None:
                session.expunge(user)
            return user

    def get_by_auth_uid(self, auth_uid: str) -> Optional[User]:
        """Fetch a user profile linked to a Supabase Auth UUID."""
        with get_session() as session:
            repo = UserRepository(session)
            user = repo.get_by_auth_uid(auth_uid)
            if user is not None:
                session.expunge(user)
            return user

    def get_or_create_oauth_user(
        self,
        *,
        auth_uid: str,
        email: Optional[str] = None,
        display_name: Optional[str] = None,
        link_user_id: Optional[int] = None,
    ) -> User:
        """
        Map an authenticated Supabase ``auth.users.id`` (``auth_uid``) to an isolated
        application ``User`` row, linking an onboarding profile only if it isn't
        already owned by a different ``auth_uid``.
        """
        clean_uid = (auth_uid or "").strip()
        clean_email = (email or "").strip().lower() or None
        if not clean_uid:
            raise ValueError("Authenticated user subject (auth_uid) is required.")

        with get_session() as session:
            repo = UserRepository(session)
            existing = repo.get_by_auth_uid(clean_uid)
            if existing is not None:
                if clean_email and existing.email != clean_email:
                    existing.email = clean_email
                session.commit()
                session.refresh(existing)
                session.expunge(existing)
                return existing

            if link_user_id is not None:
                candidate = repo.get_by_id(int(link_user_id))
                if candidate is not None and (not candidate.auth_uid or candidate.auth_uid == clean_uid):
                    candidate.auth_uid = clean_uid
                    if clean_email:
                        candidate.email = clean_email
                    candidate.is_onboarding_complete = True
                    session.commit()
                    session.refresh(candidate)
                    session.expunge(candidate)
                    return candidate

            fallback_name = (
                (display_name or "").strip()
                or (clean_email.split("@")[0].replace(".", " ").strip().title() if clean_email else "")
                or "Leaksee User"
            )
            try:
                safe_name = validate_name(fallback_name[:80], field="Name")
            except ValueError:
                safe_name = "Leaksee User"

            user = User(
                auth_uid=clean_uid,
                email=clean_email,
                name=safe_name,
                profession="Other",
                profession_custom="Member",
                currency=DEFAULT_CURRENCY,
                is_onboarding_complete=True,
            )
            repo.create(user)
            session.commit()
            session.refresh(user)
            new_user_id = user.id
            session.expunge(user)

        # Ensure brand-new Google/Email OAuth users start with default categories
        try:
            from services.category_service import CategoryService
            cat_srv = CategoryService()
            if not cat_srv.list_categories(new_user_id):
                suggestions = cat_srv.get_suggestions_for_profession("Other")
                cat_srv.accept_suggestions(new_user_id, suggestions)
        except Exception as exc:
            logger.debug("Default OAuth category seeding skipped: %s", exc)

        return user

    def has_user(self) -> bool:
        """Return True if an active profile exists (scoped to session in multi-user mode)."""
        if is_multi_user_mode():
            return self.get_current_user() is not None
        with get_session() as session:
            repo = UserRepository(session)
            return repo.count() > 0

    # Aliases for API convenience
    get_user = get_current_user
    has_profile = has_user

    def create_user(
        self,
        name: str,
        profession: str,
        profession_custom: Optional[str] = None,
        monthly_income_str: Optional[str] = None,
        fixed_expenses_str: Optional[str] = None,
        currency: str = DEFAULT_CURRENCY,
    ) -> User:
        """
        Create and persist a new user profile.

        Validates all inputs before writing to the database.
        Raises ValueError with user-facing messages on invalid input.
        """
        # Validate name.
        clean_name = validate_name(name, field="Name")

        # Map "Others" to "Other"
        if profession == "Others":
            profession = "Other"

        # Validate profession.
        if profession not in PROFESSIONS:
            raise ValueError(
                f"'{profession}' is not a recognised profession. "
                f"Choose from: {', '.join(PROFESSIONS)}"
            )

        # Validate custom profession if "Other" was selected.
        clean_profession_custom: Optional[str] = None
        if profession == "Other":
            if not profession_custom or not profession_custom.strip():
                raise ValueError("Please specify your profession.")
            clean_profession_custom = validate_profession_text(profession_custom, field="Custom profession")

        # Validate optional monetary fields.
        monthly_income_paise: Optional[int] = None
        if monthly_income_str and monthly_income_str.strip():
            amount = validate_amount_string(monthly_income_str, currency)
            monthly_income_paise = amount_to_paise(amount, currency)

        fixed_expenses_paise: Optional[int] = None
        if fixed_expenses_str and fixed_expenses_str.strip():
            amount = validate_amount_string(fixed_expenses_str, currency)
            fixed_expenses_paise = amount_to_paise(amount, currency)

        # Validate currency.
        from config.settings import CURRENCY_MINOR_UNITS
        if currency not in CURRENCY_MINOR_UNITS:
            raise ValueError(f"Unsupported currency: {currency}")

        user = User(
            name=clean_name,
            profession=profession,
            profession_custom=clean_profession_custom,
            monthly_income_paise=monthly_income_paise,
            fixed_expenses_paise=fixed_expenses_paise,
            currency=currency,
            is_onboarding_complete=False,
        )

        with get_session() as session:
            repo = UserRepository(session)
            repo.create(user)
            session.commit()
            # Refresh to get populated id and timestamps.
            session.refresh(user)
            # Expunge so the object is usable outside the session.
            session.expunge(user)

        logger.info("Profile created for user id=%d", user.id)
        return user

    create_profile = create_user

    def mark_onboarding_complete(self, user_id: int) -> None:
        """Mark the user's onboarding as finished."""
        with get_session() as session:
            repo = UserRepository(session)
            user = repo.get_by_id(user_id)
            if user is None:
                raise ValueError(f"User {user_id} not found.")
            user.is_onboarding_complete = True
            session.commit()

    def update_profile(
        self,
        user_id: int,
        name: Optional[str] = None,
        profession: Optional[str] = None,
        currency: Optional[str] = None,
        monthly_income_str: Optional[str] = None,
        fixed_expenses_str: Optional[str] = None,
    ) -> User:
        """
        Update editable profile fields.
        Only fields passed as non-None are updated.
        """
        with get_session() as session:
            repo = UserRepository(session)
            user = repo.get_by_id(user_id)
            if user is None:
                raise ValueError(f"User {user_id} not found.")

            if name is not None:
                user.name = validate_name(name, field="Name")

            if profession is not None:
                p_val = profession.strip()
                if p_val == "Others":
                    p_val = "Other"
                user.profession = p_val

            if currency is not None:
                from config.settings import CURRENCY_MINOR_UNITS
                if currency not in CURRENCY_MINOR_UNITS:
                    raise ValueError(f"Unsupported currency: {currency}")
                user.currency = currency

            cur = user.currency
            if monthly_income_str is not None:
                if monthly_income_str.strip():
                    user.monthly_income_paise = amount_to_paise(
                        validate_amount_string(monthly_income_str, cur), cur
                    )
                else:
                    user.monthly_income_paise = None

            if fixed_expenses_str is not None:
                if fixed_expenses_str.strip():
                    user.fixed_expenses_paise = amount_to_paise(
                        validate_amount_string(fixed_expenses_str, cur), cur
                    )
                else:
                    user.fixed_expenses_paise = None

            repo.update(user)
            session.commit()
            session.refresh(user)
            session.expunge(user)

        return user

    def get_preference(self, user_id: int, key: str, default: Optional[str] = None) -> Optional[str]:
        """Fetch user-specific preference value by key."""
        with get_session() as session:
            repo = UserRepository(session)
            return repo.get_preference(user_id, key, default)

    def set_preference(self, user_id: int, key: str, value: Optional[str]) -> None:
        """Set user-specific preference value."""
        with get_session() as session:
            repo = UserRepository(session)
            repo.set_preference(user_id, key, value)
            session.commit()


