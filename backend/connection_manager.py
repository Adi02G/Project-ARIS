"""WebSocket connection management for Web UI and ESP32-S3 device clients."""

import asyncio
import logging
from typing import Any, Dict, FrozenSet, List, Optional, Tuple
import uuid
from fastapi import WebSocket


logger = logging.getLogger("aris.backend.connections")


class DuplicateConnectionError(RuntimeError):
    """Raised when a WebSocket client or device connects with an already-active ID."""


class ConnectionManager:
    """Manages isolated Web UI and hardware device WebSocket connections."""

    def __init__(self, send_timeout_seconds: float = 5.0) -> None:
        self._send_timeout = send_timeout_seconds
        self._lock = asyncio.Lock()
        self._web_clients: Dict[str, WebSocket] = {}
        self._web_scopes: Dict[str, FrozenSet[str]] = {}
        self._device_clients: Dict[str, WebSocket] = {}

    async def connect_web(
        self,
        websocket: WebSocket,
        client_id: Optional[str] = None,
        reject_duplicate: bool = True,
        scopes: Optional[FrozenSet[str]] = None,
    ) -> str:
        """Accept and register a Web UI WebSocket connection, rejecting duplicate active IDs."""
        cid = (client_id or "").strip() or f"web-{uuid.uuid4().hex[:8]}"
        async with self._lock:
            if reject_duplicate and cid in self._web_clients:
                raise DuplicateConnectionError(f"Web client '{cid}' is already connected.")
            self._web_clients[cid] = websocket
            self._web_scopes[cid] = frozenset(scopes) if scopes is not None else frozenset()
            total = len(self._web_clients)
        try:
            await websocket.accept()
        except Exception:
            await self.disconnect_web(cid, websocket=websocket)
            raise
        logger.info("Web client connected: client_id=%s total_web=%d", cid, total)
        return cid

    async def disconnect_web(
        self,
        client_id: str,
        websocket: Optional[WebSocket] = None,
    ) -> bool:
        """Remove a Web UI connection only if it matches the active socket instance."""
        removed = False
        async with self._lock:
            current = self._web_clients.get(client_id)
            if current is not None and (websocket is None or current is websocket):
                self._web_clients.pop(client_id, None)
                self._web_scopes.pop(client_id, None)
                removed = True
            total = len(self._web_clients)
        if removed:
            logger.info("Web client disconnected: client_id=%s total_web=%d", client_id, total)
        return removed

    async def get_web_client_scopes(self) -> List[Tuple[str, FrozenSet[str]]]:
        """Snapshot connected web client IDs with their server-verified scopes."""
        async with self._lock:
            return [(cid, self._web_scopes.get(cid, frozenset())) for cid in self._web_clients.keys()]

    async def connect_device(
        self,
        websocket: WebSocket,
        device_id: Optional[str] = None,
        reject_duplicate: bool = True,
    ) -> str:
        """Accept and register an ESP32-S3 device WebSocket connection, rejecting duplicates."""
        did = (device_id or "").strip() or "esp32-s3-1"
        async with self._lock:
            if reject_duplicate and did in self._device_clients:
                raise DuplicateConnectionError(f"Device '{did}' is already connected.")
            self._device_clients[did] = websocket
            total = len(self._device_clients)
        try:
            await websocket.accept()
        except Exception:
            await self.disconnect_device(did, websocket=websocket)
            raise
        logger.info("Device connected: device_id=%s total_devices=%d", did, total)
        return did

    async def disconnect_device(self, device_id: str, websocket: Optional[WebSocket] = None) -> bool:
        """Remove a device connection, optionally only if the socket instance matches."""
        removed = False
        async with self._lock:
            current = self._device_clients.get(device_id)
            if current is not None and (websocket is None or current is websocket):
                self._device_clients.pop(device_id, None)
                removed = True
            total = len(self._device_clients)
        if removed:
            logger.info("Device disconnected: device_id=%s total_devices=%d", device_id, total)
        return removed

    async def _send_json_safe(
        self,
        target_id: str,
        websocket: WebSocket,
        payload: Dict[str, Any],
    ) -> bool:
        """Send JSON with bounded timeout; never raise to callers."""
        try:
            await asyncio.wait_for(websocket.send_json(payload), timeout=self._send_timeout)
            return True
        except Exception as exc:
            logger.warning("WebSocket send failed for target=%s: %s", target_id, exc)
            return False

    async def send_to_web(self, client_id: str, payload: Dict[str, Any]) -> bool:
        """Send a JSON payload to a specific Web UI client."""
        async with self._lock:
            ws = self._web_clients.get(client_id)
        if ws is None:
            return False
        ok = await self._send_json_safe(client_id, ws, payload)
        if not ok:
            await self.disconnect_web(client_id, websocket=ws)
        return ok

    async def send_to_device(self, device_id: str, payload: Dict[str, Any]) -> bool:
        """Send a JSON payload to a specific hardware device."""
        async with self._lock:
            ws = self._device_clients.get(device_id)
        if ws is None:
            return False
        ok = await self._send_json_safe(device_id, ws, payload)
        if not ok:
            await self.disconnect_device(device_id, websocket=ws)
        return ok

    async def broadcast_web(self, payload: Dict[str, Any]) -> int:
        """Broadcast a JSON payload to all connected Web UI clients."""
        async with self._lock:
            items = list(self._web_clients.items())
        if not items:
            return 0

        results = await asyncio.gather(
            *(self._send_json_safe(cid, ws, payload) for cid, ws in items),
            return_exceptions=False,
        )
        sent = 0
        for (cid, ws), ok in zip(items, results):
            if ok:
                sent += 1
            else:
                await self.disconnect_web(cid, websocket=ws)
        return sent

    async def broadcast_devices(self, payload: Dict[str, Any]) -> int:
        """Broadcast a JSON payload to all connected hardware devices."""
        async with self._lock:
            items = list(self._device_clients.items())
        if not items:
            return 0

        results = await asyncio.gather(
            *(self._send_json_safe(did, ws, payload) for did, ws in items),
            return_exceptions=False,
        )
        sent = 0
        for (did, ws), ok in zip(items, results):
            if ok:
                sent += 1
            else:
                await self.disconnect_device(did, websocket=ws)
        return sent

    async def broadcast_all(self, payload: Dict[str, Any]) -> Dict[str, int]:
        """Broadcast a JSON payload to both Web UI clients and hardware devices."""
        web_sent, dev_sent = await asyncio.gather(
            self.broadcast_web(payload),
            self.broadcast_devices(payload),
        )
        return {"web_sent": web_sent, "devices_sent": dev_sent}

    async def get_web_client_ids(self) -> List[str]:
        async with self._lock:
            return list(self._web_clients.keys())

    async def get_device_client_ids(self) -> List[str]:
        async with self._lock:
            return list(self._device_clients.keys())
