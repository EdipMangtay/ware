"""Real-time Windows/Linux workstation GPU (RTX 5070) & Multi-Core CPU Hardware Monitor.

Measures REAL telemetry directly from `nvidia-smi` and `psutil` — never fabricated.
"""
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
    def __init__(self, cache_ttl_s: float = 0.9) -> None:
        self.cache_ttl_s = cache_ttl_s
        self._last_ts: float = 0.0
        self._cached: dict[str, Any] | None = None
        if psutil is not None:
            # Prime CPU percent counters so subsequent reads are non-blocking
            psutil.cpu_percent(interval=None, percpu=True)

    def _query_nvidia_smi(self) -> dict[str, Any]:
        exe = shutil.which("nvidia-smi")
        if not exe:
            return {"available": False, "gpus": [], "primary": None, "reason": "nvidia-smi not found"}
        fields = (
            "name,driver_version,memory.total,memory.used,memory.free,"
            "utilization.gpu,utilization.memory,temperature.gpu,"
            "power.draw,power.limit,clocks.current.graphics,clocks.max.graphics,"
            "fan.speed,compute_cap,pcie.link.gen.current,pcie.link.width.current"
        )
        try:
            proc = subprocess.run(
                [exe, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2.5,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                return {"available": False, "gpus": [], "primary": None, "reason": proc.stderr.strip() or "nvidia-smi error"}
            gpus: list[dict[str, Any]] = []
            for line in proc.stdout.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 14:
                    continue

                def _f(val: str) -> float | None:
                    try:
                        return float(val)
                    except (ValueError, TypeError):
                        return None

                name = parts[0]
                upper = name.upper()
                rtx_capable = ("RTX" in upper or "L40" in upper or "L4 " in upper) and "GTX" not in upper
                gpus.append(
                    {
                        "name": name,
                        "driver_version": parts[1],
                        "vram_total_mb": _f(parts[2]),
                        "vram_used_mb": _f(parts[3]),
                        "vram_free_mb": _f(parts[4]),
                        "gpu_util_pct": _f(parts[5]),
                        "mem_util_pct": _f(parts[6]),
                        "temp_c": _f(parts[7]),
                        "power_draw_w": _f(parts[8]),
                        "power_limit_w": _f(parts[9]),
                        "clock_mhz": _f(parts[10]),
                        "clock_max_mhz": _f(parts[11]),
                        "fan_pct": _f(parts[12]),
                        "compute_cap": parts[13],
                        "pcie_gen": parts[14] if len(parts) > 14 else None,
                        "pcie_width": parts[15] if len(parts) > 15 else None,
                        "cuda_capable": True,
                        "rtx_capable": rtx_capable,
                    }
                )
            return {
                "available": len(gpus) > 0,
                "gpus": gpus,
                "primary": gpus[0] if gpus else None,
                "reason": None if gpus else "No NVIDIA GPU detected",
            }
        except Exception as exc:
            return {"available": False, "gpus": [], "primary": None, "reason": str(exc)}

    def _query_optional_packages(self) -> dict[str, Any]:
        usd_ver = None
        try:
            from pxr import Usd  # type: ignore

            usd_ver = ".".join(str(x) for x in Usd.GetVersion())
        except Exception:
            usd_ver = None

        warp_ver = None
        warp_cuda = False
        warp_device_name = None
        try:
            import warp as wp  # type: ignore

            warp_ver = getattr(wp, "__version__", "unknown")
            warp_cuda = bool(wp.is_cuda_available())
            if warp_cuda:
                dev = wp.get_cuda_device(0)
                warp_device_name = getattr(dev, "name", "CUDA:0")
        except Exception:
            warp_ver = None

        return {
            "openusd_available": usd_ver is not None,
            "openusd_version": usd_ver,
            "warp_available": warp_ver is not None,
            "warp_version": warp_ver,
            "warp_cuda_available": warp_cuda,
            "warp_cuda_device": warp_device_name,
        }

    def snapshot(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force and self._cached is not None and (now - self._last_ts) < self.cache_ttl_s:
            return self._cached

        gpu = self._query_nvidia_smi()
        cpu_count_logical = os.cpu_count() or 1
        cpu_count_physical = cpu_count_logical
        cpu_util_pct: float | None = None
        per_core_pct: list[float] = []
        ram_total_gb: float | None = None
        ram_used_gb: float | None = None
        ram_pct: float | None = None
        proc_rss_mb: float | None = None

        if psutil is not None:
            try:
                cpu_count_physical = psutil.cpu_count(logical=False) or cpu_count_logical
                per_core_pct = [round(v, 1) for v in psutil.cpu_percent(interval=None, percpu=True)]
                cpu_util_pct = round(sum(per_core_pct) / max(1, len(per_core_pct)), 1)
                vm = psutil.virtual_memory()
                ram_total_gb = round(vm.total / (1024**3), 2)
                ram_used_gb = round(vm.used / (1024**3), 2)
                ram_pct = round(vm.percent, 1)
                proc_rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024**2), 1)
            except Exception:
                pass

        result = {
            "timestamp_s": round(time.time(), 2),
            "host": {
                "os": f"{platform.system()} {platform.release()}",
                "machine": platform.machine(),
                "processor": platform.processor() or "x86_64",
                "python": platform.python_version(),
                "cpu_logical": cpu_count_logical,
                "cpu_physical": cpu_count_physical,
                "cpu_util_pct": cpu_util_pct,
                "per_core_pct": per_core_pct,
                "ram_total_gb": ram_total_gb,
                "ram_used_gb": ram_used_gb,
                "ram_pct": ram_pct,
                "backend_rss_mb": proc_rss_mb,
            },
            "gpu": gpu,
            "accelerators": self._query_optional_packages(),
        }
        self._cached = result
        self._last_ts = now
        return result
