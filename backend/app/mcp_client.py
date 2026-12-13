import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import ROOT


@asynccontextmanager
async def repository_tools(workspace: Path):
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "backend.app.mcp_server", str(workspace.resolve())],
        cwd=str(ROOT), env={"PATH": os.environ.get("PATH", ""), "PYTHONUTF8": "1"},
    )
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            listing = await session.list_tools()
            yield session, [{"type": "function", "function": {
                "name": tool.name, "description": tool.description or "", "parameters": tool.inputSchema,
            }} for tool in listing.tools]
