"""Let a waiting MCP tool ask whether its client is still connected.

With JSON responses, the SDK does not tell a tool that the connection was closed.
A long poll would go on and lease work to an agent that has gone.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING

import anyio

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

_receive: ContextVar[Receive | None] = ContextVar("mcp_client_receive", default=None)


class ClientPresence:
    """ASGI middleware that remembers the connection of each request."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = _receive.set(receive if scope["type"] == "http" else None)
        try:
            await self._app(scope, receive, send)
        finally:
            _receive.reset(token)


async def client_has_left() -> bool:
    """Look without waiting. Only for a tool, whose request was read completely."""

    receive = _receive.get()
    if receive is None:
        return False
    message: Message = {}
    with anyio.CancelScope() as look:
        look.cancel()
        message = await receive()
    return message.get("type") == "http.disconnect"


__all__ = ["ClientPresence", "client_has_left"]
