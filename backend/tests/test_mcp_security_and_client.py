"""Tests for SSRF-hardened MCP URL validation and bounded MCP ReAct agent."""

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from metric_pilot.agents.mcp_agent import run_mcp_react_agent
from metric_pilot.mcp.client import McpServerConfig, McpToolDef
from metric_pilot.mcp.security import McpSecurityError, validate_mcp_url


def test_validate_mcp_url_allows_safe_and_blocks_ssrf(monkeypatch):
    def fake_getaddrinfo(host: str, port: int, type: int = 0):
        del port, type
        if host == "mcp.example.com":
            return [(2, 1, 6, "", ("93.184.216.34", 443))]
        if host == "private-dns.example.com":
            return [(2, 1, 6, "", ("10.0.0.8", 443))]
        raise AssertionError(f"Unexpected host lookup: {host}")

    monkeypatch.setattr("metric_pilot.mcp.security.socket.getaddrinfo", fake_getaddrinfo)

    assert validate_mcp_url("https://mcp.example.com/mcp") == "https://mcp.example.com/mcp"
    assert validate_mcp_url("https://93.184.216.34/mcp") == "https://93.184.216.34/mcp"
    assert validate_mcp_url("http://localhost:8001/mcp") == "http://localhost:8001/mcp"
    assert validate_mcp_url("http://127.0.0.1:9000/mcp") == "http://127.0.0.1:9000/mcp"

    for bad_url in [
        "",
        "ftp://example.com/mcp",
        "http://mcp.example.com/mcp",
        "https://user:pass@mcp.example.com/mcp",
        "https://192.168.1.10/mcp",
        "https://10.0.0.5/mcp",
        "https://169.254.169.254/latest/meta-data",
        "https://private-dns.example.com/mcp",
        "http://10.0.0.1/mcp",
    ]:
        with pytest.raises(McpSecurityError):
            validate_mcp_url(bad_url)


class FakeMcpClient:
    def __init__(self, *, raise_on_call: bool = False) -> None:
        self.raise_on_call = raise_on_call
        self.called: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self, config: McpServerConfig) -> list[McpToolDef]:
        return [
            McpToolDef(name="get_campaign_notes", description="查询营销活动备注"),
            McpToolDef(name="disabled_tool", description="未启用工具"),
        ]

    async def call_tool(
        self, config: McpServerConfig, tool_name: str, arguments: dict[str, Any]
    ) -> tuple[str, bool]:
        if tool_name not in config.enabled_tools:
            return "未启用", True
        if self.raise_on_call:
            raise RuntimeError("upstream timeout")
        self.called.append((tool_name, arguments))
        return json.dumps({"month": "2025-03", "event": "抖音主播合作暂停调整"}, ensure_ascii=False), False


class ScriptedReactLLM:
    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self._payloads = list(payloads)
        self.idx = 0

    async def ainvoke(self, messages: Any) -> AIMessage:
        payload = self._payloads[self.idx]
        self.idx += 1
        return AIMessage(content=json.dumps(payload, ensure_ascii=False))


async def test_mcp_react_agent_happy_path_and_blocks_disabled_tool():
    llm = ScriptedReactLLM(
        [
            {
                "thought": "先查活动工具，同时测试未授权工具拦截",
                "action": "call_tools",
                "tool_calls": [
                    {"name": "get_campaign_notes", "args": {"month": "2025-03"}},
                    {"name": "disabled_tool", "args": {}},
                ],
            },
            {
                "thought": "已经拿到3月背景事件",
                "action": "final",
                "answer": "2025年3月抖音直播间经历了主播合作调整。",
            },
        ]
    )
    client = FakeMcpClient()
    events: list[dict[str, Any]] = []
    cfg = McpServerConfig(
        url="http://localhost:9001/mcp",
        enabled_tools=["get_campaign_notes"],
    )

    result = await run_mcp_react_agent(
        "为什么3月抖音渠道下滑",
        cfg,
        llm,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        stream_writer=events.append,
    )

    assert client.called == [("get_campaign_notes", {"month": "2025-03"})]
    assert "主播合作调整" in result["summary"]
    assert len(result["tool_trace"]) == 2
    assert result["tool_trace"][0]["is_error"] is False
    assert result["tool_trace"][1]["is_error"] is True
    assert any(e["type"] == "tool_result" for e in events)


async def test_mcp_react_agent_caps_steps_and_handles_tool_error():
    repeated_step = {
        "thought": "继续调用",
        "action": "call_tools",
        "tool_calls": [{"name": "get_campaign_notes", "args": {"month": "2025-03"}}],
    }
    llm = ScriptedReactLLM([repeated_step, repeated_step])
    client = FakeMcpClient(raise_on_call=True)
    cfg = McpServerConfig(
        url="http://localhost:9001/mcp",
        enabled_tools=["get_campaign_notes"],
    )

    result = await run_mcp_react_agent(
        "查活动",
        cfg,
        llm,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        max_steps=2,
    )
    assert len(result["tool_trace"]) == 2
    assert all(item["is_error"] for item in result["tool_trace"])
