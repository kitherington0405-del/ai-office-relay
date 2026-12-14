"""Google ID 토큰(ID token) 검증.

google-auth가 설치되어 있으면 실제 서명·audience를 검증한다.
테스트에서는 이 함수를 monkeypatch로 바꿔 네트워크 없이 돌린다.
"""

from __future__ import annotations

from .auth import AuthError


def verify_google_id_token(id_token: str, client_id: str) -> dict:
    if not client_id:
        raise AuthError("GOOGLE_CLIENT_ID is not configured on the relay", status_code=503)
    if not id_token:
        raise AuthError("id_token is required")
    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token
    except Exception as exc:  # noqa: BLE001
        raise AuthError("google-auth is not installed on this server", status_code=503) from exc

    try:
        claims = google_id_token.verify_oauth2_token(
            id_token,
            google_requests.Request(),
            audience=client_id,
        )
    except Exception as exc:  # noqa: BLE001 - 서명/만료/audience 불일치 모두 401
        raise AuthError("invalid Google ID token") from exc

    if not claims.get("email"):
        raise AuthError("Google ID token has no email claim")
    if claims.get("email_verified") is False:
        raise AuthError("Google email is not verified", status_code=403)
    return claims
