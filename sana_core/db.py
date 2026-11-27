"""SQLAlchemy engine/session factory. No implicit schema creation in production."""
from __future__ import annotations
from contextlib import contextmanager
from sqlalchemy import create_engine, event, inspect as sa_inspect, text
from sqlalchemy.orm import sessionmaker, Session
from .config import settings

_engine = None
_factory = None

def get_engine():
    global _engine, _factory
    if _engine is None:
        cfg = settings()
        _engine = create_engine(cfg.database_url, pool_pre_ping=True, pool_recycle=1800, future=True)
        _factory = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False, class_=Session)
    return _engine

def session_factory():
    get_engine()
    return _factory

@contextmanager
def session_scope():
    session = session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

@event.listens_for(Session, "before_flush")
def _guard_posted_journal_fiscal_period(session, flush_context, instances):
    """Attach every newly posted journal to exactly one open accounting period."""
    from .fiscal_periods import resolve_fiscal_period
    from .models import JournalEntry

    candidates = list(session.new) + list(session.dirty)
    for entry in candidates:
        if not isinstance(entry, JournalEntry):
            continue
        state = sa_inspect(entry)
        changed = entry in session.new or any(
            state.attrs[name].history.has_changes()
            for name in ("status", "organization_id", "entry_date", "fiscal_period_id")
        )
        if not changed:
            continue
        period = resolve_fiscal_period(
            session,
            organization_id=entry.organization_id,
            effective_at=entry.entry_date,
            fiscal_period_id=entry.fiscal_period_id,
            require_open=(entry.status == "posted"),
        )
        entry.fiscal_period_id = period.id


def database_health() -> bool:
    with session_scope() as session:
        session.execute(text("SELECT 1"))
    return True
