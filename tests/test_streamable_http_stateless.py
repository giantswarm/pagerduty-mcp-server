"""Replicas share no memory, so streamable-http must work without sessions."""

import anyio
import httpx2
import uvicorn
from typer.testing import CliRunner

from pagerduty_mcp import server

HEADERS = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"}


def _build_app(monkeypatch):
    """Run the CLI as the chart does and return the ASGI app instead of serving it."""
    apps = []

    async def serve(uvicorn_server, sockets=None):
        apps.append(uvicorn_server.config.app)

    monkeypatch.setattr(uvicorn.Server, "serve", serve)
    monkeypatch.setattr(server, "ApplicationContextStrategy", lambda: None)
    monkeypatch.setattr(server.ContextResolver, "set_strategy", lambda _strategy: None)

    result = CliRunner().invoke(server.app, ["--transport", "streamable-http"])

    assert result.exit_code == 0, result.output
    return apps[0]


async def _post(app, message):
    transport = httpx2.ASGITransport(app)
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client,
    ):
        return await client.post("/mcp", json=message, headers=HEADERS)


def test_second_replica_answers_client_initialized_on_first(monkeypatch):
    """A client initialized on one instance can go on with another."""
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    }

    response = anyio.run(_post, _build_app(monkeypatch), initialize)
    assert response.status_code == 200
    assert "mcp-session-id" not in response.headers

    response = anyio.run(_post, _build_app(monkeypatch), {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert response.status_code == 200
    assert '"tools"' in response.text
