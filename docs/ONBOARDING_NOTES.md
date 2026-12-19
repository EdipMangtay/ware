# WareTwin Onboarding Notes

## 1. Project Goal & Hard Physical Constraints

**Project goal.** WareTwin simulates a multi-zone e-commerce warehouse (4 picking zones `Z1`–`Z4`, 16 robots, a shared perimeter conveyor belt, a finite consolidation area, and 5 packing stations) where customer orders contain items spread across multiple zones. An order can only be packed after every one of its items reaches the consolidation area. Today, picking dispatch and conveyor release are both hard-coded FIFO, which lets early items of incomplete orders occupy scarce consolidation slots while remaining items wait in other zones. The capstone goal is to introduce a clean decision layer on top of the existing physical engine that plans **item-preparation priorities** (which queued pick task a robot starts next) and **conveyor-release priorities** (which ready carrier enters the shared belt next) jointly — comparing rule-based policies (`B1` FIFO, `B2` order-oriented) against Grey Wolf Optimizer policies (`B3` release-only GWO, `P1` integrated GWO) — to reduce mean order completion time (`completed_s - arrival_s`) without ever violating physical constraints.

**Hard physical constraints (enforced unconditionally in the engine; never converted to soft penalties or bypassed by policies):**
1. **Safe belt headway:** Two carriers on the conveyor must maintain at least `carrier_length_m + safe_gap_m = 1.2 + 2.0 = 3.2 m` spacing (`_step_conveyor`, lines 395, 426–427).
2. **Zone buffer capacity:** A zone cannot dispatch a new pick task if its local claims (`READY` carriers + active picking/carrying/dropping robots) have reached `buffer_slots_per_zone` (default 6) (`_step_robots`, lines 345–346).
3. **Whole-order consolidation admission & consolidation capacity:** A carrier may enter the belt only after its order is admitted, which atomically reserves consolidation slots for *all* items of that order at once out of `consolidation_slots` (default 24). This prevents partial-order deadlock in consolidation (`_try_admit_order_consolidation`, lines 378–389; `_step_conveyor`, lines 428–429). Slots are released atomically when the order moves to packing (`_step_packing`, lines 502–503).
4. **Process precedence:** Every item must strictly follow `SHELF` (task `QUEUED` → `ASSIGNED` → `PICKED` → `DONE`) → zone buffer (`READY` carrier) → `ON_BELT` → `CONSOLIDATION` → `PACKING` → `CONSUMED`/`PACKAGE`.
5. **Complete-order packing:** An order can start packing only when 100% of its items are in `CONSOLIDATION` and a non-failed packing station is free, taking `7.0 + 1.8 * len(order.item_ids)` seconds (`_step_packing`, lines 476–496).
6. **Physical disruptions & battery charging:** Belt stops halt belt movement and releases; failed robots/packing stations cannot work until recovery; robots charge after `battery_tasks` (12) jobs when a zone charger is free.

---

## 2. Exact Decision Points in `simulator/engine.py`

### Task Dispatch (Preparation Priority & Robot Assignment)
- **Function:** `WarehouseSimulator._step_robots(self, dt: float)` — **lines 273–356**
- **Decision block:** **lines 336–355**
  - Iterates over zones `("Z1", "Z2", "Z3", "Z4")` (line 337).
  - Selects idle robots in `self.robots` dict insertion order (`idle_robots`, line 338).
  - Selects queued tasks in `self.tasks` dict insertion order — FIFO (`queued`, line 341).
  - Enforces the zone buffer cap via `self._zone_local_claims(zid) >= self.cfg.buffer_slots_per_zone` (lines 345–346; helper `_zone_local_claims` at **lines 241–248**).
  - Pops the first queued task (`queued.pop(0)`, line 347), assigns it to `r`, builds orthogonal aisle waypoints (`self.topo.build_aisle_waypoints`, line 351), sets `r.state = "MOVING_TO_PICK"` (line 352), and moves the order from `"CREATED"` to `"IN_PROGRESS"` (lines 353–355).

### Conveyor Belt Release (Release Priority)
- **Function:** `WarehouseSimulator._step_conveyor(self, dt: float)` — **lines 391–435**
- **Decision block:** **lines 420–434**
  - Collects `READY` carriers in `self.carriers` dict insertion order — FIFO (`ready_carriers`, line 421) and current `ON_BELT` carrier positions (`active_positions`, line 422).
  - For each candidate carrier `c`, looks up `entry_m = self.topo.zone_entry_m[c.zone_id]` (line 424).
  - Checks safe headway around `entry_m` against `headway_m = self.cfg.carrier_length_m + self.cfg.safe_gap_m` (lines 395, 426–427).
  - Checks whole-order consolidation admission via `self._try_admit_order_consolidation(c.order_id)` (lines 428–429; helper at **lines 378–389**).
  - If feasible, sets `c.state = "ON_BELT"`, places it at `entry_m`, updates `active_positions` and item location (lines 430–434).

*(Note: Packing station assignment is in `WarehouseSimulator._step_packing`, lines 476–503, which assigns completely consolidated orders in `self.orders` insertion order to the first idle, non-failed packing station.)*

---

## 3. How the `simulator` Package Is Imported

Although `simulator/__init__.py` exists, the codebase uses **flat module imports** with `simulator/` placed on `sys.path`:

- **Internal imports:**
  - `simulator/engine.py` (line 21): `from topology import ZONE_META, WarehouseTopology`
  - `simulator/server.py` (lines 12–15, 23–25): inserts `SIM_DIR = Path(__file__).resolve().parent` into `sys.path`, then imports `from engine import ...`, `from hardware import ...`, `from topology import ...`.
- **Pytest (`python -m pytest simulator -q`):**
  - `simulator/test_simulator.py` (lines 7–9, 12–14) explicitly prepends `SIM_DIR = Path(__file__).resolve().parent` to `sys.path`, then imports `engine`, `server`, and `topology` as top-level modules.
- **Desktop / Electron start-up (`electron/main.cjs`):**
  - Lines 16–17 and 65–77 spawn `.venv\Scripts\python.exe simulator\server.py` with `cwd` set to the repository root. Running `simulator/server.py` as a script puts `simulator/` on `sys.path[0]`, matching the flat import style.
- **Takeaway for new subpackages (`policies/`, `planning/`):** Keep imports compatible with `simulator/` on `sys.path` (e.g., `from policies import ...` / `from engine import ...`) so both `python -m pytest simulator -q` and `python simulator/server.py` work without dual-module aliasing.

---

## 4. Mismatches Between `docs/PROJECT_BRIEF.md` and the Code (commit `b2e81c4`)

1. **Zone buffer "claims" definition vs. code (`engine.py` lines 241–248):**
   - *Brief (§2):* `"claims" = assigned/picked tasks + READY carriers`.
   - *Code:* `_zone_local_claims` counts `READY` carriers plus robots in states `("MOVING_TO_PICK", "PICKING", "CARRYING", "DROPPING")`. If a robot enters `FAILED` while holding an `ASSIGNED`/`PICKED` task, that task is temporarily excluded from `_zone_local_claims` until the robot recovers.
2. **Conveyor length comments in code vs. actual geometry (`engine.py` lines 8, 397; `topology.py` lines 3, 114, 123):**
   - *Brief (§3):* correctly states `526.0 m`.
   - *Code:* `topology.belt_length_m` computes to `526.0`, but docstrings/comments in `engine.py` and `topology.py` still say `523.7m`.
3. **Consolidation capacity upper bound (`server.py` line 31; `ControlDock.tsx` lines 199–204; `engine.py` lines 162–164):**
   - *Brief (§3):* notes 80 slot positions exist in the layout.
   - *Code:* `ConfigUpdate` and `ControlDock` allow `consolidation_slots` up to `120`, but `WarehouseTopology.consolidation_coords` only generates `80` slots. Configuring `> 80` caps `free_consolidation_slots` at 80 while `snapshot()["consolidation"]["capacity_slots"]` still reports the configured value.
4. **Frontend `overrides.rollup` in `frontend/package.json`:**
   - *Brief (§5):* says `frontend/package.json` uses `overrides.rollup = npm:@rollup/wasm-node`.
   - *Code (commit `b2e81c4`):* `frontend/package.json` has no `overrides` field. In this environment, `npm install && npm run build` succeeded with the default Rollup binary without needing the wasm override.
5. **Initial order seeding and `next_arrival_s` (`engine.py` lines 149, 170–172; `server.py` lines 59, 103, 119):**
   - `WarehouseSimulator.__init__` spawns 3 fixed multi-zone orders immediately at `t = 0.0` (`["Z1","Z2","Z4"]`, `["Z1","Z3"]`, `["Z2","Z3","Z4"]`) and sets `next_arrival_s = 0.4` (first random arrival at `t = 0.4 s`, then every `arrival_interval_s = 14.0 s`).
   - `SimRuntime.__init__` warm-starts with 60 ticks (12 s), whereas `reset()` and the `RESET` command warm-start with 40 ticks (8 s).
6. **Regression anchor & test verification:**
   - Verified with `.venv`: `python -m pytest simulator -q` → `2 passed` (1.81 s).
   - Verified regression anchor (seed 2026, arrival interval 14 s, 9000 ticks / 1800 s): **95** orders generated, **77** completed, **342.6 s** mean completion time — exact match with `PROJECT_BRIEF.md`.
