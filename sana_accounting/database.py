"""PostgreSQL connection factory for the SANA accounting services.

The legacy Matin demo still uses SQLite for its prototype UI. This module
intentionally does not fall back to SQLite: accounting services require the
dedicated PostgreSQL database configured through SANA_DATABASE_URL or
DATABASE_URL. No schema migration is run implicitly at connection time.
"""
from __future__ import annotations

import os
from typing import Mapping
from urllib.parse import urlparse


class DatabaseConfigurationError(RuntimeError):
    """The SANA PostgreSQL connection is missing or unsafe."""


def resolve_database_dsn(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    dsn = (env.get("SANA_DATABASE_URL") or env.get("DATABASE_URL") or "").strip()
    if not dsn:
        raise DatabaseConfigurationError(
            "Set SANA_DATABASE_URL (or DATABASE_URL) to the SANA PostgreSQL connection string."
        )
    parsed = urlparse(dsn)
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.hostname:
        raise DatabaseConfigurationError("SANA database URL must be a PostgreSQL URL.")
    if not parsed.username or not parsed.password or not parsed.path.strip("/"):
        raise DatabaseConfigurationError("SANA PostgreSQL URL must include credentials and a database name.")

    sslmode = env.get("SANA_DATABASE_SSLMODE", "").strip().lower()
    hosted = bool(env.get("RENDER") or env.get("RENDER_SERVICE_ID"))
    if hosted and sslmode not in ("require", "verify-ca", "verify-full"):
        raise DatabaseConfigurationError(
            "Hosted SANA PostgreSQL connections must set SANA_DATABASE_SSLMODE=require (or stronger)."
        )
    if sslmode:
        # psycopg accepts libpq keyword options in the URI query string.
        from urllib.parse import parse_qsl, urlencode, urlunparse
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query["sslmode"] = sslmode
        parsed = parsed._replace(query=urlencode(query))
        dsn = urlunparse(parsed)
    return dsn


def connect_postgres():
    """Open one DB-API connection; callers own commit/rollback and close."""
    dsn = resolve_database_dsn()
    try:
        import psycopg
    except ImportError as exc:
        raise DatabaseConfigurationError(
            "The PostgreSQL driver is not installed; install requirements.txt."
        ) from exc
    try:
        return psycopg.connect(dsn, connect_timeout=5, autocommit=False)
    except Exception as exc:
        # Never echo a DSN or driver error that may contain credentials.
        raise DatabaseConfigurationError(
            "Could not connect to the configured SANA PostgreSQL database."
        ) from exc


def connection_factory():
    """Callable compatible with SANA accounting service constructors."""
    return connect_postgres
