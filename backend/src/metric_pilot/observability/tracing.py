"""OpenTelemetry distributed tracing with in-memory waterfall ring buffer & optional OTLP export."""

import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import StatusCode

from metric_pilot.config.logging import get_logger
from metric_pilot.config.settings import Settings

logger = get_logger(__name__)

_TRACER_NAME = "metric_pilot"
_MAX_TRACES = 200


def _ns_to_ms(ns: int) -> float:
    return round(ns / 1_000_000.0, 2)


def _format_hex_id(val: int | None, width: int) -> str:
    if not val:
        return ""
    return f"{val:0{width}x}"


class TraceRingStore:
    """Thread-safe bounded ring buffer capturing recent OTel traces for built-in Waterfall UI."""

    def __init__(self, maxlen: int = _MAX_TRACES) -> None:
        self._maxlen = max(10, int(maxlen))
        self._lock = threading.Lock()
        self._spans_by_trace: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()

    def record_span(self, span: ReadableSpan) -> None:
        ctx = span.get_span_context()
        if ctx is None or not ctx.trace_id:
            return
        trace_id = _format_hex_id(ctx.trace_id, 32)
        span_id = _format_hex_id(ctx.span_id, 16)
        parent_id = _format_hex_id(span.parent.span_id, 16) if span.parent else ""
        start_ns = int(span.start_time or 0)
        end_ns = int(span.end_time or start_ns)
        attrs: dict[str, Any] = {}
        for k, v in (span.attributes or {}).items():
            if isinstance(v, (str, int, float, bool)):
                attrs[str(k)] = v if not isinstance(v, str) else v[:300]
            else:
                attrs[str(k)] = str(v)[:300]

        status_code = "error" if span.status.status_code == StatusCode.ERROR else "ok"
        status_desc = span.status.description or ""
        agent_name = str(attrs.get("mp.agent") or span.name.split(".", 1)[0])
        entry = {
            "span_id": span_id,
            "parent_span_id": parent_id,
            "name": span.name,
            "agent": agent_name,
            "start_ns": start_ns,
            "end_ns": end_ns,
            "duration_ms": max(0.01, _ns_to_ms(max(0, end_ns - start_ns))),
            "status": status_code,
            "status_message": status_desc[:240],
            "attributes": attrs,
        }

        with self._lock:
            bucket = self._spans_by_trace.get(trace_id)
            if bucket is None:
                bucket = []
                self._spans_by_trace[trace_id] = bucket
                while len(self._spans_by_trace) > self._maxlen:
                    self._spans_by_trace.popitem(last=False)
            else:
                self._spans_by_trace.move_to_end(trace_id)
            bucket.append(entry)

    def _build_trace_view(self, trace_id: str, raw_spans: list[dict[str, Any]]) -> dict[str, Any]:
        ordered = sorted(raw_spans, key=lambda s: s["start_ns"])
        min_start = min(s["start_ns"] for s in ordered)
        max_end = max(s["end_ns"] for s in ordered)
        root = next((s for s in ordered if not s["parent_span_id"]), ordered[0])
        total_ms = max(0.01, _ns_to_ms(max(0, max_end - min_start)))
        has_error = any(s["status"] == "error" for s in ordered)
        started_iso = (
            datetime.fromtimestamp(min_start / 1_000_000_000.0, tz=timezone.utc).isoformat()
            if min_start > 0
            else datetime.now(timezone.utc).isoformat()
        )
        spans_out = [
            {
                "span_id": s["span_id"],
                "parent_span_id": s["parent_span_id"],
                "name": s["name"],
                "agent": s["agent"],
                "start_offset_ms": max(0.0, _ns_to_ms(s["start_ns"] - min_start)),
                "duration_ms": s["duration_ms"],
                "status": s["status"],
                "status_message": s["status_message"],
                "attributes": dict(s["attributes"]),
            }
            for s in ordered
        ]
        root_attrs = root.get("attributes") or {}
        return {
            "trace_id": trace_id,
            "root_name": root["name"],
            "started_at": started_iso,
            "total_duration_ms": total_ms,
            "status": "error" if has_error else "ok",
            "span_count": len(spans_out),
            "user": str(root_attrs.get("mp.user") or ""),
            "kb_id": str(root_attrs.get("mp.kb_id") or ""),
            "mode": str(root_attrs.get("mp.mode") or ""),
            "query_preview": str(root_attrs.get("mp.query") or "")[:120],
            "spans": spans_out,
        }

    def list_traces(self, limit: int = 30) -> list[dict[str, Any]]:
        safe_limit = max(1, min(100, int(limit or 30)))
        with self._lock:
            items = list(reversed(self._spans_by_trace.items()))[:safe_limit]
            return [self._build_trace_view(tid, list(spans)) for tid, spans in items if spans]

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        clean = (trace_id or "").strip().lower()
        with self._lock:
            spans = self._spans_by_trace.get(clean)
            if not spans:
                return None
            return self._build_trace_view(clean, list(spans))

    def clear(self) -> None:
        with self._lock:
            self._spans_by_trace.clear()


class _RingSpanProcessor(SpanProcessor):
    def __init__(self, store: TraceRingStore) -> None:
        self._store = store

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        return None

    def on_end(self, span: ReadableSpan) -> None:
        try:
            self._store.record_span(span)
        except Exception:
            pass

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        del timeout_millis
        return True


trace_ring_store = TraceRingStore()
_TRACING_INITIALIZED = False
_TRACING_ENABLED = True
_INIT_LOCK = threading.Lock()


def _parse_otlp_headers(raw: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for pair in (raw or "").split(","):
        if "=" not in pair:
            continue
        k, v = pair.split("=", 1)
        if k.strip():
            headers[k.strip()] = v.strip()
    return headers


def init_tracing(settings: Settings) -> None:
    """Idempotently configure the global OpenTelemetry TracerProvider."""
    global _TRACING_INITIALIZED, _TRACING_ENABLED
    with _INIT_LOCK:
        _TRACING_ENABLED = bool(getattr(settings, "otel_enabled", True))
        if not _TRACING_ENABLED or _TRACING_INITIALIZED:
            return
        service_name = (getattr(settings, "otel_service_name", "") or "metric-pilot").strip()
        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        provider.add_span_processor(_RingSpanProcessor(trace_ring_store))

        otlp_endpoint = (getattr(settings, "otel_exporter_otlp_endpoint", "") or "").strip()
        if otlp_endpoint:
            try:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                    OTLPSpanExporter,
                )

                headers = _parse_otlp_headers(getattr(settings, "otel_exporter_otlp_headers", ""))
                exporter = OTLPSpanExporter(endpoint=otlp_endpoint, headers=headers or None)
                provider.add_span_processor(BatchSpanProcessor(exporter))
                logger.info("otel_otlp_exporter_enabled", endpoint=otlp_endpoint)
            except Exception as exc:
                logger.warning("otel_otlp_exporter_failed", error=str(exc))

        current_provider = trace.get_tracer_provider()
        if not isinstance(current_provider, TracerProvider):
            trace.set_tracer_provider(provider)
        else:
            current_provider.add_span_processor(_RingSpanProcessor(trace_ring_store))
        _TRACING_INITIALIZED = True
        logger.info("otel_tracing_initialized", service=service_name, otlp=bool(otlp_endpoint))


def ensure_test_tracing_ready() -> None:
    """Ensure a real TracerProvider with our RingSpanProcessor is active during tests."""
    global _TRACING_INITIALIZED, _TRACING_ENABLED
    with _INIT_LOCK:
        _TRACING_ENABLED = True
        current_provider = trace.get_tracer_provider()
        if not isinstance(current_provider, TracerProvider):
            provider = TracerProvider(resource=Resource.create({"service.name": "metric-pilot"}))
            provider.add_span_processor(_RingSpanProcessor(trace_ring_store))
            trace.set_tracer_provider(provider)
            _TRACING_INITIALIZED = True
        elif not _TRACING_INITIALIZED:
            current_provider.add_span_processor(_RingSpanProcessor(trace_ring_store))
            _TRACING_INITIALIZED = True


def current_trace_id() -> str:
    """Return active 32-hex OpenTelemetry trace_id, or empty string if none."""
    if not _TRACING_ENABLED:
        return ""
    span = trace.get_current_span()
    if span is None:
        return ""
    ctx = span.get_span_context()
    if ctx is None or not ctx.trace_id:
        return ""
    return _format_hex_id(ctx.trace_id, 32)


@contextmanager
def traced_span(
    name: str,
    *,
    attributes: dict[str, Any] | None = None,
) -> Iterator[Any]:
    """Context manager creating an OpenTelemetry span; safe no-op when disabled."""
    if not _TRACING_ENABLED:
        yield None
        return
    tracer = trace.get_tracer(_TRACER_NAME)
    with tracer.start_as_current_span(name) as span:
        if attributes:
            for key, value in attributes.items():
                if value is None:
                    continue
                if isinstance(value, (str, int, float, bool)):
                    span.set_attribute(key, value[:300] if isinstance(value, str) else value)
                else:
                    span.set_attribute(key, str(value)[:300])
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(StatusCode.ERROR, str(exc)[:240])
            raise


def record_manual_span_ms(
    name: str,
    duration_ms: float,
    *,
    attributes: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    """Helper for recording a completed timing span when an operation runs synchronously elsewhere."""
    if not _TRACING_ENABLED:
        return
    tracer = trace.get_tracer(_TRACER_NAME)
    end_ns = time.time_ns()
    start_ns = max(0, end_ns - int(max(0.01, duration_ms) * 1_000_000))
    span = tracer.start_span(name, start_time=start_ns)
    if attributes:
        for k, v in attributes.items():
            if v is not None:
                span.set_attribute(k, v if isinstance(v, (str, int, float, bool)) else str(v)[:300])
    if error:
        span.set_status(StatusCode.ERROR, error[:240])
    span.end(end_time=end_ns)
