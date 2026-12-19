"""Tests for H3 repair policy P1r, CRN disruption scenarios, and recovery metrics."""
from __future__ import annotations

from pathlib import Path
import sys

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

import pytest

from engine import SimCarrier, SimConfig, SimOrder, WarehouseSimulator
from experiments.metrics import compute_disruption_metrics, compute_metrics
from policies import P1RepairGwoPolicy, POLICIES
from topology import WarehouseTopology


def test_standard_disruption_schedule_crn_across_policies_and_differs_across_seeds():
    """Same seed produces identical disruption schedule for B1, P1, P1r; different seeds vary."""
    topo = WarehouseTopology()
    schedules = {}
    for pol in ("B1", "P1", "P1r"):
        sim = WarehouseSimulator(
            topo,
            SimConfig(policy=pol, seed=2026, disruption_scenario="standard"),
        )
        schedules[pol] = sim.disruption_schedule

    assert schedules["B1"] == schedules["P1"] == schedules["P1r"]
    sched = schedules["B1"]
    assert len(sched) == 4  # 1 belt stop + 2 robot failures + 1 packing failure
    assert sched[0] == {"time_s": 600.0, "kind": "BELT_STOP", "target": None, "duration_s": 90.0}
    robot_evs = [e for e in sched if e["kind"] == "ROBOT_FAILURE"]
    assert len(robot_evs) == 2
    assert all(e["time_s"] == 900.0 and e["duration_s"] == 120.0 for e in robot_evs)
    # Both failed robots belong to the same zone and are distinct
    zones = {str(e["target"]).split("-")[0] for e in robot_evs}
    assert len(zones) == 1
    assert robot_evs[0]["target"] != robot_evs[1]["target"]

    pack_evs = [e for e in sched if e["kind"] == "PACKING_FAILURE"]
    assert len(pack_evs) == 1
    assert pack_evs[0]["time_s"] == 1200.0 and pack_evs[0]["duration_s"] == 120.0

    # Check schedules vary across seeds
    distinct = {
        tuple((e["time_s"], e["kind"], e["target"], e["duration_s"]) for e in WarehouseSimulator(
            topo, SimConfig(policy="B1", seed=2026 + i, disruption_scenario="standard")
        ).disruption_schedule)
        for i in range(10)
    }
    assert len(distinct) >= 5


def test_p1r_never_calls_gwo_on_disruption_and_logs_repair_while_p1_replans():
    """P1r repairs without calling GWO on disruptions & recovery; P1 replans on 'disruption'."""
    assert "P1r" in POLICIES
    topo = WarehouseTopology()
    common_kw = dict(
        seed=2026,
        max_open_orders=500,
        gwo_budget_mode="iterations",
        gwo_population=4,
        gwo_iterations=2,
        gwo_horizon_s=80.0,
        replan_interval_s=30.0,
    )

    sim_p1 = WarehouseSimulator(topo, SimConfig(policy="P1", **common_kw))
    sim_p1r = WarehouseSimulator(topo, SimConfig(policy="P1r", **common_kw))

    # Step 50 s so both establish an initial plan
    sim_p1.step(250)
    sim_p1r.step(250)

    # Inject a 40 s belt stop at t = 50 s (ends at t = 90 s; P1r suspends GWO until t = 120 s)
    sim_p1.inject("BELT_STOP", None, 40.0)
    sim_p1r.inject("BELT_STOP", None, 40.0)

    # Advance 100 s -> t = 150 s
    sim_p1.step(500)
    sim_p1r.step(500)

    p1_disruption_plans = [
        d for d in sim_p1.decision_log if d["kind"] == "plan" and d["details"].get("trigger") == "disruption"
    ]
    assert len(p1_disruption_plans) >= 2  # at least start and end of belt stop

    p1r_repairs = [d for d in sim_p1r.decision_log if d["kind"] == "repair"]
    assert len(p1r_repairs) >= 2  # start and end of belt stop
    for rep in p1r_repairs:
        det = rep["details"]
        assert {"moved_tasks", "moved_releases", "trigger"}.issubset(set(det.keys()))

    # P1r must NEVER have a GWO "plan" entry with a disruption trigger or during [50, 120)
    p1r_plans = [d for d in sim_p1r.decision_log if d["kind"] == "plan"]
    assert all("disruption" not in str(d["details"].get("trigger", "")) for d in p1r_plans)
    plans_during_suspension = [
        d for d in p1r_plans if 50.0 <= float(d["time_s"]) < 120.0 - 1e-6
    ]
    assert plans_during_suspension == []

    # After recovery window (t >= 120 s), P1r resumes periodic GWO planning
    plans_after_recovery = [d for d in p1r_plans if float(d["time_s"]) >= 120.0 - 1e-6]
    assert len(plans_after_recovery) >= 1


def test_p1r_repair_preserves_relative_order_and_only_moves_unavailable():
    """Unit test on a constructed state verifying exact partition & relative-order preservation."""
    topo = WarehouseTopology()
    sim = WarehouseSimulator(
        topo,
        SimConfig(policy="P1r", auto_orders=False, initial_orders=False, seed=2026),
    )
    pol = sim.policy
    assert isinstance(pol, P1RepairGwoPolicy)

    # Create 4 single-zone orders: Z1, Z2, Z1, Z2
    o1 = sim.add_order(["Z1"])
    o2 = sim.add_order(["Z2"])
    o3 = sim.add_order(["Z1"])
    o4 = sim.add_order(["Z2"])
    t1, t2, t3, t4 = (f"T:{o.item_ids[0]}" for o in (o1, o2, o3, o4))

    # Set an explicit incumbent order [t1(Z1), t2(Z2), t3(Z1), t4(Z2)]
    pol.current_prep = [t1, t2, t3, t4]
    pol._prep_rank = {tid: idx for idx, tid in enumerate(pol.current_prep)}
    pol.current_release = [o1.item_ids[0], o2.item_ids[0], o3.item_ids[0], o4.item_ids[0]]
    pol._release_rank = {iid: idx for idx, iid in enumerate(pol.current_release)}
    pol.has_plan = True

    # Fail ALL robots in Z1 (Z2 remains healthy)
    for r in sim.robots.values():
        if r.zone_id == "Z1":
            sim.inject("ROBOT_FAILURE", r.id, 60.0)

    # Also bind o2 to failed packing station P1 (while o4 has no failed station)
    sim.inject("PACKING_FAILURE", "P1", 60.0)
    o2.packing_station_id = "P1"

    details = pol.repair_plan(sim, trigger="disruption_start")

    # Available tasks: only t4(Z2). Unavailable: t1(Z1), t2(bound to failed P1), t3(Z1) in original relative order!
    assert pol.current_prep == [t4, t1, t2, t3]
    assert details["moved_tasks"] == 3

    # For releases: belt is running, only o2 needs failed packer P1 -> o2 moves behind [o1, o3, o4]
    assert pol.current_release == [o1.item_ids[0], o3.item_ids[0], o4.item_ids[0], o2.item_ids[0]]
    assert details["moved_releases"] == 1

    # Verify repair decision logged
    assert sim.decision_log[-1]["kind"] == "repair"
    assert sim.decision_log[-1]["details"]["moved_tasks"] == 3
    assert sim.decision_log[-1]["details"]["moved_releases"] == 1


def test_p1r_with_standard_disruptions_900s_physical_invariants():
    """All physical invariants hold every tick for P1r under standard disruptions over 900 s."""
    topo = WarehouseTopology()
    cfg = SimConfig(
        policy="P1r",
        robot_rule="earliest_finish",
        seed=2026,
        disruption_scenario="standard",
        gwo_budget_mode="iterations",
        gwo_population=5,
        gwo_iterations=2,
        gwo_horizon_s=90.0,
        replan_interval_s=60.0,
    )
    sim = WarehouseSimulator(topo, cfg)
    headway = sim.cfg.carrier_length_m + sim.cfg.safe_gap_m

    # 1050 s at 0.2 s tick = 5250 ticks (covers 600s-690s BELT_STOP and 900s-1020s ROBOT_FAILURE + recovery)
    for _ in range(5250):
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
    repairs = [d for d in sim.decision_log if d["kind"] == "repair"]
    assert len(repairs) >= 2  # belt stop start & end (plus robot failure start at 900s)


def test_h3_disruption_metrics_hand_verified_small_case():
    """Verify affected metrics, accumulated_delay_s, recovery_time_s, plan_changes, and all_orders_mean_s."""
    topo = WarehouseTopology()
    sim = WarehouseSimulator(
        topo,
        SimConfig(auto_orders=False, initial_orders=False, seed=2026),
    )
    sim.time_s = 1000.0

    # Construct a clean hand-made history:
    # Disruption episode: start = 500.0, end = 560.0 (affected arrival window: [470.0, 860.0])
    sim.injected_disruptions = [
        {"time_s": 500.0, "kind": "BELT_STOP", "target": "BELT", "duration_s": 60.0, "end_s": 560.0}
    ]

    # Pre-disruption completions in [200, 500): 6 orders -> baseline rate = 6 / 300 = 0.02 orders/s
    # Target 90% rate = 0.018 orders/s -> in a 120 s window needs >= 0.018 * 120 = 2.16 -> 3 completions!
    pre_times = [250.0, 300.0, 350.0, 400.0, 440.0, 480.0]
    for idx, ct in enumerate(pre_times, start=1):
        oid = f"PRE{idx}"
        sim.orders[oid] = SimOrder(
            id=oid, arrival_s=ct - 100.0, due_s=ct + 100.0, item_ids=[], status="COMPLETED", completed_s=ct
        )

    # Affected orders (arriving in [470, 860]):
    # A1: arrived 480, due 600, completed 620 -> comp=140, late (+20 delay)
    sim.orders["A1"] = SimOrder(
        id="A1", arrival_s=480.0, due_s=600.0, item_ids=[], status="COMPLETED", completed_s=620.0
    )
    # A2: arrived 520, due 700, completed 650 -> comp=130, on-time (0 delay)
    sim.orders["A2"] = SimOrder(
        id="A2", arrival_s=520.0, due_s=700.0, item_ids=[], status="COMPLETED", completed_s=650.0
    )
    # A3: arrived 540, due 680, completed 660 -> comp=120, on-time (0 delay)
    # Note: at t = 660, rolling window [540, 660] contains 3 completions (620, 650, 660) -> rate = 3/120 = 0.025 >= 0.018!
    # Before t = 660 (e.g. t = 659), window [539, 659] has only 2 completions (620, 650) -> 2/120 = 0.0167 < 0.018.
    # So exact recovery_time_s = 660.0 - 560.0 = 100.0 s!
    sim.orders["A3"] = SimOrder(
        id="A3", arrival_s=540.0, due_s=680.0, item_ids=[], status="COMPLETED", completed_s=660.0
    )
    # A4: arrived 600, due 950, STILL OPEN at t = 1000 -> age = 400, delay = max(0, 1000 - 950) = 50
    sim.orders["A4"] = SimOrder(
        id="A4", arrival_s=600.0, due_s=950.0, item_ids=[], status="IN_PROGRESS", completed_s=None
    )

    # Decision log entries: 1 plan (+5 changes) and 1 repair (+3 changes) -> total plan_changes = 8
    sim.decision_log.append(
        {"time_s": 400.0, "policy": "P1", "kind": "plan", "details": {"changed_task_positions": 3, "changed_release_positions": 2}}
    )
    sim.decision_log.append(
        {"time_s": 500.0, "policy": "P1r", "kind": "repair", "details": {"moved_tasks": 1, "moved_releases": 1, "changed_task_positions": 2, "changed_release_positions": 1, "trigger": "disruption_start"}}
    )

    dm = compute_disruption_metrics(sim, warmup_s=0.0)
    assert dm["affected_orders"] == 4
    assert dm["affected_mean_completion_s"] == pytest.approx((140.0 + 130.0 + 120.0) / 3.0, abs=1e-3)
    assert dm["affected_late_rate"] == pytest.approx(1.0 / 3.0, abs=1e-4)
    assert dm["accumulated_delay_s"] == pytest.approx(20.0 + 0.0 + 0.0 + 50.0, abs=1e-3)
    assert dm["recovery_time_s"] == pytest.approx(100.0, abs=1e-3)
    assert dm["plan_changes"] == 8
    assert dm["repair_count"] == 1

    full_m = compute_metrics(sim, warmup_s=0.0)
    # 6 PRE orders (comp=100 each) + A1(140) + A2(130) + A3(120) + A4(open age 400) -> mean = 1390 / 10 = 139.0
    assert full_m["all_orders_mean_s"] == pytest.approx(139.0, abs=1e-3)
