"""Python ESP32-S3 WebSocket device simulator for ARIS Phase 1.5 verification."""

import asyncio
from dataclasses import dataclass, field
import json
import time
from typing import Any, Dict, List, Optional

import websockets


@dataclass
class SimulatorState:
    """Tracks messages and OLED/state commands received by the simulated ESP32-S3."""

    device_id: str
    connected: bool = False
    received_messages: List[Dict[str, Any]] = field(default_factory=list)
    oled_expressions: List[Dict[str, Any]] = field(default_factory=list)
    state_updates: List[Dict[str, Any]] = field(default_factory=list)
    audio_commands: List[Dict[str, Any]] = field(default_factory=list)
    heartbeat_acks: List[Dict[str, Any]] = field(default_factory=list)
    audio_event_acks: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[Dict[str, Any]] = field(default_factory=list)


class ESP32S3Simulator:
    """Async Python client simulating an ESP32-S3 connecting to /ws/device."""

    def __init__(
        self,
        ws_url: str,
        device_id: str = "esp32-s3-sim-1",
        api_key: Optional[str] = None,
        device_token: Optional[str] = None,
    ) -> None:
        self.ws_url = ws_url
        self.device_id = device_id
        self.api_key = api_key
        self.device_token = device_token
        self.state = SimulatorState(device_id=device_id)
        self._ws = None
        self._recv_task: Optional[asyncio.Task] = None
        self._event_notify = asyncio.Event()

    async def connect(self) -> None:
        url = f"{self.ws_url}?device_id={self.device_id}"
        headers: Dict[str, str] = {}
        if self.api_key:
            headers["X-ARIS-API-Key"] = self.api_key
        if self.device_token:
            headers["X-ARIS-Device-Token"] = self.device_token
        self._ws = await websockets.connect(url, additional_headers=headers or None)
        self.state.connected = True
        self._recv_task = asyncio.create_task(self._receive_loop())

    async def disconnect(self) -> None:
        self.state.connected = False
        if self._recv_task is not None:
            self._recv_task.cancel()
            try:
                await self._recv_task
            except asyncio.CancelledError:
                pass
            self._recv_task = None
        if self._ws is not None:
            await self._ws.close()
            self._ws = None

    async def _receive_loop(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                self.state.received_messages.append(msg)
                mtype = msg.get("type")
                if mtype == "oled_expression":
                    self.state.oled_expressions.append(msg)
                elif mtype == "state_update":
                    self.state.state_updates.append(msg)
                elif mtype == "audio_command":
                    self.state.audio_commands.append(msg)
                elif mtype == "heartbeat_ack":
                    self.state.heartbeat_acks.append(msg)
                elif mtype == "audio_event_ack":
                    self.state.audio_event_acks.append(msg)
                elif mtype == "error":
                    self.state.errors.append(msg)
                self._event_notify.set()
        except websockets.ConnectionClosed:
            self.state.connected = False

    async def send_heartbeat(
        self,
        rssi: int = -56,
        battery_pct: int = 91,
        firmware_version: str = "sim-1.5.0",
    ) -> None:
        assert self._ws is not None
        await self._ws.send(
            json.dumps(
                {
                    "type": "heartbeat",
                    "rssi": rssi,
                    "battery_pct": battery_pct,
                    "firmware_version": firmware_version,
                    "timestamp": time.time(),
                }
            )
        )

    async def send_audio_event(self, event: str = "wake_word_sim") -> None:
        assert self._ws is not None
        await self._ws.send(
            json.dumps(
                {
                    "type": "audio_event",
                    "event": event,
                    "timestamp": time.time(),
                }
            )
        )

    async def send_chat(self, message: str, session_id: Optional[str] = None) -> None:
        assert self._ws is not None
        payload: Dict[str, Any] = {"type": "chat", "message": message}
        if session_id:
            payload["session_id"] = session_id
        await self._ws.send(json.dumps(payload))

    async def wait_for(self, predicate, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate(self.state):
                return True
            self._event_notify.clear()
            remaining = max(0.01, deadline - time.monotonic())
            try:
                await asyncio.wait_for(self._event_notify.wait(), timeout=min(0.25, remaining))
            except asyncio.TimeoutError:
                pass
        return bool(predicate(self.state))


async def _cli_demo(host: str, port: int, device_id: str) -> None:
    sim = ESP32S3Simulator(f"ws://{host}:{port}/ws/device", device_id=device_id)
    await sim.connect()
    await sim.send_heartbeat()
    await sim.wait_for(lambda s: len(s.oled_expressions) >= 1 and len(s.heartbeat_acks) >= 1, timeout=5.0)
    print("OLED commands:", sim.state.oled_expressions)
    print("Heartbeat acks:", sim.state.heartbeat_acks)
    await sim.disconnect()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="ESP32-S3 WebSocket Simulator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--device-id", default="esp32-s3-sim-1")
    args = parser.parse_args()
    asyncio.run(_cli_demo(args.host, args.port, args.device_id))
