"""AI 비서실 릴레이 — 메타 뮤즈 · 피클 AI · 김대리(Claude) 자동 회의용 FastAPI 서버.

키·이메일·클라이언트 ID·CORS는 전부 환경변수에서만 온다(코드에 하드코딩 금지).
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import google_auth, meeting
from .auth import (
    AuthError,
    compare_shared_key,
    email_allowed,
    issue_session_token,
    verify_session_token,
)
from .config import Settings, get_settings
from .store import Store

WINDOW_SECONDS = 60


class RateLimiter:
    """분당 요청 제한(슬라이딩 윈도우). 초과하면 Retry-After 값을 돌려준다."""

    def __init__(self, limit_per_minute: int):
        self.limit = max(1, int(limit_per_minute))
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def hit(self, identity: str, now: float | None = None) -> int | None:
        moment = time.time() if now is None else now
        with self._lock:
            bucket = self._hits[identity]
            while bucket and moment - bucket[0] >= WINDOW_SECONDS:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return max(1, int(WINDOW_SECONDS - (moment - bucket[0])) + 1)
            bucket.append(moment)
            return None


# ---------- 요청/응답 모델 ----------


class GoogleLoginIn(BaseModel):
    id_token: str = Field(min_length=10)


class SendIn(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    source: Literal["web", "agent-room", "pickle", "claude"] = "agent-room"
    meeting_turns: int = Field(default=1, ge=1, le=10)
    topic: str | None = Field(default=None, max_length=200)


class ReplyIn(BaseModel):
    id: str = Field(min_length=1)
    reply: str = Field(min_length=1, max_length=20000)


class AckIn(BaseModel):
    id: str | None = None
    ids: list[str] | None = None


# ---------- 인증 의존성 ----------


def _authenticate(request: Request) -> str:
    settings: Settings = request.app.state.settings
    api_key = request.headers.get("X-API-Key")
    if compare_shared_key(api_key, settings.relay_shared_key):
        return "key"
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        # 뮤즈 같은 외부 연결 도구는 열쇠를 "Bearer 열쇠" 모양으로 보내기도 함
        if compare_shared_key(token, settings.relay_shared_key):
            return "key"
        try:
            payload = verify_session_token(token, settings.effective_session_secret)
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        return f"session:{payload['sub']}"
    if api_key:
        raise HTTPException(status_code=401, detail="invalid API key")
    raise HTTPException(status_code=401, detail="authentication required")


def require_auth(request: Request) -> str:
    identity = _authenticate(request)
    limiter: RateLimiter = request.app.state.limiter
    retry_after = limiter.hit(identity)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    return identity


# ---------- 앱 ----------


def create_app(settings: Settings | None = None, store: Store | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    app = FastAPI(title="AI Office Relay", version="1.0.0", docs_url="/docs", redoc_url=None)
    app.state.settings = resolved_settings
    app.state.store = store or Store(resolved_settings.state_path, max_items=resolved_settings.max_items)
    app.state.limiter = RateLimiter(resolved_settings.rate_limit_per_minute)
    app.state.login_limiter = RateLimiter(20)

    if resolved_settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved_settings.allowed_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-API-Key"],
            max_age=600,
        )

    @app.exception_handler(AuthError)
    async def _auth_error_handler(_request: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": exc.message})

    # ----- health -----
    @app.get("/")
    async def root() -> dict:
        return {
            "ok": True,
            "service": "ai-office-relay",
            "version": "1.0.0",
            "endpoints": [
                "/api/auth/google",
                "/api/muse-chat/send",
                "/api/muse-chat/signal",
                "/api/muse-chat/pending",
                "/api/muse-chat/reply",
                "/api/muse-chat/replies",
                "/api/muse-chat/ack",
                "/api/agent-chat/feed",
            ],
        }

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True, "status": "healthy"}

    # ----- login -----
    @app.post("/api/auth/google")
    async def auth_google(payload: GoogleLoginIn, request: Request) -> dict:
        client_ip = request.client.host if request.client else "unknown"
        retry_after = request.app.state.login_limiter.hit(f"ip:{client_ip}")
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail="too many login attempts",
                headers={"Retry-After": str(retry_after)},
            )
        claims = google_auth.verify_google_id_token(payload.id_token, resolved_settings.google_client_id)
        email = str(claims.get("email", "")).strip()
        if not email_allowed(email, resolved_settings.allowed_emails):
            raise HTTPException(status_code=403, detail="this Google account is not allowed")
        token, exp = issue_session_token(
            email,
            resolved_settings.effective_session_secret,
            ttl_hours=resolved_settings.session_ttl_hours,
        )
        expires_at = datetime.fromtimestamp(exp, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        return {
            "ok": True,
            "session_token": token,
            "email": email,
            "expires_at": expires_at,
            "expires_in": int(timedelta(seconds=exp - int(time.time())).total_seconds()),
        }

    # ----- muse chat -----
    @app.post("/api/muse-chat/send")
    async def muse_send(payload: SendIn, auth: str = Depends(require_auth)) -> dict:
        store: Store = app.state.store
        item = meeting.start(
            store,
            message=payload.message,
            source=payload.source,
            meeting_turns=payload.meeting_turns,
            topic=payload.topic,
        )
        return {
            "ok": True,
            "item": item,
            "meeting_id": item.get("meeting_id"),
            "meeting_turns": payload.meeting_turns,
        }

    @app.get("/api/muse-chat/signal")
    async def muse_signal(auth: str = Depends(require_auth)) -> dict:
        return {"ok": True, **app.state.store.signal()}

    @app.get("/api/muse-chat/pending")
    async def muse_pending(
        source: str | None = Query(default=None, description="쉼표로 구분: web,agent-room,pickle,claude"),
        limit: int = Query(default=20, ge=1, le=100),
        auth: str = Depends(require_auth),
    ) -> dict:
        sources = [part.strip() for part in (source or "").split(",") if part.strip()]
        items = app.state.store.pending(sources=sources or None, limit=limit)
        return {"ok": True, "count": len(items), "items": items}

    @app.post("/api/muse-chat/reply")
    async def muse_reply(payload: ReplyIn, auth: str = Depends(require_auth)) -> dict:
        store: Store = app.state.store
        item, created, fresh = store.mark_done(
            payload.id,
            payload.reply,
            planner=lambda done_item: meeting.plan_next_turn(store, done_item, payload.reply),
        )
        if item is None:
            raise HTTPException(status_code=404, detail="item not found")
        return {
            "ok": True,
            "item": item,
            "duplicate": not fresh,
            "next_turn": created,
            "turns_left": item.get("turns_left", 0),
        }

    @app.get("/api/muse-chat/replies")
    async def muse_replies(
        limit: int = Query(default=50, ge=1, le=100),
        include_acked: bool = Query(default=True),
        auth: str = Depends(require_auth),
    ) -> dict:
        items = app.state.store.done(limit=limit, include_acked=include_acked)
        return {"ok": True, "count": len(items), "items": items}

    @app.post("/api/muse-chat/ack")
    async def muse_ack(payload: AckIn, auth: str = Depends(require_auth)) -> dict:
        ids = [payload.id] if payload.id else []
        ids.extend(payload.ids or [])
        if not ids:
            raise HTTPException(status_code=422, detail="id or ids is required")
        changed = app.state.store.ack(ids)
        return {"ok": True, "acked": changed}

    # ----- agent room feed (읽기 전용) -----
    @app.get("/api/agent-chat/feed")
    async def agent_chat_feed(
        limit: int = Query(default=100, ge=1, le=100),
        auth: str = Depends(require_auth),
    ) -> dict:
        items = app.state.store.feed(limit=limit)
        return {"ok": True, "count": len(items), "items": items}

    return app


app = create_app()
