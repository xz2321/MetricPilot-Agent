"""Policy-isolated query result cache with Redis RESP2 backend and LRU memory fallback."""

import copy
import hashlib
import json
import re
import time
from collections import OrderedDict
from threading import Lock
from typing import Any

from metric_pilot.security.data_policy import MaskRule, RlsRule
from metric_pilot.security.rate_limit import _RedisRespClient

_WS_RE = re.compile(r"\s+")


def normalize_cache_query(query: str) -> str:
    """Collapse internal whitespace and lowercase query text for deterministic cache keys."""
    return _WS_RE.sub(" ", (query or "").strip()).lower()


def compute_policy_fingerprint(
    rls_rules: list[RlsRule] | None,
    mask_rules: list[MaskRule] | None,
) -> str:
    """Compute a deterministic hash isolating cache entries by RLS and masking rules."""
    rls_part = sorted(
        (
            (r.table_name or "").strip().lower(),
            (r.column_name or "").strip().lower(),
            tuple(sorted(str(v) for v in (r.allowed_values or ()))),
        )
        for r in (rls_rules or [])
    )
    mask_part = sorted(
        (
            (m.table_name or "").strip().lower(),
            (m.column_name or "").strip().lower(),
            (m.strategy or "redact").strip().lower(),
        )
        for m in (mask_rules or [])
    )
    if not rls_part and not mask_part:
        return "none"
    canonical = json.dumps({"rls": rls_part, "mask": mask_part}, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


class QueryResultCache:
    """Short-TTL cache keyed by KB generation, mode, normalized query, and policy fingerprint."""

    def __init__(
        self,
        *,
        redis_url: str = "",
        ttl_seconds: int = 300,
        max_entries: int = 256,
    ) -> None:
        self._lock = Lock()
        self._memory: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self._entry_kbs: dict[str, str] = {}
        self._generations: dict[str, int] = {}
        self._ttl_seconds = max(0, int(ttl_seconds))
        self._max_entries = max(16, int(max_entries))
        self._redis: _RedisRespClient | None = None
        if redis_url:
            self.configure_redis(redis_url)

    def configure_redis(self, redis_url: str) -> None:
        cleaned = (redis_url or "").strip()
        self._redis = _RedisRespClient(cleaned) if cleaned else None

    def configure_limits(self, ttl_seconds: int, max_entries: int = 256) -> None:
        self._ttl_seconds = max(0, int(ttl_seconds))
        self._max_entries = max(16, int(max_entries))

    def _gen_key(self, kb_id: str) -> str:
        return f"metricpilot:qcache:gen:{kb_id}"

    def _entry_key(self, kb_id: str, gen: int, mode: str, query: str, policy_fp: str) -> str:
        norm = normalize_cache_query(query)
        raw = f"{kb_id}|{gen}|{mode}|{policy_fp}|{norm}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
        return f"metricpilot:qcache:v{gen}:{digest}"

    def _current_gen(self, kb_id: str) -> int:
        if self._redis is not None:
            try:
                (val,) = self._redis.execute_pipeline([("GET", self._gen_key(kb_id))])
                return int(val) if val is not None else 0
            except Exception:
                pass
        with self._lock:
            return self._generations.get(kb_id, 0)

    def get(
        self,
        kb_id: str,
        mode: str,
        query: str,
        policy_fingerprint: str = "none",
    ) -> dict[str, Any] | None:
        """Fetch a cached chat result if present and unexpired."""
        if self._ttl_seconds <= 0 or not kb_id or not (query or "").strip():
            return None
        gen = self._current_gen(kb_id)
        key = self._entry_key(kb_id, gen, mode, query, policy_fingerprint)

        if self._redis is not None:
            try:
                (raw,) = self._redis.execute_pipeline([("GET", key)])
                if isinstance(raw, str) and raw:
                    loaded = json.loads(raw)
                    if isinstance(loaded, dict):
                        return loaded
                return None
            except Exception:
                pass

        now = time.monotonic()
        with self._lock:
            item = self._memory.get(key)
            if item is None:
                return None
            expires_at, payload = item
            if expires_at <= now:
                self._memory.pop(key, None)
                self._entry_kbs.pop(key, None)
                return None
            self._memory.move_to_end(key)
            return copy.deepcopy(payload)

    def set(
        self,
        kb_id: str,
        mode: str,
        query: str,
        policy_fingerprint: str,
        payload: dict[str, Any],
        *,
        ttl_seconds: int | None = None,
    ) -> None:
        """Store a chat result with TTL and LRU eviction."""
        ttl = self._ttl_seconds if ttl_seconds is None else max(0, int(ttl_seconds))
        if ttl <= 0 or not kb_id or not (query or "").strip():
            return
        gen = self._current_gen(kb_id)
        key = self._entry_key(kb_id, gen, mode, query, policy_fingerprint)

        if self._redis is not None:
            try:
                encoded = json.dumps(payload, ensure_ascii=False, default=str)
                self._redis.execute_pipeline([("SET", key, encoded, "EX", ttl)])
                return
            except Exception:
                pass

        expires_at = time.monotonic() + ttl
        with self._lock:
            self._memory[key] = (expires_at, copy.deepcopy(payload))
            self._entry_kbs[key] = kb_id
            self._memory.move_to_end(key)
            while len(self._memory) > self._max_entries:
                evicted_key, _ = self._memory.popitem(last=False)
                self._entry_kbs.pop(evicted_key, None)

    def invalidate_kb(self, kb_id: str) -> int:
        """Invalidate all cached entries for a knowledge base by bumping its generation."""
        if not kb_id:
            return 0
        if self._redis is not None:
            try:
                self._redis.execute_pipeline([("INCR", self._gen_key(kb_id))])
            except Exception:
                pass
        with self._lock:
            self._generations[kb_id] = self._generations.get(kb_id, 0) + 1
            stale_keys = [k for k, v in self._entry_kbs.items() if v == kb_id]
            for k in stale_keys:
                self._memory.pop(k, None)
                self._entry_kbs.pop(k, None)
            return len(stale_keys)

    def invalidate_all(self, kb_ids: list[str] | None = None) -> int:
        """Invalidate cached entries for all known knowledge bases across memory and Redis."""
        with self._lock:
            all_kb_ids = sorted(
                {kid.strip() for kid in (kb_ids or []) if kid and kid.strip()}
                | set(self._generations.keys())
                | set(self._entry_kbs.values())
            )
            removed = len(self._memory)
            self._memory.clear()
            self._entry_kbs.clear()
            for kid in all_kb_ids:
                self._generations[kid] = self._generations.get(kid, 0) + 1
        if self._redis is not None and all_kb_ids:
            try:
                self._redis.execute_pipeline([("INCR", self._gen_key(kid)) for kid in all_kb_ids])
            except Exception:
                pass
        return removed

    def stats(self) -> dict[str, Any]:
        """Return cache backend configuration and live in-memory entry counts."""
        now = time.monotonic()
        with self._lock:
            expired_keys = [k for k, (exp, _) in self._memory.items() if exp <= now]
            for k in expired_keys:
                self._memory.pop(k, None)
                self._entry_kbs.pop(k, None)
            return {
                "enabled": self._ttl_seconds > 0,
                "backend": "redis" if self._redis is not None else "memory",
                "ttl_seconds": self._ttl_seconds,
                "max_entries": self._max_entries,
                "memory_entries": len(self._memory),
                "tracked_kbs": len(self._generations),
            }

    def clear(self) -> None:
        """Clear in-memory cache entries and generations (useful for tests)."""
        with self._lock:
            self._memory.clear()
            self._entry_kbs.clear()
            self._generations.clear()


query_cache = QueryResultCache()
