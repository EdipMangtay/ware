# WareTwin — Project Brief for AI Coding Agents

Read this file completely before touching the code. It is the single source of truth about what the
project is, what already exists, and what is going to be built. If the code and this brief disagree,
trust the code for *what exists* and this brief for *what is intended*, and report the difference.

---

## 1. What the project is

**Capstone title:** Integrated Optimization of Order Preparation and Conveyor Flow in Multi-Zone Warehouses
**University / course:** Istinye University, Software Engineering, SWE403 Capstone Project 1 (continues in Capstone 2)
**Team:** Tuana Harmankaya (2309111029) and Ali Edip Mangtay (210911044)
**Supervisor:** Assoc. Prof. Bahman Arasteh Abbasabad
**Repository:** github.com/EdipMangtay/ware (app name: WareTwin)

**Problem.** In a multi-zone e-commerce warehouse, the items of one customer order are picked in different
zones by robots, travel on one shared conveyor belt, and wait in a limited consolidation area until every
item of the order has arrived; only then can the order be packed. If item preparation (which task a robot
does next) and conveyor access (which carrier enters the belt next) are planned separately, early items
block scarce consolidation space while the last item is still being picked, and orders finish late.

**Goal.** Plan item-preparation priorities and conveyor-release priorities *together*, under hard physical
constraints, and measure whether this reduces the mean order completion time (packing finish − arrival).

**Research question.** Can jointly planning item preparation and conveyor transfers reduce order completion
time compared with separate planning under the same resources, and when does the extra search cost of the
Grey Wolf Optimizer (GWO) pay off?

- **H1:** Integrated planning beats conveyor-only planning with fixed preparation priorities, especially
  with many multi-zone orders and resource conflicts.
- **H2:** With an equal computational budget, integrated GWO finds better feasible plans than integrated
  local search or an order-oriented rule, at least in some conditions.
- **H3:** Re-planning that keeps the physical state after a disruption limits delay better than a simple
  repair that only shifts invalid reservations to the earliest free time.

All data are **synthetic** (approved by the supervisor). No real company data, no personal data.

---

## 2. Domain vocabulary (used in code and report)

| Term | Meaning in this project |
|---|---|
| Zone (Z1–Z4) | Picking zone with its own racks, robots, buffer and belt entry point |
| Task | Picking one item of an order in one zone (QUEUED → ASSIGNED → PICKED → DONE) |
| Carrier | The item on its way after the robot drops it: READY (zone buffer) → ON_BELT → CONSOLIDATION → PACKING → CONSUMED |
| Zone buffer | Finite waiting places at a zone; "claims" = assigned/picked tasks + READY carriers |
| Whole-order admission | A carrier may enter the belt only if its order is admitted; admission reserves consolidation slots for **all** items of the order at once (prevents deadlock) |
| Safe headway | Minimum distance between carriers on the belt = carrier_length_m + safe_gap_m = 1.2 + 2.0 = 3.2 m |
| Consolidation | Area where items of an order wait until the order is complete |
| Packing | Starts only when all items are in consolidation and a station is free; duration 7 + 1.8·items s |
| Policy | Decision rule that orders candidates (tasks to dispatch, carriers to release). Physics stays in the engine |

**Hard constraints (never become penalties, never bypassed by a policy):** safe headway, buffer capacity,
consolidation capacity, whole-order admission, process precedence (pick → drop → belt → consolidation →
packing), packing only with all items present.

---

## 3. What exists in the code today (commit b2e81c4)

```
simulator/
  engine.py         SimConfig + WarehouseSimulator (≈656 lines) — the physical model
  topology.py       WarehouseTopology: reads shared/layouts/large.json, pick spots, aisle routing, belt geometry
  server.py         FastAPI + WebSocket service, SimRuntime (real-time loop)
  hardware.py       GPU/CPU telemetry for the UI title bar
  test_simulator.py 2 pytest tests (both pass)
electron/           main.cjs (finds a free port from 8765, starts Python service, waits for /api/health,
                    loads the UI served by the Python service), preload.cjs (IPC bridge)
frontend/src/       React 18 + TypeScript + Vite + Zustand + Three.js / React Three Fiber 3D client
shared/layouts/large.json   layout dataset (180 m × 120 m, 247 racks, 24 conveyor segments, 12 stations,
                            16 chargers, 4 docks); an identical copy is in frontend/src/data/large_layout.json
setup.ps1, "Launch WareTwin Desktop.bat", README.md
```

**Engine model (engine.py).**
- Fixed time step `tick_s = 0.2 s`; seeded randomness (`seed = 2026`) → reproducible runs.
- Per tick, in this fixed order: maybe spawn an order → update robots → update conveyor → update packing.
- Order generator: one order every `arrival_interval_s = 14 s` while open orders < 18 (cap is hard-coded);
  number of zones k ∈ {1,2,3,4} with probabilities 0.18 / 0.36 / 0.30 / 0.16; one item per selected zone on a
  random rack of that zone; due time = arrival + 360 s. `add_order(zones, due_after_s)` adds manual orders.
- Robots: 4 per zone, speed 2.6 m/s, pick 4 s, drop 2 s; states IDLE, MOVING_TO_PICK, PICKING, CARRYING,
  DROPPING, CHARGING, FAILED. Charging after 12 jobs for 18 s at a free charger of the zone.
- **Dispatch today = hard-coded FIFO** in `_step_robots` (oldest QUEUED task of the zone → idle robot, only
  if zone claims < `buffer_slots_per_zone = 6`). Robots follow orthogonal paths from
  `topology.build_aisle_waypoints` through the zone corridor.
- **Belt release today = hard-coded FIFO** in `_step_conveyor`: a READY carrier enters at its zone entry
  (`zone_entry_m`: Z4 0, Z2 72, Z1 309, Z3 381 m) only if no carrier is within 3.2 m of that entry and
  `_try_admit_order_consolidation(order_id)` succeeds. Belt speed 2.4 m/s, length 526.0 m.
- Consolidation: 24 slots by default (80 slot positions exist in the layout). Packing: 5 stations.
- Disruptions via `inject(kind, target, duration_s)`: BELT_STOP, ROBOT_FAILURE, PACKING_FAILURE.
- `snapshot()` returns the full state + metrics (completed_orders, open_orders, mean_completion_s,
  throughput_per_hour, on_belt_carriers, rack_count) for the UI.

**Service (server.py).** GET /api/health, GET /api/hardware, GET /api/state, POST /api/commands
(PLAY, PAUSE, STEP, RESET, INJECT, ADD_ORDER), POST /api/config (bounded ConfigUpdate), WS /ws/sim
(pushes a frame when the runtime revision changes; loop every 20 ms, max 4 ticks per loop).

**Reference result to protect (regression anchor).** Current code, seed 2026, arrival interval 14 s,
9000 ticks (1800 s): 95 orders generated (len(sim.orders)), 77 completed, mean completion 342.6 s.

**Known limitations (reported in the Capstone 1 report; fix only when a task asks):** open-order cap 18 is
hard-coded so arrival interval barely changes load; charger zone mapping puts 13 chargers in Z1; robots jump
to chargers instantly; a robot that fails while carrying resumes as MOVING_TO_PICK; no robot–robot
collision avoidance; camera/sensor entities in the layout are unused.

**Important history.** An older research prototype (GWO, local search, B1–B4 policies, experiment runner)
was deliberately deleted on 5 Dec 2026 (commit 152c679). **Do not restore it** and do not copy from it.
The new optimisation layer is to be written cleanly on top of the current engine.

---

## 4. What is going to be built (Tasks 1–5)

Target for the Capstone 1 deadline: at least **50 % of the non-simulation work** done, i.e. a working,
tested decision layer on top of the engine.

| Task | Content |
|---|---|
| 1 | Policy interface (`simulator/policies/`), B1 FIFO as a policy, earliest-expected-finish robot rule, event log, decision log, `/api/policies` |
| 2 | B2 order-oriented rule, `auto_orders` / `initial_orders` / `max_open_orders` config, separate random streams, `sim.clone()`, hand-verified scenario tests |
| 3 | Schedule builder with timed belt reservations and the objective J(X,t) (`simulator/planning/`) |
| 4 | GWO core, B3 (GWO on release priorities only), P1 (integrated GWO, rolling horizon, commitment, fallback) |
| 5 | Headless comparison runner, metrics + statistics, policy selector in the UI, documentation |

**Policies.**
- **B1 FIFO:** tasks and releases in arrival order.
- **B2 order-oriented:** the last missing item of an order first; ties by due time, then arrival.
- **B3 GWO, fixed preparation:** searches only conveyor-release priorities.
- **B4 integrated local search:** *not in this round.*
- **P1 integrated GWO:** searches preparation and release priorities together.
All policies share the robot rule, the packing rule, the physical checks and the same information.

**Objective.** At decision time t, O_t = known orders not yet completed, r_o = arrival time,
Ĉ_o(X) = predicted packing completion under plan X:
J(X,t) = (1/|O_t|) · Σ_{o∈O_t} (Ĉ_o(X) − r_o). Infeasible plans are rejected (never penalised); all
candidates at one instant are scored on the same order set; orders not finished in the horizon get a
common completion rule.

**GWO encoding.** X = (p, q) ∈ [0,1]^(m+n): p = keys of tasks not yet started, q = keys of items not yet
on the belt; argsort ascending gives the two priority sequences (random-key decoding, Komaki & Kayvanfar
2015). Standard GWO update (Mirjalili et al. 2014), a: 2 → 0, population seeded with B1, B2 and the
incumbent plan, stop at iteration or wall-time budget, best feasible plan always kept.

**Experiment rules.** Common random numbers (the order stream depends only on the scenario seed, never on
the policy); report wall-clock decision time separately from simulation-time metrics; open orders at the
end are reported, not hidden.

---

## 5. Working rules for the agent

- Environment: Windows, CMD (not PowerShell), project inside a OneDrive folder. Use the existing Python
  virtual environment created by setup.ps1; install missing dev packages (pytest, httpx) into it.
- Windows Smart App Control blocks Rollup's native binary; the frontend uses
  `overrides.rollup = npm:@rollup/wasm-node` in package.json — keep it.
- Never run git commands (commit, push, branch, reset, checkout). The user commits with GitHub Desktop.
- Never delete or weaken existing features, endpoints, fields or tests; keep the regression anchor green.
- Follow the simulator package's existing import style; both `python -m pytest simulator -q` and the
  desktop start-up must keep working.
- English only for code, comments, docs and commit-ready text. Type hints everywhere.
- After each task: run all tests, show the output, list changed files, update docs/IMPLEMENTATION_STATUS.md.
- If something in a task is ambiguous or contradicts the code, stop and ask instead of guessing.
