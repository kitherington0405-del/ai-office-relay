"""로그인·세션 토큰·공용 키 인증 테스트."""

import time

import pytest

from app.auth import AuthError, issue_session_token, verify_session_token

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
SHARED_KEY = "test-shared-key-0123456789abcdef0123456789abcdef"


def test_google_login_issues_24h_session(client, google_claims):
    google_claims("dummy-id-token-value", CLIENT_ID)
    response = client.post("/api/auth/google", json={"id_token": "dummy-id-token-value"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["email"] == "moi@example.com"
    assert body["session_token"]
    assert 86000 <= body["expires_in"] <= 86400


def test_google_login_rejects_disallowed_email(client, monkeypatch):
    monkeypatch.setattr(
        "app.google_auth.verify_google_id_token",
        lambda token, cid: {"email": "stranger@example.com", "email_verified": True},
    )
    response = client.post("/api/auth/google", json={"id_token": "dummy-id-token-value"})
    assert response.status_code == 403


def test_google_login_rejects_invalid_token(client, monkeypatch):
    def boom(token, cid):
        raise AuthError("invalid Google ID token")

    monkeypatch.setattr("app.google_auth.verify_google_id_token", boom)
    response = client.post("/api/auth/google", json={"id_token": "dummy-id-token-value"})
    assert response.status_code == 401


def test_google_login_without_client_id_is_config_error(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from app.store import Store

    settings = Settings(
        relay_shared_key=SHARED_KEY,
        session_secret="s" * 40,
        google_client_id="",
        allowed_emails=(),
        state_path=str(tmp_path / "state.json"),
    )
    app = create_app(settings=settings, store=Store(settings.state_path))
    response = TestClient(app).post("/api/auth/google", json={"id_token": "dummy-id-token-value"})
    assert response.status_code == 503


def test_session_token_roundtrip_and_expiry():
    token, exp = issue_session_token("moi@example.com", "secret-value", ttl_hours=24)
    payload = verify_session_token(token, "secret-value")
    assert payload["sub"] == "moi@example.com"
    assert abs(payload["exp"] - exp) <= 1
    with pytest.raises(AuthError):
        verify_session_token(token, "secret-value", now=exp + 1)


def test_session_token_rejects_tampering():
    token, _ = issue_session_token("moi@example.com", "secret-value")
    body, signature = token.split(".")
    with pytest.raises(AuthError):
        verify_session_token(f"{body}.{signature[:-2]}xx", "secret-value")
    with pytest.raises(AuthError):
        verify_session_token(token, "other-secret")


def test_session_token_works_on_protected_endpoint(client, session_headers):
    response = client.get("/api/muse-chat/signal", headers=session_headers)
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_expired_session_token_is_401(client, settings):
    expired, _ = issue_session_token("moi@example.com", settings.effective_session_secret, ttl_hours=-1)
    response = client.get("/api/muse-chat/signal", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401


def test_shared_key_works_on_muse_endpoints(client, key_headers):
    response = client.get("/api/muse-chat/pending", headers=key_headers)
    assert response.status_code == 200


def test_missing_and_wrong_key_are_401(client):
    assert client.get("/api/muse-chat/pending").status_code == 401
    assert client.get("/api/muse-chat/pending", headers={"X-API-Key": "wrong"}).status_code == 401


def test_login_rate_limit_returns_429(client, google_claims):
    google_claims("dummy-id-token-value", CLIENT_ID)
    statuses = [
        client.post("/api/auth/google", json={"id_token": "dummy-id-token-value"}).status_code
        for _ in range(25)
    ]
    assert statuses[0] == 200
    assert 429 in statuses


def test_request_rate_limit_returns_429_with_retry_after(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from app.store import Store

    settings = Settings(
        relay_shared_key=SHARED_KEY,
        session_secret="s" * 40,
        google_client_id=CLIENT_ID,
        allowed_emails=(),
        state_path=str(tmp_path / "state.json"),
        rate_limit_per_minute=3,
    )
    app = create_app(settings=settings, store=Store(settings.state_path))
    client = TestClient(app)
    headers = {"X-API-Key": SHARED_KEY}
    codes = [client.get("/api/muse-chat/signal", headers=headers).status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429
    response = client.get("/api/muse-chat/signal", headers=headers)
    assert response.headers.get("Retry-After")
    assert int(response.headers["Retry-After"]) >= 1
    # 윈도우가 지나면 다시 통과한다
    assert app.state.limiter.hit("key", now=time.time() + 61) is None


def test_shared_key_works_as_bearer(client, key_headers):
    key = key_headers["X-API-Key"]
    response = client.get("/api/muse-chat/pending", headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 200
