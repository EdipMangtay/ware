# Pull Request: WareTwin Decision Layer, Rolling-Horizon GWO Planner, and Paired Policy Comparison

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
7. **Task 6 (`0b35e00`) — `Task 6: reproducible budgets, paired loads, starvation guard, final 30-seed results`**  
   Addressed PR #1 review findings:
   - Added deterministic equal-budget GWO stopping (`SimConfig.gwo_budget_mode="iterations"|"wall"`, `gwo_max_evaluations`, and `gwo_max_orders_in_plan=40`); real-time UI keeps `"wall"`, `run_compare.py` defaults to `"iterations"`.
   - Raised `run_compare.py` default `--max-open-orders` to `500`, added load presets (`--loads calm high extreme`: 25 s / 20 s / 8 s), added per-seed exact order-stream CRN pairing verification (`crn_paired` column + stderr warning on mismatch), and added multiprocessing (`--jobs N`, default `CPU count - 1`) verified bit-for-bit identical to `--jobs 1`.
   - Added shared starvation guard (`SimConfig.starvation_guard_s`, `apply_starvation_guard()` in `policies/base.py`) used uniformly by every policy including `SequencePolicy` inside `build_schedule`, plus registered `B2g` and `P1g` (`300 s` default guard).
   - Ran the full 30-seed × 3-load × 6-policy (540-run) paired comparison with exact Wilcoxon signed-rank p-values and archived summary outputs in `docs/results/final_20261219/`.
8. **Task 7 (branch `feature/h3-repair`) — `Task 7: H3 repair variant, disruption scenarios, recovery metrics and results`**  
   - Implemented `P1r` (`P1RepairGwoPolicy`, registered as `"P1r"`): identical to `P1` except disruptions never trigger GWO; instead runs `repair_plan()` shifting unavailable tasks/carriers behind available ones (preserving relative order), logs `"repair"` decisions, and suspends GWO during active disruption + `replan_interval_s` recovery.
   - Added CRN `SimConfig.disruption_scenario = None | "standard"` (`disruption_rng = Random(seed * 104729 + 7)` injecting `t=600s` 90 s `BELT_STOP`, `t=900s` 2 random robots in 1 zone failed for 120 s, `t=1200s` 1 random packing station failed for 120 s) and `--disruptions` + per-seed disruption pairing verification in `run_compare.py`.
   - Fixed `_zone_local_claims` in `engine.py` to count `FAILED` robots still holding an active `task_id` (preventing buffer-cap overruns on robot recovery) and suppressed future uninjected scenario disruptions on look-ahead clones in `build_schedule`.
   - Added H3 metrics (`affected_mean_completion_s`, `affected_late_rate`, `recovery_time_s`, `accumulated_delay_s`, `plan_changes`, `all_orders_mean_s`) and `p1_vs_p1r.csv`, UI disruption scenario option in `ControlDock.tsx`, 5 tests in `simulator/test_h3.py`, and ran the 30-seed H3 experiment archived in `docs/results/h3_20261219/`.

---

## Final 30-Seed Paired Comparison Results

**Command:**
```cmd
.venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 B3 P1 B2g P1g --loads calm high extreme --seeds 30 --duration-s 1800 --gwo-budget-mode iterations --gwo-iterations 4 --gwo-population 10
```
**Settings:** 30 paired seeds (`2026..2055`), `duration_s = 1800 s`, `warmup_s = 120 s`, `max_open_orders = 500`, `robot_rule = earliest_finish`, `gwo_budget_mode = iterations`, `gwo_iterations = 4`, `gwo_population = 10`, `gwo_max_orders_in_plan = 40`, `replan_interval_s = 30 s`, `jobs = 31` (total wall time `2401.3 s`).  
**CRN verification:** `CRN paired: OK` on **all 30 seeds across all 3 loads** (identical `(arrival_s, zones)` order stream for every policy on every seed).  
**Equal GWO budget verification:** `B3`, `P1`, and `P1g` executed the exact same evaluation count on every load (`2998.4` calm, `3000.0` high, `3800.0` extreme).  
**Archived artifacts:** `docs/results/final_20261219/` (`config.json`, `summary_all.csv`, and per-load `summary.csv`, `runs.csv`, `completion_boxplot.png`).

### Load 1: `calm` (`arrival_interval_s = 25 s`, under-saturated)

| Policy | Mean Comp (s) | Diff vs B1 (s) | Wilcoxon p | P95 (s) | Open @ End | Open Age (s) | Thrpt (/h) | Late Rate | Plan Wall (ms) | Evals |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `B1` | 261.00 ± 4.67 | 0.00 ± 0.00 | n/a | 323.5 | 10.03 | 142.1 | 122.07 | 0.014 | 0.0 | 0 |
| `B2` | 261.60 ± 4.82 | +0.61 ± 0.42 | 0.006082 | 332.7 | 10.07 | 143.4 | 122.00 | 0.025 | 0.0 | 0 |
| `B3` | 260.80 ± 4.62 | -0.20 ± 0.15 | 0.006319 | 324.0 | 10.00 | 141.6 | 122.14 | 0.015 | 640.0 | 2998.4 |
| `P1` | 260.79 ± 4.62 | -0.20 ± 0.15 | 0.003778 | 323.9 | 10.00 | 141.6 | 122.14 | 0.015 | 640.1 | 2998.4 |
| `B2g` | 261.57 ± 4.80 | +0.58 ± 0.40 | 0.006082 | 332.6 | 10.07 | 143.4 | 122.00 | 0.025 | 0.0 | 0 |
| `P1g` | 260.79 ± 4.62 | -0.20 ± 0.15 | 0.003778 | 323.9 | 10.00 | 141.6 | 122.14 | 0.015 | 645.3 | 2998.4 |

### Load 2: `high` (`arrival_interval_s = 20 s`, near-capacity contention)

| Policy | Mean Comp (s) | Diff vs B1 (s) | Wilcoxon p | P95 (s) | Open @ End | Open Age (s) | Thrpt (/h) | Late Rate | Plan Wall (ms) | Evals |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `B1` | 315.68 ± 16.06 | 0.00 ± 0.00 | n/a | 447.6 | 18.33 | 203.4 | 140.72 | 0.284 | 0.0 | 0 |
| `B2` | 304.13 ± 12.71 | -11.55 ± 4.95 | 5e-06 | 524.9 | 18.37 | 233.6 | 140.64 | 0.157 | 0.0 | 0 |
| `B3` | 307.36 ± 14.33 | -8.33 ± 2.80 | <1e-06 | 479.1 | 17.90 | 212.4 | 141.64 | 0.201 | 1824.4 | 3000.0 |
| `P1` | 304.52 ± 12.57 | -11.17 ± 4.43 | <1e-06 | 471.4 | 17.57 | 213.2 | 142.36 | 0.191 | 1823.2 | 3000.0 |
| `B2g` | 309.81 ± 13.84 | -5.88 ± 3.69 | 0.000555 | 502.8 | 18.20 | 214.5 | 141.00 | 0.203 | 0.0 | 0 |
| `P1g` | 308.13 ± 13.53 | -7.56 ± 3.40 | 6e-06 | 473.1 | 17.63 | 205.9 | 142.22 | 0.224 | 1873.8 | 3000.0 |

### Load 3: `extreme` (`arrival_interval_s = 8 s`, deliberate ~3× overload)

| Policy | Mean Comp (s) | Diff vs B1 (s) | Wilcoxon p | P95 (s) | Open @ End | Open Age (s) | Thrpt (/h) | Late Rate | Plan Wall (ms) | Evals |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `B1` | 799.68 ± 16.79 | 0.00 ± 0.00 | n/a | 1170.3 | 150.37 | 605.9 | 127.79 | 0.966 | 0.0 | 0 |
| `B2` | 376.37 ± 10.35 | -423.31 ± 17.71 | <1e-06 | 646.9 | 125.23 | 688.2 | 181.64 | 0.466 | 0.0 | 0 |
| `B3` | 778.82 ± 17.97 | -20.86 ± 4.50 | <1e-06 | 1154.2 | 149.87 | 605.6 | 128.86 | 0.954 | 7331.1 | 3800.0 |
| `P1` | 630.16 ± 14.03 | -169.52 ± 12.30 | <1e-06 | 1077.9 | 140.87 | 596.6 | 148.14 | 0.835 | 7337.2 | 3800.0 |
| `B2g` | 762.87 ± 21.15 | -36.81 ± 10.80 | 1e-06 | 1204.6 | 154.83 | 623.7 | 118.21 | 0.801 | 0.0 | 0 |
| `P1g` | 767.03 ± 20.18 | -32.65 ± 9.07 | <1e-06 | 1173.3 | 152.83 | 615.7 | 122.50 | 0.845 | 9050.0 | 3800.0 |

### Honest Interpretation & Limitations

- **Where H1 holds (integrated `P1` vs. release-only `B3` and `B1`):** Under equal evaluation budgets, `P1` outperforms `B3` and `B1` on both `high` (`304.5 s` vs `307.4 s` / `315.7 s`, higher throughput `142.36 /h`, fewer open orders `17.57`) and `extreme` (`630.2 s` vs `778.8 s` / `799.7 s`, `+19.3 /h` throughput over `B3`, and *lower* open-order mean age `596.6 s` than `B1`'s `605.9 s`).
- **Where `P1` is NOT better than `B1` or `B2` (honest caveats):**
  1. **Calm load (`25 s`):** `P1`'s `-0.20 s` gain over `B1` (`< 0.1%`), though statistically detectable across 30 seeds, is practically negligible and does **not** justify `~640 ms` planning wall time per replan. Simple `B1` is the practical choice under low load (`B2` is slightly worse by `+0.61 s`).
  2. **High load (`20 s`) mean completion vs. `B2`:** `P1` (`304.5 s`) does **not** beat zero-cost `B2` (`304.1 s`) on mean completion time or late rate (`0.191` vs `0.157`). Where `P1` improves over `B2` is tail & backlog balance: `P1` lowers P95 (`471.4 s` vs `524.9 s`), reduces open-order mean age (`213.2 s` vs `233.6 s`), and raises throughput (`142.36 /h` vs `140.64 /h`), at the cost of `~1.82 s` planning wall time per replan.
  3. **Extreme overload (`8 s`) vs. `B2`:** `B2` (`376.4 s` mean, `181.6 /h` throughput, `125.2` open orders) **strongly outperforms `P1`** (`630.2 s`, `148.1 /h`, `140.9` open orders) on completed-order metrics at zero search cost. Two structural factors explain this: (a) `P1` is restricted to `gwo_max_orders_in_plan = 40` oldest orders and `4` iterations, so it cannot prioritize quick 1-item orders arriving beyond position 40, and (b) `B2` performs aggressive SRPT-like cherry-picking across the entire backlog — which boosts throughput while starving remaining open orders (`open_at_end_mean_age_s = 688.2 s`, `+82.2 s` older than `B1`, whereas `P1` keeps open-order age at `596.6 s`, `-9.3 s` younger than `B1`).
  4. **Starvation guard (`300 s`):** Under `high` load, `B2g` trims `B2`'s P95 (`524.9 s → 502.8 s`) and open-order age (`233.6 s → 214.5 s`) at a `+5.7 s` mean cost, and `P1g` brings open-order age down to `B1` levels (`205.9 s` vs `203.4 s`, `p = 0.28`). Under `extreme` overload, however, average queue delay exceeds `300 s`, so a fixed `300 s` guard triggers on almost every old order and reverts both `B2g` (`762.9 s`) and `P1g` (`767.0 s`) back toward FIFO head-of-line blocking (even lowering throughput below `B1`). A load-adaptive or due-date-relative guard is better suited for sustained overload.

---

## H3 Results: State-Preserving Re-Planning (`P1`) vs. Simple Repair (`P1r`) Under Disruptions

**Hypothesis H3:** *"Re-planning that preserves the physical state after a disruption limits delay accumulation better than a simple repair that only shifts invalid reservations to the earliest available time."*

**Command:**
```cmd
.venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 P1 P1r --loads high --disruptions standard --seeds 30 --duration-s 1800 --gwo-budget-mode iterations --gwo-iterations 4 --gwo-population 10
```
**Settings:** 30 paired seeds (`2026..2055`), `high` load (`arrival_interval_s = 20 s`), `disruption_scenario = standard` (`t=600 s` 90 s belt stop; `t=900 s` 2 random robots in 1 random zone failed for 120 s; `t=1200 s` 1 random packing station failed for 120 s), `duration_s = 1800 s`, `warmup_s = 120 s`, `max_open_orders = 500`, `gwo_budget_mode = iterations`, `gwo_iterations = 4`, `gwo_population = 10` (total wall `295.4 s`, `jobs = 31`).  
**Pairing verification:** `CRN paired: OK | Disruptions paired: OK` across all 30 seeds (`P1r` executed exactly `6` repairs per seed: start & end of all 3 disruption episodes).  
**Archived artifacts:** `docs/results/h3_20261219/` (`config.json`, `summary_all.csv`, `high/summary.csv`, `high/p1_vs_p1r.csv`, `high/runs.csv`, `high/completion_boxplot.png`).

### All Policies on `high` Load with Standard Disruptions (30 seeds)

| Policy | Mean Comp (s) | All-Orders Mean (s) | Affected Mean (s) | Affected Late | Accum. Delay (s) | Recovery (s) | P95 (s) | Open @ End (Age s) | Thrpt (/h) | Evals / Repairs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `B1` | 374.04 ± 19.80 | 338.61 ± 16.08 | 396.75 ± 26.22 | 0.600 | 3157.0 ± 743.1 | 56.95 ± 10.30 | 539.3 | 21.40 (235.3) | 134.14 | 0 / 0 |
| `B2` | 340.77 ± 12.34 | 331.78 ± 14.40 | 335.17 ± 11.76 | 0.303 | 3222.5 ± 571.6 | 48.73 ± 5.85 | 619.8 | 21.07 (296.8) | 134.86 | 0 / 0 |
| `P1` | 350.21 ± 15.16 | **327.50 ± 13.46** | 353.97 ± 17.40 | 0.386 | **2858.1 ± 531.7** | **48.57 ± 5.98** | 574.5 | **19.93** (253.2) | **137.29** | 3050 / 0 |
| `P1r` | 355.28 ± 16.15 | 330.49 ± 14.10 | 362.86 ± 18.81 | 0.449 | 2902.7 ± 565.8 | 55.31 ± 9.10 | 568.9 | 20.13 (250.3) | 136.86 | 2350 / 6 |

### Paired H3 Difference (`P1 - P1r`, 30 seeds)

| Metric | `P1` | `P1r` | Paired Diff (`P1 - P1r`) | 95% CI | Wilcoxon p |
|---|---:|---:|---:|---:|---:|
| `affected_mean_completion_s` | 353.968 ± 17.400 | 362.857 ± 18.810 | **-8.889 ± 6.228** | `[-15.117, -2.662]` | **0.002766** |
| `accumulated_delay_s` | 2858.067 ± 531.697 | 2902.733 ± 565.770 | -44.667 ± 93.366 | `[-138.033, +48.700]` | 0.612006 |
| `recovery_time_s` | 48.573 ± 5.984 | 55.307 ± 9.095 | -6.733 ± 6.914 | `[-13.648, +0.181]` | **0.041327** |
| `mean_completion_s` | 350.207 ± 15.157 | 355.275 ± 16.153 | **-5.068 ± 4.000** | `[-9.069, -1.068]` | **0.006195** |
| `all_orders_mean_s` | 327.503 ± 13.459 | 330.488 ± 14.104 | **-2.984 ± 1.559** | `[-4.543, -1.426]` | **0.000380** |
| `affected_late_rate` | 0.386 ± 0.069 | 0.449 ± 0.072 | **-0.064 ± 0.028** | `[-0.091, -0.036]` | **0.000176** |
| `plan_changes` | 933.500 ± 265.231 | 720.800 ± 200.141 | +212.700 ± 76.874 | `[+135.826, +289.574]` | 0.000002 |

### Honest Assessment of H3: **Partly Supported**

- **Supported:** State-preserving re-planning (`P1`) yields statistically significant improvements over simple repair (`P1r`) on `affected_mean_completion_s` (`-8.89 ± 6.23 s`, `p = 0.0028`), `affected_late_rate` (`-6.4 pp`, `p = 0.00018`), overall `mean_completion_s` (`-5.07 ± 4.00 s`, `p = 0.0062`), `all_orders_mean_s` (`-2.98 ± 1.56 s`, `p = 0.00038`), and `recovery_time_s` under the Wilcoxon signed-rank test (`-6.73 s`, `p = 0.041`, though its 95% t-CI narrowly crosses zero at `+0.18 s`). Moreover, `P1` achieves the best `all_orders_mean_s` (`327.50 s`), lowest `accumulated_delay_s` (`2858.1 s`), lowest `open_at_end` (`19.93`), and highest throughput (`137.29 /h`) of all four policies — beating `B2` once starving open orders are accounted for (`B2` leaves open orders at `296.8 s` mean age vs `253.2 s` for `P1`, inflating `B2`'s `accumulated_delay_s` to `3222.5 s`).
- **Not supported / caveats:** On `accumulated_delay_s` specifically, the paired difference `P1 - P1r = -44.7 ± 93.4 s` is **not statistically significant** (`p = 0.612`, CI spans 0) due to high seed-to-seed variance in extreme late tails. In addition, `P1` pays for its improvement with higher schedule churn (`+212.7` plan changes) and `+700` additional GWO evaluations per run (`3050` vs `2350`), and `B2` remains faster on completed-order mean (`340.77 s`) and `affected_mean_completion_s` (`335.17 s`) at zero search cost.

---

### Preliminary, Not Paired (Task 5 Capped 5-Seed Run — Kept for Reference Only)

> **Note:** This earlier 5-seed run (`results/compare_20261219_160945`) used the legacy `max_open_orders = 18` cap and wall-time GWO stopping (`1.5 s`), so order arrivals were throttled differently across policies (not strictly CRN-paired) and GWO evaluation counts varied with CPU speed. Do not use it for hypothesis testing; use the 30-seed paired tables above.

```text
Policy      MeanComp(s)    DiffVsB1(s)     P95(s)   OpenEnd  Thrpt(/h)  LateRate  PlanWall(ms)  Accepted
B1       358.315±49.691    0.000±0.000    518.716    17.800    138.856     0.510         0.000     0.000
B2       350.495±50.869  -7.819±12.678    761.384    17.600    138.000     0.274         0.000     0.000
B3       345.916±45.117  -12.399±9.149    679.116    17.400    140.572     0.354      1501.745    17.800
P1       342.090±49.861  -16.224±5.414    638.848    17.400    141.858     0.327      1513.620    25.400
```

---

## Implementation Status (`docs/IMPLEMENTATION_STATUS.md`)

| Component | Status | Files | Tests |
|---|---|---|---|
| Policy interface + B1 | Done | `simulator/policies/base.py`, `simulator/policies/fifo.py`, `simulator/policies/registry.py`, `simulator/policies/__init__.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_policies.py`, `simulator/test_simulator.py` |
| Earliest-expected-finish robot rule | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| Event log | Done | `simulator/engine.py` | `simulator/test_policies.py`, `simulator/test_scenarios.py` |
| Decision log | Done | `simulator/engine.py` | `simulator/test_policies.py`, `simulator/test_gwo.py` |
| B2 order-oriented policy + `B2g` starvation-guarded variant | Done | `simulator/policies/order_oriented.py`, `simulator/policies/base.py`, `simulator/policies/registry.py`, `simulator/policies/__init__.py` | `simulator/test_scenarios.py`, `simulator/test_experiments.py` |
| Scenario control + separate RNG streams + cloning | Done | `simulator/engine.py`, `simulator/server.py` | `simulator/test_scenarios.py`, `simulator/test_policies.py` |
| Hand-verified physical scenario tests | Done | `simulator/test_scenarios.py` | `simulator/test_scenarios.py` |
| Schedule builder + timed reservations + J(X, t) | Done (25.4 ms/eval, ~39.4 evals/s @ 600 s B1, 120 s horizon, 0.4 s tick) | `simulator/policies/sequence.py`, `simulator/planning/schedule_builder.py`, `simulator/planning/__init__.py`, `simulator/engine.py`, `scripts/bench_builder.py` | `simulator/test_schedule_builder.py` |
| GWO core (Mirjalili 2014 + random-key decoding + reproducible iteration/eval budgets + `gwo_max_orders_in_plan`) | Done | `simulator/planning/gwo.py`, `simulator/planning/__init__.py` | `simulator/test_gwo.py`, `simulator/test_experiments.py` |
| B3 (release-only GWO) | Done | `simulator/policies/planned.py`, `simulator/policies/registry.py` | `simulator/test_gwo.py` |
| P1 / `P1g` (integrated GWO + 300 s starvation guard) + rolling horizon (commitment, triggers, fallback, async server worker) | Done | `simulator/policies/planned.py`, `simulator/policies/base.py`, `simulator/policies/registry.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_gwo.py`, `simulator/test_experiments.py` |
| Shared starvation guard (`SimConfig.starvation_guard_s`, `apply_starvation_guard`) | Done | `simulator/policies/base.py`, `simulator/policies/*.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_experiments.py` |
| Experiment runner (`run_compare.py`: load presets, CRN verification, multiprocessing `--jobs`) | Done | `simulator/experiments/run_compare.py`, `simulator/experiments/__init__.py` | `simulator/test_experiments.py` |
| Metrics & statistics (`metrics.py`, CI95, paired diff vs B1, Wilcoxon p, boxplots, `summary_all.csv`) | Done | `simulator/experiments/metrics.py`, `simulator/experiments/run_compare.py` | `simulator/test_experiments.py` |
| UI policy selector + planner summary | Done | `frontend/src/components/ControlDock.tsx`, `frontend/src/components/InspectorDrawer.tsx`, `frontend/src/state/studioStore.ts`, `frontend/src/services/desktopApi.ts`, `frontend/src/types/simulation.ts` | `npm run build` (`tsc --noEmit && vite build`) |
| B4 integrated local search | Not started | — | — |
| H3 disruption repair variant (`P1r`) | Done | `simulator/policies/planned.py`, `simulator/policies/registry.py`, `simulator/engine.py` | `simulator/test_h3.py`, `simulator/test_gwo.py` |
| CRN disruption scenarios (`disruption_scenario="standard"`, `--disruptions`) | Done | `simulator/engine.py`, `simulator/server.py`, `simulator/experiments/run_compare.py`, `frontend/src/components/ControlDock.tsx` | `simulator/test_h3.py` |
| H3 disruption recovery & delay metrics (`affected_*`, `recovery_time_s`, `accumulated_delay_s`, `plan_changes`, `p1_vs_p1r.csv`) | Done | `simulator/experiments/metrics.py`, `simulator/experiments/run_compare.py` | `simulator/test_h3.py` |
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
| 2026-12-19 | Task 6 | Added `SimConfig.gwo_max_orders_in_plan = 40` so GWO builds random-key vectors only over the oldest 40 open orders (appending newer open orders in FIFO order), while `build_schedule` still evaluates `J(X, t)` over all open orders `O_t`. | Keeps extreme-load (arrival interval 8 s) GWO search tractable and well-conditioned while scoring all candidates at instant `t` on the exact same open-order set `O_t`. |
| 2026-12-19 | Task 6 | Implemented `apply_starvation_guard()` in `policies/base.py` using `age >= starvation_guard_s` (oldest order first) and propagated `B2g`/`P1g` default `300.0 s` guard onto `SimConfig.starvation_guard_s` inside `WarehouseSimulator.__init__`. | Guarantees identical guard behaviour across live execution, `clone()`, and `SequencePolicy` inside `build_schedule`, preserving exact prediction == execution parity. |
| 2026-12-19 | Task 6 | Installed `scipy` in `.venv` for exact Wilcoxon signed-rank p-values in the 30-seed comparison while keeping `run_compare.py`'s graceful `"n/a"` fallback when `scipy` is absent, and updated `test_gwo.py` policy-set assertion to expect all 6 registered policies (`B1`, `B2`, `B2g`, `B3`, `P1`, `P1g`). | Produces real statistical significance p-values in the 30-seed final report without breaking environments without `scipy`, and keeps the registry test strict rather than weakening it. |
| 2026-12-19 | Task 6 | Anchored `results/` and `exports/` in `.gitignore` to `/results/` and `/exports/`. | Unanchored `results/` was also ignoring `docs/results/final_20261219/`; anchoring keeps root `results/` ignored while allowing archived final comparison summaries under `docs/results/` to be committed cleanly. |
| 2026-12-19 | Task 7 | Suppressed future uninjected scenario disruptions on look-ahead clones inside `build_schedule` (`clone._next_disruption_idx = len(clone.disruption_schedule)`) while preserving all already-active disruption states (`belt_stopped_until_s`, `failed_until_s`). | Prevents look-ahead GWO from peeking into future disruptions before they occur, matching real-time online planning causality (same principle as `auto_orders=False` on look-ahead clones). |
| 2026-12-19 | Task 7 | For `accumulated_delay_s` on affected orders still open at `sim.time_s`, substituted effective completion time `arrival_s + age = sim.time_s`, contributing `max(0, sim.time_s - due_s)` (parallel to `all_orders_mean_s` using `sim.time_s - arrival_s`), and grouped simultaneous same-kind injections (e.g. 2 robots failing at `t = 900 s`) into one disruption episode for `recovery_time_s`. | Avoids penalizing non-late open orders arriving near horizon end as "delayed" while keeping tardiness accumulation continuous and preventing double-counting simultaneous robot failures in recovery-time averages. |
| 2026-12-19 | Task 7 | Updated `test_gwo.py` exact policy-set assertion to include `P1r` (`7` policies total) and added `disruption_scenario` (`none`/`standard`) to `ControlDock`'s existing 2-column config popover without restructuring the UI. | Keeps registry test strict and exposes the H3 disruption scenario cleanly in the UI. |
| 2026-12-19 | Task 7 | Included `FAILED` robots that still hold an assigned/picked `task_id` in `WarehouseSimulator._zone_local_claims()` (and added a graceful infeasible fallback in `run_gwo` instead of `assert best_plan is not None`). | Previously, failing active robots dropped `_zone_local_claims` below the buffer cap so extra tasks were dispatched, causing claims to exceed `buffer_slots_per_zone` upon recovery (`7 > 6` on seed 2026 at `t=1020 s`); counting failed robots with active tasks matches `PROJECT_BRIEF.md` §2 (`claims = assigned/picked tasks + READY carriers`) and keeps all disruption-free regression runs bit-for-bit identical. |

---

## Final Verification Output

### Python Test Suite (`pytest`)
```text
$ .\.venv\Scripts\python.exe -m pytest simulator -q
.........................................                                [100%]
41 passed, 1 warning
```

### Frontend Type-Check & Production Build
```text
$ cd frontend && npm run build
> waretwin-desktop-studio@2.0.0 build
> tsc --noEmit && vite build
✓ 2254 modules transformed.
✓ built in ~9s
```

---

## How to Review

1. **Run the full Python test suite:**
   ```cmd
   .venv\Scripts\python.exe -m pytest simulator -q
   ```
2. **Run a quick paired multi-load smoke test (2 seeds, 600 s):**
   ```cmd
   .venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 B2g --loads calm high --quick
   ```
3. **Reproduce the 30-seed paired comparison:**
   ```cmd
   .venv\Scripts\python.exe simulator\experiments\run_compare.py --policies B1 B2 B3 P1 B2g P1g --loads calm high extreme --seeds 30 --duration-s 1800 --gwo-budget-mode iterations --gwo-iterations 4 --gwo-population 10
   ```
   Archived final outputs are committed in `docs/results/final_20261219/`.
4. **Build and test the UI policy selector:**
   ```cmd
   cd frontend && npm run build
   ```
   Launch via `Launch WareTwin Desktop.bat` (or `.venv\Scripts\python.exe simulator\server.py` at `http://127.0.0.1:8765/`). Use the **Policy** dropdown (`B1`, `B2`, `B2g`, `B3`, `P1`, `P1g`) in `ControlDock` and inspect active policy + GWO planner metrics in `InspectorDrawer`.

---

## Not Done Yet (Planned for Next Milestone)

- **B4 integrated local search** baseline policy (for Hypothesis H2).
- **Order-tracking and decision-review UI screens** (dedicated inspection views for full order timelines and planner decision history).
