"""In-process OpenUSD live stage synchronization & export service.

Exports the authoritative live Python simulation frame into a genuine,
standards-compliant OpenUSD (.usda) scene referencing the 247-rack layered
warehouse environment.
"""
from __future__ import annotations

from pathlib import Path
import sys
import time
from typing import Any

from visualization_bridge.state_mapper import build_bridge_snapshot

DESKTOP_ROOT = Path(__file__).resolve().parents[1]
BASE_STAGE_PATH = DESKTOP_ROOT / "assets" / "usd" / "waretwin_warehouse.usda"
PROTOTYPES_DIR = DESKTOP_ROOT / "assets" / "usd" / "prototypes"
EXPORTS_DIR = DESKTOP_ROOT / "exports"


def _import_stage_sync():
    ext_root = DESKTOP_ROOT / "omniverse" / "exts" / "waretwin.digital_twin"
    if str(ext_root) not in sys.path:
        sys.path.insert(0, str(ext_root))
    from pxr import Usd  # type: ignore
    from waretwin.digital_twin.usd_stage_sync import UsdWarehouseStageSync  # type: ignore

    return Usd, UsdWarehouseStageSync


def openusd_status() -> dict[str, Any]:
    try:
        from pxr import Usd  # type: ignore

        ver = ".".join(str(x) for x in Usd.GetVersion())
        return {
            "available": True,
            "usd_version": ver,
            "base_stage_exists": BASE_STAGE_PATH.is_file(),
            "base_stage_path": str(BASE_STAGE_PATH),
            "exports_dir": str(EXPORTS_DIR),
        }
    except Exception as exc:
        return {
            "available": False,
            "usd_version": None,
            "base_stage_exists": BASE_STAGE_PATH.is_file(),
            "base_stage_path": str(BASE_STAGE_PATH),
            "exports_dir": str(EXPORTS_DIR),
            "reason": str(exc),
        }


def export_live_openusd_stage(
    session_id: str,
    generation: int,
    revision: int,
    snapshot: dict[str, Any],
    *,
    filename: str | None = None,
) -> dict[str, Any]:
    """Compose the base OpenUSD warehouse with live simulation actors & scientific overlays."""
    t0 = time.perf_counter()
    Usd, UsdWarehouseStageSync = _import_stage_sync()

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = filename or f"waretwin_live_t{int(snapshot.get('time_s', 0)):04d}s_rev{revision}.usda"
    if not safe_name.endswith((".usda", ".usd", ".usdc")):
        safe_name = f"{safe_name}.usda"
    out_path = EXPORTS_DIR / Path(safe_name).name

    # Open base stage in memory, sync authoritative actors + overlays, export clean flattened/layered snapshot
    stage = Usd.Stage.Open(str(BASE_STAGE_PATH))
    sync = UsdWarehouseStageSync(stage, prototypes_dir=PROTOTYPES_DIR)

    frame = {
        "type": "SNAPSHOT",
        "session_id": session_id,
        "generation": generation,
        "revision": revision,
        "paused": True,
        "speed": 1.0,
        "error": None,
        "state": snapshot,
    }
    bridge_frame = build_bridge_snapshot(frame, sequence=1)
    sync.apply_message(bridge_frame)

    # Export composed live stage layer to disk
    stage.Export(str(out_path))
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    prim_count = sum(1 for _ in stage.Traverse())
    instanced_count = sum(1 for p in stage.Traverse() if p.IsInstance())

    return {
        "ok": True,
        "output_path": str(out_path),
        "file_size_kb": round(out_path.stat().st_size / 1024.0, 1),
        "usd_version": ".".join(str(x) for x in Usd.GetVersion()),
        "export_ms": elapsed_ms,
        "prim_count": prim_count,
        "instanced_count": instanced_count,
        "sim_time_s": snapshot.get("time_s"),
        "policy": snapshot.get("policy"),
        "robot_count": len(snapshot.get("robots", [])),
        "carrier_count": len(snapshot.get("carriers", [])),
        "open_orders": snapshot.get("metrics", {}).get("open_orders", 0),
    }
