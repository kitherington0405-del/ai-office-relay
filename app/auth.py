"""세션 토큰(24시간 HMAC)과 공용 키 비교."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

SESSION_TTL_HOURS_DEFAULT = 24


class AuthError(Exception):
    """인증 실패. status_code로 401/403을 구분한다."""

    def __init__(self, message: str, status_code: int = 401):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(secret: str, payload: bytes) -> bytes:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest()


def issue_session_token(email: str, secret: str, ttl_hours: int = SESSION_TTL_HOURS_DEFAULT) -> tuple[str, int]:
    """24시간짜리 세션 토큰을 만든다. (token, exp_epoch)를 돌려준다."""
    now = int(time.time())
    exp = now + int(ttl_hours * 3600)
    payload = json.dumps({"sub": email, "iat": now, "exp": exp}, separators=(",", ":"), sort_keys=True)
    body = payload.encode("utf-8")
    token = f"{_b64encode(body)}.{_b64encode(_sign(secret, body))}"
    return token, exp


def verify_session_token(token: str, secret: str, now: int | None = None) -> dict:
    """토큰을 검증하고 payload를 돌려준다. 실패하면 AuthError."""
    if not secret:
        raise AuthError("session secret is not configured", status_code=503)
    if not token or token.count(".") != 1:
        raise AuthError("malformed session token")
    body_part, sig_part = token.split(".", 1)
    try:
        body = _b64decode(body_part)
        signature = _b64decode(sig_part)
    except Exception as exc:  # noqa: BLE001 - 깨진 토큰은 모두 401
        raise AuthError("malformed session token") from exc
    expected = _sign(secret, body)
    if not hmac.compare_digest(signature, expected):
        raise AuthError("bad session signature")
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise AuthError("malformed session payload") from exc
    current = int(time.time() if now is None else now)
    if int(payload.get("exp", 0)) <= current:
        raise AuthError("session expired")
    if not payload.get("sub"):
        raise AuthError("session has no subject")
    return payload


def compare_shared_key(provided: str | None, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.strip(), expected)


def email_allowed(email: str, allowed: tuple[str, ...]) -> bool:
    """ALLOWED_EMAILS가 비어 있으면 제한 없음, 있으면 대소문자 무시하고 비교한다."""
    if not allowed:
        return True
    normalized = (email or "").strip().lower()
    return normalized in {item.strip().lower() for item in allowed}
