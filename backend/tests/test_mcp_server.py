"""Tests verifying MCPServer registered tools and schema resource templates."""

from metric_pilot.mcp.server import mcp_server


async def test_mcp_server_tools_and_resources_registered():
    tools = await mcp_server.list_tools()
    tool_names = {tool.name for tool in tools}
    assert {
        "list_knowledge_bases",
        "query_data",
        "analyze_question",
        "get_current_time",
        "resolve_relative_date_range",
    }.issubset(tool_names)

    templates = await mcp_server.list_resource_templates()
    uris = {str(tpl.uri_template) for tpl in templates}
    assert "kb://{kb_id}/schema" in uris
