"""Validation tests for SequencePolicy, schedule_builder, timed reservations, and J(X, t)."""
from __future__ import annotations

import copy
import math
from pathlib import Path
import random
import sys

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

import pytest

from engine import SimCarrier, SimConfig, WarehouseSimulator
from planning import (
    PlanResult,
    build_schedule,
    check_plan_feasibility,
    default_sequences,
    est_remaining,
)
from policies import SequencePolicy
from topology import WarehouseTopology


def _make_six_order_fixture() -> WarehouseSimulator:
    topo = WarehouseTopology()
    sim = WarehouseSimulator(
        topo,
        SimConfig(
            policy="B1",
            robot_rule="earliest_finish",
            auto_orders=False,
            initial_orders=False,
            seed=2026,
        ),
    )
    sim.add_order(["Z1", "Z2"])
    sim.add_order(["Z3", "Z4"])
    sim.add_order(["Z1", "Z3", "Z4"])
    sim.add_order(["Z2", "Z3"])
    sim.add_order(["Z1", "Z2", "Z4"])
    sim.add_order(["Z2", "Z4"])
    return sim


def test_prediction_matches_real_execution_exactly():
    """With B1 sequences and lookahead_tick_s == tick_s, predicted completions match real sim."""
    sim = _make_six_order_fixture()
    horizon_s = 320.0
    prep, rel = default_sequences(sim, rule="B1")

    plan = build_schedule(
        sim,
        prep,
        rel,
        horizon_s=horizon_s,
        lookahead_tick_s=sim.cfg.tick_s,
    )
    assert isinstance(plan, PlanResult)
    assert plan.feasible is True
    assert math.isfinite(plan.J)
    assert len(plan.completed_in_horizon) >= 2
    assert len(plan.assignments) > 0
    assert len(plan.reservations) > 0

    # Step the actual simulator the same horizon and compare every order completed in horizon
    n_ticks = int(round(horizon_s / sim.cfg.tick_s))
    sim.step(n_ticks)

    real_completed = {
        o.id: o.completed_s
        for o in sim.orders.values()
        if o.status == "COMPLETED" and o.completed_s is not None
    }
    assert plan.completed_in_horizon == set(real_completed.keys())
    for oid in plan.completed_in_horizon:
        assert plan.predicted_completion[oid] == real_completed[oid]


def test_builder_never_modifies_original_simulator():
    sim = _make_six_order_fixture()
    sim.step(50)
    before = copy.deepcopy(sim.snapshot())
    before_ev = len(sim.event_log)
    before_dec = len(sim.decision_log)

    prep, rel = default_sequences(sim, rule="B2")
    plan = build_schedule(sim, prep, rel, horizon_s=120.0, lookahead_tick_s=0.4)
    assert plan.feasible is True
    assert sim.snapshot() == before
    assert len(sim.event_log) == before_ev
    assert len(sim.decision_log) == before_dec


def test_objective_J_matches_hand_computation_two_order_fixture():
    """Verify J(X, t) matches hand calculation for both completed and horizon-end orders."""
    topo = WarehouseTopology()
    sim = WarehouseSimulator(
        topo,
        SimConfig(
            policy="B1",
            auto_orders=False,
            initial_orders=False,
            seed=2026,
        ),
    )
    # Order 1: single item in Z3 (entry 381 m -> short belt travel ~60s -> finishes within 180s)
    o1 = sim.add_order(["Z3"])
    # Advance 10 s before adding Order 2 so arrival times r_1 != r_2
    sim.step(50)  # time_s = 10.0
    # Order 2: Z4 item (entry 0 m -> belt travel 526/2.4 = 219.2 s -> still on belt at t_h = 150s)
    o2 = sim.add_order(["Z4"])
    assert o1.arrival_s == 0.0
    assert o2.arrival_s == 10.0

    horizon_s = 140.0
    lookahead_tick_s = 0.4
    prep, rel = default_sequences(sim, rule="B1")
    plan = build_schedule(sim, prep, rel, horizon_s=horizon_s, lookahead_tick_s=lookahead_tick_s)
    assert plan.feasible is True
    assert o1.id in plan.completed_in_horizon
    assert o2.id not in plan.completed_in_horizon

    # Reproduce the exact clone end state to hand-compute C_hat for o1 and o2
    ref = sim.clone(record_logs=False)
    ref.cfg.auto_orders = False
    ref.cfg.tick_s = lookahead_tick_s
    ref.policy = SequencePolicy(prep, rel)
    ref.step(int(round(horizon_s / lookahead_tick_s)))

    t_h = ref.time_s
    c_hat_1 = ref.orders[o1.id].completed_s
    assert c_hat_1 is not None

    o2_item = ref.orders[o2.id].item_ids[0]
    o2_carrier = ref.carriers[f"C:{o2_item}"]
    assert o2_carrier.state == "ON_BELT"
    expected_rem_2 = (topo.belt_length_m - o2_carrier.position_m) / ref.cfg.belt_speed_mps
    assert est_remaining(ref, o2_item) == pytest.approx(expected_rem_2)

    pack_2 = ref.cfg.packing_base_s + ref.cfg.packing_per_item_s * 1
    c_hat_2 = round(t_h + expected_rem_2 + pack_2, 3)

    expected_J = ((c_hat_1 - o1.arrival_s) + (c_hat_2 - o2.arrival_s)) / 2.0
    assert plan.predicted_completion[o1.id] == c_hat_1
    assert plan.predicted_completion[o2.id] == pytest.approx(c_hat_2)
    assert plan.J == pytest.approx(expected_J)


def test_est_remaining_all_item_states():
    topo = WarehouseTopology()
    sim = WarehouseSimulator(topo, SimConfig(auto_orders=False, initial_orders=False, seed=2026))
    o = sim.add_order(["Z1", "Z2", "Z3", "Z4"])
    i1, i2, i3, i4 = o.item_ids

    # 1) CONSOLIDATION -> 0.0
    sim.items[i1].location = "CONSOLIDATION"
    assert est_remaining(sim, i1) == 0.0

    # 2) ON_BELT -> (belt_length - pos) / belt_speed
    sim.carriers[f"C:{i2}"] = SimCarrier(
        id=f"C:{i2}", item_id=i2, order_id=o.id, zone_id="Z2", task_id=f"T:{i2}",
        state="ON_BELT", position_m=200.0,
    )
    sim.items[i2].location = "ON_BELT"
    assert est_remaining(sim, i2) == pytest.approx((topo.belt_length_m - 200.0) / sim.cfg.belt_speed_mps)

    # 3) READY in buffer -> (belt_length - zone_entry_m) / belt_speed
    sim.carriers[f"C:{i3}"] = SimCarrier(
        id=f"C:{i3}", item_id=i3, order_id=o.id, zone_id="Z3", task_id=f"T:{i3}",
        state="READY", position_m=topo.zone_entry_m["Z3"],
    )
    sim.items[i3].location = "BUFFER:Z3"
    assert est_remaining(sim, i3) == pytest.approx(
        (topo.belt_length_m - topo.zone_entry_m["Z3"]) / sim.cfg.belt_speed_mps
    )

    # 4) Unpicked on shelf -> nominal robot roundtrip + pick + drop + belt travel
    rem4 = est_remaining(sim, i4)
    min_belt_z4 = (topo.belt_length_m - topo.zone_entry_m["Z4"]) / sim.cfg.belt_speed_mps
    assert rem4 > min_belt_z4 + sim.cfg.pick_s + sim.cfg.drop_s


def test_feasibility_checker_flags_corrupted_reservations_and_unsafe_tick():
    corrupted = [
        {"item_id": "O0001:I1", "zone_id": "Z1", "entry_time_s": 10.0, "entry_position_m": 309.0},
        {"item_id": "O0002:I1", "zone_id": "Z1", "entry_time_s": 10.2, "entry_position_m": 309.0},
    ]
    violations = check_plan_feasibility(
        corrupted,
        headway_m=3.2,
        belt_speed_mps=2.4,
        tick_s=0.4,
    )
    assert len(violations) >= 1
    assert "headway" in violations[0].lower()

    # Lookahead tick larger than safe_gap / belt_speed must fail assertion
    sim = _make_six_order_fixture()
    prep, rel = default_sequences(sim, "B1")
    with pytest.raises(AssertionError):
        build_schedule(sim, prep, rel, horizon_s=60.0, lookahead_tick_s=1.0)


def test_random_permutation_plan_is_always_feasible():
    sim = _make_six_order_fixture()
    rng = random.Random(999)
    all_tasks = [t.id for t in sim.tasks.values() if t.status == "QUEUED"]
    all_items = list(sim.items.keys())
    rng.shuffle(all_tasks)
    rng.shuffle(all_items)

    plan = build_schedule(sim, all_tasks, all_items, horizon_s=180.0, lookahead_tick_s=0.4)
    assert plan.feasible is True
    assert math.isfinite(plan.J)
    assert plan.violations == []


def test_sequence_policy_ordering_with_unlisted_items():
    sim = _make_six_order_fixture()
    z1_tasks = [t for t in sim.tasks.values() if t.zone_id == "Z1"]
    assert len(z1_tasks) == 3

    # Put last task first, omit the middle task -> unlisted task appended in creation order
    pol = SequencePolicy(
        prep_priority=[z1_tasks[2].id, z1_tasks[0].id],
        release_priority=[z1_tasks[2].item_id],
    )
    ordered = pol.prioritize_tasks(sim, "Z1", z1_tasks)
    assert [t.id for t in ordered] == [z1_tasks[2].id, z1_tasks[0].id, z1_tasks[1].id]

    carriers = [
        SimCarrier(id=f"C:{t.item_id}", item_id=t.item_id, order_id=t.order_id, zone_id="Z1", task_id=t.id)
        for t in z1_tasks
    ]
    ordered_c = pol.prioritize_releases(sim, carriers)
    assert [c.item_id for c in ordered_c] == [z1_tasks[2].item_id, z1_tasks[0].item_id, z1_tasks[1].item_id]
