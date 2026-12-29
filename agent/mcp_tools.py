"""Calls a tool on an official MCP server from normal code."""

import asyncio

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ToolError(Exception):
    """The tool answered with an error, or couldn't be reached."""


async def _call(server: StdioServerParameters, name: str, arguments: dict, log) -> str:
    async with asyncio.timeout(30):
        async with stdio_client(server, errlog=log) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await session.call_tool(name, arguments)
    text = "".join(getattr(block, "text", "") for block in result.content)
    if result.is_error:
        raise ToolError(text)
    return text


def call_tool(server: StdioServerParameters, name: str, arguments: dict) -> str:
    try:
        with open("/dev/null", "w") as log:  # Errors arrive in the answer, not in the server's log.
            return asyncio.run(_call(server, name, arguments, log))
    except Exception as error:
        while isinstance(error, ExceptionGroup):  # The MCP library wraps errors in groups.
            error = error.exceptions[0]
        raise ToolError(str(error) or type(error).__name__) from None
