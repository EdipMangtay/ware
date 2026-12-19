# WareTwin Implementation Status

Tracks progress of the WareTwin optimization & decision-layer milestones (Tasks 1–5) on top of the standalone physical engine.

| Component | Status | Files | Tests |
|---|---|---|---|
| Policy interface + B1 | Done | `simulator/policies/base.py`, `simulator/policies/fifo.py`, `simulator/policies/registry.py`, `simulator/policies/__init__.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_policies.py`, `simulator/test_simulator.py` |
| Earliest-expected-finish robot rule | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| Event log | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| Decision log | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| B2 order-oriented policy | Done | `simulator/policies/order_oriented.py`, `simulator/policies/registry.py`, `simulator/policies/__init__.py` | `simulator/test_scenarios.py` |
| Scenario control (`auto_orders`, `initial_orders`, `max_open_orders`) + separate RNG streams | Done | `simulator/engine.py`, `simulator/server.py` | `simulator/test_scenarios.py`, `simulator/test_policies.py` |
| Simulator cloning (`WarehouseSimulator.clone`) | Done | `simulator/engine.py` | `simulator/test_scenarios.py` |
| Hand-verified physical scenario tests (cases 1–5 + clone, CRN, B2) | Done | `simulator/test_scenarios.py` | `simulator/test_scenarios.py` |
| Schedule builder + timed belt reservations + J(X, t) | Done (25.11 ms/eval, 39.83 evals/s @ 600s B1, 120s horizon, 0.4s tick) | `simulator/policies/sequence.py`, `simulator/planning/schedule_builder.py`, `simulator/planning/__init__.py`, `simulator/engine.py`, `scripts/bench_builder.py` | `simulator/test_schedule_builder.py` |
| GWO core (Mirjalili 2014 + random-key decoding) | Done | `simulator/planning/gwo.py`, `simulator/planning/__init__.py` | `simulator/test_gwo.py` |
| B3 (release-only GWO) + P1 (integrated GWO) + rolling horizon (commitment, event triggers, fallback) | Done | `simulator/policies/planned.py`, `simulator/policies/registry.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_gwo.py` |
| B4 integrated local search | Not started | — | — |
| H3 disruption repair baseline variant | Not started | — | — |
| Headless comparison runner + stats + UI policy selector + docs | Planned (Task 5) | — | — |
