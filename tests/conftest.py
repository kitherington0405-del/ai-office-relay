import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.store import Store  # noqa: E402

SHARED_KEY = "test-shared-key-0123456789abcdef0123456789abcdef"
SESSION_SECRET = "test-session-secret-0123456789abcdef0123456789"
CLIENT_ID = "test-client-id.apps.googleusercontent.com"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        relay_shared_key=SHARED_KEY,
        session_secret=SESSION_SECRET,
        google_client_id=CLIENT_ID,
        allowed_emails=("moi@example.com",),
        allowed_origins=("https://example.github.io",),
        state_path=str(tmp_path / "state" / "state.json"),
        rate_limit_per_minute=120,
        session_ttl_hours=24,
        max_items=100,
    )


@pytest.fixture
def app(settings):
    store = Store(settings.state_path, max_items=settings.max_items)
    return create_app(settings=settings, store=store)


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture
def key_headers():
    return {"X-API-Key": SHARED_KEY}


@pytest.fixture
def google_claims(monkeypatch):
    """Google ID 토큰 검증을 네트워크 없이 통과시킨다."""

    def _stub(id_token: str, client_id: str, email: str = "moi@example.com"):
        def fake(token: str, cid: str) -> dict:
            assert cid == client_id
            return {"email": email, "email_verified": True, "sub": "1234567890"}

        monkeypatch.setattr("app.google_auth.verify_google_id_token", fake)
        return fake

    return _stub


@pytest.fixture
def session_headers(client, google_claims):
    google_claims("dummy-id-token-value", CLIENT_ID)
    response = client.post("/api/auth/google", json={"id_token": "dummy-id-token-value"})
    assert response.status_code == 200, response.text
    token = response.json()["session_token"]
    return {"Authorization": f"Bearer {token}"}
