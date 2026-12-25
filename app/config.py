"""Runtime configuration. Every secret is read from environment variables only."""

import os

from dotenv import load_dotenv

load_dotenv()

APP_NAME = "ROY Core"
APP_VERSION = "4.0.0"
CREATOR_NAME = "Roy"

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))
MAX_SEARCH_RESULTS = max(1, min(int(os.getenv("MAX_SEARCH_RESULTS", "5")), 10))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

HISTORY_LIMIT = 12
CHAT_RATE_LIMIT_PER_MINUTE = int(os.getenv("CHAT_RATE_LIMIT_PER_MINUTE", "20"))
CONTACT_RATE_LIMIT_PER_HOUR = int(os.getenv("CONTACT_RATE_LIMIT_PER_HOUR", "5"))


def allowed_origins() -> list[str]:
    """Extra browser origins allowed to call the API. The bundled UI is same-origin."""
    extra = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    return ["http://127.0.0.1:8000", "http://localhost:8000", *extra]


def database_url() -> str | None:
    return os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or None


def hash_salt() -> str:
    return os.getenv("IP_HASH_SALT") or os.getenv("DATABASE_URL", "roy-core")[:32]
