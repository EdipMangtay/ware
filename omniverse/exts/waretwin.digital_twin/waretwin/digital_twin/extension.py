"""NVIDIA Omniverse Kit Extension Entrypoint (`waretwin.digital_twin`).

Loads `assets/usd/waretwin_warehouse.usda`, connects to WareTwin's FastAPI Visualization
Bridge (`WS /api/visualization/sessions/{sid}/bridge?role=omniverse_rtx`), updates the
live OpenUSD stage with authoritative snapshots/deltas, applies render-only interpolation,
publishes genuine RTX/DLSS/VRAM/FPS telemetry, and serves the local RTX control server.
"""
from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any
import urllib.request

from .rtx_controller import HAS_KIT, OmniverseRtxController
from .usd_stage_sync import UsdWarehouseStageSync

log = logging.getLogger("waretwin.omniverse")

try:
    import carb.settings  # type: ignore[import-not-found]
    import omni.ext  # type: ignore[import-not-found]
    import omni.kit.app  # type: ignore[import-not-found]
    import omni.usd  # type: ignore[import-not-found]
except ImportError:
    omni = None
    carb = None


class _BaseExt:
    pass


ExtBase = omni.ext.IExt if HAS_KIT and omni is not None else _BaseExt


class WareTwinDigitalTwinExtension(ExtBase):
    """Genuine NVIDIA Omniverse Kit Python extension for WareTwin RTX Digital Twin."""

    def on_startup(self, ext_id: str) -> None:
        log.info("Starting WareTwin Digital Twin Omniverse extension: %s", ext_id)
        self._running = True
        self._controller = OmniverseRtxController()
        self._sync: UsdWarehouseStageSync | None = None
        self._httpd: ThreadingHTTPServer | None = None
        self._bridge_thread: threading.Thread | None = None
        self._last_tick_time = time.perf_counter()
        self._tick_interval_s = 1.0
        self._update_sub = None

        settings = carb.settings.get_settings() if HAS_KIT and carb else None
        self._api_base = os.environ.get(
            "WARETWIN_API_URL",
            settings.get("/exts/waretwin.digital_twin/apiBaseUrl") if settings else "http://127.0.0.1:8000",
        )
        self._control_host = os.environ.get(
            "WARETWIN_OMNIVERSE_CONTROL_HOST",
            settings.get("/exts/waretwin.digital_twin/controlHost") if settings else "127.0.0.1",
        )
        self._control_port = int(
            os.environ.get(
                "WARETWIN_OMNIVERSE_CONTROL_PORT",
                settings.get("/exts/waretwin.digital_twin/controlPort") if settings else 8211,
            )
        )
        self._signaling_port = int(
            os.environ.get(
                "WARETWIN_OMNIVERSE_SIGNALING_PORT",
                settings.get("/exts/waretwin.digital_twin/signalingPort") if settings else 49100,
            )
        )
        default_stage = str(Path(__file__).resolve().parents[6] / "assets" / "usd" / "waretwin_warehouse.usda")
        self._stage_path = os.environ.get("WARETWIN_USD_STAGE", default_stage)
        self._session_id = os.environ.get("WARETWIN_SESSION_ID", "")

        if HAS_KIT and omni is not None:
            usd_ctx = omni.usd.get_context()
            if Path(self._stage_path).is_file():
                usd_ctx.open_stage(self._stage_path)
            stage = usd_ctx.get_stage()
            if stage is not None:
                self._sync = UsdWarehouseStageSync(stage)
            self._controller.set_rtx_mode(os.environ.get("WARETWIN_RTX_MODE", "rt2"))
            update_stream = omni.kit.app.get_app().get_update_event_stream()
            self._update_sub = update_stream.create_subscription_to_pop(self._on_kit_frame)

        self._start_control_server()
        self._bridge_thread = threading.Thread(target=self._run_bridge_loop, daemon=True)
        self._bridge_thread.start()

    def _on_kit_frame(self, _event: Any) -> None:
        self._controller.record_frame()
        if self._sync is not None and self._tick_interval_s > 0.0:
            elapsed = time.perf_counter() - self._last_tick_time
            alpha = min(1.0, max(0.0, elapsed / self._tick_interval_s))
            self._sync.interpolate_visuals(alpha)

    def _start_control_server(self) -> None:
        ext = self

        class ControlHandler(BaseHTTPRequestHandler):
            def _send_json(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path == "/health":
                    prim_count = len(list(ext._sync.stage.Traverse())) if ext._sync else 0
                    payload = ext._controller.telemetry_payload(
                        stage_sync_ms=ext._sync.last_sync_ms if ext._sync else 0.0,
                        usd_prim_count=prim_count,
                        signaling_url=f"ws://{ext._control_host}:{ext._signaling_port}",
                        control_url=f"http://{ext._control_host}:{ext._control_port}",
                    )
                    self._send_json(200, payload)
                else:
                    self._send_json(404, {"detail": "not found"})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                if self.path == "/mode":
                    res = ext._controller.set_rtx_mode(data.get("rtx_mode", "rt2"), dlss=data.get("dlss"))
                    self._send_json(200, res)
                elif self.path == "/camera" and ext._sync is not None:
                    ext._controller.set_camera_pose(
                        ext._sync.stage,
                        data.get("position", [148, 128, 206]),
                        data.get("target", [90, 1.5, 60]),
                        float(data.get("fov", 40.0)),
                    )
                    if "cutaway" in data:
                        ext._sync.set_cutaway(bool(data["cutaway"]))
                    if "exposure" in data:
                        ext._controller.set_exposure(float(data["exposure"]))
                    self._send_json(200, {"ok": True})
                elif self.path == "/screenshot":
                    try:
                        png_bytes = ext._controller.capture_screenshot(
                            int(data.get("width", 1920)),
                            int(data.get("height", 1080)),
                        )
                        self.send_response(200)
                        self.send_header("Content-Type", "image/png")
                        self.send_header("Content-Length", str(len(png_bytes)))
                        self.end_headers()
                        self.wfile.write(png_bytes)
                    except Exception as exc:
                        self._send_json(503, {"detail": str(exc)})
                else:
                    self._send_json(404, {"detail": "unknown endpoint"})

            def log_message(self, *args: Any) -> None:
                pass

        try:
            self._httpd = ThreadingHTTPServer((self._control_host, self._control_port), ControlHandler)
            threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        except OSError as exc:
            log.warning("Could not bind RTX control server on %s:%s: %s", self._control_host, self._control_port, exc)

    def _run_bridge_loop(self) -> None:
        asyncio.run(self._bridge_async())

    async def _bridge_async(self) -> None:
        try:
            import websockets  # type: ignore[import-not-found]
        except ImportError:
            log.warning("websockets package unavailable in Kit Python; bridge client idle.")
            return

        backoff = 1.0
        while self._running:
            sid = self._session_id
            if not sid:
                await asyncio.sleep(1.0)
                continue
            ws_base = self._api_base.replace("http://", "ws://").replace("https://", "wss://").rstrip("/")
            url = f"{ws_base}/api/visualization/sessions/{sid}/bridge?role=omniverse_rtx&mode=delta"
            try:
                async with websockets.connect(url) as ws:
                    backoff = 1.0
                    last_telem = 0.0
                    async for raw in ws:
                        if not self._running:
                            break
                        msg = json.loads(raw)
                        mtype = msg.get("type")
                        if mtype in ("BRIDGE_SNAPSHOT", "BRIDGE_DELTA") and self._sync is not None:
                            res = self._sync.apply_message(msg)
                            if res.get("reason") == "resync_required":
                                await ws.send(json.dumps({"type": "REQUEST_RESYNC"}))
                            elif res.get("applied"):
                                self._last_tick_time = time.perf_counter()
                                spd = max(0.25, float(msg.get("speed", 1.0)))
                                self._tick_interval_s = float(msg.get("tick_s", 1.0)) / spd
                        elif mtype == "SET_RENDER_MODE":
                            self._controller.set_rtx_mode(msg.get("rtx_mode", "rt2"), dlss=msg.get("dlss"))
                        elif mtype == "SET_CAMERA" and self._sync is not None:
                            cam = msg.get("camera") or {}
                            if "position" in cam and "target" in cam:
                                self._controller.set_camera_pose(
                                    self._sync.stage, cam["position"], cam["target"], float(cam.get("fov", 40.0))
                                )
                            if "cutaway" in cam:
                                self._sync.set_cutaway(bool(cam["cutaway"]))
                            if "exposure" in cam:
                                self._controller.set_exposure(float(cam["exposure"]))
                        elif mtype == "SELECT_ENTITY" and self._sync is not None:
                            self._sync.set_selection(msg.get("selection"))
                        elif mtype == "SET_OVERLAYS" and self._sync is not None:
                            self._sync.set_overlays(msg.get("overlays") or {})

                        now = time.perf_counter()
                        if now - last_telem >= 1.0:
                            last_telem = now
                            prim_count = len(list(self._sync.stage.Traverse())) if self._sync else 0
                            telem = self._controller.telemetry_payload(
                                stage_sync_ms=self._sync.last_sync_ms if self._sync else 0.0,
                                usd_prim_count=prim_count,
                                signaling_url=f"ws://{self._control_host}:{self._signaling_port}",
                                control_url=f"http://{self._control_host}:{self._control_port}",
                            )
                            await ws.send(json.dumps({"type": "RTX_TELEMETRY", "telemetry": telem}))
            except Exception as exc:
                log.debug("Bridge reconnect in %.1fs: %s", backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(8.0, backoff * 2.0)

    def on_shutdown(self) -> None:
        self._running = False
        self._update_sub = None
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd = None
