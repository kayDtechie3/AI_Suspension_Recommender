"""Database lifecycle, immutability triggers, and health verification."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Dict, Generator, List

from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from database.connection import (
    Base,
    create_db_engine,
    create_session_factory,
    get_db_session,
    is_sqlite_engine,
)
import database.models  # noqa: F401 — ensure all ORM tables are registered.

SQLITE_IMMUTABILITY_TRIGGERS: List[str] = [
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
    BEFORE UPDATE ON audit_logs
    BEGIN
        SELECT RAISE(ABORT, 'audit_logs records are immutable and cannot be updated.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
    BEFORE DELETE ON audit_logs
    BEGIN
        SELECT RAISE(ABORT, 'audit_logs records are immutable and cannot be deleted.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_clinical_reviews_no_update
    BEFORE UPDATE ON clinical_reviews
    BEGIN
        SELECT RAISE(ABORT, 'clinical_reviews records are immutable and cannot be updated.');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_clinical_reviews_no_delete
    BEFORE DELETE ON clinical_reviews
    BEGIN
        SELECT RAISE(ABORT, 'clinical_reviews records are immutable and cannot be deleted.');
    END;
    """,
]


def install_sqlite_immutability_triggers(engine: Engine) -> None:
    """Install append-only triggers on audit_logs and clinical_reviews (SQLite)."""
    if not is_sqlite_engine(engine):
        return
    with engine.begin() as conn:
        for ddl in SQLITE_IMMUTABILITY_TRIGGERS:
            conn.execute(text(ddl))


class DatabaseManager:
    """Centralized coordinator for SQLAlchemy engines, schema init, and sessions."""

    def __init__(self, database_url: str, echo: bool = False) -> None:
        self.database_url = database_url
        self.engine: Engine = create_db_engine(database_url, echo=echo)
        self.session_factory: sessionmaker[Session] = create_session_factory(
            self.engine
        )

    def init_database(self) -> None:
        """Create all tables (dev/test convenience) and install immutability triggers.

        For version-controlled production schema management, run Alembic migrations
        (`alembic -c database/migrations/alembic.ini upgrade head`).
        """
        Base.metadata.create_all(bind=self.engine)
        install_sqlite_immutability_triggers(self.engine)

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        """Yield a transactional SQLAlchemy session."""
        with get_db_session(self.session_factory) as db_session:
            yield db_session

    def list_tables(self) -> List[str]:
        """Return sorted list of table names currently present in the database."""
        return sorted(inspect(self.engine).get_table_names())

    def health_check(self) -> Dict[str, object]:
        """Perform a lightweight connectivity check without exposing credentials."""
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {
            "status": "ok",
            "dialect": self.engine.dialect.name,
            "table_count": len(self.list_tables()),
        }

    def dispose(self) -> None:
        """Dispose underlying SQLAlchemy connection pool."""
        self.engine.dispose()
