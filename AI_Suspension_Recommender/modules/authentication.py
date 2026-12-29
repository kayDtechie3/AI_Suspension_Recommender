"""Authentication, Argon2id hashing, session management, and RBAC enforcement."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, FrozenSet, Optional, Sequence, Set

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from config.settings import Settings
from database.database_manager import DatabaseManager
from database.models import User, utc_now
from modules.audit_logger import AuditLogger
from utils.security import FieldEncryptor
from utils.validators import AuditOutcome, LoginSchema, UserCreateSchema, UserRole


class AuthenticationError(Exception):
    """Raised on failed login, inactive/locked account, or expired session."""


class AuthorizationError(PermissionError):
    """Raised when an authenticated user lacks required role or permission."""


class UserConflictError(ValueError):
    """Raised when creating a user with an existing username or email."""


# Permission identifiers mapped to Phase 1 SRS Section 4.2 RBAC Matrix.
ROLE_PERMISSIONS: Dict[UserRole, FrozenSet[str]] = {
    UserRole.ADMIN: frozenset(
        {
            "dashboard:read",
            "product:read",
            "product:write_draft",
            "report:read_system",
            "audit:read_all",
            "ai_assistant:use",
            "settings:manage",
            "users:manage",
        }
    ),
    UserRole.PHARMACIST: frozenset(
        {
            "dashboard:read",
            "patient:read",
            "patient:create",
            "patient:update",
            "patient:clinical_write",
            "product:read",
            "product:write_draft",
            "product:verify",
            "product:deactivate",
            "recommendation:execute",
            "safety:execute",
            "review:read",
            "review:decide",
            "report:read_clinical",
            "report:export_clinical",
            "audit:read_own",
            "ai_assistant:use",
        }
    ),
    UserRole.PHYSICIAN: frozenset(
        {
            "dashboard:read",
            "patient:read",
            "patient:create",
            "patient:update",
            "patient:clinical_write",
            "product:read",
            "recommendation:execute",
            "safety:execute",
            "review:read",
            "review:decide",
            "report:read_clinical",
            "report:export_clinical",
            "audit:read_own",
            "ai_assistant:use",
        }
    ),
    UserRole.TECHNICIAN: frozenset(
        {
            "dashboard:read_limited",
            "patient:read_masked",
            "patient:create",
            "patient:update",
            "patient:clinical_draft",
            "product:read",
            "recommendation:prepare",
            "safety:execute",
            "ai_assistant:use",
        }
    ),
    UserRole.AUDITOR: frozenset(
        {
            "dashboard:read",
            "product:read",
            "review:read",
            "report:read_compliance",
            "report:export_compliance",
            "audit:read_all",
        }
    ),
}


@dataclass
class SessionContext:
    """In-memory authenticated user session metadata."""

    token: str
    user_id: int
    username: str
    full_name: str
    role: UserRole
    created_at: datetime
    last_activity_at: datetime


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize SQLite naive datetimes back to timezone-aware UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def has_permission(role: UserRole, permission: str) -> bool:
    """Return True if the supplied role grants the requested permission."""
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


class AuthenticationService:
    """Handles user lifecycle, Argon2id password verification, lockout, and RBAC."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        settings: Settings,
        audit_logger: AuditLogger,
        encryptor: FieldEncryptor,
    ) -> None:
        self._db = db_manager
        self._settings = settings
        self._audit = audit_logger
        self._encryptor = encryptor
        self._hasher = PasswordHasher(
            time_cost=3,
            memory_cost=65536,
            parallelism=2,
            hash_len=32,
            salt_len=16,
        )
        # Dummy hash used to keep verification timing consistent for unknown users.
        self._dummy_hash = self._hasher.hash("dummy-timing-guard-placeholder!")
        self._sessions: Dict[str, SessionContext] = {}

    def hash_password(self, plain_password: str) -> str:
        """Hash a plaintext password using Argon2id."""
        return self._hasher.hash(plain_password)

    def verify_password(self, password_hash: str, plain_password: str) -> bool:
        """Verify a plaintext password against an Argon2id hash."""
        try:
            return self._hasher.verify(password_hash, plain_password)
        except (VerifyMismatchError, InvalidHashError, ValueError):
            return False

    def user_count(self) -> int:
        """Return total number of registered user accounts."""
        with self._db.session() as db_session:
            return int(db_session.scalar(select(func.count(User.id))) or 0)

    def bootstrap_first_admin(self, payload: UserCreateSchema) -> User:
        """One-time first-run administrator creation (locks once any user exists)."""
        if payload.role != UserRole.ADMIN:
            raise ValueError("Initial bootstrap account must have ADMIN role.")
        password_hash = self.hash_password(payload.password)
        encrypted_license = self._encryptor.encrypt(payload.license_number)
        with self._db.session() as db_session:
            existing = int(db_session.scalar(select(func.count(User.id))) or 0)
            if existing > 0:
                raise AuthorizationError(
                    "Bootstrap disabled: at least one user account already exists."
                )
            user = User(
                username=payload.username,
                email=payload.email,
                password_hash=password_hash,
                full_name=payload.full_name,
                role=payload.role.value,
                license_number_enc=encrypted_license,
                is_active=True,
                failed_login_count=0,
            )
            db_session.add(user)
            db_session.flush()
            self._audit.log(
                action_type="BOOTSTRAP_ADMIN",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=user.id,
                actor_role=UserRole.ADMIN.value,
                entity_type="users",
                entity_id=user.id,
                metadata={"username": user.username, "role": user.role},
                session=db_session,
            )
            return user

    def create_user(
        self,
        payload: UserCreateSchema,
        actor: SessionContext,
    ) -> User:
        """Create a new system user (restricted to ADMIN role)."""
        self.require_permission(actor, "users:manage", entity_type="users")
        return self._insert_user(payload=payload, actor=actor, action="USER_CREATE")

    def _insert_user(
        self,
        payload: UserCreateSchema,
        actor: Optional[SessionContext],
        action: str,
    ) -> User:
        password_hash = self.hash_password(payload.password)
        encrypted_license = self._encryptor.encrypt(payload.license_number)
        with self._db.session() as db_session:
            user = User(
                username=payload.username,
                email=payload.email,
                password_hash=password_hash,
                full_name=payload.full_name,
                role=payload.role.value,
                license_number_enc=encrypted_license,
                is_active=True,
                failed_login_count=0,
            )
            db_session.add(user)
            try:
                db_session.flush()
            except IntegrityError as exc:
                raise UserConflictError(
                    "Username or email address is already registered."
                ) from exc

            self._audit.log(
                action_type=action,
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=actor.user_id if actor else user.id,
                actor_role=actor.role.value if actor else UserRole.ADMIN.value,
                entity_type="users",
                entity_id=user.id,
                metadata={"username": user.username, "role": user.role},
                session=db_session,
            )
            return user

    def authenticate(self, raw_username: str, raw_password: str) -> SessionContext:
        """Verify credentials, enforce lockout policy, and issue a session token."""
        creds = LoginSchema(username=raw_username, password=raw_password)
        now = utc_now()

        with self._db.session() as db_session:
            user = db_session.scalar(
                select(User).where(User.username == creds.username)
            )
            if user is None:
                # Spend comparable Argon2id time to avoid username enumeration.
                self.verify_password(self._dummy_hash, creds.password)
                self._audit.log(
                    action_type="LOGIN_ATTEMPT",
                    outcome=AuditOutcome.FAILURE,
                    actor_user_id=None,
                    actor_role=None,
                    entity_type="users",
                    entity_id=None,
                    metadata={"reason": "invalid_credentials"},
                    session=db_session,
                )
                raise AuthenticationError("Invalid username or password.")

            locked_until = _ensure_utc(user.locked_until)
            if locked_until and locked_until > now:
                self._audit.log(
                    action_type="LOGIN_ATTEMPT",
                    outcome=AuditOutcome.DENIED,
                    actor_user_id=user.id,
                    actor_role=user.role,
                    entity_type="users",
                    entity_id=user.id,
                    metadata={"reason": "account_locked"},
                    session=db_session,
                )
                raise AuthenticationError(
                    "Account is temporarily locked due to repeated failed attempts."
                )

            if not user.is_active:
                self._audit.log(
                    action_type="LOGIN_ATTEMPT",
                    outcome=AuditOutcome.DENIED,
                    actor_user_id=user.id,
                    actor_role=user.role,
                    entity_type="users",
                    entity_id=user.id,
                    metadata={"reason": "account_inactive"},
                    session=db_session,
                )
                raise AuthenticationError("Account is inactive. Contact an administrator.")

            if not self.verify_password(user.password_hash, creds.password):
                user.failed_login_count += 1
                reason = "invalid_credentials"
                if user.failed_login_count >= self._settings.max_failed_login_attempts:
                    user.locked_until = now + timedelta(
                        minutes=self._settings.lockout_duration_minutes
                    )
                    reason = "invalid_credentials_locked"
                self._audit.log(
                    action_type="LOGIN_ATTEMPT",
                    outcome=AuditOutcome.FAILURE,
                    actor_user_id=user.id,
                    actor_role=user.role,
                    entity_type="users",
                    entity_id=user.id,
                    metadata={
                        "reason": reason,
                        "failed_count": user.failed_login_count,
                    },
                    session=db_session,
                )
                raise AuthenticationError("Invalid username or password.")

            # Successful login — reset counters and transparently rehash if needed.
            user.failed_login_count = 0
            user.locked_until = None
            user.last_login_at = now
            if self._hasher.check_needs_rehash(user.password_hash):
                user.password_hash = self.hash_password(creds.password)

            token = secrets.token_urlsafe(32)
            ctx = SessionContext(
                token=token,
                user_id=user.id,
                username=user.username,
                full_name=user.full_name,
                role=UserRole(user.role),
                created_at=now,
                last_activity_at=now,
            )
            self._sessions[token] = ctx

            self._audit.log(
                action_type="LOGIN_SUCCESS",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=user.id,
                actor_role=user.role,
                entity_type="users",
                entity_id=user.id,
                metadata={"username": user.username},
                session=db_session,
            )
            return ctx

    def validate_session(self, token: Optional[str]) -> SessionContext:
        """Return active SessionContext if valid and unexpired; refresh idle timer."""
        if not token or token not in self._sessions:
            raise AuthenticationError("Session not found or has ended.")

        ctx = self._sessions[token]
        now = utc_now()
        idle_limit = timedelta(minutes=self._settings.session_timeout_minutes)
        abs_limit = timedelta(hours=self._settings.session_absolute_hours)

        if (now - ctx.last_activity_at) > idle_limit or (now - ctx.created_at) > abs_limit:
            self._sessions.pop(token, None)
            self._audit.log(
                action_type="SESSION_EXPIRED",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=ctx.user_id,
                actor_role=ctx.role.value,
                entity_type="users",
                entity_id=ctx.user_id,
            )
            raise AuthenticationError("Session expired. Please sign in again.")

        ctx.last_activity_at = now
        return ctx

    def logout(self, token: Optional[str]) -> None:
        """Invalidate an active session token and log the logout event."""
        if not token:
            return
        ctx = self._sessions.pop(token, None)
        if ctx is not None:
            self._audit.log(
                action_type="LOGOUT",
                outcome=AuditOutcome.SUCCESS,
                actor_user_id=ctx.user_id,
                actor_role=ctx.role.value,
                entity_type="users",
                entity_id=ctx.user_id,
            )

    def require_permission(
        self,
        session_ctx: Optional[SessionContext],
        permission: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[object] = None,
    ) -> SessionContext:
        """Enforce authenticated RBAC permission and audit any denied access."""
        if session_ctx is None:
            self._audit.log(
                action_type="UNAUTHORIZED_ACCESS_ATTEMPT",
                outcome=AuditOutcome.DENIED,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata={"permission": permission, "reason": "unauthenticated"},
            )
            raise AuthenticationError("Authentication required.")

        active_ctx = self.validate_session(session_ctx.token)
        if not has_permission(active_ctx.role, permission):
            self._audit.log(
                action_type="UNAUTHORIZED_ACCESS_ATTEMPT",
                outcome=AuditOutcome.DENIED,
                actor_user_id=active_ctx.user_id,
                actor_role=active_ctx.role.value,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata={"permission": permission, "reason": "insufficient_role"},
            )
            raise AuthorizationError(
                f"Role '{active_ctx.role.value}' is not authorized for '{permission}'."
            )
        return active_ctx

    def require_role(
        self,
        session_ctx: Optional[SessionContext],
        allowed_roles: Sequence[UserRole],
        entity_type: Optional[str] = None,
        entity_id: Optional[object] = None,
    ) -> SessionContext:
        """Enforce membership in an explicit allowlist of roles."""
        if session_ctx is None:
            raise AuthenticationError("Authentication required.")
        active_ctx = self.validate_session(session_ctx.token)
        allowed: Set[UserRole] = set(allowed_roles)
        if active_ctx.role not in allowed:
            self._audit.log(
                action_type="UNAUTHORIZED_ACCESS_ATTEMPT",
                outcome=AuditOutcome.DENIED,
                actor_user_id=active_ctx.user_id,
                actor_role=active_ctx.role.value,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata={
                    "allowed_roles": sorted(r.value for r in allowed),
                    "reason": "role_not_allowed",
                },
            )
            raise AuthorizationError(
                f"Role '{active_ctx.role.value}' is not permitted for this action."
            )
        return active_ctx

    def decrypt_license_number(self, encrypted_value: Optional[str]) -> Optional[str]:
        """Decrypt a user's stored professional license number."""
        return self._encryptor.decrypt(encrypted_value)
