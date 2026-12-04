"""Bounded per-client WebSocket queues with five public message types."""

import asyncio
from typing import Literal

from fastapi import WebSocket
from fastapi.encoders import jsonable_encoder

MessageType = Literal[
    "SCHEDULE_UPDATED", "AGENT_LOG", "HITL_REQUIRED", "CUSTOMER_MESSAGE", "KPI_UPDATE"
]


class Hub:
    """Slow clients disconnect and can recover via the full-state endpoint."""

    def __init__(self) -> None:
        self.clients: dict[WebSocket, asyncio.Queue] = {}

    async def connect(self, socket: WebSocket) -> asyncio.Queue:
        """Accept a client and allocate its bounded outgoing queue."""
        await socket.accept()
        queue: asyncio.Queue = asyncio.Queue(maxsize=128)
        self.clients[socket] = queue
        return queue

    def disconnect(self, socket: WebSocket) -> None:
        """Forget a disconnected client."""
        self.clients.pop(socket, None)

    async def publish(self, kind: MessageType, payload: dict) -> None:
        """Enqueue in publication order without waiting for network sends."""
        message = jsonable_encoder({"type": kind, "payload": payload})
        for socket, queue in tuple(self.clients.items()):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                self.disconnect(socket)
                # A sentinel makes the connection handler close the slow client.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)
