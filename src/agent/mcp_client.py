"""Synchronous MCP client for the agents.

The simulation loop is synchronous, the MCP SDK is async, so the client runs its own event loop on a
background thread. Two transports, both speaking real MCP (JSON-RPC over a stream):
- inproc: the server runs in this process over in-memory streams (fast; default)
- stdio : the server runs as a separate process (`python -m src.agent.mcp_server`)
"""
from __future__ import annotations

import asyncio
import atexit
import json
import os
import sys
import threading
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session


class MCPClient:
    def __init__(self, transport: str = "inproc"):
        self.transport = transport
        self.calls = 0
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._session: ClientSession | None = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="mcp-client", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=30)
        if self._error:
            raise RuntimeError(f"MCP server failed to start: {self._error}") from self._error
        if self._session is None:
            raise RuntimeError("MCP server did not start in 30 s")
        self.tools = self._call(self._session.list_tools()).tools
        atexit.register(self.close)

    # -- loop thread ------------------------------------------------------------------------------
    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except BaseException as exc:  # surfaced to the constructor
            self._error = exc
            self._ready.set()

    async def _serve(self) -> None:
        self._stop = asyncio.Event()
        if self.transport == "stdio":
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            params = StdioServerParameters(command=sys.executable, args=["-m", "src.agent.mcp_server"], cwd=root)
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await self._hold(session)
        else:
            from .mcp_server import mcp as server
            async with create_connected_server_and_client_session(server._mcp_server) as session:
                await self._hold(session)

    async def _hold(self, session: ClientSession) -> None:
        self._session = session
        self._ready.set()
        await self._stop.wait()

    # -- public -----------------------------------------------------------------------------------
    def _call(self, coro) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=60)

    def call(self, tool: str, **args: Any) -> Any:
        """Call an MCP tool and return its JSON result."""
        self.calls += 1
        res = self._call(self._session.call_tool(tool, args))
        if res.isError:
            raise RuntimeError(f"MCP tool {tool} failed: {res.content[0].text if res.content else ''}")
        sc = getattr(res, "structuredContent", None)
        if sc is not None:
            return sc["result"] if set(sc) == {"result"} else sc
        texts = [c.text for c in res.content if getattr(c, "type", "") == "text"]
        if len(texts) == 1:
            return json.loads(texts[0])
        return [json.loads(t) for t in texts]

    def close(self) -> None:
        if self._stop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(timeout=5)
