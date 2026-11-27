"""Real-time WebSocket event bus scoped by workspace for live collaboration & presence."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket


class WorkspaceEventBus:
    """Thread-safe async pub-sub hub pushing live model, comment, and ERP events per tenant."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket, workspace_id: str) -> int:
        """Accept a WebSocket client and register it under workspace_id."""
        await ws.accept()
        async with self._lock:
            peers = self._connections.setdefault(workspace_id, set())
            peers.add(ws)
            count = len(peers)
        return count

    async def disconnect(self, ws: WebSocket, workspace_id: str) -> int:
        """Remove WebSocket client cleanly and return remaining peer count."""
        async with self._lock:
            peers = self._connections.get(workspace_id)
            if not peers:
                return 0
            peers.discard(ws)
            count = len(peers)
            if count == 0:
                self._connections.pop(workspace_id, None)
            return count

    def presence_count(self, workspace_id: str) -> int:
        """Return active WebSocket subscriber count for workspace_id."""
        return len(self._connections.get(workspace_id, ()))

    async def broadcast(
        self,
        workspace_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        """Push JSON event frame to all active WebSocket peers in workspace_id."""
        async with self._lock:
            peers = list(self._connections.get(workspace_id, ()))
        if not peers:
            return 0

        frame = {
            "type": event_type,
            "workspace_id": workspace_id,
            "timestamp": datetime.now(UTC).isoformat(),
            "presence_count": len(peers),
            **(payload or {}),
        }
        stale: list[WebSocket] = []
        sent = 0
        for ws in peers:
            try:
                await ws.send_json(frame)
                sent += 1
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                group = self._connections.get(workspace_id)
                if group:
                    for ws in stale:
                        group.discard(ws)
                    if not group:
                        self._connections.pop(workspace_id, None)
        return sent
