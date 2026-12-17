"""
Pytest configuration and isolated test database setup for Leaksee.
"""

import os
import shutil
import tempfile

# Isolate all pytest DB operations from the workspace data/ directory.
_PYTEST_DATA_DIR = tempfile.mkdtemp(prefix="leaksee_pytest_data_")
os.environ["LEAKSEE_DATA_DIR"] = _PYTEST_DATA_DIR
os.environ.setdefault("LEAKSEE_MULTI_USER", "false")
os.environ.pop("DATABASE_URL", None)
os.environ.pop("RENDER", None)

import utils.flet_compat  # noqa: E402, F401 — Ensure Flet 1.0 compatibility layer is active
import pytest  # noqa: E402
from database.database import init_db, get_session  # noqa: E402
from database.models import User  # noqa: E402
from services.category_service import CategoryService  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def setup_test_session():
    """Ensure database tables and baseline test user exist in the isolated test DB."""
    init_db()
    with get_session() as session:
        user = session.get(User, 1)
        if not user:
            user = User(id=1, name="Test User", profession="Engineer", currency="INR")
            session.add(user)
            session.commit()
            cat_service = CategoryService()
            suggestions = cat_service.get_suggestions_for_profession("Engineer")
            cat_service.accept_suggestions(1, suggestions)
    yield
    shutil.rmtree(_PYTEST_DATA_DIR, ignore_errors=True)
