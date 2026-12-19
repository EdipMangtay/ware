"""Tests for decision policies, robot assignment rules, event/decision logs, and policy API."""
from __future__ import annotations

from pathlib import Path
import sys

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from fastapi.testclient import TestClient
import pytest

from engine import SimConfig, WarehouseSimulator
from policies import DecisionPolicy, FifoPolicy, POLICIES, make_policy
from server import app
from topology import WarehouseTopology

EVENT_KEYS = {
    "time_s",
    "type",
    "order_id",
    "item_id",
    "task_id",
    "carrier_id",
    "resource_id",
    "from_state",
    "to_state",
}


def test_b1_first_idle_regression_anchor():
    """B1 + first_idle must match the pre-refactor reference run exactly."""
    topo = WarehouseTopology()
    cfg = SimConfig(policy="B1", robot_rule="first_idle", arrival_interval_s=14.0, seed=2026)
    sim = WarehouseSimulator(topo, cfg)
    sim.step(9000)

    completed = [o for o in sim.orders.values() if o.status == "COMPLETED" and o.completed_s is not None]
    mean_completion = round(
        sum(o.completed_s - o.arrival_s for o in completed if o.completed_s is not None) / len(completed),
        1,
    )
    assert len(sim.orders) == 95
    assert len(completed) == 77
    assert mean_completion == 342.6


def test_policy_registry_and_unknown_policy_error():
    pol = make_policy("B1")
    assert isinstance(pol, FifoPolicy)
    assert isinstance(pol, DecisionPolicy)
    assert pol.name == "B1"
    assert "B1" in POLICIES

    with pytest.raises(ValueError) as exc_info:
        make_policy("NON_EXISTENT")
    assert "B1" in str(exc_info.value)


def test_earliest_finish_selects_fastest_robot_and_breaks_ties_by_id():
    topo = WarehouseTopology()
    cfg = SimConfig(policy="B1", robot_rule="earliest_finish", robots_per_zone=2, arrival_interval_s=1000.0)
    sim = WarehouseSimulator(topo, cfg)

    # Clear seeded orders/tasks to build a deterministic single-task test in Z1
    sim.orders.clear()
    sim.items.clear()
    sim.tasks.clear()
    sim.carriers.clear()
    sim.next_arrival_s = 1e9

    order = sim.add_order(["Z1"])
    task = sim.tasks[f"T:{order.item_ids[0]}"]
    px, pz = task.pick_pos

    r1 = sim.robots["Z1-R1"]
    r2 = sim.robots["Z1-R2"]
    # Place Z1-R2 directly at the pick aisle close to pick_pos, and Z1-R1 far away on a different aisle
    r1.x, r1.z = 70.0, 56.0
    r2.x, r2.z = px, pz

    t1 = sim.estimate_task_finish_s(r1, task)
    t2 = sim.estimate_task_finish_s(r2, task)
    assert t2 < t1

    sim.step(1)
    assert task.status == "ASSIGNED"
    assert task.robot_id == "Z1-R2"
    assert r2.task_id == task.id
    assert r1.state == "IDLE"

    # Now verify tie-breaking by robot id when two idle robots have identical expected finish time
    sim2 = WarehouseSimulator(topo, cfg)
    sim2.orders.clear()
    sim2.items.clear()
    sim2.tasks.clear()
    sim2.carriers.clear()
    sim2.next_arrival_s = 1e9
    order2 = sim2.add_order(["Z1"])
    task2 = sim2.tasks[f"T:{order2.item_ids[0]}"]
    # Put both robots at the exact same coordinates
    sim2.robots["Z1-R1"].x, sim2.robots["Z1-R1"].z = 10.0, 20.5
    sim2.robots["Z1-R2"].x, sim2.robots["Z1-R2"].z = 10.0, 20.5
    assert sim2.estimate_task_finish_s(sim2.robots["Z1-R1"], task2) == pytest.approx(
        sim2.estimate_task_finish_s(sim2.robots["Z1-R2"], task2)
    )
    sim2.step(1)
    assert task2.robot_id == "Z1-R1"


def test_event_log_and_decision_log_full_order_lifecycle():
    topo = WarehouseTopology()
    cfg = SimConfig(policy="B1", robot_rule="earliest_finish", seed=2026)
    sim = WarehouseSimulator(topo, cfg)
    sim.step(2000)

    completed = [o for o in sim.orders.values() if o.status == "COMPLETED"]
    assert len(completed) >= 1
    order = completed[0]

    # Verify schema on all recorded events
    assert len(sim.event_log) > 0
    for ev in sim.event_log:
        assert set(ev.keys()) == EVENT_KEYS

    order_events = [ev for ev in sim.event_log if ev["order_id"] == order.id]
    event_types = [ev["type"] for ev in order_events]
    times = [ev["time_s"] for ev in order_events]

    # Non-decreasing timestamps across the entire order lifecycle
    assert times == sorted(times)

    # Starts with ORDER_ARRIVED and ends with PACK_END
    assert event_types[0] == "ORDER_ARRIVED"
    assert event_types[-1] == "PACK_END"

    # Full lifecycle event types present
    for expected_type in (
        "ORDER_ARRIVED",
        "TASK_ASSIGNED",
        "PICK_START",
        "PICK_END",
        "DROP_END",
        "ORDER_ADMITTED",
        "BELT_ENTER",
        "BELT_EXIT",
        "PACK_START",
        "PACK_END",
    ):
        assert expected_type in event_types

    # Each item's task has an "assign" decision and a "release" decision
    assign_entries = [
        d for d in sim.decision_log if d["kind"] == "assign" and d["details"].get("order_id") == order.id
    ]
    release_entries = [
        d for d in sim.decision_log if d["kind"] == "release" and d["details"].get("order_id") == order.id
    ]
    assert len(assign_entries) == len(order.item_ids)
    assert len(release_entries) == len(order.item_ids)
    for d in assign_entries:
        assert d["policy"] == "B1"
        assert "task_id" in d["details"]
        assert "robot_id" in d["details"]
        assert "expected_finish_s" in d["details"]
    for d in release_entries:
        assert d["policy"] == "B1"
        assert "carrier_id" in d["details"]
        assert "zone_id" in d["details"]
        assert "entry_m" in d["details"]

    # Snapshot exposes new fields without breaking existing keys
    snap = sim.snapshot()
    assert snap["policy"] == "B1"
    assert snap["robot_rule"] == "earliest_finish"
    assert len(snap["recent_events"]) <= 50
    assert len(snap["recent_decisions"]) <= 50
    assert snap["config"]["policy"] == "B1"
    assert snap["config"]["robot_rule"] == "earliest_finish"


def test_disruption_and_charge_events_logged():
    topo = WarehouseTopology()
    sim = WarehouseSimulator(topo, SimConfig(policy="B1", battery_tasks=1, charge_s=2.0, seed=2026))
    sim.inject("BELT_STOP", None, 2.0)
    sim.inject("ROBOT_FAILURE", "Z1-R1", 2.0)
    sim.inject("PACKING_FAILURE", "P1", 2.0)
    sim.step(600)

    ev_types = [ev["type"] for ev in sim.event_log]
    assert ev_types.count("DISRUPTION_START") >= 3
    assert ev_types.count("DISRUPTION_END") >= 3
    assert "ROBOT_CHARGE_START" in ev_types
    assert "ROBOT_CHARGE_END" in ev_types


def test_api_policies_endpoint_and_validation():
    with TestClient(app) as client:
        res = client.get("/api/policies")
        assert res.status_code == 200
        body = res.json()
        assert "available" in body
        assert "B1" in body["available"]
        assert body["active"] == "B1"

        bad = client.post("/api/config", json={"policy": "XYZ"})
        assert bad.status_code == 422
        assert "B1" in bad.text

        ok = client.post("/api/config", json={"policy": "B1", "robot_rule": "first_idle"})
        assert ok.status_code == 200
        state = ok.json()["state"]
        assert state["policy"] == "B1"
        assert state["robot_rule"] == "first_idle"

        # Restore default robot_rule for clean global server state
        restore = client.post("/api/config", json={"policy": "B1", "robot_rule": "earliest_finish"})
        assert restore.status_code == 200
