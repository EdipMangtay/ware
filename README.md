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

## Decision Policies and Experiments

WareTwin separates **hard physical warehouse mechanics** (safe belt headway, zone buffer limits, whole-order consolidation admission, process precedence, and complete-order packing) from pluggable **decision policies** (`simulator/policies/`) and look-ahead **GWO planning** (`simulator/planning/`):

| Policy | Description |
|---|---|
| `B1` | **FIFO baseline:** dispatches queued tasks and releases ready carriers in arrival/creation order. |
| `B2` | **Order-oriented heuristic:** prioritizes orders with the fewest remaining items ("last missing item first"), breaking ties by due time and arrival time. |
| `B3` | **Release-only GWO:** keeps FIFO task preparation while optimizing conveyor-release priorities with the Grey Wolf Optimizer over a rolling look-ahead horizon. |
| `P1` | **Integrated GWO:** jointly optimizes both item-preparation (task) priorities and conveyor-release priorities with rolling-horizon re-planning, state commitment, event triggers, and incumbent fallback. |

All policies share the same robot assignment rule (`earliest_finish` by default, or `first_idle`), packing rule, and hard physical constraints.

### Selecting a Policy

- **In the Desktop 3D UI:** Use the **Policy** dropdown in the bottom control dock (`ControlDock`). Switching policies sends `POST /api/config {"policy": "..."}` (populated from `GET /api/policies`). The right-hand inspector shows the active policy and, for `B3`/`P1`, the latest GWO plan summary (`J_best`, acceptance status, and decision wall time).
- **Via REST API:**
  - `GET /api/policies` — list available policies and the active policy.
  - `POST /api/config` with `{"policy": "P1"}` (and optional GWO parameters such as `gwo_population`, `gwo_iterations`, `gwo_time_budget_s`, `gwo_horizon_s`, `replan_interval_s`).
- **In Python:** pass `SimConfig(policy="P1")` to `WarehouseSimulator`.

### Running Headless Policy Comparisons

Run paired common-random-numbers experiments across policies and seeds:

```cmd
.venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 B3 P1 --seeds 5 --duration-s 1800
```

For a fast smoke test (2 seeds, 600 s):

```cmd
.venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 --quick
```

Results are written to a timestamped folder under `results/compare_<YYYYmmdd_HHMMSS>/` (git-ignored) containing:
- `runs.csv` — per-seed × per-policy simulation-time metrics and separate wall-clock decision timings.
- `summary.csv` — per-policy means, 95% confidence intervals, paired differences vs. `B1` with 95% CIs, and Wilcoxon signed-rank p-values (when `scipy` is installed; otherwise `n/a`).
- `config.json` — full experiment parameters and environment metadata.
- `completion_boxplot.png` — order completion time boxplot across policies.

---

## Verification Tests

```powershell
.\.venv\Scripts\python.exe -m pytest simulator -q
npm --prefix frontend run build
```
