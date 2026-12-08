"""External MCP server discovery endpoints."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

from metric_pilot.api.dependencies import get_mcp_client
from metric_pilot.api.schemas import McpToolsRequest
from metric_pilot.mcp.client import McpClientManager, McpServerConfig
from metric_pilot.mcp.security import McpSecurityError, validate_mcp_url

mcp_router = APIRouter(prefix="/api/mcp", tags=["mcp"])


@mcp_router.post("/tools")
async def discover_mcp_tools(
    body: McpToolsRequest,
    mcp_client: Annotated[McpClientManager, Depends(get_mcp_client)],
) -> dict[str, Any]:
    """Validate an external Streamable HTTP MCP URL and list its tools."""
    try:
        safe_url = validate_mcp_url(body.url)
    except (McpSecurityError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        tools = await mcp_client.list_tools(
            McpServerConfig(url=safe_url, token=body.token, enabled_tools=[])
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"连接 MCP 服务失败: {exc}") from exc

    return {"tools": [tool.model_dump() for tool in tools]}
