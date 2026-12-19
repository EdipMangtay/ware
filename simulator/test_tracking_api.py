"""Tests for Order-Tracking (/api/orders) and Decision-Review (/api/decisions) views."""
from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from engine import SimConfig, WarehouseSimulator
from server import app
from topology import WarehouseTopology


def test_order_tracking_view_reports_items_missing_waits_and_reservations():
    topo = WarehouseTopology()
    cfg = SimConfig(
        policy="P1",
        seed=2026,
        gwo_budget_mode="iterations",
        gwo_iterations=2,
        gwo_population=6,
        replan_interval_s=30.0,
    )
    sim = WarehouseSimulator(topo, cfg)
    sim.step(300)  # 60 s -> orders in progress, items picked, carriers on belt / planned

    view = sim.order_tracking_view()
    assert view["policy"] == "P1"
    assert view["summary"]["total_orders"] == len(sim.orders)
    assert len(view["orders"]) == len(sim.orders)

    sel = view["selected_order"]
    assert sel is not None
    assert len(sel["items"]) == sel["item_count"]
    assert sum(1 for it in sel["items"] if it["is_missing"]) == sel["missing_count"]
    assert len(sel["events"]) >= 1
    assert all(ev["order_id"] == sel["id"] for ev in sel["events"])

    # Explicit order_id selection returns that exact order
    last_oid = list(sim.orders.keys())[-1]
    view_last = sim.order_tracking_view(order_id=last_oid)
    assert view_last["selected_order"]["id"] == last_oid


def test_decision_review_view_reports_objective_constraints_and_plan_changes():
    topo = WarehouseTopology()
    cfg = SimConfig(
        policy="P1",
        seed=2026,
        gwo_budget_mode="iterations",
        gwo_iterations=2,
        gwo_population=6,
        replan_interval_s=30.0,
    )
    sim = WarehouseSimulator(topo, cfg)
    sim.step(350)  # 70 s -> at least initial + replan

    rev = sim.decision_review_view(limit=100)
    assert rev["policy"] == "P1"
    assert rev["plan_version"] >= 1
    assert len(rev["plan_history"]) >= 1
    first_plan = rev["plan_history"][0]
    assert first_plan["kind"] == "plan"
    assert first_plan["J_best"] is not None
    assert "changed_task_positions" in first_plan
    assert "changed_release_positions" in first_plan

    constraints = rev["active_constraints"]
    assert constraints["headway_m"] == 3.2
    assert len(constraints["zones"]) == 4
    assert constraints["whole_order_admission"] is True
    assert constraints["consolidation_capacity"] == cfg.consolidation_slots
    assert len(rev["recent_decisions"]) <= 100
    assert len(rev["recent_events"]) <= 100


def test_orders_and_decisions_api_endpoints():
    with TestClient(app) as client:
        r_orders = client.get("/api/orders")
        assert r_orders.status_code == 200
        orders_data = r_orders.json()
        assert "orders" in orders_data
        assert "summary" in orders_data
        assert orders_data["selected_order"] is not None

        oid = orders_data["orders"][0]["id"]
        r_sel = client.get(f"/api/orders?order_id={oid}")
        assert r_sel.status_code == 200
        assert r_sel.json()["selected_order"]["id"] == oid

        r_dec = client.get("/api/decisions?limit=50")
        assert r_dec.status_code == 200
        dec_data = r_dec.json()
        assert "active_constraints" in dec_data
        assert "plan_history" in dec_data
        assert "recent_decisions" in dec_data
        assert "recent_events" in dec_data

