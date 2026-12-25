"""Thread-safe Prometheus metrics registry and LangChain token usage callback."""

import re
import threading
import time
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

from langchain_core.callbacks import BaseCallbackHandler

from metric_pilot.config.errors import classify_llm_api_error
from metric_pilot.config.settings import Settings

_DURATION_BUCKETS: tuple[float, ...] = (0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
_ID_SEG_RE = re.compile(r"^[0-9a-fA-F-]{8,}$|^(?:user|sub|fb|gold|dlv|job|draft|ext|aud|mcp)_[A-Za-z0-9_-]+$|^\d+$")


@dataclass
class TokenUsageTracker:
    """Per-request accumulator tracking LLM tokens and estimated CNY cost."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    llm_calls: int = 0
    estimated_cost_cny: float = 0.0

    def record(self, prompt_tokens: int, completion_tokens: int, cost_cny: float) -> None:
        p = max(0, int(prompt_tokens or 0))
        c = max(0, int(completion_tokens or 0))
        self.prompt_tokens += p
        self.completion_tokens += c
        self.total_tokens += p + c
        self.llm_calls += 1
        self.estimated_cost_cny = round(self.estimated_cost_cny + max(0.0, float(cost_cny)), 6)

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "llm_calls": self.llm_calls,
            "estimated_cost_cny": round(self.estimated_cost_cny, 6),
        }


current_usage_tracker: ContextVar[TokenUsageTracker | None] = ContextVar(
    "current_usage_tracker", default=None
)


def estimate_llm_cost_cny(
    prompt_tokens: int,
    completion_tokens: int,
    *,
    tier: Literal["strong", "fast"],
    settings: Settings,
) -> float:
    """Estimate CNY cost from prompt/completion tokens and configured per-1M pricing."""
    if tier == "fast":
        in_price = float(getattr(settings, "llm_fast_input_price_per_1m", 1.0))
        out_price = float(getattr(settings, "llm_fast_output_price_per_1m", 2.0))
    else:
        in_price = float(getattr(settings, "llm_input_price_per_1m", 2.0))
        out_price = float(getattr(settings, "llm_output_price_per_1m", 8.0))
    cost = (max(0, prompt_tokens) / 1_000_000.0) * in_price + (
        max(0, completion_tokens) / 1_000_000.0
    ) * out_price
    return round(cost, 6)


def _normalize_path(path: str) -> str:
    cleaned = (path or "/").split("?", 1)[0].strip() or "/"
    if not cleaned.startswith("/api/"):
        if cleaned == "/mcp" or cleaned.startswith("/mcp/"):
            return "/mcp"
        return cleaned if cleaned in {"/", "/metrics", "/docs", "/openapi.json"} else "other"
    parts = cleaned.split("/")
    normalized: list[str] = []
    for idx, seg in enumerate(parts):
        if idx >= 3 and _ID_SEG_RE.match(seg):
            normalized.append(":id")
        else:
            normalized.append(seg)
    return "/".join(normalized)


def _escape_label(val: str) -> str:
    return str(val).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx] * 1000.0, 1)  # milliseconds


class _HistogramState:
    def __init__(self) -> None:
        self.bucket_counts: list[int] = [0 for _ in _DURATION_BUCKETS]
        self.count: int = 0
        self.total_sum: float = 0.0
        self.samples: deque[float] = deque(maxlen=500)

    def observe(self, duration_sec: float) -> None:
        val = max(0.0, float(duration_sec))
        self.count += 1
        self.total_sum += val
        self.samples.append(val)
        for i, upper in enumerate(_DURATION_BUCKETS):
            if val <= upper:
                self.bucket_counts[i] += 1


class PrometheusMetricsRegistry:
    """In-memory thread-safe Prometheus 0.0.4 metrics store."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._started_at = time.time()
            self._http_requests: dict[tuple[str, str, str], int] = {}
            self._http_duration = _HistogramState()
            self._llm_calls: dict[tuple[str, str], int] = {}
            self._llm_tokens: dict[tuple[str, str], int] = {}
            self._llm_errors: dict[str, int] = {}
            self._sql_executions: dict[tuple[str, str], int] = {}
            self._sql_duration = _HistogramState()
            self._slow_sql: dict[str, int] = {}
            self._quota_rejections = 0
            self._cache_hits = 0
            self._cache_misses = 0
            self._total_cost_cny = 0.0
            self._active_chat_streams = 0

    def inc_active_streams(self) -> None:
        with self._lock:
            self._active_chat_streams += 1

    def dec_active_streams(self) -> None:
        with self._lock:
            self._active_chat_streams = max(0, self._active_chat_streams - 1)

    def record_http_request(
        self, method: str, path: str, status_code: int, duration_sec: float
    ) -> None:
        group = _normalize_path(path)
        key = (method.upper(), group, str(status_code))
        with self._lock:
            self._http_requests[key] = self._http_requests.get(key, 0) + 1
            self._http_duration.observe(duration_sec)

    def record_llm_usage(
        self,
        *,
        tier: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_cny: float,
    ) -> None:
        with self._lock:
            ckey = (tier, "ok")
            self._llm_calls[ckey] = self._llm_calls.get(ckey, 0) + 1
            pkey = (tier, "prompt")
            okey = (tier, "completion")
            self._llm_tokens[pkey] = self._llm_tokens.get(pkey, 0) + max(0, prompt_tokens)
            self._llm_tokens[okey] = self._llm_tokens.get(okey, 0) + max(0, completion_tokens)
            self._total_cost_cny += max(0.0, float(cost_cny))

    def record_llm_error(self, *, tier: str, kind: str) -> None:
        with self._lock:
            ckey = (tier, "error")
            self._llm_calls[ckey] = self._llm_calls.get(ckey, 0) + 1
            self._llm_errors[kind] = self._llm_errors.get(kind, 0) + 1

    def record_sql_execution(
        self,
        *,
        dialect: str,
        duration_sec: float,
        ok: bool,
        slow_threshold_ms: int = 2000,
    ) -> None:
        d_low = (dialect or "postgres").strip().lower()
        d = d_low if d_low in {"postgres", "mysql", "starrocks", "doris", "clickhouse", "mssql"} else "postgres"
        status = "ok" if ok else "error"
        with self._lock:
            skey = (d, status)
            self._sql_executions[skey] = self._sql_executions.get(skey, 0) + 1
            self._sql_duration.observe(duration_sec)
            if duration_sec * 1000.0 >= max(100, int(slow_threshold_ms)):
                self._slow_sql[d] = self._slow_sql.get(d, 0) + 1

    def record_quota_rejection(self) -> None:
        with self._lock:
            self._quota_rejections += 1

    def record_cache_hit(self) -> None:
        with self._lock:
            self._cache_hits += 1

    def record_cache_miss(self) -> None:
        with self._lock:
            self._cache_misses += 1

    def snapshot(self) -> dict[str, Any]:
        """Return JSON-friendly operational metrics for the Admin observability tab."""
        with self._lock:
            http_samples = list(self._http_duration.samples)
            sql_samples = list(self._sql_duration.samples)
            total_http = sum(self._http_requests.values())
            http_5xx = sum(v for (_, _, sc), v in self._http_requests.items() if sc.startswith("5"))
            total_llm_calls = sum(self._llm_calls.values())
            total_llm_err = sum(v for (_, st), v in self._llm_calls.items() if st == "error")
            total_tokens = sum(self._llm_tokens.values())
            total_sql = sum(self._sql_executions.values())
            total_slow_sql = sum(self._slow_sql.values())
            return {
                "uptime_seconds": int(max(0, time.time() - self._started_at)),
                "active_chat_streams": self._active_chat_streams,
                "http_total_requests": total_http,
                "http_5xx_count": http_5xx,
                "http_p50_ms": _percentile(http_samples, 50),
                "http_p95_ms": _percentile(http_samples, 95),
                "sql_total_executions": total_sql,
                "sql_p50_ms": _percentile(sql_samples, 50),
                "sql_p95_ms": _percentile(sql_samples, 95),
                "slow_sql_count": total_slow_sql,
                "llm_total_calls": total_llm_calls,
                "llm_error_count": total_llm_err,
                "llm_error_breakdown": dict(self._llm_errors),
                "llm_total_tokens": total_tokens,
                "llm_total_cost_cny": round(self._total_cost_cny, 6),
                "quota_rejections": self._quota_rejections,
                "cache_hits": self._cache_hits,
                "cache_misses": self._cache_misses,
                "cache_hit_rate": round(
                    (self._cache_hits / (self._cache_hits + self._cache_misses)) * 100.0, 1
                )
                if (self._cache_hits + self._cache_misses) > 0
                else 0.0,
            }

    def render_prometheus_text(self) -> str:
        """Render current counters, gauges, and histograms in Prometheus 0.0.4 text format."""
        lines: list[str] = []
        with self._lock:
            lines.append("# HELP metricpilot_uptime_seconds Process uptime in seconds.")
            lines.append("# TYPE metricpilot_uptime_seconds gauge")
            lines.append(f"metricpilot_uptime_seconds {int(max(0, time.time() - self._started_at))}")

            lines.append("# HELP metricpilot_active_chat_streams Active SSE chat streams.")
            lines.append("# TYPE metricpilot_active_chat_streams gauge")
            lines.append(f"metricpilot_active_chat_streams {self._active_chat_streams}")

            lines.append("# HELP metricpilot_http_requests_total Total HTTP requests handled.")
            lines.append("# TYPE metricpilot_http_requests_total counter")
            for (method, path, status), val in sorted(self._http_requests.items()):
                lines.append(
                    f'metricpilot_http_requests_total{{method="{_escape_label(method)}",'
                    f'path="{_escape_label(path)}",status="{_escape_label(status)}"}} {val}'
                )

            lines.append("# HELP metricpilot_http_request_duration_seconds HTTP request latency.")
            lines.append("# TYPE metricpilot_http_request_duration_seconds histogram")
            for i, upper in enumerate(_DURATION_BUCKETS):
                lines.append(
                    f'metricpilot_http_request_duration_seconds_bucket{{le="{upper}"}} '
                    f"{self._http_duration.bucket_counts[i]}"
                )
            lines.append(
                f'metricpilot_http_request_duration_seconds_bucket{{le="+Inf"}} '
                f"{self._http_duration.count}"
            )
            lines.append(
                f"metricpilot_http_request_duration_seconds_sum {self._http_duration.total_sum:.6f}"
            )
            lines.append(
                f"metricpilot_http_request_duration_seconds_count {self._http_duration.count}"
            )

            lines.append("# HELP metricpilot_llm_calls_total Total LLM invocations by tier/status.")
            lines.append("# TYPE metricpilot_llm_calls_total counter")
            for (tier, status), val in sorted(self._llm_calls.items()):
                lines.append(
                    f'metricpilot_llm_calls_total{{tier="{_escape_label(tier)}",'
                    f'status="{_escape_label(status)}"}} {val}'
                )

            lines.append("# HELP metricpilot_llm_tokens_total Total LLM tokens consumed.")
            lines.append("# TYPE metricpilot_llm_tokens_total counter")
            for (tier, ttype), val in sorted(self._llm_tokens.items()):
                lines.append(
                    f'metricpilot_llm_tokens_total{{tier="{_escape_label(tier)}",'
                    f'type="{_escape_label(ttype)}"}} {val}'
                )

            lines.append("# HELP metricpilot_llm_cost_cny_total Estimated cumulative LLM cost (CNY).")
            lines.append("# TYPE metricpilot_llm_cost_cny_total counter")
            lines.append(f"metricpilot_llm_cost_cny_total {self._total_cost_cny:.6f}")

            lines.append("# HELP metricpilot_llm_errors_total LLM invocation errors by class.")
            lines.append("# TYPE metricpilot_llm_errors_total counter")
            for kind, val in sorted(self._llm_errors.items()):
                lines.append(f'metricpilot_llm_errors_total{{kind="{_escape_label(kind)}"}} {val}')

            lines.append("# HELP metricpilot_sql_executions_total SQL query executions.")
            lines.append("# TYPE metricpilot_sql_executions_total counter")
            for (dialect, status), val in sorted(self._sql_executions.items()):
                lines.append(
                    f'metricpilot_sql_executions_total{{dialect="{_escape_label(dialect)}",'
                    f'status="{_escape_label(status)}"}} {val}'
                )

            lines.append("# HELP metricpilot_sql_execution_duration_seconds SQL execution latency.")
            lines.append("# TYPE metricpilot_sql_execution_duration_seconds histogram")
            for i, upper in enumerate(_DURATION_BUCKETS):
                lines.append(
                    f'metricpilot_sql_execution_duration_seconds_bucket{{le="{upper}"}} '
                    f"{self._sql_duration.bucket_counts[i]}"
                )
            lines.append(
                f'metricpilot_sql_execution_duration_seconds_bucket{{le="+Inf"}} '
                f"{self._sql_duration.count}"
            )
            lines.append(
                f"metricpilot_sql_execution_duration_seconds_sum {self._sql_duration.total_sum:.6f}"
            )
            lines.append(
                f"metricpilot_sql_execution_duration_seconds_count {self._sql_duration.count}"
            )

            lines.append("# HELP metricpilot_slow_sql_total SQL queries exceeding slow threshold.")
            lines.append("# TYPE metricpilot_slow_sql_total counter")
            for dialect, val in sorted(self._slow_sql.items()):
                lines.append(
                    f'metricpilot_slow_sql_total{{dialect="{_escape_label(dialect)}"}} {val}'
                )

            lines.append("# HELP metricpilot_quota_rejections_total Requests blocked by daily token quota.")
            lines.append("# TYPE metricpilot_quota_rejections_total counter")
            lines.append(f"metricpilot_quota_rejections_total {self._quota_rejections}")

            lines.append("# HELP metricpilot_query_cache_hits_total Hot query cache hits.")
            lines.append("# TYPE metricpilot_query_cache_hits_total counter")
            lines.append(f"metricpilot_query_cache_hits_total {self._cache_hits}")

            lines.append("# HELP metricpilot_query_cache_misses_total Hot query cache misses.")
            lines.append("# TYPE metricpilot_query_cache_misses_total counter")
            lines.append(f"metricpilot_query_cache_misses_total {self._cache_misses}")

        return "\n".join(lines) + "\n"


metrics_registry = PrometheusMetricsRegistry()


def _extract_token_counts(response: Any) -> tuple[int, int]:
    """Extract (prompt_tokens, completion_tokens) across OpenAI-compatible LangChain responses."""
    llm_out = getattr(response, "llm_output", None) or {}
    if isinstance(llm_out, dict):
        usage = llm_out.get("token_usage") or llm_out.get("usage") or {}
        if isinstance(usage, dict):
            p = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            c = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
            if p > 0 or c > 0:
                return p, c

    generations = getattr(response, "generations", None) or []
    for gen_group in generations:
        for gen in gen_group or []:
            msg = getattr(gen, "message", None)
            umeta = getattr(msg, "usage_metadata", None) or {}
            if isinstance(umeta, dict):
                p = int(umeta.get("input_tokens") or umeta.get("prompt_tokens") or 0)
                c = int(umeta.get("output_tokens") or umeta.get("completion_tokens") or 0)
                if p > 0 or c > 0:
                    return p, c
            rmeta = getattr(msg, "response_metadata", None) or {}
            if isinstance(rmeta, dict):
                tu = rmeta.get("token_usage") or rmeta.get("usage") or {}
                if isinstance(tu, dict):
                    p = int(tu.get("prompt_tokens") or tu.get("input_tokens") or 0)
                    c = int(tu.get("completion_tokens") or tu.get("output_tokens") or 0)
                    if p > 0 or c > 0:
                        return p, c
    return 0, 0


class MetricsCallbackHandler(BaseCallbackHandler):
    """LangChain callback recording LLM tokens, cost, and error counts per tier."""

    def __init__(self, tier: Literal["strong", "fast"], settings: Settings) -> None:
        super().__init__()
        self.tier: Literal["strong", "fast"] = tier
        self.settings = settings

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        del kwargs
        prompt_t, comp_t = _extract_token_counts(response)
        cost = estimate_llm_cost_cny(
            prompt_t, comp_t, tier=self.tier, settings=self.settings
        )
        tracker = current_usage_tracker.get()
        if tracker is not None:
            tracker.record(prompt_t, comp_t, cost)
        metrics_registry.record_llm_usage(
            tier=self.tier,
            prompt_tokens=prompt_t,
            completion_tokens=comp_t,
            cost_cny=cost,
        )

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        del kwargs
        fatal = classify_llm_api_error(error)
        if fatal is not None:
            kind = f"http_{fatal.status_code or 'fatal'}"
        elif "timeout" in str(error).lower() or isinstance(error, TimeoutError):
            kind = "timeout"
        else:
            kind = "other"
        metrics_registry.record_llm_error(tier=self.tier, kind=kind)
