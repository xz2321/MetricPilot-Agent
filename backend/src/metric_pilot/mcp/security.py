"""SSRF-hardened URL validation for external Streamable HTTP MCP servers."""

import ipaddress
import socket
from urllib.parse import urlparse

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class McpSecurityError(ValueError):
    """Raised when an MCP server URL violates SSRF or transport security rules."""


def validate_mcp_url(url: str, *, allow_localhost_http: bool = True) -> str:
    """Validate an MCP HTTP(S) URL and block private, loopback, or metadata targets for remote hosts."""
    cleaned = url.strip()
    if not cleaned:
        raise McpSecurityError("MCP 服务地址不能为空")

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise McpSecurityError("仅支持有效的 HTTP 或 HTTPS MCP 服务地址")
    if parsed.username or parsed.password:
        raise McpSecurityError("请勿在 MCP URL 中内嵌账号或密码")

    host = parsed.hostname.lower().strip("[]")
    if host in _LOCAL_HOSTS:
        if parsed.scheme == "http" and not allow_localhost_http:
            raise McpSecurityError("当前策略不允许使用 HTTP 连接本机 MCP 服务")
        return cleaned

    if parsed.scheme != "https":
        raise McpSecurityError("远程 MCP 服务必须使用 HTTPS；HTTP 仅限本机调试")

    # Reject literal non-global IPs immediately
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if not ip_obj.is_global:
            raise McpSecurityError("禁止连接私有网络、回环或云元数据地址")
        return cleaned

    port = parsed.port or 443
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise McpSecurityError(f"无法解析 MCP 服务域名: {host}") from exc

    addresses = {item[4][0].split("%", 1)[0] for item in infos if item[4]}
    if not addresses:
        raise McpSecurityError(f"未能解析到有效 IP 地址: {host}")
    for addr in addresses:
        ip_val = ipaddress.ip_address(addr)
        if not ip_val.is_global:
            raise McpSecurityError("MCP 服务域名解析到私有网络或受限地址，已拦截")

    return cleaned
