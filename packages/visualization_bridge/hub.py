"""Async Visualization Bridge Hub managing Omniverse RTX clients and browser viewport sync.

Strictly decoupled from `packages/warehouse_core`: never mutates simulation state,
never injects fake metrics, and gracefully handles zero RTX clients (browser-only mode).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import time
from typing import Any

from .capabilities import detect_host_capabilities
from .protocol import RtxRenderMode, RtxRuntimeTelemetry


@dataclass
class ConnectedClient:
    client_id: str
    role: str  # "omniverse_rtx" | "browser"
    session_id: str
    queue: asyncio.Queue[dict[str, Any]] = field(default_factory=lambda: asyncio.Queue(maxsize=32))
    connected_at: float = field(default_factory=time.time)


class VisualizationBridgeHub:
    """Coordinates live state snapshots/deltas, RTX telemetry, and camera/selection/overlay sync."""

    def __init__(self) -> None:
        self._clients: dict[str, ConnectedClient] = {}
        self._rtx_telemetry: RtxRuntimeTelemetry = RtxRuntimeTelemetry()
        self._active_rtx_client_id: str | None = None
        self._preferred_rtx_mode: RtxRenderMode = "rt2"
        self._overlay_config: dict[str, bool] = {
            "robot_tasks": True,
            "order_highlights": True,
            "conveyor_reservations": True,
            "safe_distances": False,
            "zone_heatmaps": False,
            "buffer_saturation": True,
            "consolidation_occupancy": True,
            "packing_queues": True,
            "resource_failures": True,
            "backpressure": True,
            "gwo_plan_diff": True,
            "objective_j": True,
        }
        self._camera_state: dict[str, Any] = {
            "mode": "overview",
            "position": [148.0, 128.0, 206.0],
            "target": [90.0, 1.5, 60.0],
            "fov": 40.0,
            "cutaway": True,
            "exposure": 1.05,
        }
        self._selected_entity: dict[str, str] | None = None
        self._lock = asyncio.Lock()

    async def register(self, client_id: str, role: str, session_id: str) -> ConnectedClient:
        async with self._lock:
            client = ConnectedClient(client_id=client_id, role=role, session_id=session_id)
            self._clients[client_id] = client
            if role == "omniverse_rtx":
                self._active_rtx_client_id = client_id
                self._rtx_telemetry.connected = True
                self._rtx_telemetry.last_updated_s = time.time()
            return client

    async def unregister(self, client_id: str) -> None:
        async with self._lock:
            client = self._clients.pop(client_id, None)
            if client and client.role == "omniverse_rtx" and self._active_rtx_client_id == client_id:
                other = next((c.client_id for c in self._clients.values() if c.role == "omniverse_rtx"), None)
                self._active_rtx_client_id = other
                if other is None:
                    self._rtx_telemetry = RtxRuntimeTelemetry(connected=False)

    async def update_rtx_telemetry(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            t = self._rtx_telemetry
            t.connected = True
            for key in (
                "kit_version",
                "active_rtx_mode",
                "gpu_model",
                "driver_version",
                "vram_total_mb",
                "vram_used_mb",
                "rendered_fps",
                "streamed_fps",
                "generated_fps",
                "frame_time_ms",
                "stage_sync_ms",
                "stream_resolution",
                "usd_prim_count",
                "dlss_super_resolution",
                "dlss_ray_reconstruction",
                "dlss_frame_generation",
                "signaling_url",
                "control_url",
            ):
                if key in payload:
                    setattr(t, key, payload[key])
            t.last_updated_s = time.time()
            snap = t.to_dict()
        await self.broadcast_control({"type": "RTX_TELEMETRY", "telemetry": snap}, target_role="browser")
        return snap

    async def handle_control(self, sender_id: str, message: dict[str, Any]) -> dict[str, Any] | None:
        msg_type = str(message.get("type", ""))
        if msg_type == "RTX_TELEMETRY":
            snap = await self.update_rtx_telemetry(message.get("telemetry") or message)
            return {"type": "RTX_TELEMETRY_ACK", "telemetry": snap}
        if msg_type == "SET_CAMERA":
            cam = message.get("camera") or {}
            async with self._lock:
                self._camera_state.update(cam)
                out = {"type": "SET_CAMERA", "camera": dict(self._camera_state)}
            await self.broadcast_control(out, exclude_client=sender_id)
            return out
        if msg_type == "SELECT_ENTITY":
            sel = message.get("selection")
            async with self._lock:
                self._selected_entity = sel
                out = {"type": "SELECT_ENTITY", "selection": sel}
            await self.broadcast_control(out, exclude_client=sender_id)
            return out
        if msg_type == "SET_OVERLAYS":
            patch = message.get("overlays") or {}
            async with self._lock:
                for k, v in patch.items():
                    if k in self._overlay_config:
                        self._overlay_config[k] = bool(v)
                out = {"type": "SET_OVERLAYS", "overlays": dict(self._overlay_config)}
            await self.broadcast_control(out, exclude_client=sender_id)
            return out
        if msg_type == "SET_RENDER_MODE":
            mode = message.get("rtx_mode")
            if mode in ("rt2", "pt"):
                async with self._lock:
                    self._preferred_rtx_mode = mode
                out = {
                    "type": "SET_RENDER_MODE",
                    "rtx_mode": mode,
                    "dlss": message.get("dlss"),
                    "quality": message.get("quality"),
                }
                await self.broadcast_control(out, target_role="omniverse_rtx", exclude_client=sender_id)
                return out
        if msg_type == "CAPTURE_SCREENSHOT":
            out = {
                "type": "CAPTURE_SCREENSHOT",
                "request_id": message.get("request_id"),
                "width": int(message.get("width", 1920)),
                "height": int(message.get("height", 1080)),
            }
            await self.broadcast_control(out, target_role="omniverse_rtx", exclude_client=sender_id)
            return out
        return None

    async def broadcast_control(
        self,
        message: dict[str, Any],
        *,
        target_role: str | None = None,
        exclude_client: str | None = None,
    ) -> None:
        async with self._lock:
            targets = [
                c
                for c in self._clients.values()
                if (target_role is None or c.role == target_role) and c.client_id != exclude_client
            ]
        for client in targets:
            if client.queue.full():
                try:
                    client.queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                client.queue.put_nowait(message)
            except asyncio.QueueFull:
                pass

    def rtx_telemetry(self) -> dict[str, Any]:
        return self._rtx_telemetry.to_dict()

    def capabilities(self, *, probe_remote: bool = True) -> dict[str, Any]:
        return detect_host_capabilities(
            active_rtx_telemetry=self._rtx_telemetry.to_dict() if self._rtx_telemetry.connected else None,
            probe_remote=probe_remote,
        )

    def current_view_state(self) -> dict[str, Any]:
        return {
            "camera": dict(self._camera_state),
            "overlays": dict(self._overlay_config),
            "selection": self._selected_entity,
            "preferred_rtx_mode": self._preferred_rtx_mode,
            "connected_clients": [
                {"client_id": c.client_id, "role": c.role, "session_id": c.session_id}
                for c in self._clients.values()
            ],
        }
