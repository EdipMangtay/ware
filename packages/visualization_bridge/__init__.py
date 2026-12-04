"""WareTwin Visualization Bridge — Authoritative State-to-Renderer Adapter.

Strictly read-only consumer of `packages/warehouse_core` snapshots (`schema_version = "2.0"`).
Provides:
- Real host/GPU/RTX/OpenUSD/Omniverse capability probing (never fabricates RTX support).
- Canonical scene snapshot & incremental delta mapping for interchangeable renderers
  (Browser Three.js WebGPU/WebGL2 and optional NVIDIA Omniverse Kit RTX / OpenUSD).
- Sequence ordering, generation reset detection, stale-frame rejection, and bidirectional
  camera/selection/overlay/mode messaging without ever altering simulation decisions or RNG.
"""
from .capabilities import detect_host_capabilities, is_rtx_capable_gpu
from .hub import VisualizationBridgeHub
from .protocol import (
    BRIDGE_SCHEMA_VERSION,
    RENDER_MODES,
    RendererBackend,
    RenderModeId,
    RtxRenderMode,
)
from .state_mapper import BridgeSyncTracker, build_bridge_delta, build_bridge_snapshot

__all__ = [
    "BRIDGE_SCHEMA_VERSION",
    "RENDER_MODES",
    "RendererBackend",
    "RenderModeId",
    "RtxRenderMode",
    "BridgeSyncTracker",
    "VisualizationBridgeHub",
    "build_bridge_delta",
    "build_bridge_snapshot",
    "detect_host_capabilities",
    "is_rtx_capable_gpu",
]
