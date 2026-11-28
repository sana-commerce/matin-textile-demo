"""One-connection-per-unit-of-work PostgreSQL boundary for SANA core.

A transaction requires an authenticated BusinessContext. Metadata is set with
PostgreSQL SET LOCAL semantics; this module owns commit, rollback and close.
It never runs migrations or falls back to SQLite.
"""
from __future__ import annotations
from contextlib import contextmanager
from typing import Callable, Iterator
from sana_accounting.database import connect_postgres
from .context import BusinessContext

class CoreDatabaseError(RuntimeError):
    """A core database operation could not be completed safely."""

class CoreDatabase:
    def __init__(self, connection_factory: Callable[[], object] = connect_postgres):
        if not callable(connection_factory):
            raise TypeError("connection_factory must be callable.")
        self._connection_factory = connection_factory

    @contextmanager
    def transaction(self, context: BusinessContext, *, read_only: bool = False) -> Iterator[object]:
        """Yield a scoped connection; commit on success, rollback on any error."""
        if not isinstance(context, BusinessContext):
            raise CoreDatabaseError("An explicit BusinessContext is required.")
        conn = self._connection_factory()
        try:
            cur = conn.cursor()
            if read_only:
                cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SELECT set_config('sana.business_instance_id', %s, true)",
                        (str(context.business_instance_id),))
            cur.execute("SELECT set_config('sana.actor_user_id', %s, true)",
                        (str(context.actor_user_id) if context.actor_user_id else "",))
            cur.execute("SELECT set_config('sana.request_id', %s, true)",
                        (context.request_id or "",))
            cur.close()
            yield conn
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass
