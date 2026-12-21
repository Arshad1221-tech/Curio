from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Configure the temporary database before importing the application.
_TMP_DIR = Path(tempfile.mkdtemp(prefix="curio-tests-"))
atexit.register(shutil.rmtree, _TMP_DIR, ignore_errors=True)
os.environ["CURIO_DATABASE_URL"] = f"sqlite:///{(_TMP_DIR / 'test.db').as_posix()}"
os.environ["CURIO_SECRET_KEY"] = "test-secret-key-not-for-production"
os.environ["GOOGLE_BOOKS_API_KEY"] = ""
os.environ["TMDB_API_KEY"] = ""
os.environ["TMDB_READ_ACCESS_TOKEN"] = ""
os.environ["CURIO_AUTO_COVERS"] = "false"  # tests never call the real metadata APIs
os.environ["CURIO_PDF_COVERS"] = "false"  # ...or download cover images for PDFs

from app.database import engine
from app.main import app
from app.models import Base
from app.recommendations import service as recommendations
from tests.helpers import extract_csrf

atexit.register(engine.dispose)


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    recommendations.reset_caches()  # ids restart with every fresh database
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def csrf(client):
    """Return a function that fetches a fresh CSRF token for the client's session."""

    def _get(path: str = "/login") -> str:
        response = client.get(path)
        return extract_csrf(response.text)

    return _get


@pytest.fixture()
def logged_in(client, csrf):
    """Register and sign in a user; returns the client."""
    token = csrf("/register")
    response = client.post(
        "/register",
        data={
            "csrf_token": token,
            "username": "alice",
            "email": "alice@example.com",
            "display_name": "Alice",
            "password": "Password123",
            "confirm_password": "Password123",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return client
