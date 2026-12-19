# WareTwin Implementation Status

Tracks progress of the WareTwin optimization & decision-layer milestones (Tasks 1–5) on top of the standalone physical engine.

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
| Order-tracking and decision-review screens | Done | `simulator/engine.py`, `simulator/server.py`, `simulator/policies/planned.py`, `frontend/src/components/OrderTrackingView.tsx`, `frontend/src/components/DecisionReviewView.tsx`, `frontend/src/components/TitleBar.tsx`, `frontend/src/components/InspectorDrawer.tsx`, `frontend/src/App.tsx`, `frontend/src/state/studioStore.ts`, `frontend/src/services/desktopApi.ts`, `frontend/src/types/simulation.ts`, `frontend/src/styles/studio.css` | `simulator/test_tracking_api.py`, `npm run build` |
