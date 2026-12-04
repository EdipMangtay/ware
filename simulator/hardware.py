"""Lightweight real-time workstation GPU (nvidia-smi) & CPU/RAM telemetry."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time
from typing import Any

try:
    import psutil  # type: ignore
except ImportError:
    psutil = None


class HardwareMonitor:
    def __init__(self, cache_ttl_s: float = 1.0) -> None:
        self.cache_ttl_s = cache_ttl_s
        self._last_ts = 0.0
        self._cached: dict[str, Any] | None = None
        if psutil is not None:
            psutil.cpu_percent(interval=None, percpu=True)

    def _query_gpu(self) -> dict[str, Any]:
        exe = shutil.which("nvidia-smi")
        if not exe:
            return {"available": False, "primary": None, "reason": "NVIDIA GPU algılanmadı"}
        fields = "name,driver_version,memory.total,memory.used,utilization.gpu,temperature.gpu,power.draw,clocks.current.graphics"
        try:
            proc = subprocess.run(
                [exe, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return {"available": False, "primary": None, "reason": "nvidia-smi okunamadı"}
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) < 8:
                return {"available": False, "primary": None, "reason": "Eksik GPU verisi"}

            def _f(v: str) -> float | None:
                try:
                    return float(v)
                except ValueError:
                    return None

            return {
                "available": True,
                "primary": {
                    "name": parts[0],
                    "driver_version": parts[1],
                    "vram_total_mb": _f(parts[2]),
                    "vram_used_mb": _f(parts[3]),
                    "gpu_util_pct": _f(parts[4]),
                    "temp_c": _f(parts[5]),
                    "power_draw_w": _f(parts[6]),
                    "clock_mhz": _f(parts[7]),
                },
                "reason": None,
            }
        except Exception as exc:
            return {"available": False, "primary": None, "reason": str(exc)}

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._cached is not None and (now - self._last_ts) < self.cache_ttl_s:
            return self._cached

        cpu_logical = os.cpu_count() or 1
        cpu_physical = cpu_logical
        cpu_pct = None
        ram_used = None
        ram_total = None

        if psutil is not None:
            try:
                cpu_physical = psutil.cpu_count(logical=False) or cpu_logical
                per = psutil.cpu_percent(interval=None, percpu=True)
                cpu_pct = round(sum(per) / max(1, len(per)), 1)
                vm = psutil.virtual_memory()
                ram_used = round(vm.used / (1024**3), 2)
                ram_total = round(vm.total / (1024**3), 2)
            except Exception:
                pass

        self._cached = {
            "host": {
                "os": f"{platform.system()} {platform.release()}",
                "cpu_logical": cpu_logical,
                "cpu_physical": cpu_physical,
                "cpu_util_pct": cpu_pct,
                "ram_used_gb": ram_used,
                "ram_total_gb": ram_total,
            },
            "gpu": self._query_gpu(),
        }
        self._last_ts = now
        return self._cached
