"""SQLAlchemy engine/session factory. No implicit schema creation in production."""
from __future__ import annotations
from contextlib import contextmanager
from sqlalchemy import create_engine, text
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

def database_health() -> bool:
    with session_scope() as session:
        session.execute(text("SELECT 1"))
    return True
