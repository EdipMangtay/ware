# WareTwin — Standalone 3D Multi-Zone Warehouse Desktop Simulator

Pure, standalone, dark-theme **Windows Desktop 3D Warehouse Physical Simulator** built with a clean local Python simulation core (`simulator/`) and a hardware-GPU-accelerated **Electron + Three.js PBR** desktop viewport (`frontend/`).

This repository contains **only the standalone physical warehouse simulator and 3D desktop visualization** — ready to run locally out of the box and designed as a clean foundation for plugging in custom scheduling, coordination, or AI methods later.

---

## Quick Start (İndir ve Çalıştır)

### Requirements
- **Windows 10 / 11** (64-bit)
- **Python 3.11+** (3.12 recommended)
- **Node.js 18+**

### Clone & Run in One Click
```bash
git clone https://github.com/EdipMangtay/ware.git
cd ware
```
Double-click **`Launch WareTwin Desktop.bat`** (or run `.\setup.ps1` in PowerShell).

- **First launch:** Automatically creates `.venv`, installs minimal Python & Electron/3D packages, builds the desktop UI, and opens the native fullscreen desktop window.
- **Subsequent launches:** Opens directly in ~2 seconds and cleanly terminates the local Python engine when closed.
- Optional: Run `Create Desktop Shortcut.ps1` to create a `WareTwin Desktop Studio` shortcut on your Desktop.

---

## Architecture

- **`simulator/`** — Pure Python discrete-time physical simulator (`dt = 0.2s` for smooth real-time motion):
  - `topology.py` — Parses `shared/layouts/large.json` (`180 × 120 × 14 m`, 247 racks, `523.7 m` directed perimeter conveyor, 5 consolidation benches, 5 packing stations, 16 charging stations) and provides rack-free orthogonal aisle routing.
  - `engine.py` — Models 4 warehouse zones (`Z1..Z4`), local buffer limits, safe conveyor headway, whole-order consolidation admission, complete-order packing, battery charging, and live equipment disruptions (`ROBOT_FAILURE`, `BELT_STOP`, `PACKING_FAILURE`, `ADD_ORDER`).
  - `server.py` — Lightweight local `127.0.0.1` FastAPI + WebSocket server.
  - `hardware.py` — Real-time local GPU (`nvidia-smi`) & CPU/RAM monitor.
- **`frontend/`** — Dark-theme Three.js + React Three Fiber 3D warehouse viewport:
  - 4 architecturally distinct zones (`Z1` Steel-Teal, `Z2` Bronze-Terracotta, `Z3` Emerald, `Z4` Royal Indigo) with 247 GPU-instanced stocked pallet racks.
  - 4 articulated robot archetypes (Humanoid Bipedal, 6-DoF Mobile Manipulator Arm, Autonomous Forklift, High-Speed Pod AMR) with smooth constant-velocity interpolation.
  - 2D interactive tactical radar mini-map, 7 camera modes (Orbit, Top, FPV, 6-DoF WASD Free-Fly, live Robot Follow, Cinematic, Guided Tour + Bookmarks), live disruption injection, capacity controls, and PNG screenshot export.
- **`electron/`** — Native frameless Windows desktop shell (`main.cjs`, `preload.cjs`).

---

## Verification Tests

```powershell
.\.venv\Scripts\python.exe -m pytest simulator\test_simulator.py -v
npm --prefix frontend run build
```
