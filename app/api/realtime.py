"""Real-time WebSocket event bus scoped by workspace with optional Redis Pub/Sub cluster fan-out."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("optiforge.realtime")


class WorkspaceEventBus:
    """Thread-safe async pub-sub hub pushing live events per tenant (in-memory or Redis Pub/Sub)."""

    def __init__(self, redis_url: str = "") -> None:
        self._connections: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()
        self.redis_url = redis_url.strip()
        self._redis: Any = None
        self._pubsub: Any = None
        self._listener_task: asyncio.Task[None] | None = None
        self.redis_connected: bool = False

    async def start_redis(self, redis_url: str | None = None) -> bool:
        """Connect to Redis Pub/Sub for horizontal WebSocket fan-out across uvicorn workers."""
        target = (redis_url if redis_url is not None else self.redis_url).strip()
        if not target:
            return False
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(target, decode_responses=True, socket_connect_timeout=3.0)
            await client.ping()
            pubsub = client.pubsub()
            await pubsub.psubscribe("optiforge:ws:*")
            self._redis = client
            self._pubsub = pubsub
            self.redis_connected = True
            self._listener_task = asyncio.create_task(self._redis_listener_loop())
            return True
        except Exception as exc:
            logger.warning("Redis Pub/Sub disabled (fallback to local memory): %s", exc)
            self.redis_connected = False
            return False

    async def stop_redis(self) -> None:
        """Shutdown Redis Pub/Sub listener and connections gracefully."""
        if self._listener_task is not None:
            self._listener_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._listener_task
            self._listener_task = None
        if self._pubsub is not None:
            with suppress(Exception):
                await self._pubsub.aclose()
            self._pubsub = None
        if self._redis is not None:
            with suppress(Exception):
                await self._redis.aclose()
            self._redis = None
        self.redis_connected = False

    async def _redis_listener_loop(self) -> None:
        assert self._pubsub is not None
        while True:
            try:
                msg = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("type") == "pmessage":
                    channel = str(msg.get("channel") or "")
                    workspace_id = channel.removeprefix("optiforge:ws:")
                    raw = msg.get("data")
                    if workspace_id and isinstance(raw, str):
                        frame = json.loads(raw)
                        await self._deliver_local(workspace_id, frame)
                else:
                    await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning("Redis listener error: %s", exc)
                await asyncio.sleep(0.5)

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

    def total_presence_count(self) -> int:
        """Return total active WebSocket peers across all workspaces on this instance."""
        return sum(len(peers) for peers in self._connections.values())

    async def _deliver_local(self, workspace_id: str, frame: dict[str, Any]) -> int:
        async with self._lock:
            peers = list(self._connections.get(workspace_id, ()))
        if not peers:
            return 0
        frame_with_presence = {**frame, "presence_count": len(peers)}
        stale: list[WebSocket] = []
        sent = 0
        for ws in peers:
            try:
                await ws.send_json(frame_with_presence)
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

    async def broadcast(
        self,
        workspace_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        """Push JSON event frame to workspace peers (via Redis Pub/Sub if active, else locally)."""
        frame = {
            "type": event_type,
            "workspace_id": workspace_id,
            "timestamp": datetime.now(UTC).isoformat(),
            **(payload or {}),
        }
        if self.redis_connected and self._redis is not None:
            try:
                await self._redis.publish(
                    f"optiforge:ws:{workspace_id}",
                    json.dumps(frame, ensure_ascii=False),
                )
                return self.presence_count(workspace_id)
            except Exception as exc:
                logger.warning("Redis publish failed, falling back to local broadcast: %s", exc)
        return await self._deliver_local(workspace_id, frame)
