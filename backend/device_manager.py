"""Hardware device tracking and command dispatch for ESP32-S3 clients."""

from dataclasses import dataclass, field
import logging
import math
import re
import threading
import time
from typing import Any, Dict, List, Optional

from backend.connection_manager import ConnectionManager


logger = logging.getLogger("aris.backend.device")

_FW_VER_RE = re.compile(r"^[a-zA-Z0-9._+-]{1,64}$")
_AUDIO_EVENT_RE = re.compile(r"^[a-z0-9_]{1,32}$")


class TelemetryValidationError(ValueError):
    """Raised when a device sends invalid or out-of-range heartbeat/audio telemetry."""


@dataclass
class DeviceRecord:
    """Tracked state for a physical ESP32-S3 client."""

    device_id: str
    device_type: str = "esp32-s3"
    connected: bool = False
    connected_at: Optional[float] = None
    last_heartbeat_at: Optional[float] = None
    disconnected_at: Optional[float] = None
    reconnect_count: int = 0
    firmware_version: Optional[str] = None
    rssi: Optional[int] = None
    battery_pct: Optional[int] = None
    capabilities: List[str] = field(default_factory=list)
    last_expression: str = "neutral"
    last_state: str = "IDLE"
    last_audio_event_at: Optional[float] = None

    def to_dict(self, heartbeat_timeout_seconds: float = 45.0) -> Dict[str, Any]:
        now = time.time()
        stale = (
            self.connected
            and self.last_heartbeat_at is not None
            and (now - self.last_heartbeat_at) > heartbeat_timeout_seconds
        )
        return {
            "device_id": self.device_id,
            "device_type": self.device_type,
            "connected": self.connected,
            "stale": stale,
            "connected_at": self.connected_at,
            "last_heartbeat_at": self.last_heartbeat_at,
            "disconnected_at": self.disconnected_at,
            "reconnect_count": self.reconnect_count,
            "firmware_version": self.firmware_version,
            "rssi": self.rssi,
            "battery_pct": self.battery_pct,
            "capabilities": list(self.capabilities),
            "last_expression": self.last_expression,
            "last_state": self.last_state,
            "last_audio_event_at": self.last_audio_event_at,
        }

    def to_sanitized_dict(self) -> Dict[str, Any]:
        """Return minimal non-sensitive operational summary without internal timing telemetry."""
        return {
            "device_id": self.device_id,
            "device_type": self.device_type,
            "connected": self.connected,
            "reconnect_count": self.reconnect_count,
            "rssi": self.rssi,
            "battery_pct": self.battery_pct,
            "firmware_version": self.firmware_version,
        }


class DeviceManager:
    """Manages ESP32-S3 registration, heartbeats, expressions, and future audio hooks."""

    def __init__(
        self,
        connection_manager: ConnectionManager,
        heartbeat_timeout_seconds: float = 45.0,
    ) -> None:
        self._connections = connection_manager
        self._heartbeat_timeout = heartbeat_timeout_seconds
        self._lock = threading.Lock()
        self._devices: Dict[str, DeviceRecord] = {}

    def register_device(
        self,
        device_id: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> DeviceRecord:
        """Register a newly connected or reconnected ESP32-S3 device."""
        now = time.time()
        meta = metadata or {}
        with self._lock:
            existing = self._devices.get(device_id)
            if existing is None:
                rec = DeviceRecord(
                    device_id=device_id,
                    device_type=str(meta.get("device_type") or "esp32-s3"),
                    connected=True,
                    connected_at=now,
                    last_heartbeat_at=now,
                    firmware_version=meta.get("firmware_version"),
                    capabilities=list(meta.get("capabilities") or ["oled", "mic", "camera"]),
                )
                self._devices[device_id] = rec
            else:
                rec = existing
                if rec.disconnected_at is not None or rec.connected_at is not None:
                    rec.reconnect_count += 1
                rec.connected = True
                rec.connected_at = now
                rec.last_heartbeat_at = now
                if meta.get("firmware_version"):
                    rec.firmware_version = str(meta["firmware_version"])
                if meta.get("capabilities"):
                    rec.capabilities = list(meta["capabilities"])
            logger.info(
                "Device registered: device_id=%s reconnect_count=%d",
                device_id,
                rec.reconnect_count,
            )
            return rec

    def mark_disconnected(self, device_id: str) -> None:
        """Mark an ESP32-S3 device as disconnected without discarding reconnect history."""
        now = time.time()
        with self._lock:
            rec = self._devices.get(device_id)
            if rec is not None:
                rec.connected = False
                rec.disconnected_at = now
        logger.info("Device marked disconnected: device_id=%s", device_id)

    def record_heartbeat(self, device_id: str, payload: Optional[Dict[str, Any]] = None) -> DeviceRecord:
        """Validate and update device liveness and telemetry for an authenticated device_id."""
        now = time.time()
        data = payload or {}
        if not isinstance(data, dict):
            raise TelemetryValidationError("Heartbeat payload must be a JSON object.")

        validated_rssi: Optional[int] = None
        has_rssi = "rssi" in data and data["rssi"] is not None
        if has_rssi:
            raw_rssi = data["rssi"]
            if isinstance(raw_rssi, bool) or not isinstance(raw_rssi, (int, float)) or not math.isfinite(raw_rssi):
                raise TelemetryValidationError("Invalid 'rssi' telemetry value.")
            rssi_int = int(raw_rssi)
            if rssi_int < -120 or rssi_int > 0:
                raise TelemetryValidationError("Telemetry 'rssi' must be between -120 and 0 dBm.")
            validated_rssi = rssi_int

        validated_batt: Optional[int] = None
        has_batt = "battery_pct" in data and data["battery_pct"] is not None
        if has_batt:
            raw_batt = data["battery_pct"]
            if isinstance(raw_batt, bool) or not isinstance(raw_batt, (int, float)) or not math.isfinite(raw_batt):
                raise TelemetryValidationError("Invalid 'battery_pct' telemetry value.")
            batt_int = int(raw_batt)
            if batt_int < 0 or batt_int > 100:
                raise TelemetryValidationError("Telemetry 'battery_pct' must be between 0 and 100.")
            validated_batt = batt_int

        validated_fw: Optional[str] = None
        has_fw = "firmware_version" in data and data["firmware_version"] is not None
        if has_fw:
            raw_fw = str(data["firmware_version"]).strip()
            if not raw_fw or not _FW_VER_RE.match(raw_fw):
                raise TelemetryValidationError("Invalid 'firmware_version' telemetry value.")
            validated_fw = raw_fw

        with self._lock:
            rec = self._devices.get(device_id)
            if rec is None:
                rec = DeviceRecord(device_id=device_id, connected=True, connected_at=now)
                self._devices[device_id] = rec
            rec.connected = True
            rec.last_heartbeat_at = now
            if has_rssi:
                rec.rssi = validated_rssi
            if has_batt:
                rec.battery_pct = validated_batt
            if has_fw:
                rec.firmware_version = validated_fw
            return rec

    def handle_audio_event(self, device_id: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Validate and record microphone/speaker lifecycle telemetry from an authenticated device."""
        now = time.time()
        data = payload or {}
        if not isinstance(data, dict):
            raise TelemetryValidationError("Audio event payload must be a JSON object.")
        event_name = str(data.get("event") or "audio_event").strip().lower()
        if not _AUDIO_EVENT_RE.match(event_name):
            raise TelemetryValidationError("Invalid audio event name.")
        with self._lock:
            rec = self._devices.get(device_id)
            if rec is not None:
                rec.last_audio_event_at = now
        logger.info("Received device audio event stub: device_id=%s event=%s", device_id, event_name)
        return {
            "type": "audio_event_ack",
            "device_id": device_id,
            "event": event_name,
            "accepted": True,
        }

    @staticmethod
    def build_oled_expression_command(expression: str, state: str) -> Dict[str, Any]:
        """Build structured OLED expression update payload for ESP32-S3."""
        return {
            "type": "oled_expression",
            "state": state,
            "expression": expression,
            "timestamp": time.time(),
        }

    @staticmethod
    def build_state_update_command(
        state: str,
        expression: str,
        message: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Build structured system-state update payload for ESP32-S3."""
        payload: Dict[str, Any] = {
            "type": "state_update",
            "state": state,
            "expression": expression,
            "timestamp": time.time(),
        }
        if message:
            payload["message"] = message
        return payload

    @staticmethod
    def build_audio_playback_command(
        action: str = "play_url",
        audio_url: Optional[str] = None,
        sample_rate: int = 22050,
    ) -> Dict[str, Any]:
        """Build structured audio playback command stub for future ESP32-S3 speaker support."""
        return {
            "type": "audio_command",
            "action": action,
            "audio_url": audio_url,
            "sample_rate": sample_rate,
            "timestamp": time.time(),
        }

    async def send_expression_update(
        self,
        expression: str,
        state: str,
        device_id: Optional[str] = None,
    ) -> int:
        """Dispatch OLED expression command to a target device or all connected devices."""
        cmd = self.build_oled_expression_command(expression=expression, state=state)
        with self._lock:
            for did, rec in self._devices.items():
                if device_id is None or did == device_id:
                    rec.last_expression = expression
                    rec.last_state = state

        if device_id is not None:
            ok = await self._connections.send_to_device(device_id, cmd)
            return 1 if ok else 0
        return await self._connections.broadcast_devices(cmd)

    async def send_state_update(
        self,
        state: str,
        expression: str,
        message: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> int:
        """Dispatch system-state update to a target device or all connected devices."""
        cmd = self.build_state_update_command(state=state, expression=expression, message=message)
        with self._lock:
            for did, rec in self._devices.items():
                if device_id is None or did == device_id:
                    rec.last_expression = expression
                    rec.last_state = state

        if device_id is not None:
            ok = await self._connections.send_to_device(device_id, cmd)
            return 1 if ok else 0
        return await self._connections.broadcast_devices(cmd)

    async def send_audio_command(
        self,
        action: str = "play_url",
        audio_url: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> int:
        """Dispatch future audio playback command to connected ESP32-S3 devices."""
        cmd = self.build_audio_playback_command(action=action, audio_url=audio_url)
        if device_id is not None:
            ok = await self._connections.send_to_device(device_id, cmd)
            return 1 if ok else 0
        return await self._connections.broadcast_devices(cmd)

    def get_status(self) -> Dict[str, Any]:
        """Return summary and per-device connection telemetry."""
        with self._lock:
            devices = [
                rec.to_dict(heartbeat_timeout_seconds=self._heartbeat_timeout)
                for rec in self._devices.values()
            ]
        connected_count = sum(1 for d in devices if d["connected"])
        return {
            "connected_count": connected_count,
            "total_known": len(devices),
            "devices": devices,
        }

    def get_sanitized_status(self, allowed_device_id: Optional[str] = None) -> Dict[str, Any]:
        """Return minimal, optionally device-scoped operational telemetry for authorized clients."""
        with self._lock:
            records = [
                rec
                for did, rec in self._devices.items()
                if allowed_device_id is None or did == allowed_device_id
            ]
            devices = [rec.to_sanitized_dict() for rec in records]
        connected_count = sum(1 for d in devices if d["connected"])
        return {
            "connected_count": connected_count,
            "devices": devices,
        }
