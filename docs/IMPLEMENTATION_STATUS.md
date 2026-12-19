# WareTwin Implementation Status

Tracks progress of the WareTwin optimization & decision-layer milestones (Tasks 1–5) on top of the standalone physical engine.

| Component | Status | Files | Tests |
|---|---|---|---|
| Policy interface + B1 | Done | `simulator/policies/base.py`, `simulator/policies/fifo.py`, `simulator/policies/registry.py`, `simulator/policies/__init__.py`, `simulator/engine.py`, `simulator/server.py` | `simulator/test_policies.py`, `simulator/test_simulator.py` |
| Earliest-expected-finish robot rule | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| Event log | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| Decision log | Done | `simulator/engine.py` | `simulator/test_policies.py` |
| B2 order-oriented policy + scenario config + clone | Planned (Task 2) | — | — |
| Schedule builder + timed belt reservations + J(X, t) | Planned (Task 3) | — | — |
| GWO core + B3 (release-only GWO) + P1 (integrated GWO) | Planned (Task 4) | — | — |
| Headless comparison runner + stats + UI policy selector + docs | Planned (Task 5) | — | — |
