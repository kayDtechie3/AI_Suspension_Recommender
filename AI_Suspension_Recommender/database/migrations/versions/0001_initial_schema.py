"""Initial 16-table schema and append-only audit/review triggers.

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-29
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from database.connection import Base
from database.database_manager import SQLITE_IMMUTABILITY_TRIGGERS
import database.models  # noqa: F401

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    if bind.dialect.name == "sqlite":
        for ddl in SQLITE_IMMUTABILITY_TRIGGERS:
            op.execute(ddl)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_update;")
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete;")
        op.execute("DROP TRIGGER IF EXISTS trg_clinical_reviews_no_update;")
        op.execute("DROP TRIGGER IF EXISTS trg_clinical_reviews_no_delete;")
    Base.metadata.drop_all(bind=bind)
