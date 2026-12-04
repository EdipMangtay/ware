"""End-to-end verification tests for WareTwin Desktop Studio local engine."""
from __future__ import annotations

from pathlib import Path
import sys

DESKTOP_ROOT = Path(__file__).resolve().parents[1]
for p in (str(DESKTOP_ROOT / "packages"), str(DESKTOP_ROOT / "backend"), str(DESKTOP_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fastapi.testclient import TestClient
from server import app


def test_health_hardware_and_catalog():
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        hw = client.get("/api/hardware")
        assert hw.status_code == 200
        data = hw.json()
        assert data["host"]["cpu_logical"] >= 1
        assert data["accelerators"]["openusd_available"] is True
        assert data["accelerators"]["warp_available"] is True

        cat = client.get("/api/catalog")
        assert cat.status_code == 200
        cj = cat.json()
        assert set(cj["policies"]) == {"fifo", "order_aware", "gwo_conveyor", "local_search", "gwo_integrated"}
        assert "large_balanced" in cj["scenarios"]


def test_authoritative_session_disruptions_and_openusd_export():
    with TestClient(app) as client:
        res = client.post(
            "/api/sessions",
            json={
                "scenario": "large_balanced",
                "warehouse_profile": "large_warehouse_v1",
                "policy": "gwo_integrated",
                "interruption_mode": "replanning",
                "scenario_seed": 5001,
                "search_budget": 6,
            },
        )
        assert res.status_code == 201, res.text
        frame = res.json()
        sid = frame["session_id"]
        assert frame["state"]["topology"]["rack_count"] == 247

        # Step 10 ticks
        st = client.post(f"/api/sessions/{sid}/commands", json={"command_id": "c1", "action": "STEP", "ticks": 10})
        assert st.status_code == 200
        assert st.json()["state"]["tick"] == 10

        # Inject robot failure + belt stop + manual order
        r_fail = client.post(
            f"/api/sessions/{sid}/commands",
            json={"command_id": "c2", "action": "INJECT", "kind": "ROBOT_FAILURE", "target": "Z1-R1", "duration_s": 25},
        )
        assert r_fail.status_code == 200
        r_belt = client.post(
            f"/api/sessions/{sid}/commands",
            json={"command_id": "c3", "action": "INJECT", "kind": "BELT_STOP", "target": None, "duration_s": 10},
        )
        assert r_belt.status_code == 200
        assert r_belt.json()["state"]["belt"]["stopped"] is True

        # Switch policy live to H3 simple_repair
        r_pol = client.post(
            f"/api/sessions/{sid}/commands",
            json={"command_id": "c4", "action": "SET_POLICY", "policy": "gwo_integrated", "interruption_mode": "simple_repair"},
        )
        assert r_pol.status_code == 200

        # Export live OpenUSD stage (.usda)
        usd = client.post(f"/api/sessions/{sid}/export/usd", json={"filename": "test_live_export.usda"})
        assert usd.status_code == 200, usd.text
        uj = usd.json()
        assert uj["ok"] is True
        assert uj["instanced_count"] >= 247
        assert Path(uj["output_path"]).is_file()

        # Verify CSV/JSON/ZIP exports
        assert client.get(f"/api/sessions/{sid}/export/csv").status_code == 200
        assert client.get(f"/api/sessions/{sid}/export/json").status_code == 200
        assert client.get(f"/api/sessions/{sid}/export/zip").status_code == 200

        client.delete(f"/api/sessions/{sid}")


def test_nvidia_warp_rtx_benchmark_and_parallel_experiment():
    with TestClient(app) as client:
        wb = client.post("/api/gpu/warp-benchmark", json={"batch_sizes": [8, 128, 1024]})
        assert wb.status_code == 200, wb.text
        wj = wb.json()
        assert len(wj["batched_objective_j"]) == 3
        for row in wj["batched_objective_j"]:
            assert row["best_candidate_parity"] is True
            assert row["gpu_deterministic_replay"] is True
            assert row["gpu_violations"] == 0

        # Parallel multi-core paired experiment (B1 vs P1, 2 seeds, fast benchmark_4zone)
        exp = client.post(
            "/api/experiments/start",
            json={
                "scenario": "balanced",
                "warehouse_profile": "benchmark_4zone",
                "policies": ["fifo", "gwo_integrated"],
                "include_h3_repair": False,
                "seeds": 2,
                "seed_start": 1001,
                "search_budget": 6,
                "workers": 4,
            },
        )
        assert exp.status_code == 202, exp.text
        jid = exp.json()["job_id"]

        import time
        deadline = time.time() + 60
        job = exp.json()
        while job["status"] == "running" and time.time() < deadline:
            time.sleep(0.5)
            job = client.get(f"/api/experiments/{jid}").json()
        assert job["status"] == "completed", job
        assert job["completed_runs"] == 4
        assert len(job["summary"]["arms"]) == 2
        assert len(job["summary"]["paired_comparisons"]) >= 1
