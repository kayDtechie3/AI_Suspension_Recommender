"""Application logging configuration with sensitive-field redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from config.settings import LOGS_DIR

_SENSITIVE_PATTERN = re.compile(
    r"(password|passwd|secret|token|api_key|encryption_key|license_number|"
    r"clinical_notes|clinical_history|display_name)\s*[:=]\s*['\"]?[^\s,;'\"\}]+",
    re.IGNORECASE,
)


class SensitiveDataRedactionFilter(logging.Filter):
    """Redact potential credentials or sensitive patient fields from log lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = _SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def configure_logging(
    level: str = "INFO",
    log_dir: Optional[Path] = None,
    enable_file_handler: bool = True,
) -> logging.Logger:
    """Configure root application logger with console and rotating file sinks."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger = logging.getLogger("ai_suspension")
    logger.setLevel(numeric_level)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)sZ | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    redaction_filter = SensitiveDataRedactionFilter()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redaction_filter)
    logger.addHandler(console_handler)

    if enable_file_handler:
        target_dir = log_dir or LOGS_DIR
        target_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            target_dir / "application.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redaction_filter)
        logger.addHandler(file_handler)

    logger.propagate = False
    return logger
