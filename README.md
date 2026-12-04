# WareTwin — Standalone 3D Multi-Zone Warehouse Simulator (Desktop Studio)

**İstinye Üniversitesi — B.Sc. Software Engineering Capstone Project**  
*"Integrated Optimization of Order Preparation and Conveyor Flow in Multi-Zone Warehouses"*  
Tuana Harmankaya · Ali Edip Mangtay · Supervisor: Assoc. Prof. Bahman Arasteh Abbasabad

Standalone, local-first **Windows Desktop 3D Warehouse Digital Twin** powered by an authoritative pure-Python discrete-event coordination engine (`packages/warehouse_core`) and a dark-theme hardware-GPU-accelerated **Electron + Three.js PBR** desktop viewport.

---

## Quick Start (İndir ve Tek Tıkla Çalıştır)

### Requirements
- **Windows 10 / 11** (64-bit)
- **Python 3.11+** (3.12 recommended; [`uv`](https://docs.astral.sh/uv/) optional for faster install)
- **Node.js 18+**
- **GPU:** Any OpenGL/WebGL 2 GPU (unleashes full 4K shadows, HDR Bloom & 180+ FPS on NVIDIA RTX GPUs)

### Run Immediately After Cloning
```bash
git clone https://github.com/EdipMangtay/ware.git
cd ware
```
Then simply **double-click `Launch WareTwin Desktop.bat`** (or run `.\setup.ps1` in PowerShell).

- **First run:** Automatically creates `.venv`, installs Python & Electron/3D packages, builds the desktop bundle, and launches the app.
- **Next runs:** Launches directly as a native fullscreen desktop window in ~2 seconds and cleanly shuts down the embedded local Python engine when closed.
- Optional: Run `Create Desktop Shortcut.ps1` to place a `WareTwin Desktop Studio` icon on your Desktop.

---

## Core Capabilities

- **Authoritative Scientific Simulation Core (`packages/warehouse_core/`):**
  - 4 architecturally specialized zones (`Z1` Precision Picking, `Z2` Heavy Pallet & Bulk, `Z3` Fast-Mover Flow, `Z4` Multi-SKU & Fragile) managed by local `ZoneAgent`s and a `GlobalCoordinator`.
  - Full-scale `180 × 120 × 14 m` physical warehouse (`large_warehouse_v1`: 247 stocked racks, `523.7 m` shared perimeter conveyor with timed reservations & safe headway, 5 consolidation benches, 5 robotic packing stations, 16 charging stations) + `benchmark_4zone` compatibility profile.
  - All 5 comparative policies: **`B1` FIFO**, **`B2` Order-Oriented Rule**, **`B3` Conveyor-Only GWO**, **`B4` Integrated Local Search**, **`P1` Integrated GWO**, plus **H3 `replanning` vs `simple_repair`**.
  - Live **Equation 1 $J(X, t)$** objective monitor, hard physical invariants (zero item loss, zero safe-headway violation, zero buffer/consolidation overflow, 100% complete-order packing), and live disruption injection (`ROBOT_FAILURE`, `BELT_STOP`, `PACKING_FAILURE`, manual multi-zone orders).
- **Dark-Theme Hardware GPU 3D Digital Twin:**
  - **Heterogeneous Articulated Robot Fleet** (1:1 synced to authoritative Python state with smooth constant-velocity tick-interval interpolation):
    - **Humanoid Bipedal Robots** (articulated walking gait, battery backpack, optical visor, box-carrying arms)
    - **6-DoF Mobile Manipulator Arm AMRs**
    - **Autonomous Counterbalanced Forklift / Reach AMRs**
    - **High-Speed Heavy-Lift Pod AMRs**
  - Interactive 2D tactical radar mini-map, 7 camera modes (Orbit, Top, FPV, 6-DoF WASD Free-Fly, live Robot Follow, Cinematic, Guided Tour + Bookmarks), live `nvidia-smi` RTX GPU & CPU telemetry, and high-resolution PNG capture.
- **Optional OpenUSD & NVIDIA Omniverse Assets (`assets/usd/`, `omniverse/`):**
  - Layered, instanced OpenUSD warehouse stage (`waretwin_warehouse.usda`) and optional Omniverse Kit 109.x streaming extension included for RTX workstations.

---

## Verification Tests

```powershell
.\.venv\Scripts\python.exe -m pytest backend\test_desktop_engine.py -v
npm --prefix frontend run build
```
