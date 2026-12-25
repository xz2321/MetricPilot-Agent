"""Pydantic API request and response schemas."""

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from metric_pilot.mcp.client import McpServerConfig


class HealthResponse(BaseModel):
    """Service and database readiness payload."""

    status: str
    database: str
    embedding_provider: str
    llm_model: str | None = None
    llm_fast_model: str | None = None


class KnowledgeBaseSummary(BaseModel):
    """Summary entry for a selectable knowledge base."""

    id: str
    name: str
    description: str
    dialect: str
    table_count: int
    tables: list[str] = Field(default_factory=list)
    datasource_id: str = "local_retail_dw"
    datasource_kind: str = "local_dw"
    owner_id: str | None = None
    owner_name: str = ""
    visibility: str = "private"
    department_ids: list[str] = Field(default_factory=list)
    can_edit: bool = False


class ChatRequest(BaseModel):
    """Incoming natural language analytics request or HITL clarification resume."""

    query: str = Field(default="", max_length=2000)
    knowledge_base_id: str = Field(..., min_length=1, max_length=64)
    session_id: str | None = Field(default=None, max_length=64)
    resume_input: str | None = Field(default=None, max_length=2000)
    mode: Literal["auto", "report", "autonomous"] = "auto"
    bypass_cache: bool = False
    mcp_server: McpServerConfig | None = None
    mcp_server_ids: list[str] = Field(default_factory=list)
    mcp_tool_overrides: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_query_or_resume(self) -> "ChatRequest":
        has_query = bool(self.query.strip())
        has_resume = bool(self.resume_input and self.resume_input.strip())
        if not has_query and not has_resume and self.mode != "autonomous":
            raise ValueError("query 与 resume_input 不能同时为空")
        if has_resume and not self.session_id:
            raise ValueError("恢复追问时必须提供 session_id")
        return self


class McpToolsRequest(BaseModel):
    """Request payload for discovering tools on an external MCP server."""

    url: str = Field(..., min_length=1, max_length=512)
    token: str | None = Field(default=None, max_length=1024)


class SessionSummary(BaseModel):
    """Persisted conversation session summary."""

    id: str
    title: str
    knowledge_base_id: str | None = None
    created_at: str
    updated_at: str
    messages: list[dict[str, Any]] | None = None
