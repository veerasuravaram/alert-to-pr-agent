"""Reads Grafana through its official MCP server. Nothing here can write."""

import json
import sys
from pathlib import Path

from mcp import StdioServerParameters

from .config import Settings
from .mcp_tools import ToolError, call_tool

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


def read_rule(settings: Settings) -> dict:
    """Return the watched alert rule, with the alerts that are active now."""
    if not settings.grafana_token:
        raise GrafanaError("GRAFANA_SERVICE_ACCOUNT_TOKEN is not set.")
    try:
        return json.loads(call_tool(server(settings, "alerting"), RULE_TOOL, rule_arguments(settings)))
    except (ToolError, ValueError) as error:
        raise GrafanaError(str(error).replace(settings.grafana_token, "<token>")[:300]) from None
