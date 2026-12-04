# WareTwin — NVIDIA Omniverse Kit RTX Application (`apps/omniverse/`)

This directory contains the optional, genuine **NVIDIA Omniverse Kit SDK (`109.x`)** application definitions and pure-Python extension (`waretwin.digital_twin`) that render WareTwin's OpenUSD industrial warehouse (`assets/usd/waretwin_warehouse.usda`) using NVIDIA RTX Real-Time 2.0 and RTX Interactive Path Tracing, and stream the viewport over WebRTC to the React Research Lab.

## Requirements

- **OS:** Windows 11 (x86_64) or Ubuntu 22.04 / 24.04 LTS (x86_64). *(Not supported on macOS / Apple Silicon.)*
- **GPU:** NVIDIA RTX GPU with hardware RT Cores (e.g., GeForce RTX 3070 / 4080 / 5070 / 5080, RTX L40S, RTX PRO Blackwell). Non-RT GPUs (A100/H100) are not supported by Omniverse RTX Renderer.
- **NVIDIA Driver:** R580 / R595+ (validated locally on Driver `621.40`, RTX 5070 `sm_120`).
- **Tools:** `git` + `git-lfs` (for `kit-app-template`). Pure-Python extension requires **no MSVC / C++ compiler**.

## Structure

- `apps/waretwin.rtx.streaming.kit` — Headless RTX + WebRTC streaming experience (signaling port `49100`, control API port `8211`).
- `apps/waretwin.rtx.workstation.kit` — Local workstation desktop RTX + WebRTC experience.
- `exts/waretwin.digital_twin/` — Omniverse Kit extension (`UsdWarehouseStageSync`, `OmniverseRtxController`, live WebSocket bridge client, scientific overlays, dynamic DLSS probing, and high-res screenshot server).

## Quick Setup (Windows RTX Workstation)

Due to Windows `MAX_PATH` limits in `kit-app-template`, the setup script clones NVIDIA's official `kit-app-template` into a short directory (`C:\_waretwin_ov` by default) and links WareTwin's `.kit` apps and `exts/waretwin.digital_twin` directly without polluting the Git repository:

```powershell
.\apps\omniverse\setup_kit_app.ps1 -KitDir C:\_waretwin_ov
```

Then start WareTwin's backend + frontend + Omniverse RTX streaming app:

```powershell
.\deployment\rtx\start_rtx_workstation.ps1 -SessionId <active-session-id>
```

## Quick Setup (Linux RTX Workstation / Remote Server)

```bash
bash apps/omniverse/setup_kit_app.sh /opt/waretwin_ov
WARETWIN_SESSION_ID=<active-session-id> bash deployment/rtx/start_rtx_linux.sh
```
