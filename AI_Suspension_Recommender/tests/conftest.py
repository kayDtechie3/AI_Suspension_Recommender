"""Shared Pytest fixtures using isolated temporary SQLite databases."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from config.settings import Settings
from database.database_manager import DatabaseManager
from modules.audit_logger import AuditLogger
from modules.authentication import AuthenticationService, SessionContext
from utils.security import FieldEncryptor
from utils.validators import UserCreateSchema, UserRole


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    """Return isolated Settings pointing to a fresh temporary SQLite DB."""
    db_file = tmp_path / "test_suspension.db"
    return Settings(
        environment="testing",
        database_url=f"sqlite:///{db_file.as_posix()}",
        encryption_key=Fernet.generate_key().decode("ascii"),
        session_timeout_minutes=30,
        session_absolute_hours=8,
        max_failed_login_attempts=5,
        lockout_duration_minutes=15,
    )


@pytest.fixture()
def db_manager(test_settings: Settings):
    """Initialize all 16 tables and SQLite immutability triggers."""
    manager = DatabaseManager(test_settings.database_url)
    manager.init_database()
    yield manager
    manager.dispose()


@pytest.fixture()
def encryptor(test_settings: Settings) -> FieldEncryptor:
    return FieldEncryptor(key=test_settings.encryption_key, is_production=False)


@pytest.fixture()
def audit_logger(db_manager: DatabaseManager) -> AuditLogger:
    return AuditLogger(db_manager)


@pytest.fixture()
def auth_service(
    db_manager: DatabaseManager,
    test_settings: Settings,
    audit_logger: AuditLogger,
    encryptor: FieldEncryptor,
) -> AuthenticationService:
    return AuthenticationService(
        db_manager=db_manager,
        settings=test_settings,
        audit_logger=audit_logger,
        encryptor=encryptor,
    )


@pytest.fixture()
def seeded_admin_session(auth_service: AuthenticationService) -> SessionContext:
    """Bootstrap an initial admin account and return an active SessionContext."""
    auth_service.bootstrap_first_admin(
        UserCreateSchema(
            username="admin_test",
            email="admin@example.org",
            full_name="System Admin Test",
            role=UserRole.ADMIN,
            password="Str0ng!AdminPassword",
        )
    )
    return auth_service.authenticate("admin_test", "Str0ng!AdminPassword")
