"""Security, normalization, and field-level encryption helpers."""

from __future__ import annotations

import logging
import re
from typing import Optional, Tuple

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger("ai_suspension.security")

_WHITESPACE_RE = re.compile(r"\s+")
_NON_ALNUM_SPACE_RE = re.compile(r"[^a-z0-9\s\-\/\+]")


def normalize_text(value: Optional[str]) -> str:
    """Normalize text for case-insensitive clinical matching.

    Lowercases, removes extraneous punctuation while preserving hyphens,
    slashes, and plus signs used in pharmaceutical names, and collapses spaces.
    """
    if not value:
        return ""
    cleaned = _NON_ALNUM_SPACE_RE.sub(" ", value.strip().lower())
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def canonical_drug_pair(drug_a: str, drug_b: str) -> Tuple[str, str]:
    """Return a deterministic alphabetical ordering for pairwise drug lookup."""
    norm_a = normalize_text(drug_a)
    norm_b = normalize_text(drug_b)
    if not norm_a or not norm_b:
        raise ValueError("Both drug names must be non-empty.")
    return (norm_a, norm_b) if norm_a <= norm_b else (norm_b, norm_a)


def sanitize_display_text(value: Optional[str], max_length: int = 2000) -> str:
    """Strip control characters and trim untrusted text inputs."""
    if value is None:
        return ""
    # Strip ASCII control characters except newline/tab.
    cleaned = "".join(
        ch for ch in str(value) if ch in ("\n", "\t") or ord(ch) >= 32
    )
    return cleaned.strip()[:max_length]


def mask_identifier(value: Optional[str], visible_chars: int = 3) -> str:
    """Mask sensitive identifiers for list views and data minimization."""
    if not value:
        return "—"
    text = value.strip()
    if len(text) <= visible_chars:
        return "*" * len(text)
    return f"{text[:visible_chars]}{'*' * min(len(text) - visible_chars, 6)}"


class EncryptionError(RuntimeError):
    """Raised when encryption or decryption fails."""


class FieldEncryptor:
    """Authenticated symmetric encryption wrapper (Fernet / AES-128-CBC + HMAC).

    In production, APP_ENCRYPTION_KEY must be supplied explicitly. In local
    development/testing when unset, an ephemeral in-memory key is generated
    and a warning is logged (data encrypted with an ephemeral key cannot be
    decrypted after process restart).
    """

    def __init__(self, key: Optional[str] = None, is_production: bool = False) -> None:
        resolved_key = (key or "").strip()
        self._is_ephemeral = False

        if not resolved_key:
            if is_production:
                raise EncryptionError(
                    "APP_ENCRYPTION_KEY is required in production."
                )
            resolved_key = Fernet.generate_key().decode("ascii")
            self._is_ephemeral = True
            logger.warning(
                "No APP_ENCRYPTION_KEY configured; using ephemeral in-memory "
                "key for non-production session."
            )

        try:
            self._fernet = Fernet(resolved_key.encode("ascii"))
        except Exception as exc:
            raise EncryptionError(
                "Invalid APP_ENCRYPTION_KEY format. Expected URL-safe base64 32-byte Fernet key."
            ) from exc

    @property
    def is_ephemeral(self) -> bool:
        """Return True if an ephemeral dev/test key is active."""
        return self._is_ephemeral

    def encrypt(self, plaintext: Optional[str]) -> Optional[str]:
        """Encrypt a plaintext string and return a prefixed ciphertext token."""
        if plaintext is None or plaintext == "":
            return plaintext
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        return f"enc:v1:{token}"

    def decrypt(self, ciphertext: Optional[str]) -> Optional[str]:
        """Decrypt a prefixed ciphertext token back to plaintext."""
        if ciphertext is None or ciphertext == "":
            return ciphertext
        if not ciphertext.startswith("enc:v1:"):
            raise EncryptionError("Unexpected ciphertext format prefix.")
        raw_token = ciphertext[len("enc:v1:") :]
        try:
            return self._fernet.decrypt(raw_token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise EncryptionError(
                "Failed to decrypt field value (invalid key or corrupted data)."
            ) from exc
