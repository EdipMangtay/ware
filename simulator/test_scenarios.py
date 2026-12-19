"""Hand-verified physical scenarios, cloning, CRN, and B2 ordering tests."""
from __future__ import annotations

import copy
from pathlib import Path
import sys

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from fastapi.testclient import TestClient

from engine import SimCarrier, SimConfig, WarehouseSimulator
from policies import OrderOrientedPolicy, POLICIES, make_policy
from server import app
from topology import WarehouseTopology


def _make_clean_sim(**overrides) -> WarehouseSimulator:
    topo = WarehouseTopology()
    params = dict(auto_orders=False, initial_orders=False, seed=2026)
    params.update(overrides)
    return WarehouseSimulator(topo, SimConfig(**params))


def test_scenario_a_single_two_zone_order():
    """a) Single 2-zone order completes with exact event precedence and packing duration."""
    sim = _make_clean_sim()
    assert len(sim.orders) == 0

    order = sim.add_order(["Z1", "Z2"])
    for _ in range(3000):
        sim.step(1)
        if order.status == "COMPLETED":
            break

    assert order.status == "COMPLETED"
    assert order.completed_s is not None

    events = list(sim.event_log)
    idx_arrived = next(i for i, e in enumerate(events) if e["type"] == "ORDER_ARRIVED" and e["order_id"] == order.id)
    idx_pack_start = next(i for i, e in enumerate(events) if e["type"] == "PACK_START" and e["order_id"] == order.id)
    idx_pack_end = next(i for i, e in enumerate(events) if e["type"] == "PACK_END" and e["order_id"] == order.id)

    for iid in order.item_ids:
        idx_pick_end = next(i for i, e in enumerate(events) if e["type"] == "PICK_END" and e["item_id"] == iid)
        idx_drop_end = next(i for i, e in enumerate(events) if e["type"] == "DROP_END" and e["item_id"] == iid)
        idx_belt_enter = next(i for i, e in enumerate(events) if e["type"] == "BELT_ENTER" and e["item_id"] == iid)
        idx_belt_exit = next(i for i, e in enumerate(events) if e["type"] == "BELT_EXIT" and e["item_id"] == iid)

        seq = [idx_arrived, idx_pick_end, idx_drop_end, idx_belt_enter, idx_belt_exit, idx_pack_start, idx_pack_end]
        assert seq == sorted(seq) and len(set(seq)) == len(seq)

        times = [events[idx]["time_s"] for idx in seq]
        assert times == sorted(times)
        # Strict time increase across physical duration stages
        assert events[idx_arrived]["time_s"] < events[idx_pick_end]["time_s"]
        assert events[idx_pick_end]["time_s"] < events[idx_drop_end]["time_s"]
        assert events[idx_belt_enter]["time_s"] < events[idx_belt_exit]["time_s"]
        assert events[idx_pack_start]["time_s"] < events[idx_pack_end]["time_s"]

    expected_pack_s = sim.cfg.packing_base_s + sim.cfg.packing_per_item_s * 2
    actual_pack_s = events[idx_pack_end]["time_s"] - events[idx_pack_start]["time_s"]
    assert abs(actual_pack_s - expected_pack_s) <= sim.cfg.tick_s + 1e-6


def test_scenario_b_same_zone_merge_safe_headway():
    """b) Two orders entering at the same zone merge respect headway time and >= 3.2 m spacing."""
    sim = _make_clean_sim()
    o1 = sim.add_order(["Z1"])
    o2 = sim.add_order(["Z1"])
    # Stop belt long enough for both items to finish picking/dropping into Z1 buffer simultaneously
    sim.inject("BELT_STOP", None, 60.0)

    headway_m = sim.cfg.carrier_length_m + sim.cfg.safe_gap_m
    assert headway_m == 3.2

    for _ in range(3000):
        sim.step(1)
        on_belt = sorted(c.position_m for c in sim.carriers.values() if c.state == "ON_BELT")
        for a, b in zip(on_belt, on_belt[1:]):
            assert (b - a) >= headway_m - 1e-6
        if o1.status == "COMPLETED" and o2.status == "COMPLETED":
            break

    assert o1.status == "COMPLETED"
    assert o2.status == "COMPLETED"

    enters = [e for e in sim.event_log if e["type"] == "BELT_ENTER"]
    assert len(enters) == 2
    min_sep_s = headway_m / sim.cfg.belt_speed_mps - sim.cfg.tick_s
    assert (enters[1]["time_s"] - enters[0]["time_s"]) >= min_sep_s - 1e-6


def test_scenario_c_full_buffer_blocks_third_dispatch():
    """c) Buffer cap=2 with 5 Z1 orders under BELT_STOP caps claims at 2 until a release occurs."""
    sim = _make_clean_sim(buffer_slots_per_zone=2, robots_per_zone=4)
    orders = [sim.add_order(["Z1"]) for _ in range(5)]
    sim.inject("BELT_STOP", None, 80.0)

    # During belt stop (ticks 1..399, time 0.2..79.8s): claims never exceed 2, and no 3rd task is assigned
    for _ in range(399):
        sim.step(1)
        assert sim._zone_local_claims("Z1") <= 2

    assigns_before_resume = [e for e in sim.event_log if e["type"] == "TASK_ASSIGNED"]
    enters_before_resume = [e for e in sim.event_log if e["type"] == "BELT_ENTER"]
    assert len(enters_before_resume) == 0
    assert len(assigns_before_resume) == 2

    # Resume and run to completion
    for _ in range(4000):
        sim.step(1)
        assert sim._zone_local_claims("Z1") <= 2
        if all(o.status == "COMPLETED" for o in orders):
            break

    assert all(o.status == "COMPLETED" for o in orders)

    all_assigns = [e for e in sim.event_log if e["type"] == "TASK_ASSIGNED"]
    all_enters = [e for e in sim.event_log if e["type"] == "BELT_ENTER"]
    assert len(all_assigns) == 5
    assert all_assigns[2]["time_s"] >= all_enters[0]["time_s"]


def test_scenario_d_missing_component_waits_for_failed_zone():
    """d) 2-zone order with all Z2 robots failed does not start packing before Z2 recovers."""
    sim = _make_clean_sim(robots_per_zone=4)
    order = sim.add_order(["Z1", "Z2"])

    failure_dur_s = 200.0
    for rid, r in sim.robots.items():
        if r.zone_id == "Z2":
            sim.inject("ROBOT_FAILURE", rid, failure_dur_s)

    for _ in range(5000):
        sim.step(1)
        if order.status == "COMPLETED":
            break

    assert order.status == "COMPLETED"

    z1_item = next(iid for iid in order.item_ids if sim.items[iid].zone_id == "Z1")
    z2_item = next(iid for iid in order.item_ids if sim.items[iid].zone_id == "Z2")

    z1_exit = next(e for e in sim.event_log if e["type"] == "BELT_EXIT" and e["item_id"] == z1_item)
    z2_exit = next(e for e in sim.event_log if e["type"] == "BELT_EXIT" and e["item_id"] == z2_item)
    pack_start = next(e for e in sim.event_log if e["type"] == "PACK_START" and e["order_id"] == order.id)

    # Z1 item arrived well before Z2 recovered, yet packing waited until Z2 recovered & arrived
    assert z1_exit["time_s"] < failure_dur_s
    assert z2_exit["time_s"] > failure_dur_s
    assert pack_start["time_s"] >= failure_dur_s
    assert pack_start["time_s"] >= z2_exit["time_s"]


def test_scenario_e_belt_stop_freezes_motion_and_resumes():
    """e) Carriers on the belt do not move during BELT_STOP, and all orders complete afterward."""
    sim = _make_clean_sim()
    o1 = sim.add_order(["Z1", "Z2"])
    o2 = sim.add_order(["Z3", "Z4"])

    # Advance until at least one carrier is on the belt
    for _ in range(1000):
        sim.step(1)
        if any(c.state == "ON_BELT" for c in sim.carriers.values()):
            break
    assert any(c.state == "ON_BELT" for c in sim.carriers.values())

    stop_dur_s = 20.0
    sim.inject("BELT_STOP", None, stop_dur_s)
    frozen_positions = {
        c.id: c.position_m for c in sim.carriers.values() if c.state == "ON_BELT"
    }
    enters_at_stop = sum(1 for e in sim.event_log if e["type"] == "BELT_ENTER")

    # Step through the entire belt stop (excluding the exact recovery tick)
    stop_ticks = int(round(stop_dur_s / sim.cfg.tick_s)) - 1
    for _ in range(stop_ticks):
        sim.step(1)
        assert sim.belt_stopped is True
        for cid, pos in frozen_positions.items():
            assert sim.carriers[cid].state == "ON_BELT"
            assert sim.carriers[cid].position_m == pos
        assert sum(1 for e in sim.event_log if e["type"] == "BELT_ENTER") == enters_at_stop

    # Run until both orders complete after resume
    for _ in range(4000):
        sim.step(1)
        if o1.status == "COMPLETED" and o2.status == "COMPLETED":
            break

    assert o1.status == "COMPLETED"
    assert o2.status == "COMPLETED"
    belt_ends = [e for e in sim.event_log if e["type"] == "DISRUPTION_END" and e["resource_id"] == "BELT"]
    assert len(belt_ends) == 1


def test_scenario_f_clone_independence():
    """f) Stepping a clone 500 ticks leaves the original simulator snapshot completely unchanged."""
    topo = WarehouseTopology()
    sim = WarehouseSimulator(topo, SimConfig(policy="B2", seed=2026))
    sim.step(100)
    before = copy.deepcopy(sim.snapshot())
    before_events_len = len(sim.event_log)
    before_decisions_len = len(sim.decision_log)

    cloned = sim.clone(record_logs=False)
    assert cloned.topo is sim.topo
    assert cloned.policy is not sim.policy
    assert cloned.record_logs is False

    cloned.step(500)
    assert cloned.tick == sim.tick + 500
    assert len(cloned.event_log) == 0
    assert len(cloned.decision_log) == 0

    assert sim.snapshot() == before
    assert len(sim.event_log) == before_events_len
    assert len(sim.decision_log) == before_decisions_len


def test_scenario_g_common_random_numbers_b1_vs_b2():
    """g) Generated order stream (arrival_s, zones) over 1800 s is identical for B1 and B2."""
    topo = WarehouseTopology()
    sim_b1 = WarehouseSimulator(
        topo,
        SimConfig(policy="B1", arrival_interval_s=14.0, max_open_orders=500, seed=2026),
    )
    sim_b2 = WarehouseSimulator(
        topo,
        SimConfig(policy="B2", arrival_interval_s=14.0, max_open_orders=500, seed=2026),
    )
    sim_b1.step(9000)
    sim_b2.step(9000)

    stream_b1 = [
        (o.arrival_s, [sim_b1.items[iid].zone_id for iid in o.item_ids])
        for o in sim_b1.orders.values()
    ]
    stream_b2 = [
        (o.arrival_s, [sim_b2.items[iid].zone_id for iid in o.item_ids])
        for o in sim_b2.orders.values()
    ]
    assert len(stream_b1) > 100
    assert stream_b1 == stream_b2


def test_scenario_h_b2_order_oriented_priority_ordering():
    """h) B2 orders queued tasks and READY carriers by (remaining, due_s, arrival_s, id)."""
    assert "B2" in POLICIES
    policy = make_policy("B2")
    assert isinstance(policy, OrderOrientedPolicy)

    sim = _make_clean_sim(policy="B2")
    # Order 1: 3 items, none on belt/consolidation -> remaining = 3, earliest due_s
    o1 = sim.add_order(["Z1", "Z2", "Z3"], due_after_s=100.0)
    # Order 2: 2 items, 1 in CONSOLIDATION -> remaining = 1, later due_s
    o2 = sim.add_order(["Z1", "Z2"], due_after_s=300.0)
    sim.items[o2.item_ids[1]].location = "CONSOLIDATION"
    # Order 3: 2 items, 1 ON_BELT -> remaining = 1, due_s = 200, arrival_s = 0.0
    o3 = sim.add_order(["Z1", "Z2"], due_after_s=200.0)
    sim.items[o3.item_ids[1]].location = "ON_BELT"
    # Order 4: 2 items, 1 ON_BELT -> remaining = 1, same due_s = 200, later arrival_s = 10.0
    sim.time_s = 10.0
    o4 = sim.add_order(["Z1", "Z2"], due_after_s=190.0)  # due_s = 200.0
    sim.items[o4.item_ids[1]].location = "ON_BELT"

    z1_tasks = [sim.tasks[f"T:{o.item_ids[0]}"] for o in (o1, o2, o3, o4)]
    ordered_tasks = policy.prioritize_tasks(sim, "Z1", z1_tasks)
    assert [t.order_id for t in ordered_tasks] == [o3.id, o4.id, o2.id, o1.id]

    # Same ordering for READY carriers in prioritize_releases
    carriers = [
        SimCarrier(
            id=f"C:{o.item_ids[0]}",
            item_id=o.item_ids[0],
            order_id=o.id,
            zone_id="Z1",
            task_id=f"T:{o.item_ids[0]}",
            state="READY",
        )
        for o in (o1, o2, o3, o4)
    ]
    ordered_carriers = policy.prioritize_releases(sim, carriers)
    assert [c.order_id for c in ordered_carriers] == [o3.id, o4.id, o2.id, o1.id]

    # API exposes B2 and accepts scenario config bounds
    with TestClient(app) as client:
        pols = client.get("/api/policies").json()
        assert "B1" in pols["available"]
        assert "B2" in pols["available"]

        r_bad = client.post("/api/config", json={"max_open_orders": 0})
        assert r_bad.status_code == 422

        r_ok = client.post("/api/config", json={"policy": "B2", "max_open_orders": 40})
        assert r_ok.status_code == 200
        assert r_ok.json()["state"]["policy"] == "B2"
        assert r_ok.json()["state"]["config"]["max_open_orders"] == 40

        # Restore defaults
        client.post("/api/config", json={"policy": "B1", "max_open_orders": 18})
