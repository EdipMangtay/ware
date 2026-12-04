"""Verification tests for the standalone physical 3D warehouse simulator."""
from __future__ import annotations

from pathlib import Path
import sys

SIM_DIR = Path(__file__).resolve().parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from fastapi.testclient import TestClient
from engine import SimConfig, WarehouseSimulator
from server import app
from topology import WarehouseTopology


def test_physical_warehouse_lifecycle_and_constraints():
    topo = WarehouseTopology()
    assert topo.rack_count == 247
    assert topo.belt_length_m > 500.0

    sim = WarehouseSimulator(topo, SimConfig(robots_per_zone=4, buffer_slots_per_zone=6, consolidation_slots=24))
    headway = sim.cfg.carrier_length_m + sim.cfg.safe_gap_m

    # Advance 1500 ticks (300 simulation seconds) and verify physical constraints on every tick
    for _ in range(1500):
        sim.step(1)
        snap = sim.snapshot()
        assert snap["consolidation"]["reserved_slots"] <= snap["consolidation"]["capacity_slots"]
        for z in snap["zones"]:
            assert z["local_claims"] <= z["buffer_slots"]
        belt_pos = sorted(c["position_m"] for c in snap["carriers"] if c["state"] == "ON_BELT")
        for a, b in zip(belt_pos, belt_pos[1:]):
            assert (b - a) >= headway - 0.15

    final = sim.snapshot()
    assert final["metrics"]["completed_orders"] >= 1


def test_local_api_commands_disruptions_and_config():
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/hardware").status_code == 200

        st = client.get("/api/state")
        assert st.status_code == 200
        assert len(st.json()["state"]["robots"]) == 16

        # Inject disruptions & manual order
        r1 = client.post("/api/commands", json={"action": "INJECT", "kind": "ROBOT_FAILURE", "target": "Z1-R1", "duration_s": 20})
        assert r1.status_code == 200
        assert any(r["id"] == "Z1-R1" and r["state"] == "FAILED" for r in r1.json()["state"]["robots"])

        r2 = client.post("/api/commands", json={"action": "INJECT", "kind": "BELT_STOP", "duration_s": 15})
        assert r2.status_code == 200
        assert r2.json()["state"]["belt"]["stopped"] is True

        r3 = client.post("/api/commands", json={"action": "ADD_ORDER", "zones": ["Z1", "Z2", "Z3", "Z4"]})
        assert r3.status_code == 200

        # Reconfigure warehouse capacity cleanly
        r4 = client.post("/api/config", json={"robots_per_zone": 6, "buffer_slots_per_zone": 8, "consolidation_slots": 32, "packing_stations": 5})
        assert r4.status_code == 200
        assert len(r4.json()["state"]["robots"]) == 24
