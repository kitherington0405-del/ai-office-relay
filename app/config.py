"""환경변수만으로 설정을 읽는다. 키·이메일·클라이언트 ID는 코드에 절대 넣지 않는다."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _split_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(part.strip() for part in value.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    relay_shared_key: str = ""
    session_secret: str = ""
    google_client_id: str = ""
    allowed_emails: tuple[str, ...] = field(default_factory=tuple)
    allowed_origins: tuple[str, ...] = field(default_factory=tuple)
    state_path: str = "/tmp/ai_office_relay/state.json"
    rate_limit_per_minute: int = 60
    session_ttl_hours: int = 24
    max_items: int = 100

    @property
    def effective_session_secret(self) -> str:
        # SESSION_SECRET이 없으면 공용 키에서 파생한다(둘 다 환경변수에만 존재).
        return self.session_secret or self.relay_shared_key


def load_settings_from_env() -> Settings:
    session_secret = os.environ.get("SESSION_SECRET", "").strip()
    shared_key = os.environ.get("RELAY_SHARED_KEY", "").strip()
    return Settings(
        relay_shared_key=shared_key,
        session_secret=session_secret,
        google_client_id=os.environ.get("GOOGLE_CLIENT_ID", "").strip(),
        allowed_emails=_split_csv(os.environ.get("ALLOWED_EMAILS")),
        allowed_origins=_split_csv(os.environ.get("ALLOWED_ORIGINS")),
        state_path=os.environ.get("STATE_PATH", "/tmp/ai_office_relay/state.json").strip(),
        rate_limit_per_minute=int(os.environ.get("RATE_LIMIT_PER_MINUTE", "60") or 60),
        session_ttl_hours=int(os.environ.get("SESSION_TTL_HOURS", "24") or 24),
        max_items=int(os.environ.get("MAX_ITEMS", "100") or 100),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings_from_env()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
