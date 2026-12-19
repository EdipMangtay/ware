"""Tests for GWO core, B3 (release-only GWO), P1 (integrated GWO), and rolling-horizon API."""
from __future__ import annotations

import math
from pathlib import Path
import sys
from time import perf_counter

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from fastapi.testclient import TestClient

from engine import SimConfig, WarehouseSimulator
from planning import collect_decision_ids, decode_keys, default_sequences, run_gwo
from policies import POLICIES
from server import app
from topology import WarehouseTopology

PLAN_LOG_KEYS = {
    "J_best",
    "J_incumbent",
    "J_B1",
    "J_B2",
    "accepted",
    "evaluations",
    "iterations",
    "wall_ms",
    "changed_task_positions",
    "changed_release_positions",
}


def _make_gwo_fixture(seed: int = 2026) -> WarehouseSimulator:
    topo = WarehouseTopology()
    sim = WarehouseSimulator(
        topo,
        SimConfig(
            policy="B1",
            robot_rule="earliest_finish",
            auto_orders=False,
            initial_orders=False,
            seed=seed,
        ),
    )
    sim.add_order(["Z1", "Z2", "Z4"])
    sim.add_order(["Z1", "Z3"])
    sim.add_order(["Z2", "Z3", "Z4"])
    sim.add_order(["Z1", "Z4"])
    sim.add_order(["Z2", "Z3"])
    sim.add_order(["Z1", "Z2", "Z3"])
    sim.step(50)  # advance 10 s so some tasks are active and some remain queued
    return sim


def test_gwo_determinism_same_seed_and_state():
    sim1 = _make_gwo_fixture(seed=42)
    sim2 = _make_gwo_fixture(seed=42)

    res1 = run_gwo(
        sim1,
        search_prep=True,
        population_size=6,
        max_iterations=4,
        time_budget_s=10.0,
        horizon_s=120.0,
    )
    res2 = run_gwo(
        sim2,
        search_prep=True,
        population_size=6,
        max_iterations=4,
        time_budget_s=10.0,
        horizon_s=120.0,
    )
    assert res1.best_plan.feasible and res2.best_plan.feasible
    assert res1.best_keys == res2.best_keys
    assert res1.best_J == res2.best_J
    assert res1.seed_J == res2.seed_J


def test_gwo_never_worse_than_seeds():
    sim = _make_gwo_fixture(seed=2026)
    inc_prep, inc_rel = default_sequences(sim, rule="B2")

    for search_prep in (True, False):
        res = run_gwo(
            sim.clone(record_logs=False),
            search_prep=search_prep,
            population_size=6,
            max_iterations=4,
            time_budget_s=5.0,
            horizon_s=120.0,
            incumbent_prep=inc_prep,
            incumbent_release=inc_rel,
        )
        assert res.best_plan.feasible is True
        assert math.isfinite(res.best_J)
        assert set(res.seed_J.keys()) == {"B1", "B2", "incumbent"}
        assert res.best_J <= min(res.seed_J.values()) + 1e-9


def test_gwo_random_key_decoding_and_frozen_prep():
    task_ids = ["T1", "T2", "T3"]
    item_ids = ["I1", "I2", "I3", "I4"]
    keys = [0.9, 0.1, 0.5, 0.8, 0.2, 0.6, 0.1]

    prep, rel = decode_keys(task_ids, item_ids, keys, search_prep=True)
    assert prep == ["T2", "T3", "T1"]
    assert rel == ["I4", "I2", "I3", "I1"]

    # With search_prep=False, p is frozen to the B1 order (task_ids)
    prep_b3, rel_b3 = decode_keys(task_ids, item_ids, keys, search_prep=False, fixed_prep=task_ids)
    assert prep_b3 == task_ids
    assert rel_b3 == ["I4", "I2", "I3", "I1"]

    # Also verify run_gwo(search_prep=False) freezes prep_priority to B1 task order
    sim = _make_gwo_fixture(seed=2026)
    expected_b1_tasks, _ = collect_decision_ids(sim)
    res_b3 = run_gwo(
        sim,
        search_prep=False,
        population_size=5,
        max_iterations=3,
        time_budget_s=5.0,
        horizon_s=100.0,
    )
    assert res_b3.best_prep == expected_b1_tasks


def test_gwo_respects_wall_time_budget():
    sim = _make_gwo_fixture(seed=2026)
    budget_s = 0.25
    t0 = perf_counter()
    res = run_gwo(
        sim,
        search_prep=True,
        population_size=12,
        max_iterations=200,
        time_budget_s=budget_s,
        horizon_s=120.0,
    )
    elapsed_s = perf_counter() - t0
    assert res.best_plan.feasible is True
    assert elapsed_s <= budget_s + 0.5


def test_p1_and_b3_headless_900s_physical_invariants_and_plan_logs():
    topo = WarehouseTopology()
    for policy_name in ("B3", "P1"):
        cfg = SimConfig(
            policy=policy_name,
            robot_rule="earliest_finish",
            seed=2026,
            gwo_population=6,
            gwo_iterations=3,
            gwo_time_budget_s=0.2,
            gwo_horizon_s=100.0,
            replan_interval_s=90.0,
        )
        sim = WarehouseSimulator(topo, cfg)
        headway = sim.cfg.carrier_length_m + sim.cfg.safe_gap_m

        # 900 s at tick_s = 0.2 s -> 4500 ticks
        for _ in range(4500):
            sim.step(1)
            reserved = sum(len(v) for v in sim.consolidation_reserved.values())
            assert reserved <= sim.cfg.consolidation_slots
            for zid in ("Z1", "Z2", "Z3", "Z4"):
                assert sim._zone_local_claims(zid) <= sim.cfg.buffer_slots_per_zone
            belt_pos = sorted(c.position_m for c in sim.carriers.values() if c.state == "ON_BELT")
            for a, b in zip(belt_pos, belt_pos[1:]):
                assert (b - a) >= headway - 0.15

        snap = sim.snapshot()
        assert snap["metrics"]["completed_orders"] >= 1
        assert snap["planner"] is not None
        assert PLAN_LOG_KEYS.issubset(set(snap["planner"].keys()))

        plan_logs = [d for d in sim.decision_log if d["kind"] == "plan"]
        assert len(plan_logs) >= 1
        for entry in plan_logs:
            assert entry["policy"] == policy_name
            assert PLAN_LOG_KEYS.issubset(set(entry["details"].keys()))

    # Verify snapshot()["planner"] is None for B1 and B2
    for base_pol in ("B1", "B2"):
        s = WarehouseSimulator(topo, SimConfig(policy=base_pol, seed=2026))
        s.step(10)
        assert s.snapshot()["planner"] is None


def test_common_random_numbers_p1_vs_b1():
    """Generated order stream (arrival_s, zones) is identical for P1 and B1 with same seed."""
    topo = WarehouseTopology()
    sim_b1 = WarehouseSimulator(
        topo,
        SimConfig(
            policy="B1",
            arrival_interval_s=14.0,
            max_open_orders=500,
            seed=2026,
        ),
    )
    sim_p1 = WarehouseSimulator(
        topo,
        SimConfig(
            policy="P1",
            arrival_interval_s=14.0,
            max_open_orders=500,
            seed=2026,
            gwo_population=5,
            gwo_iterations=2,
            gwo_time_budget_s=0.15,
            gwo_horizon_s=90.0,
            replan_interval_s=120.0,
        ),
    )
    sim_b1.step(3000)  # 600 s
    sim_p1.step(3000)

    stream_b1 = [
        (o.arrival_s, [sim_b1.items[iid].zone_id for iid in o.item_ids])
        for o in sim_b1.orders.values()
    ]
    stream_p1 = [
        (o.arrival_s, [sim_p1.items[iid].zone_id for iid in o.item_ids])
        for o in sim_p1.orders.values()
    ]
    assert len(stream_b1) >= 40
    assert stream_b1 == stream_p1


def test_api_registers_b3_and_p1_and_validates_gwo_config():
    assert set(POLICIES.keys()) == {"B1", "B2", "B2g", "B3", "P1", "P1g", "P1r"}
    with TestClient(app) as client:
        res = client.get("/api/policies")
        assert res.status_code == 200
        assert set(res.json()["available"]) == {"B1", "B2", "B2g", "B3", "P1", "P1g", "P1r"}

        # Invalid GWO parameter rejected with 422
        bad = client.post("/api/config", json={"gwo_population": 1})
        assert bad.status_code == 422

        # Switch to P1 and verify config update returns promptly (non-blocking)
        t0 = perf_counter()
        ok = client.post(
            "/api/config",
            json={
                "policy": "P1",
                "gwo_population": 6,
                "gwo_iterations": 4,
                "gwo_time_budget_s": 0.3,
                "gwo_horizon_s": 100.0,
                "replan_interval_s": 30.0,
            },
        )
        assert ok.status_code == 200
        assert (perf_counter() - t0) < 2.0
        state = ok.json()["state"]
        assert state["policy"] == "P1"
        assert state["config"]["gwo_population"] == 6
        assert "planner" in state

        # Restore default B1
        client.post("/api/config", json={"policy": "B1"})
