import os
from dataclasses import dataclass


@dataclass
class _Settings:
    DATABASE_URL: str = os.getenv("LS_DATABASE_URL", "sqlite+aiosqlite:///./license.db")
    SIGNING_KEY_PATH: str = os.getenv("LS_SIGNING_KEY_PATH", "./signing_key.pem")
    LS_WEBHOOK_SECRET: str = os.getenv("LS_WEBHOOK_SECRET", "")
    # The app renews its license every 14 days, and each renewal extends the session.
    # So it must outlast that, plus the time a family's server may be offline.
    SESSION_TTL_SECONDS: int = int(
        os.getenv("LS_SESSION_TTL_SECONDS", str(90 * 86400)))
    CODE_TTL_SECONDS: int = int(os.getenv("LS_CODE_TTL_SECONDS", "600"))


settings = _Settings()
