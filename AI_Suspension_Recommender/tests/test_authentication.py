"""Phase 2 tests for authentication, Argon2id hashing, lockout, RBAC, and audit scrubbing."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from database.models import utc_now
from modules.audit_logger import AuditLogger, sanitize_metadata
from modules.authentication import (
    AuthenticationError,
    AuthenticationService,
    AuthorizationError,
    SessionContext,
)
from utils.security import FieldEncryptor
from utils.validators import UserCreateSchema, UserRole


def test_argon2id_hash_and_verify(auth_service: AuthenticationService) -> None:
    hashed = auth_service.hash_password("Secure!Pass123")
    assert hashed.startswith("$argon2id$")
    assert auth_service.verify_password(hashed, "Secure!Pass123") is True
    assert auth_service.verify_password(hashed, "Wrong!Pass123") is False


def test_password_policy_rejects_weak_password() -> None:
    with pytest.raises(ValidationError):
        UserCreateSchema(
            username="weakuser",
            email="weak@example.org",
            full_name="Weak User",
            role=UserRole.TECHNICIAN,
            password="password",
        )


def test_bootstrap_locks_after_first_admin(
    auth_service: AuthenticationService,
    seeded_admin_session: SessionContext,
) -> None:
    assert seeded_admin_session.role == UserRole.ADMIN
    with pytest.raises(AuthorizationError):
        auth_service.bootstrap_first_admin(
            UserCreateSchema(
                username="second_admin",
                email="second@example.org",
                full_name="Second Admin",
                role=UserRole.ADMIN,
                password="Str0ng!AdminPassword2",
            )
        )


def test_account_lockout_after_repeated_failures(
    auth_service: AuthenticationService,
    seeded_admin_session: SessionContext,
    audit_logger: AuditLogger,
) -> None:
    auth_service.create_user(
        UserCreateSchema(
            username="lock_target",
            email="lock@example.org",
            full_name="Lock Target",
            role=UserRole.PHARMACIST,
            password="Valid!Password99",
        ),
        actor=seeded_admin_session,
    )
    for _ in range(5):
        with pytest.raises(AuthenticationError):
            auth_service.authenticate("lock_target", "Wrong!Password99")

    # Even the correct password must fail while locked out.
    with pytest.raises(AuthenticationError, match="temporarily locked"):
        auth_service.authenticate("lock_target", "Valid!Password99")

    denied = audit_logger.list_recent(action_type="LOGIN_ATTEMPT", outcome="DENIED")
    assert len(denied) >= 1


def test_rbac_blocks_technician_from_clinical_approval(
    auth_service: AuthenticationService,
    seeded_admin_session: SessionContext,
    audit_logger: AuditLogger,
) -> None:
    auth_service.create_user(
        UserCreateSchema(
            username="tech_user",
            email="tech@example.org",
            full_name="Tech One",
            role=UserRole.TECHNICIAN,
            password="Tech!Password99",
        ),
        actor=seeded_admin_session,
    )
    tech_session = auth_service.authenticate("tech_user", "Tech!Password99")

    # Allowed action passes.
    auth_service.require_permission(tech_session, "patient:create", entity_type="patients")

    # Unauthorized clinical approval is blocked and audited.
    with pytest.raises(AuthorizationError):
        auth_service.require_permission(
            tech_session, "review:decide", entity_type="recommendation_sessions", entity_id=1
        )

    denied_events = audit_logger.list_recent(
        action_type="UNAUTHORIZED_ACCESS_ATTEMPT", outcome="DENIED"
    )
    assert any(ev.actor_user_id == tech_session.user_id for ev in denied_events)


def test_session_expiration_and_logout(
    auth_service: AuthenticationService,
    seeded_admin_session: SessionContext,
) -> None:
    token = seeded_admin_session.token
    assert auth_service.validate_session(token).username == "admin_test"

    # Simulate idle timeout past 30 minutes.
    seeded_admin_session.last_activity_at = utc_now() - timedelta(minutes=31)
    with pytest.raises(AuthenticationError, match="expired"):
        auth_service.validate_session(token)

    # Fresh login + explicit logout.
    fresh = auth_service.authenticate("admin_test", "Str0ng!AdminPassword")
    auth_service.logout(fresh.token)
    with pytest.raises(AuthenticationError):
        auth_service.validate_session(fresh.token)


def test_field_encryptor_roundtrip(encryptor: FieldEncryptor) -> None:
    secret_note = "Synthetic patient clinical note."
    ciphertext = encryptor.encrypt(secret_note)
    assert ciphertext is not None and ciphertext.startswith("enc:v1:")
    assert secret_note not in ciphertext
    assert encryptor.decrypt(ciphertext) == secret_note


def test_audit_metadata_scrubs_sensitive_keys() -> None:
    raw = {
        "username": "pharm_a",
        "password": "DoNotLogMe!",
        "clinical_notes": "Sensitive patient details",
        "nested": {"email": "person@example.org", "role": "PHARMACIST"},
    }
    cleaned = sanitize_metadata(raw)
    assert cleaned["username"] == "pharm_a"
    assert cleaned["password"] == "[REDACTED]"
    assert cleaned["clinical_notes"] == "[REDACTED]"
    assert cleaned["nested"]["email"] == "[REDACTED]"
    assert cleaned["nested"]["role"] == "PHARMACIST"
