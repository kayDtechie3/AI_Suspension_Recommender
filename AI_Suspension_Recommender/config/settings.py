"""Centralized application settings and governance defaults.

Loads configuration from environment variables and (optionally) Streamlit
secrets without exposing credentials in source code or logs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Mapping, Optional

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
LOGS_DIR = PROJECT_ROOT / "logs"

CLINICAL_DISCLAIMER = (
    "CLINICAL DECISION SUPPORT ONLY: This application assists qualified "
    "healthcare professionals in reviewing pharmaceutical suspension options. "
    "It does not diagnose conditions, prescribe medications, calculate "
    "unverified patient doses, or replace professional clinical judgment."
)

DEMO_DATA_WARNING = (
    "DEMONSTRATION DATA ACTIVE: One or more records in this database are "
    "synthetic/sample records for software development and testing only. "
    "Do not use for patient care."
)

ALGORITHM_VERSION = "1.0.0-deterministic"
WEIGHT_PROFILE_VERSION = "UNVALIDATED_DEV_DEFAULT_v1"

# Equal, transparent baseline weights marked unvalidated until approved by
# qualified clinical experts before any real-world deployment.
DEFAULT_RANKING_WEIGHTS: Dict[str, float] = {
    "indication_match": 0.25,
    "verification_freshness": 0.20,
    "formulation_suitability": 0.20,
    "data_completeness": 0.15,
    "safety_clearance": 0.20,
}


def _read_secret_or_env(key: str, default: str = "") -> str:
    """Read a configuration value from env vars, falling back to st.secrets."""
    env_val = os.getenv(key)
    if env_val is not None and env_val != "":
        return env_val

    try:
        import streamlit as st  # Local import keeps domain layer Streamlit-free.

        if hasattr(st, "secrets") and key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass

    return default


def _parse_bool(raw: str, default: bool = False) -> bool:
    """Parse boolean environment variable values safely."""
    if not raw:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw: str, default: int, minimum: int = 0) -> int:
    """Parse integer environment variable values with a lower bound."""
    try:
        value = int(raw)
        return max(value, minimum)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings container."""

    environment: str = "development"
    database_url: str = f"sqlite:///{(DATA_DIR / 'ai_suspension.db').as_posix()}"
    encryption_key: str = ""
    session_timeout_minutes: int = 30
    session_absolute_hours: int = 8
    max_failed_login_attempts: int = 5
    lockout_duration_minutes: int = 15
    log_level: str = "INFO"
    data_retention_days: int = 0  # 0 disables automatic archival/deletion.
    enable_demo_data_banner: bool = True
    ai_assistant_enabled: bool = False
    ai_assistant_api_key: str = ""
    algorithm_version: str = ALGORITHM_VERSION
    weight_profile_version: str = WEIGHT_PROFILE_VERSION
    weights_clinically_validated: bool = False
    ranking_weights: Mapping[str, float] = field(
        default_factory=lambda: dict(DEFAULT_RANKING_WEIGHTS)
    )
    allergen_synonyms_path: Path = DATA_DIR / "allergen_synonyms.json"

    @property
    def is_production(self) -> bool:
        """Return True when running in production mode."""
        return self.environment.strip().lower() == "production"

    @property
    def is_sqlite(self) -> bool:
        """Return True when configured database URL targets SQLite."""
        return self.database_url.strip().lower().startswith("sqlite")

    def validate_for_startup(self) -> None:
        """Validate critical security and weight invariants."""
        weight_sum = sum(self.ranking_weights.values())
        if any(w < 0 for w in self.ranking_weights.values()):
            raise ValueError("Ranking weights must be non-negative.")
        if abs(weight_sum - 1.0) > 1e-6:
            raise ValueError(
                f"Ranking weights must sum to 1.0 (got {weight_sum:.6f})."
            )
        if self.is_production:
            if not self.encryption_key:
                raise RuntimeError(
                    "APP_ENCRYPTION_KEY must be set in production."
                )
            if self.is_sqlite:
                raise RuntimeError(
                    "SQLite is not permitted in production; configure PostgreSQL DATABASE_URL."
                )
            if not self.weights_clinically_validated:
                raise RuntimeError(
                    "Unvalidated ranking weights cannot be used in production."
                )


_SETTINGS_CACHE: Optional[Settings] = None


def get_settings() -> Settings:
    """Load and cache runtime settings from environment and Streamlit secrets."""
    global _SETTINGS_CACHE
    if _SETTINGS_CACHE is None:
        default_db = f"sqlite:///{(DATA_DIR / 'ai_suspension.db').as_posix()}"
        _SETTINGS_CACHE = Settings(
            environment=_read_secret_or_env("ENVIRONMENT", "development"),
            database_url=_read_secret_or_env("DATABASE_URL", default_db),
            encryption_key=_read_secret_or_env("APP_ENCRYPTION_KEY", ""),
            session_timeout_minutes=_parse_int(
                _read_secret_or_env("SESSION_TIMEOUT_MINUTES", "30"), 30, 5
            ),
            session_absolute_hours=_parse_int(
                _read_secret_or_env("SESSION_ABSOLUTE_HOURS", "8"), 8, 1
            ),
            max_failed_login_attempts=_parse_int(
                _read_secret_or_env("MAX_FAILED_LOGIN_ATTEMPTS", "5"), 5, 3
            ),
            lockout_duration_minutes=_parse_int(
                _read_secret_or_env("LOCKOUT_DURATION_MINUTES", "15"), 15, 1
            ),
            log_level=_read_secret_or_env("LOG_LEVEL", "INFO").upper(),
            data_retention_days=_parse_int(
                _read_secret_or_env("DATA_RETENTION_DAYS", "0"), 0, 0
            ),
            enable_demo_data_banner=_parse_bool(
                _read_secret_or_env("ENABLE_DEMO_DATA_BANNER", "true"), True
            ),
            ai_assistant_enabled=_parse_bool(
                _read_secret_or_env("AI_ASSISTANT_ENABLED", "false"), False
            ),
            ai_assistant_api_key=_read_secret_or_env("AI_ASSISTANT_API_KEY", ""),
        )
    return _SETTINGS_CACHE


def reset_settings_cache() -> None:
    """Clear cached settings (used primarily by automated tests)."""
    global _SETTINGS_CACHE
    _SETTINGS_CACHE = None
