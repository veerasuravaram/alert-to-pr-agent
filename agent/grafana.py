"""Reads Grafana through its official MCP server. Nothing here can write."""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import Settings

RULE_TOOL = "alerting_rules_read"


class GrafanaError(Exception):
    """Grafana couldn't be read. The message never includes the token."""


def server(settings: Settings, tools: str) -> StdioServerParameters:
    """How to start the MCP server. It gets the Grafana token and no other key."""
    return StdioServerParameters(
        command=str(Path(sys.executable).parent / "mcp-grafana"),
        args=[
            "-t", "stdio", "--disable-write", "--enabled-tools", tools,
            "--usage-stats=disabled", "--log-level", "error",
        ],
        env={
            "GRAFANA_URL": settings.grafana_url,
            "GRAFANA_SERVICE_ACCOUNT_TOKEN": settings.grafana_token,
            "ANTHROPIC_API_KEY": "",  # Not needed there, so hide it.
        },
    )


def rule_arguments(settings: Settings) -> dict:
    return {"operation": "get", "rule_uid": settings.alert_rule_uid, "limit_alerts": 200}


async def _call(settings: Settings, name: str, arguments: dict) -> dict:
    async with asyncio.timeout(30):
        async with stdio_client(server(settings, "alerting")) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await session.call_tool(name, arguments)
    text = "".join(getattr(block, "text", "") for block in result.content)
    if result.is_error:
        raise GrafanaError(text)
    return json.loads(text)


def read_rule(settings: Settings) -> dict:
    """Return the watched alert rule, with the alerts that are active now."""
    if not settings.grafana_token:
        raise GrafanaError("GRAFANA_SERVICE_ACCOUNT_TOKEN is not set.")
    try:
        return asyncio.run(_call(settings, RULE_TOOL, rule_arguments(settings)))
    except Exception as error:
        while isinstance(error, ExceptionGroup):  # The MCP library wraps errors in groups.
            error = error.exceptions[0]
        text = str(error) or type(error).__name__
        raise GrafanaError(text.replace(settings.grafana_token, "<token>")[:300]) from None
