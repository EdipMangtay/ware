"""Versioned wire protocol definitions for the WareTwin Dual Rendering Bridge.

Pure Python standard library module so it can be imported identically inside:
- FastAPI (`apps/api`)
- Omniverse Kit embedded Python (`apps/omniverse`)
- Standalone OpenUSD / test tooling (`.venv-nvidia`, `tests/`)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

BRIDGE_SCHEMA_VERSION = "1.0"

RendererBackend = Literal["browser_webgpu", "browser_webgl", "omniverse_rtx"]

RenderModeId = Literal[
    "browser_performance",
    "browser_balanced",
    "browser_ultra",
    "rtx_realtime",
    "rtx_cinematic",
]

RtxRenderMode = Literal["rt2", "pt"]

RENDER_MODES: tuple[dict[str, Any], ...] = (
    {
        "id": "browser_performance",
        "label": "Browser Performance",
        "backend": "browser",
        "requires_rtx": False,
        "quality_tier": "low",
        "description": "Native Three.js (WebGPU with WebGL 2 fallback), 1x DPR, shadows off, lightweight fixtures.",
    },
    {
        "id": "browser_balanced",
        "label": "Browser Balanced",
        "backend": "browser",
        "requires_rtx": False,
        "quality_tier": "medium",
        "description": "Native Three.js (WebGPU with WebGL 2 fallback), up to 1.25x DPR, 2048 soft shadows, balanced AO/AA.",
    },
    {
        "id": "browser_ultra",
        "label": "Browser Ultra",
        "backend": "browser",
        "requires_rtx": False,
        "quality_tier": "high",
        "description": "Native Three.js (WebGPU with WebGL 2 fallback), up to 1.75x DPR, 4096 soft shadows, full PBR & post-processing.",
    },
    {
        "id": "rtx_realtime",
        "label": "NVIDIA RTX Real-Time",
        "backend": "omniverse_rtx",
        "requires_rtx": True,
        "rtx_mode": "rt2",
        "description": "Omniverse Kit RTX Real-Time 2.0 path-traced GI, reflections, shadows, and dynamically verified DLSS.",
    },
    {
        "id": "rtx_cinematic",
        "label": "NVIDIA RTX Cinematic",
        "backend": "omniverse_rtx",
        "requires_rtx": True,
        "rtx_mode": "pt",
        "description": "Omniverse Kit RTX Interactive Path Tracing reference lighting and reflections.",
    },
)


@dataclass(frozen=True)
class DlssFeatureSupport:
    supported: bool = False
    enabled: bool = False
    reason: str | None = "No active Omniverse RTX runtime connected"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RtxRuntimeTelemetry:
    connected: bool = False
    kit_version: str | None = None
    active_rtx_mode: str | None = None  # "rt2" | "pt" | None
    gpu_model: str | None = None
    driver_version: str | None = None
    vram_total_mb: int | None = None
    vram_used_mb: int | None = None
    rendered_fps: float | None = None
    streamed_fps: float | None = None
    generated_fps: float | None = None
    frame_time_ms: float | None = None
    stage_sync_ms: float | None = None
    stream_resolution: list[int] | None = None
    usd_prim_count: int | None = None
    dlss_super_resolution: dict[str, Any] = field(default_factory=lambda: DlssFeatureSupport().to_dict())
    dlss_ray_reconstruction: dict[str, Any] = field(default_factory=lambda: DlssFeatureSupport().to_dict())
    dlss_frame_generation: dict[str, Any] = field(default_factory=lambda: DlssFeatureSupport().to_dict())
    signaling_url: str | None = None
    control_url: str | None = None
    last_updated_s: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
