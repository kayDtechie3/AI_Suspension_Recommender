"""Append-only audit logging service with automatic PHI/secret scrubbing."""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Mapping, Optional

from sqlalchemy import desc, select

from database.database_manager import DatabaseManager
from database.models import AuditLog
from utils.validators import AuditOutcome

# Keys strictly prohibited inside audit metadata payloads to protect privacy.
_BLOCKED_METADATA_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "passwd",
        "token",
        "secret",
        "api_key",
        "encryption_key",
        "clinical_notes",
        "clinical_history",
        "display_name",
        "display_name_enc",
        "full_name",
        "license_number",
        "license_number_enc",
        "reaction_description",
        "notes",
        "email",
    }
)


def sanitize_metadata(metadata: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Strip prohibited PHI/credential keys recursively from audit metadata."""
    if not metadata:
        return {}
    clean: Dict[str, Any] = {}
    for key, value in metadata.items():
        key_str = str(key).strip()
        if key_str.lower() in _BLOCKED_METADATA_KEYS:
            clean[key_str] = "[REDACTED]"
            continue
        if isinstance(value, Mapping):
            clean[key_str] = sanitize_metadata(value)
        elif isinstance(value, (str, int, float, bool)) or value is None:
            clean[key_str] = str(value)[:300] if isinstance(value, str) else value
        elif isinstance(value, (list, tuple)):
            clean[key_str] = [
                sanitize_metadata(item)
                if isinstance(item, Mapping)
                else str(item)[:120]
                for item in value[:25]
            ]
        else:
            clean[key_str] = str(value)[:200]
    return clean


class AuditLogger:
    """Writes and queries immutable audit trail records."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager

    def log(
        self,
        action_type: str,
        outcome: AuditOutcome = AuditOutcome.SUCCESS,
        actor_user_id: Optional[int] = None,
        actor_role: Optional[str] = None,
        entity_type: Optional[str] = None,
        entity_id: Optional[object] = None,
        metadata: Optional[Mapping[str, Any]] = None,
        session: Optional[Any] = None,
    ) -> AuditLog:
        """Append a single audit event.

        Pass an existing SQLAlchemy `session` to commit atomically alongside
        another domain transaction; otherwise a dedicated transaction is used.
        """
        safe_meta = sanitize_metadata(metadata)
        entry = AuditLog(
            event_uuid=str(uuid.uuid4()),
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action_type=action_type.strip().upper()[:80],
            entity_type=entity_type[:60] if entity_type else None,
            entity_id=str(entity_id)[:80] if entity_id is not None else None,
            outcome=outcome.value if isinstance(outcome, AuditOutcome) else str(outcome),
            summary_metadata_json=json.dumps(safe_meta, sort_keys=True),
        )

        if session is not None:
            session.add(entry)
            session.flush()
            return entry

        with self._db.session() as db_session:
            db_session.add(entry)
            db_session.flush()
            return entry

    def list_recent(
        self,
        limit: int = 100,
        action_type: Optional[str] = None,
        actor_user_id: Optional[int] = None,
        outcome: Optional[str] = None,
    ) -> List[AuditLog]:
        """Query recent audit log records with optional filters."""
        capped_limit = max(1, min(limit, 500))
        with self._db.session() as db_session:
            stmt = select(AuditLog)
            if action_type:
                stmt = stmt.where(AuditLog.action_type == action_type.strip().upper())
            if actor_user_id is not None:
                stmt = stmt.where(AuditLog.actor_user_id == actor_user_id)
            if outcome:
                stmt = stmt.where(AuditLog.outcome == outcome.strip().upper())
            stmt = stmt.order_by(desc(AuditLog.occurred_at), desc(AuditLog.id)).limit(
                capped_limit
            )
            return list(db_session.scalars(stmt).all())
