"""Application settings loaded from environment variables with safe local defaults."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "roorkee_split.db"


def get_db_path() -> Path:
    """Return the configured SQLite database file path."""
    raw = os.getenv("DB_PATH", "").strip()
    return Path(raw) if raw else DEFAULT_DB_PATH


def get_jwt_secret() -> str:
    """Return the HMAC secret used to sign bearer JWT tokens."""
    return os.getenv("JWT_SECRET", "dev-iitr-roorkee-split-secret-change-in-prod")


def get_token_ttl_seconds() -> int:
    """Return token lifetime in seconds (default: 7 days)."""
    raw = os.getenv("TOKEN_TTL_SECONDS", "").strip()
    return int(raw) if raw.isdigit() else 60 * 60 * 24 * 7


def get_cors_origins() -> list[str]:
    """Return allowed CORS origins from a comma-separated env var."""
    raw = os.getenv("CORS_ORIGINS", "*").strip()
    if not raw or raw == "*":
        return ["*"]
    return [origin.strip() for origin in raw.split(",") if origin.strip()]
