"""Sliding-window rate limiter with optional Redis RESP backend for multi-instance HA."""

import math
import socket
import time
from collections import deque
from threading import Lock
from urllib.parse import urlparse


class _RedisRespClient:
    """Minimal pure-stdlib RESP2 client supporting sorted-set sliding window commands."""

    def __init__(self, redis_url: str, *, timeout: float = 1.5) -> None:
        parsed = urlparse(redis_url)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or 6379
        self.password = parsed.password
        db_str = (parsed.path or "").lstrip("/")
        self.db = int(db_str) if db_str.isdigit() else 0
        self.timeout = timeout

    def _encode(self, *args: object) -> bytes:
        parts = [f"*{len(args)}\r\n".encode("ascii")]
        for arg in args:
            raw = str(arg).encode("utf-8")
            parts.append(f"${len(raw)}\r\n".encode("ascii") + raw + b"\r\n")
        return b"".join(parts)

    def _read_resp(self, sock: socket.socket) -> object:
        f = sock.makefile("rb")
        line = f.readline()
        if not line:
            raise ConnectionError("Redis closed connection")
        prefix = line[:1]
        body = line[1:].rstrip(b"\r\n")
        if prefix == b"+":
            return body.decode("utf-8", errors="replace")
        if prefix == b":":
            return int(body)
        if prefix == b"-":
            raise RuntimeError(body.decode("utf-8", errors="replace"))
        if prefix == b"$":
            length = int(body)
            if length < 0:
                return None
            return f.read(length + 2)[:-2].decode("utf-8", errors="replace")
        if prefix == b"*":
            count = int(body)
            if count < 0:
                return None
            return [self._read_element(f) for _ in range(count)]
        raise RuntimeError(f"Unsupported RESP prefix: {prefix!r}")

    def _read_element(self, f) -> object:
        line = f.readline()
        if not line:
            raise ConnectionError("Redis closed connection")
        prefix = line[:1]
        body = line[1:].rstrip(b"\r\n")
        if prefix == b"+":
            return body.decode("utf-8", errors="replace")
        if prefix == b":":
            return int(body)
        if prefix == b"$":
            length = int(body)
            if length < 0:
                return None
            return f.read(length + 2)[:-2].decode("utf-8", errors="replace")
        if prefix == b"-":
            raise RuntimeError(body.decode("utf-8", errors="replace"))
        return None

    def execute_pipeline(self, commands: list[tuple[object, ...]]) -> list[object]:
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
            sock.settimeout(self.timeout)
            preamble: list[tuple[object, ...]] = []
            if self.password:
                preamble.append(("AUTH", self.password))
            if self.db:
                preamble.append(("SELECT", self.db))
            all_cmds = [*preamble, *commands]
            sock.sendall(b"".join(self._encode(*cmd) for cmd in all_cmds))
            results = [self._read_resp(sock) for _ in all_cmds]
            return results[len(preamble) :]


class SlidingWindowRateLimiter:
    """Thread-safe per-key sliding-window limiter with optional Redis HA backend."""

    def __init__(self, redis_url: str = "") -> None:
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()
        self._redis: _RedisRespClient | None = None
        if redis_url:
            self.configure_redis(redis_url)

    def configure_redis(self, redis_url: str) -> None:
        cleaned = (redis_url or "").strip()
        self._redis = _RedisRespClient(cleaned) if cleaned else None

    def _rkey(self, key: str) -> str:
        return f"metricpilot:rl:{key}"

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check(self, key: str, limit: int, window_seconds: int) -> int:
        """Return 0 if allowed, otherwise seconds to wait before retrying."""
        if limit <= 0 or window_seconds <= 0:
            return 0
        if self._redis is not None:
            try:
                now = time.time()
                cutoff = now - window_seconds
                rkey = self._rkey(key)
                _, count, oldest = self._redis.execute_pipeline(
                    [
                        ("ZREMRANGEBYSCORE", rkey, "-inf", cutoff),
                        ("ZCARD", rkey),
                        ("ZRANGE", rkey, 0, 0, "WITHSCORES"),
                    ]
                )
                if int(count or 0) >= limit:
                    if isinstance(oldest, list) and len(oldest) >= 2:
                        first_ts = float(oldest[1])
                        return max(1, int(math.ceil((first_ts + window_seconds) - now)))
                    return max(1, int(window_seconds))
                return 0
            except Exception:
                # Fail open to local in-memory bucket if Redis is temporarily unavailable
                pass

        now_m = time.monotonic()
        cutoff_m = now_m - window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return 0
            self._prune(bucket, cutoff_m)
            if not bucket:
                self._buckets.pop(key, None)
                return 0
            if len(bucket) >= limit:
                wait = (bucket[0] + window_seconds) - now_m
                return max(1, int(math.ceil(wait)))
            return 0

    def hit(self, key: str, window_seconds: int) -> None:
        """Record a single event timestamp for key."""
        if window_seconds <= 0:
            return
        if self._redis is not None:
            try:
                now = time.time()
                cutoff = now - window_seconds
                rkey = self._rkey(key)
                member = f"{now:.6f}:{time.monotonic_ns()}"
                self._redis.execute_pipeline(
                    [
                        ("ZREMRANGEBYSCORE", rkey, "-inf", cutoff),
                        ("ZADD", rkey, now, member),
                        ("EXPIRE", rkey, int(window_seconds) + 5),
                    ]
                )
                return
            except Exception:
                pass

        now_m = time.monotonic()
        cutoff_m = now_m - window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            self._prune(bucket, cutoff_m)
            bucket.append(now_m)

    def reset(self, key: str) -> None:
        """Clear recorded attempts for a single key (e.g. after successful sign-in)."""
        if self._redis is not None:
            try:
                self._redis.execute_pipeline([("DEL", self._rkey(key))])
            except Exception:
                pass
        with self._lock:
            self._buckets.pop(key, None)

    def clear_all(self) -> None:
        """Clear all local recorded buckets (useful in tests)."""
        with self._lock:
            self._buckets.clear()


auth_rate_limiter = SlidingWindowRateLimiter()
