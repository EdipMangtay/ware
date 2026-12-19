# Pull Request: WareTwin Decision Layer, Rolling-Horizon GWO Planner, and Policy Comparison Runner

**Branch:** `feature/decision-layer-gwo` → `main`  
**PR Compare URL:** https://github.com/EdipMangtay/ware/pull/new/feature/decision-layer-gwo

---

## Summary of Commits & Tasks

1. **Setup (`ecfb152`) — `docs: project brief and onboarding notes`**  
   Added `docs/PROJECT_BRIEF.md`, `docs/ONBOARDING_NOTES.md`, and `docs/DECISIONS.md`; verified `.venv` (Python 3.12.9), frontend build, and baseline regression anchor (95 orders, 77 completed, 342.6 s mean completion).
2. **Task 1 (`e27c8ac`) — `Task 1: decision policy interface, robot rule, and event/decision logs`**  
   Created `simulator/policies/` (`DecisionPolicy`, `FifoPolicy` / `B1`, `POLICIES` registry, `make_policy`). Wired policy ordering into `WarehouseSimulator`, added the shared `earliest_finish` / `first_idle` robot assignment rule, full lifecycle `event_log`, structured `decision_log`, `snapshot()` extensions, `GET /api/policies`, validated `policy` / `robot_rule` on `POST /api/config`, and `simulator/test_policies.py` (including the B1+`first_idle` regression anchor).
3. **Task 2 (`daf01d9`) — `Task 2: B2 policy, scenario control, cloning, and hand-verified scenarios`**  
   Implemented and registered `B2` (`OrderOrientedPolicy`, "last missing item first"). Added `auto_orders`, `initial_orders`, and `max_open_orders` to `SimConfig` and `ConfigUpdate`; isolated `order_rng` from `planner_rng` for common random numbers; implemented `WarehouseSimulator.clone(record_logs=False)`; added 8 hand-verified physical scenario tests in `simulator/test_scenarios.py`.
4. **Task 3 (`03e6953`) — `Task 3: schedule builder, timed belt reservations, and J(X, t)`**  
   Implemented `SequencePolicy`, `simulator/planning/schedule_builder.py` (`PlanResult`, `est_remaining`, `check_plan_feasibility`, `default_sequences`, `build_schedule`), validation tests (`simulator/test_schedule_builder.py`), and `scripts/bench_builder.py` (~25.4 ms/eval, ~39.4 evals/s).
5. **Task 4 (`628dc30`) — `Task 4: GWO core, B3/P1 rolling-horizon policies, and async server planning`**  
   Implemented standard GWO (Mirjalili et al., 2014) with random-key decoding (Komaki & Kayvanfar, 2015) in `simulator/planning/gwo.py`, plus `PlannedGwoPolicy`, `B3` (release-only GWO), and `P1` (integrated GWO) in `simulator/policies/planned.py` with state commitment, periodic/new-orders/disruption triggers, incumbent fallback, and `"plan"` decision logs. Added non-blocking `asyncio.to_thread` background planning in `SimRuntime` and tests in `simulator/test_gwo.py`.
6. **Task 5 (`777d7be`) — `Task 5: experiment runner, metrics/stats, UI policy selector, and docs`**  
   Added `simulator/experiments/metrics.py` and `simulator/experiments/run_compare.py` (paired CRN runner outputting `runs.csv`, `summary.csv`, `config.json`, `completion_boxplot.png`), `simulator/test_experiments.py`, minimal UI policy dropdown (`ControlDock.tsx`) and active policy / GWO planner display (`InspectorDrawer.tsx`), and updated `README.md` and `docs/IMPLEMENTATION_STATUS.md`.

---

## Implementation Status (`docs/IMPLEMENTATION_STATUS.md`)

| Component | Status | Files | Tests |
|---|---|---|---|
| Policy interface + B1 | Done | `simulator/policies/base.py`, `simulator/policies/fifo.py`, `simulator/policies/registry.py`, `simulator/policies/__init__.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_policies.py`, `simulator/test_simulator.py` |
| Earliest-expected-finish robot rule | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| Event log | Done | `simulator/engine.py` | `simulator/test_policies.py`, `simulator/test_scenarios.py` |
| Decision log | Done | `simulator/engine.py` | `simulator/test_policies.py`, `simulator/test_gwo.py` |
| B2 order-oriented policy | Done | `simulator/policies/order_oriented.py`, `simulator/policies/registry.py`, `simulator/policies/__init__.py` | `simulator/test_scenarios.py` |
| Scenario control + separate RNG streams + cloning | Done | `simulator/engine.py`, `simulator/server.py` | `simulator/test_scenarios.py`, `simulator/test_policies.py` |
| Hand-verified physical scenario tests | Done | `simulator/test_scenarios.py` | `simulator/test_scenarios.py` |
| Schedule builder + timed reservations + J(X, t) | Done (25.4 ms/eval, ~39.4 evals/s @ 600 s B1, 120 s horizon, 0.4 s tick) | `simulator/policies/sequence.py`, `simulator/planning/schedule_builder.py`, `simulator/planning/__init__.py`, `simulator/engine.py`, `scripts/bench_builder.py` | `simulator/test_schedule_builder.py` |
| GWO core (Mirjalili 2014 + random-key decoding) | Done | `simulator/planning/gwo.py`, `simulator/planning/__init__.py` | `simulator/test_gwo.py` |
| B3 (release-only GWO) | Done | `simulator/policies/planned.py`, `simulator/policies/registry.py` | `simulator/test_gwo.py` |
| P1 (integrated GWO) + rolling horizon (commitment, triggers, fallback, async server worker) | Done | `simulator/policies/planned.py`, `simulator/policies/registry.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_gwo.py` |
| Experiment runner (`run_compare.py`) | Done | `simulator/experiments/run_compare.py`, `simulator/experiments/__init__.py` | `simulator/test_experiments.py` |
| Metrics & statistics (`metrics.py`, CI95, paired diff vs B1, boxplot) | Done | `simulator/experiments/metrics.py`, `simulator/experiments/run_compare.py` | `simulator/test_experiments.py` |
| UI policy selector + planner summary | Done | `frontend/src/components/ControlDock.tsx`, `frontend/src/components/InspectorDrawer.tsx`, `frontend/src/state/studioStore.ts`, `frontend/src/services/desktopApi.ts`, `frontend/src/types/simulation.ts` | `npm run build` (`tsc --noEmit && vite build`) |
| B4 integrated local search | Not started | — | — |
| H3 disruption repair variant | Not started | — | — |
| Order-tracking and decision-review screens | Not started | — | — |

---

## Autonomous Decisions Log (`docs/DECISIONS.md`)

| Date | Task | Decision | Reason |
|---|---|---|---|
| 2026-12-19 | Setup | Kept `frontend/package.json` without `overrides.rollup` wasm override. | `npm install && npm run build` succeeded cleanly on this Windows machine with exit code 0 (Smart App Control did not block the native Rollup binary). |
| 2026-12-19 | Setup | Used `cmd /c` for `npm` commands when invoking from the PowerShell shell tool. | Windows PowerShell execution policy blocks `npm.ps1`, whereas `cmd /c` invokes `npm.cmd` cleanly and matches the CMD-compatible instruction. |
| 2026-12-19 | Task 2 | Used `max_open_orders=500` in the common-random-numbers test comparing B1 and B2 over 1800 s, while keeping default `max_open_orders=18`. | With the legacy cap of 18, arrivals pause whenever open orders reach 18, coupling arrival timestamps to policy completion speed; raising `max_open_orders` in the CRN test isolates pure `order_rng` stream identity while default 18 preserves the Task 1 regression anchor. |
| 2026-12-19 | Task 2 | Made new `ConfigUpdate` fields (`auto_orders`, `initial_orders`, `max_open_orders`) optional (preserving active runtime config when omitted) and validated `max_open_orders` in `[1, 500]`. | Keeps existing UI and test payloads that omit these fields fully backward-compatible while enforcing the documented bounds when provided. |
| 2026-12-19 | Task 3 | Updated `WarehouseSimulator.step()` time advance from `round(self.tick * dt, 3)` to `round(self.time_s + dt, 3)`. | When `build_schedule` clones a simulator at `t > 0` and changes `clone.cfg.tick_s` to `lookahead_tick_s = 0.4`, `tick * dt` would jump `time_s` discontinuously; incremental `round(time_s + dt, 3)` preserves exact bit-for-bit regression anchor behaviour at fixed `dt = 0.2` while enabling variable look-ahead step sizes. |
| 2026-12-19 | Task 3 | `default_sequences(sim, "B1")` populates `release_priority` with currently `READY` carriers in creation order (leaving future carriers unlisted so `SequencePolicy` preserves carrier drop order), whereas `"B2"` orders all items not yet on the belt/consolidation/package using B2's key. | Guarantees exact prediction == execution parity with `FifoPolicy` (`B1`) while giving B2 and future GWO seeding full-horizon item ordering. |
| 2026-12-19 | Task 4 | Memoized deterministic `build_schedule` calls within a single `run_gwo` invocation by decoded `(prep_priority, release_priority)` tuple, and omitted `"incumbent"` from `seed_J` when no prior incumbent plan exists. | Deduplicating identical discrete decodings preserves exact GWO semantics while dramatically increasing search throughput within wall-time budgets; omitting `"incumbent"` when absent keeps all `seed_J` values numeric so `min(seed_J.values())` never fails with `None`. |
| 2026-12-19 | Task 4 | Kept headless GWO synchronous/deterministic (`defer_planning=False`) and ran server GWO off-thread via `asyncio.to_thread` on a cloned snapshot (`defer_planning=True` with epoch guard in `SimRuntime`). | Guarantees 100% reproducible tests/experiments while preventing the 20 ms real-time FastAPI/WebSocket loop from stalling during GWO planning. |
| 2026-12-19 | Task 5 | Installed `matplotlib` in `.venv` (and listed it in `simulator/requirements.txt`) while leaving `scipy` optional (`wilcoxon_p_vs_B1` outputs `"n/a"` when `scipy` is absent). | Task 5 requires `completion_boxplot.png` via matplotlib and explicitly specifies `"n/a"` fallback when scipy is not installed. |
| 2026-12-19 | Task 5 | Made physical fields in `ConfigUpdate` optional (`default=None`, preserving active `runtime.cfg` values when omitted). | Allows the UI policy dropdown to send minimal `POST /api/config {"policy": "..."}` payloads without resetting customized warehouse parameters. |
| 2026-12-19 | Task 5 | Pruned completed orders, `DONE` tasks, and `CONSUMED` carriers on the look-ahead clone and skipped visual `sample_belt` updates (`_skip_visuals=True`) inside `build_schedule`. | Keeps look-ahead evaluation cost bounded by open orders `O_t` throughout 1800 s runs with zero change to physics or prediction accuracy. |

---

## Final Verification Output

### Python Test Suite (`pytest`)
```text
$ .\.venv\Scripts\python.exe -m pytest simulator -q
................................                                         [100%]
============================== warnings summary ===============================
.venv\Lib\site-packages\fastapi\testclient.py:1
  C:\Users\tuana\OneDrive\Belgeler\GitHub\ware\.venv\Lib\site-packages\fastapi\testclient.py:1: StarletteDeprecationWarning: Using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead.
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
32 passed, 1 warning in 36.24s
```

### Frontend Type-Check & Production Build
```text
$ cd frontend && npm run build
> waretwin-desktop-studio@2.0.0 build
> tsc --noEmit && vite build

vite v5.4.21 building for production...
transforming...
✓ 2254 modules transformed.
rendering chunks...
computing gzip size...
dist/index.html                          0.81 kB │ gzip:   0.41 kB
dist/assets/index-kwhEY_cK.css          19.92 kB │ gzip:   4.53 kB
dist/assets/vendor-postfx-Cq4gmuwY.js   75.31 kB │ gzip:  18.17 kB
dist/assets/index-DWSsHeVg.js          135.14 kB │ gzip:  30.08 kB
dist/assets/vendor-react-7HqfLGnU.js   141.83 kB │ gzip:  45.45 kB
dist/assets/vendor-r3f-COVZhBKN.js     157.59 kB │ gzip:  50.94 kB
dist/assets/vendor-three-DDKNo8Oe.js   688.97 kB │ gzip: 177.05 kB
✓ built in 12.12s
```

### Headless Policy Comparison (`B1`, `B2`, `B3`, `P1` — 5 seeds, 1800 s)
Result folder (git-ignored): `results/compare_20261219_160945` (`runs.csv`, `summary.csv`, `config.json`, `completion_boxplot.png`)

```text
========================================================================================================
Policy      MeanComp(s)    DiffVsB1(s)     P95(s)   OpenEnd  Thrpt(/h)  LateRate  PlanWall(ms)  Accepted
--------------------------------------------------------------------------------------------------------
B1       358.315±49.691    0.000±0.000    518.716    17.800    138.856     0.510         0.000     0.000
B2       350.495±50.869  -7.819±12.678    761.384    17.600    138.000     0.274         0.000     0.000
B3       345.916±45.117  -12.399±9.149    679.116    17.400    140.572     0.354      1501.745    17.800
P1       342.090±49.861  -16.224±5.414    638.848    17.400    141.858     0.327      1513.620    25.400
========================================================================================================
```

---

## How to Review

1. **Run the full Python test suite:**
   ```cmd
   .venv\Scripts\python.exe -m pytest simulator -q
   ```
2. **Run a quick smoke comparison (2 seeds, 600 s):**
   ```cmd
   .venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 --quick
   ```
3. **Run the full 4-policy paired comparison (5 seeds, 1800 s):**
   ```cmd
   .venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 B3 P1 --seeds 5 --duration-s 1800
   ```
   Inspect `runs.csv`, `summary.csv`, `config.json`, and `completion_boxplot.png` in the printed `results/compare_<timestamp>/` folder.
4. **Build and test the UI policy selector:**
   ```cmd
   cd frontend && npm run build
   ```
   Launch the desktop app via `Launch WareTwin Desktop.bat` (or run `.venv\Scripts\python.exe simulator\server.py` and open `http://127.0.0.1:8765/`). Use the **Policy** dropdown (`B1`, `B2`, `B3`, `P1`) in the bottom control dock (`ControlDock`) to switch policies, and observe the active policy and GWO planner telemetry (`J_best`, acceptance status, decision `wall_ms`) in the right-hand inspector (`InspectorDrawer`).

---

## Not Done Yet (Planned for Next Milestone)

- **B4 integrated local search** baseline policy.
- **H3 disruption repair variant** (simple reservation-shift repair baseline for disruption re-planning comparisons).
- **Order-tracking and decision-review UI screens** (dedicated inspection views for full order timelines and planner decision history).
