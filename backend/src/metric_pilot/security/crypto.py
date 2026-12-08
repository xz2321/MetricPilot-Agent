"""Symmetric encryption helpers for stored external datasource credentials."""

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
