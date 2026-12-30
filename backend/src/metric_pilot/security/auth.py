"""Zero-dependency scrypt password hashing and HS256 JWT token utilities."""

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from threading import Lock
from typing import Any, Literal

from pydantic import BaseModel, Field

from metric_pilot.config.settings import Settings
from metric_pilot.security.rate_limit import _RedisRespClient

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


class CurrentUser(BaseModel):
    """Authenticated user principal injected into FastAPI endpoints."""

    id: str
    username: str
    display_name: str
    role: Literal["admin", "user"]
    is_active: bool = True
    department_ids: list[str] = Field(default_factory=list)
    auth_via: Literal["jwt", "api_key"] = "jwt"
    api_key_scopes: list[str] = Field(default_factory=list)

    @property
    def is_admin(self) -> bool:
        """Return True when the authenticated user holds the admin role."""
        return self.role == "admin"

    def has_scope(self, scope: str) -> bool:
        """Return True for JWT sessions or API keys granted the requested scope."""
        if self.auth_via != "api_key":
            return True
        return scope in self.api_key_scopes or "*" in self.api_key_scopes


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _get_jwt_secret(settings: Settings) -> bytes:
    explicit = (settings.jwt_secret_key or "").strip()
    if explicit:
        return explicit.encode("utf-8")
    seed = f"metricpilot-jwt:{settings.app_secret_key or 'dev-insecure-default'}"
    return hashlib.sha256(seed.encode("utf-8")).digest()


def hash_password(password: str) -> str:
    """Hash a plaintext password using salted scrypt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3:
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    actual = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=len(expected),
    )
    return hmac.compare_digest(actual, expected)


def create_access_token(
    *,
    user_id: str,
    username: str,
    role: str,
    display_name: str,
    settings: Settings,
    token_version: int = 1,
) -> str:
    """Sign an HS256 JWT access token using settings secret and configured TTL."""
    now = int(time.time())
    ttl_seconds = max(300, int(settings.jwt_expire_hours) * 3600)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "username": username,
        "role": role,
        "display_name": display_name,
        "tv": int(token_version),
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(_get_jwt_secret(settings), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Verify HS256 signature and expiration of a JWT access token."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3:
        raise ValueError("Invalid token format")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(_get_jwt_secret(settings), signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Malformed token encoding") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise ValueError("Unsupported token algorithm")
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise ValueError("Invalid token signature")
    if not isinstance(payload, dict) or not payload.get("sub"):
        raise ValueError("Missing token subject")

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or int(exp) <= int(time.time()):
        raise ValueError("Token expired")
    return payload


class TokenBlacklist:
    """Thread-safe JWT jti revocation store with optional Redis HA backend."""

    def __init__(self, redis_url: str = "") -> None:
        self._revoked: dict[str, float] = {}
        self._lock = Lock()
        self._redis: _RedisRespClient | None = None
        if redis_url:
            self.configure_redis(redis_url)

    def configure_redis(self, redis_url: str) -> None:
        cleaned = (redis_url or "").strip()
        self._redis = _RedisRespClient(cleaned) if cleaned else None

    def _prune_locked(self, now: float) -> None:
        expired = [k for k, exp_ts in self._revoked.items() if exp_ts <= now]
        for k in expired:
            self._revoked.pop(k, None)

    def revoke(self, jti: str, exp_timestamp: float | int) -> None:
        clean = (jti or "").strip()
        if not clean:
            return
        now = time.time()
        ttl = max(1, int(float(exp_timestamp) - now))
        with self._lock:
            self._prune_locked(now)
            self._revoked[clean] = float(exp_timestamp)
        if self._redis is not None:
            try:
                self._redis.execute_pipeline([("SETEX", f"mp:revoked_jti:{clean}", ttl, "1")])
            except Exception:
                pass

    def is_revoked(self, jti: str) -> bool:
        clean = (jti or "").strip()
        if not clean:
            return False
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            exp_ts = self._revoked.get(clean)
            if exp_ts is not None and exp_ts > now:
                return True
        if self._redis is not None:
            try:
                res = self._redis.execute_pipeline([("EXISTS", f"mp:revoked_jti:{clean}")])
                if res and res[0] == 1:
                    return True
            except Exception:
                pass
        return False

    def clear(self) -> None:
        with self._lock:
            self._revoked.clear()


token_blacklist = TokenBlacklist()
