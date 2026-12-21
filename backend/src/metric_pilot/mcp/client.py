"""Streamable HTTP MCP client manager for external tool discovery and invocation."""

import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from pydantic import BaseModel, Field

from metric_pilot.mcp.security import validate_mcp_url

MAX_TOOL_RESULT_CHARS = 12000


class McpServerConfig(BaseModel):
    """User-supplied or DB-backed external MCP server connection and tool allowlist."""

    id: str = ""
    name: str = ""
    url: str
    token: str | None = None
    enabled_tools: list[str] = Field(default_factory=list)


class McpToolDef(BaseModel):
    """Normalized MCP tool descriptor."""

    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)


def _format_tool_result(result: Any) -> tuple[str, bool]:
    is_error = bool(getattr(result, "isError", False))
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        text = json.dumps(structured, ensure_ascii=False, default=str)
        return text[:MAX_TOOL_RESULT_CHARS], is_error

    parts: list[str] = []
    for item in getattr(result, "content", []) or []:
        text_val = getattr(item, "text", None)
        if text_val is not None:
            parts.append(str(text_val))
        else:
            parts.append(str(item))
    combined = "\n".join(parts).strip() or "工具未返回文本内容"
    return combined[:MAX_TOOL_RESULT_CHARS], is_error


class McpClientManager:
    """Stateless async client wrapper over official MCP Streamable HTTP transport."""

    def _headers(self, token: str | None) -> dict[str, str] | None:
        if token and token.strip():
            return {"Authorization": f"Bearer {token.strip()}"}
        return None

    async def list_tools(self, config: McpServerConfig) -> list[McpToolDef]:
        """Connect to the configured MCP server and return exposed tool schemas."""
        safe_url = validate_mcp_url(config.url)
        headers = self._headers(config.token)
        async with create_mcp_http_client(headers=headers) as http_client:
            async with streamable_http_client(safe_url, http_client=http_client) as streams:
                read_stream, write_stream, *_ = streams
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    return [
                        McpToolDef(
                            name=tool.name,
                            description=tool.description or "",
                            input_schema=getattr(tool, "inputSchema", {}) or {},
                        )
                        for tool in listed.tools
                    ]

    async def call_tool(
        self,
        config: McpServerConfig,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> tuple[str, bool]:
        """Invoke an allowlisted external MCP tool and return truncated output + error flag."""
        if tool_name not in set(config.enabled_tools):
            return f"工具 {tool_name!r} 未在当前启用列表中，已拒绝调用。", True

        safe_url = validate_mcp_url(config.url)
        headers = self._headers(config.token)
        async with create_mcp_http_client(headers=headers) as http_client:
            async with streamable_http_client(safe_url, http_client=http_client) as streams:
                read_stream, write_stream, *_ = streams
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, arguments=arguments)
                    return _format_tool_result(result)
