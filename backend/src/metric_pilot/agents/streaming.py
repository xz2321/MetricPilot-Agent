"""Shared token-level streaming helpers for extracting JSON string fields from LLM streams."""

from collections.abc import Callable
from typing import Any, Literal

from metric_pilot.agents.sql_agent import _extract_text


def _extract_chunk_text(content: Any) -> str:
    """Extract raw text from a streaming LLM chunk without stripping whitespace."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("text")
        )
    return str(content)


class _JsonFieldStreamExtractor:
    """Incrementally extracts and unescapes a target string field from streamed JSON chunks."""

    def __init__(self, field_name: str = "answer_markdown") -> None:
        self._needle = f'"{field_name}"'
        self._buffer = ""
        self._mode: Literal["search_key", "search_colon", "search_quote", "in_value", "done"] = (
            "search_key"
        )
        self._escape = False
        self._unicode_buf: str | None = None

    def feed(self, chunk: str) -> str:
        if not chunk or self._mode == "done":
            return ""
        self._buffer += chunk
        out: list[str] = []

        while self._buffer and self._mode != "done":
            if self._mode == "search_key":
                idx = self._buffer.find(self._needle)
                if idx == -1:
                    keep = len(self._needle) - 1
                    if len(self._buffer) > keep:
                        self._buffer = self._buffer[-keep:]
                    break
                self._buffer = self._buffer[idx + len(self._needle) :]
                self._mode = "search_colon"
            elif self._mode == "search_colon":
                stripped = self._buffer.lstrip()
                if not stripped:
                    self._buffer = ""
                    break
                if stripped[0] == ":":
                    self._buffer = stripped[1:]
                    self._mode = "search_quote"
                else:
                    self._buffer = stripped
                    self._mode = "search_key"
            elif self._mode == "search_quote":
                stripped = self._buffer.lstrip()
                if not stripped:
                    self._buffer = ""
                    break
                if stripped[0] == '"':
                    self._buffer = stripped[1:]
                    self._mode = "in_value"
                else:
                    self._mode = "done"
                    break
            elif self._mode == "in_value":
                i = 0
                buf = self._buffer
                while i < len(buf):
                    ch = buf[i]
                    i += 1
                    if self._unicode_buf is not None:
                        self._unicode_buf += ch
                        if len(self._unicode_buf) == 4:
                            try:
                                out.append(chr(int(self._unicode_buf, 16)))
                            except ValueError:
                                out.append(self._unicode_buf)
                            self._unicode_buf = None
                        continue
                    if self._escape:
                        self._escape = False
                        if ch == "n":
                            out.append("\n")
                        elif ch == "r":
                            out.append("\r")
                        elif ch == "t":
                            out.append("\t")
                        elif ch == "b":
                            out.append("\b")
                        elif ch == "f":
                            out.append("\f")
                        elif ch == "u":
                            self._unicode_buf = ""
                        else:
                            out.append(ch)
                        continue
                    if ch == "\\":
                        self._escape = True
                    elif ch == '"':
                        self._mode = "done"
                        break
                    else:
                        out.append(ch)
                self._buffer = buf[i:]
                break

        return "".join(out)


async def stream_json_field(
    llm: Any,
    messages: list[Any],
    *,
    field_name: str,
    writer: Callable[[dict[str, Any]], None],
    event_type: str,
    extra_payload: dict[str, Any] | None = None,
) -> str:
    """Stream an LLM JSON response while emitting incremental text deltas for one field."""
    if callable(getattr(llm, "astream", None)):
        raw_parts: list[str] = []
        extractor = _JsonFieldStreamExtractor(field_name)
        streamed_any = False
        base = dict(extra_payload or {})
        try:
            async for chunk in llm.astream(messages):
                piece = _extract_chunk_text(
                    chunk.content if hasattr(chunk, "content") else chunk
                )
                if not piece:
                    continue
                raw_parts.append(piece)
                delta = extractor.feed(piece)
                if delta:
                    streamed_any = True
                    writer({**base, "type": event_type, "delta": delta})
            return "".join(raw_parts).strip()
        except (NotImplementedError, TypeError):
            if streamed_any:
                raise
    response = await llm.ainvoke(messages)
    return _extract_text(response.content)
