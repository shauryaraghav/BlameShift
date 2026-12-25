"""SQLAlchemy engine and session management supporting PostgreSQL and SQLite WAL."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, scoped_session, sessionmaker

from deploypulse.config import settings


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str | None = None):
    url = database_url or settings.database_url
    is_sqlite = url.startswith("sqlite")
    kwargs = {"future": True}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}
    else:
        kwargs["pool_pre_ping"] = True
        kwargs["pool_size"] = 10
        kwargs["max_overflow"] = 20

    eng = create_engine(url, **kwargs)
    if is_sqlite:
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _conn_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()
    return eng


engine = build_engine()
SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
ScopedSession = scoped_session(SessionFactory)


def configure_database(database_url: str) -> None:
    """Rebind global engine/session factory (used by tests or dynamic runtime config)."""
    global engine, SessionFactory, ScopedSession
    ScopedSession.remove()
    engine.dispose()
    engine = build_engine(database_url)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    ScopedSession = scoped_session(SessionFactory)


def init_db() -> None:
    from deploypulse import models  # noqa: F401
    Base.metadata.create_all(bind=engine)


@contextmanager
def db_session() -> Iterator[Session]:
    session = SessionFactory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database_health() -> dict:
    """Run a real SELECT 1 health query against the configured database."""
    import time

    t0 = time.perf_counter()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        dialect = engine.dialect.name
        return {"status": "ok", "dialect": dialect, "latency_ms": latency_ms}
    except Exception as exc:
        return {"status": "error", "dialect": engine.dialect.name, "error": str(exc)}
