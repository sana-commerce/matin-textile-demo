"""Environment-driven configuration shared by all SANA deployments."""
from __future__ import annotations
import os
from dataclasses import dataclass

@dataclass(frozen=True)
class Settings:
    database_url: str
    session_ttl_seconds: int
    session_cookie_name: str
    session_cookie_secure: bool
    password_iterations: int
    deployment_mode: str

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.environ.get("SANA_DATABASE_URL", "").strip()
        if not url:
            raise RuntimeError("SANA_DATABASE_URL is required; configure persistent PostgreSQL.")
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return cls(
            database_url=url,
            session_ttl_seconds=max(300, int(os.environ.get("SANA_SESSION_TTL", "43200"))),
            session_cookie_name=os.environ.get("SANA_SESSION_COOKIE", "sana_session"),
            session_cookie_secure=os.environ.get("SANA_COOKIE_SECURE", "true").lower() in {"1", "true", "yes"},
            password_iterations=max(300_000, int(os.environ.get("SANA_PASSWORD_ITERATIONS", "600000"))),
            deployment_mode=os.environ.get("SANA_DEPLOYMENT_MODE", "cloud").lower(),
        )

settings = Settings.from_env
