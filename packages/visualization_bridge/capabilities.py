"""Genuine hardware, driver, OpenUSD, and NVIDIA Omniverse RTX capability detection.

Strict honesty rules:
- Never assume CUDA hardware supports Omniverse RTX rendering (A100/H100 lack RT Cores).
- Never report macOS / Apple Silicon as RTX or Omniverse Kit compatible.
- Never report an Omniverse RTX stream as available unless a live Kit RTX endpoint
  actually responds to health checks or is actively connected to the bridge hub.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.request

from .protocol import BRIDGE_SCHEMA_VERSION, RENDER_MODES, DlssFeatureSupport

REPO_ROOT = Path(__file__).resolve().parents[2]

# GPUs with hardware RT Cores compatible with Omniverse RTX Renderer.
_RTX_POSITIVE_RE = re.compile(
    r"(\bRTX\b|\bL40S?\b|\bL4\b|\bL20\b|\bA40\b|\bA16\b|\bA10G?\b|\bA6000\b|\bA5500\b|\bA5000\b|\bA4500\b|\bA4000\b|\bA2000\b|\bTITAN RTX\b|\bQUADRO RTX\b)",
    re.IGNORECASE,
)
# Datacenter compute-only or pre-Turing GPUs without hardware RT Cores.
_NON_RT_RE = re.compile(
    r"(\bA100\b|\bH100\b|\bH200\b|\bB100\b|\bB200\b|\bGB200\b|\bV100\b|\bP100\b|\bP40\b|\bK80\b|\bGTX\b|\bMX\d+\b)",
    re.IGNORECASE,
)


def is_rtx_capable_gpu(gpu_name: str | None, compute_cap: str | None = None) -> tuple[bool, str]:
    """Determine whether an NVIDIA GPU has hardware RT Cores required by Omniverse RTX."""
    if not gpu_name:
        return False, "No NVIDIA GPU detected"
    if _NON_RT_RE.search(gpu_name) and not _RTX_POSITIVE_RE.search(gpu_name):
        return (
            False,
            f"{gpu_name} is CUDA-capable compute/raster hardware without hardware RT Cores required for Omniverse RTX Renderer",
        )
    if _RTX_POSITIVE_RE.search(gpu_name):
        if compute_cap:
            try:
                major = int(compute_cap.split(".")[0])
                if major < 7:
                    return False, f"{gpu_name} compute capability {compute_cap} is below Turing (7.5)"
            except ValueError:
                pass
        return True, f"{gpu_name} includes hardware RT Cores compatible with Omniverse RTX Renderer"
    return False, f"{gpu_name} could not be verified as having hardware RT Cores for Omniverse RTX"


def _query_nvidia_smi() -> dict[str, Any]:
    """Probe real GPU metrics via nvidia-smi if present; returns clean absent report otherwise."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return {"available": False, "gpus": [], "reason": "nvidia-smi not found in PATH"}
    try:
        proc = subprocess.run(
            [
                smi,
                "--query-gpu=name,driver_version,memory.total,memory.used,memory.free,compute_cap,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {
                "available": False,
                "gpus": [],
                "reason": (proc.stderr or "nvidia-smi returned no GPU rows").strip()[:200],
            }
        gpus = []
        for raw_line in proc.stdout.strip().splitlines():
            parts = [p.strip() for p in raw_line.split(",")]
            if len(parts) < 7:
                continue
            name, driver, mem_tot, mem_used, mem_free, cc, util = parts[:7]
            rtx_ok, rtx_reason = is_rtx_capable_gpu(name, cc)
            gpus.append(
                {
                    "name": name,
                    "driver_version": driver,
                    "memory_total_mb": _safe_int(mem_tot),
                    "memory_used_mb": _safe_int(mem_used),
                    "memory_free_mb": _safe_int(mem_free),
                    "compute_cap": cc,
                    "utilization_gpu_pct": _safe_int(util),
                    "cuda_capable": True,
                    "rtx_capable": rtx_ok,
                    "rtx_reason": rtx_reason,
                }
            )
        return {"available": bool(gpus), "gpus": gpus, "reason": None if gpus else "No GPUs reported"}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "gpus": [], "reason": f"nvidia-smi probe failed: {exc}"}


def _safe_int(val: str) -> int | None:
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


def _probe_nvcc_version() -> str | None:
    nvcc = shutil.which("nvcc")
    if not nvcc:
        return None
    try:
        proc = subprocess.run([nvcc, "--version"], capture_output=True, text=True, timeout=3.0, check=False)
        m = re.search(r"release\s+([0-9]+\.[0-9]+)", proc.stdout)
        return m.group(1) if m else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _probe_rtx_control_endpoint(control_url: str, timeout_s: float = 0.45) -> dict[str, Any]:
    """Probe the optional local or remote Omniverse Kit RTX control service."""
    health_url = control_url.rstrip("/") + "/health"
    req = urllib.request.Request(health_url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if resp.status != 200:
                return {"reachable": False, "verified_rtx": False, "reason": f"HTTP {resp.status} from {health_url}"}
            payload = json.loads(resp.read().decode("utf-8"))
            verified = payload.get("renderer") == "omniverse_rtx" and bool(payload.get("kit_running"))
            return {
                "reachable": True,
                "verified_rtx": verified,
                "payload": payload,
                "reason": None if verified else payload.get("reason", "Endpoint is not an active Omniverse Kit RTX process"),
            }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "reachable": False,
            "verified_rtx": False,
            "reason": f"Omniverse RTX service not reachable at {health_url} ({type(exc).__name__})",
        }


def detect_host_capabilities(
    *,
    active_rtx_telemetry: dict[str, Any] | None = None,
    probe_remote: bool = True,
) -> dict[str, Any]:
    """Collect real, non-fabricated host hardware, OpenUSD, and Omniverse RTX capabilities."""
    os_name = platform.system()
    machine = platform.machine()
    is_macos = os_name == "Darwin"
    is_apple_silicon = is_macos and machine.lower() in ("arm64", "aarch64")
    supported_kit_os = os_name in ("Windows", "Linux") and machine.lower() in ("amd64", "x86_64")

    if is_macos:
        gpu_report = {
            "available": False,
            "gpus": [],
            "reason": "macOS / Apple Silicon does not support NVIDIA CUDA, RTX Renderer, or Omniverse Kit SDK",
        }
        cuda_toolkit = None
    else:
        gpu_report = _query_nvidia_smi()
        cuda_toolkit = _probe_nvcc_version()

    primary_gpu = gpu_report["gpus"][0] if gpu_report["gpus"] else None
    rtx_hardware_capable = bool(supported_kit_os and primary_gpu and primary_gpu.get("rtx_capable"))

    # Check OpenUSD & Warp availability without importing heavy native libraries in FastAPI hot path.
    pxr_in_process = importlib.util.find_spec("pxr") is not None
    warp_in_process = importlib.util.find_spec("warp") is not None
    nvidia_venv_python = REPO_ROOT / ".venv-nvidia" / ("Scripts/python.exe" if os_name == "Windows" else "bin/python")

    usd_stage_path = REPO_ROOT / "assets" / "usd" / "waretwin_warehouse.usda"
    kit_app_path = REPO_ROOT / "apps" / "omniverse" / "apps" / "waretwin.rtx.streaming.kit"

    control_url = os.environ.get("WARETWIN_OMNIVERSE_CONTROL_URL", "http://127.0.0.1:8211")
    signaling_url = os.environ.get("WARETWIN_OMNIVERSE_SIGNALING_URL", "ws://127.0.0.1:49100")
    signaling_port = int(os.environ.get("WARETWIN_OMNIVERSE_SIGNALING_PORT", "49100"))
    streaming_server = os.environ.get("WARETWIN_OMNIVERSE_STREAM_SERVER", "127.0.0.1")

    live_connected = bool(active_rtx_telemetry and active_rtx_telemetry.get("connected"))
    endpoint_probe: dict[str, Any] = {"reachable": False, "verified_rtx": False, "reason": "Remote probe skipped"}
    if not live_connected and probe_remote:
        endpoint_probe = _probe_rtx_control_endpoint(control_url)

    rtx_stream_available = live_connected or bool(endpoint_probe.get("verified_rtx"))
    remote_payload = endpoint_probe.get("payload") if isinstance(endpoint_probe.get("payload"), dict) else {}

    if live_connected and active_rtx_telemetry:
        dlss = {
            "super_resolution": active_rtx_telemetry.get("dlss_super_resolution", DlssFeatureSupport().to_dict()),
            "ray_reconstruction": active_rtx_telemetry.get("dlss_ray_reconstruction", DlssFeatureSupport().to_dict()),
            "frame_generation": active_rtx_telemetry.get("dlss_frame_generation", DlssFeatureSupport().to_dict()),
        }
        rtx_reason = None
        kit_version = active_rtx_telemetry.get("kit_version")
        active_rtx_mode = active_rtx_telemetry.get("active_rtx_mode")
    elif endpoint_probe.get("verified_rtx"):
        dlss = remote_payload.get(
            "dlss",
            {
                "super_resolution": DlssFeatureSupport(reason="Awaiting Kit capability handshake").to_dict(),
                "ray_reconstruction": DlssFeatureSupport(reason="Awaiting Kit capability handshake").to_dict(),
                "frame_generation": DlssFeatureSupport(reason="Awaiting Kit capability handshake").to_dict(),
            },
        )
        rtx_reason = None
        kit_version = remote_payload.get("kit_version")
        active_rtx_mode = remote_payload.get("active_rtx_mode")
    else:
        unavailable_reason = (
            "macOS / Apple Silicon cannot host local Omniverse Kit RTX (connect a remote Linux/Windows RTX server to stream)"
            if is_apple_silicon
            else endpoint_probe.get("reason")
            or "Omniverse Kit RTX streaming application is not running (browser WebGPU/WebGL renderer active)"
        )
        dlss = {
            "super_resolution": DlssFeatureSupport(supported=False, enabled=False, reason=unavailable_reason).to_dict(),
            "ray_reconstruction": DlssFeatureSupport(supported=False, enabled=False, reason=unavailable_reason).to_dict(),
            "frame_generation": DlssFeatureSupport(supported=False, enabled=False, reason=unavailable_reason).to_dict(),
        }
        rtx_reason = unavailable_reason
        kit_version = None
        active_rtx_mode = None

    modes = []
    for mode in RENDER_MODES:
        entry = dict(mode)
        if mode["requires_rtx"]:
            entry["selectable"] = rtx_stream_available
            entry["unavailable_reason"] = None if rtx_stream_available else rtx_reason
        else:
            entry["selectable"] = True
            entry["unavailable_reason"] = None
        modes.append(entry)

    return {
        "bridge_version": BRIDGE_SCHEMA_VERSION,
        "host": {
            "os": os_name,
            "os_release": platform.release(),
            "architecture": machine,
            "python_version": platform.python_version(),
            "is_apple_silicon": is_apple_silicon,
            "omniverse_kit_os_supported": supported_kit_os,
        },
        "gpu": {
            "nvidia_smi_available": gpu_report["available"],
            "cuda_toolkit_version": cuda_toolkit,
            "gpus": gpu_report["gpus"],
            "primary_gpu": primary_gpu,
            "rtx_hardware_capable": rtx_hardware_capable,
            "reason": gpu_report.get("reason"),
        },
        "openusd": {
            "usd_core_in_api_env": pxr_in_process,
            "nvidia_optional_venv_present": nvidia_venv_python.is_file(),
            "warehouse_stage_present": usd_stage_path.is_file(),
            "warehouse_stage_path": str(usd_stage_path.relative_to(REPO_ROOT)).replace("\\", "/"),
            "kit_app_config_present": kit_app_path.is_file(),
        },
        "warp": {
            "warp_in_api_env": warp_in_process,
            "nvidia_optional_venv_present": nvidia_venv_python.is_file(),
        },
        "rtx_streaming": {
            "available": rtx_stream_available,
            "connected_via_bridge": live_connected,
            "endpoint_reachable": bool(endpoint_probe.get("reachable")),
            "kit_version": kit_version,
            "active_rtx_mode": active_rtx_mode,
            "streaming_server": streaming_server,
            "signaling_port": signaling_port,
            "signaling_url": signaling_url,
            "control_url": control_url,
            "dlss": dlss,
            "telemetry": active_rtx_telemetry if live_connected else (remote_payload.get("telemetry") if remote_payload else None),
            "reason": rtx_reason,
        },
        "render_modes": modes,
    }
