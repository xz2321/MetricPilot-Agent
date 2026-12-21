"""Symmetric encryption helpers for stored external datasource and MCP credentials."""

import base64
import hashlib

from cryptography.fernet import Fernet


class SecretBox:
    """Encrypt and decrypt sensitive secrets using Fernet symmetric encryption."""

    def __init__(self, secret_key: str) -> None:
        if not secret_key:
            raise ValueError("APP_SECRET_KEY must be configured to encrypt credentials")
        self._fernet = Fernet(secret_key.encode("utf-8"))

    def encrypt(self, plaintext: str) -> str:
        """Encrypt plaintext string into a URL-safe token."""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, token: str) -> str:
        """Decrypt token back into plaintext string."""
        return self._fernet.decrypt(token.encode("utf-8")).decode("utf-8")


def build_secret_box(secret_key: str) -> SecretBox:
    """Return a SecretBox using secret_key directly if Fernet-valid, else derive one via SHA-256."""
    raw = (secret_key or "").strip()
    if raw:
        try:
            return SecretBox(raw)
        except Exception:
            pass
    seed = raw or "metricpilot-dev-secret"
    derived = base64.urlsafe_b64encode(hashlib.sha256(seed.encode("utf-8")).digest()).decode(
        "ascii"
    )
    return SecretBox(derived)
