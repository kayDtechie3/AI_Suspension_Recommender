"""SQLAlchemy 2.x engine factory, SQLite hardening, and transactional sessions."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    """Declarative base class for all 16 ORM models."""


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    """Create parent directory for file-backed SQLite databases if missing."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return
    if not url.database or url.database == ":memory:":
        return
    Path(url.database).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def _configure_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    """Enforce foreign keys, WAL mode, and busy timeout on SQLite connections."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON;")
        cursor.execute("PRAGMA busy_timeout = 5000;")
        # WAL improves concurrency on file-backed DBs; ignored silently in :memory:.
        cursor.execute("PRAGMA journal_mode = WAL;")
    finally:
        cursor.close()


def create_db_engine(database_url: str, echo: bool = False) -> Engine:
    """Create a hardened SQLAlchemy engine for SQLite or PostgreSQL."""
    _ensure_sqlite_parent_dir(database_url)
    url = make_url(database_url)
    backend = url.get_backend_name()

    if backend == "sqlite":
        is_memory = not url.database or url.database == ":memory:"
        kwargs = {
            "echo": echo,
            "future": True,
            "connect_args": {"check_same_thread": False},
        }
        if is_memory:
            kwargs["poolclass"] = StaticPool
        engine = create_engine(database_url, **kwargs)
        event.listen(engine, "connect", _configure_sqlite_pragmas)
        return engine

    # PostgreSQL / other relational DB configuration
    return create_engine(
        database_url,
        echo=echo,
        future=True,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a SQLAlchemy sessionmaker bound to the supplied engine."""
    return sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        class_=Session,
    )


@contextmanager
def get_db_session(
    session_factory: sessionmaker[Session],
) -> Generator[Session, None, None]:
    """Provide an atomic transactional session with rollback on exception."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def is_sqlite_engine(engine: Optional[Engine]) -> bool:
    """Return True if the supplied SQLAlchemy engine targets SQLite."""
    return engine is not None and engine.dialect.name == "sqlite"
