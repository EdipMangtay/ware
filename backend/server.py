"""WareTwin Desktop Studio — Standalone Authoritative Local Simulation Engine.

Single source of truth for all scientific simulation, multi-agent coordination,
GWO optimization, hard physical invariants, multi-core parallel experiments,
real-time RTX 5070 hardware monitoring, NVIDIA Warp GPU batch lab, and OpenUSD
live stage export. Zero legacy commerce or storefront dependencies.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
import csv
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
from time import monotonic
from typing import Any
import uuid
from zipfile import ZIP_DEFLATED, ZipFile

DESKTOP_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(DESKTOP_ROOT / "packages"), str(DESKTOP_ROOT / "backend"), str(DESKTOP_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from contracts.research import CatalogResponse, Command, CreateSession, SessionFrame
from diagnostics import (
    build_scenario_with_stress,
    compute_agent_orchestration_payload,
    compute_workload_telemetry,
    enrich_diagnostics_with_realized,
    list_available_scenarios,
    list_warehouse_profiles,
    resolve_scenario_path,
    step_engine_with_diagnostics,
)
from gpu_warp_service import run_warp_gpu_benchmark
from hardware_monitor import HardwareMonitor
from openusd_service import export_live_openusd_stage, openusd_status
from parallel_experiments import ParallelExperimentManager
from visualization_bridge.capabilities import detect_host_capabilities
from visualization_bridge.hub import VisualizationBridgeHub
from visualization_bridge.state_mapper import build_bridge_snapshot
from warehouse_core.policies import INTERRUPTION_MODES, INTERRUPTION_MODE_SPECS, POLICIES, POLICY_SPECS
from warehouse_core.prediction import PREDICTORS
from warehouse_core.simulation.engine import Simulation
from warehouse_core.telemetry.artifacts import save_run, version_info


class DesktopSession:
    def __init__(self, request: CreateSession, output_dir: Path, version: dict[str, Any]) -> None:
        path = resolve_scenario_path(DESKTOP_ROOT, request.scenario)
        if path is None:
            raise ValueError(f"Unknown scenario: {request.scenario}")
        self.id = uuid.uuid4().hex[:12]
        stress = request.stress_config.model_dump(exclude_none=True) if request.stress_config else None
        self.scenario = build_scenario_with_stress(
            path,
            request.scenario_seed,
            warehouse_profile=request.warehouse_profile or "large_warehouse_v1",
            planning_horizon_s=request.planning_horizon_s,
            replan_s=request.replan_s,
            commitment_s=request.commitment_s,
            stress_config=stress,
        )
        self.request = request
        self.engine = self._new_engine()
        self.diagnostics: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.paused = True
        self.speed = 1.0
        self.accumulator = 0.0
        self.revision = 0
        self.generation = 0
        self.lock = asyncio.Lock()
        self.worker: asyncio.Task | None = None
        self.error: str | None = None
        self.commands: list[dict[str, Any]] = []
        self.seen: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.last_access = monotonic()
        self.output_dir = output_dir
        self.version = version

    def _new_engine(self) -> Simulation:
        r = self.request
        return Simulation(
            self.scenario,
            r.policy,
            r.algorithm_seed,
            r.search_budget,
            r.time_limit_ms,
            population_size=r.population_size,
            interruption_mode=r.interruption_mode,
            predictor=r.predictor,
        )

    def _step_one(self) -> None:
        step_engine_with_diagnostics(self.engine, self.diagnostics, max_entries=80)

    def _step_bounded(self, count: int) -> int:
        stepped = 0
        for _ in range(count):
            if self.engine.finished or self.engine.now >= self.scenario.horizon_s:
                break
            self._step_one()
            stepped += 1
            if self.engine.finished or self.engine.now >= self.scenario.horizon_s:
                break
        return stepped

    def frame(self) -> dict[str, Any]:
        self.last_access = monotonic()
        return SessionFrame(
            session_id=self.id,
            revision=self.revision,
            generation=self.generation,
            paused=self.paused,
            speed=self.speed,
            error=self.error,
            state=self.engine.snapshot(),
        ).model_dump()

    def diagnostics_payload(self) -> dict[str, Any]:
        self.last_access = monotonic()
        return {
            "session_id": self.id,
            "revision": self.revision,
            "generation": self.generation,
            "time_s": self.engine.now,
            "policy": self.engine.policy,
            "interruption_mode": self.engine.interruption_mode,
            "predictor": self.engine.predictor_name,
            "workload": compute_workload_telemetry(self.engine),
            "agent_orchestration": compute_agent_orchestration_payload(self.engine),
            "decisions": enrich_diagnostics_with_realized(self.diagnostics, self.engine),
        }

    async def command(self, cmd: Command) -> dict[str, Any]:
        async with self.lock:
            body = cmd.model_dump()
            if cmd.command_id in self.seen:
                if self.seen[cmd.command_id] != body:
                    raise ValueError("command_id already used with different payload")
                return self.frame()

            at = self.engine.now
            action = cmd.action
            if action == "STEP":
                if not self.paused:
                    self.paused = True
                    self.accumulator = 0.0
                await asyncio.to_thread(self._step_bounded, cmd.ticks)
            elif action == "PLAY":
                if self.error:
                    raise ValueError("Reset session after simulation error")
                self.paused = False
                self.speed = cmd.speed
                self.accumulator = 0.0
            elif action == "PAUSE":
                self.paused = True
                self.accumulator = 0.0
            elif action == "RESET":
                self.engine = self._new_engine()
                self.diagnostics.clear()
                self.paused = True
                self.accumulator = 0.0
                self.error = None
                self.generation += 1
                self.commands = []
                if self.worker is None or self.worker.done():
                    self.worker = asyncio.create_task(self.run())
            elif action == "INJECT":
                self.engine.inject(cmd.kind, cmd.target, cmd.duration_s)
            elif action == "SET_POLICY":
                self.engine.policy = cmd.policy
                if cmd.interruption_mode is not None:
                    self.engine.interruption_mode = cmd.interruption_mode
                self.engine.request_replan("policy_changed")
            elif action == "ADD_ORDER":
                if cmd.order_id in {o["id"] for o in self.scenario.orders}:
                    raise ValueError("Order ID already exists in scenario")
                self.engine.add_order(
                    {
                        "id": cmd.order_id,
                        "zones": cmd.zones,
                        "arrival_s": self.engine.now,
                        "due_s": self.engine.now + cmd.due_after_s,
                    }
                )

            self.commands.append({"at_s": at, "generation": self.generation, **body})
            self.seen[cmd.command_id] = body
            if len(self.seen) > 4096:
                self.seen.popitem(last=False)
            self.revision += 1
            return self.frame()

    async def run(self) -> None:
        last = monotonic()
        try:
            while True:
                await asyncio.sleep(0.016)
                current = monotonic()
                dt, last = min(0.15, current - last), current
                async with self.lock:
                    if self.paused:
                        continue
                    self.accumulator += dt * self.speed
                    # Advance 1 tick cleanly at normal speeds so every WebSocket frame arrives at steady cadence
                    max_burst = 1 if self.speed <= 4.0 else 4
                    count = min(max_burst, int(self.accumulator / self.engine.config.tick_s))
                    if count:
                        stepped = await asyncio.to_thread(self._step_bounded, count)
                        self.accumulator = max(0.0, self.accumulator - stepped * self.engine.config.tick_s)
                        if stepped:
                            self.revision += 1
                        if self.engine.finished or self.engine.now >= self.scenario.horizon_s:
                            self.paused = True
                            self.accumulator = 0.0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self.paused = True
            self.revision += 1


class DesktopRegistry:
    def __init__(self) -> None:
        self.sessions: dict[str, DesktopSession] = {}
        self.output_dir = DESKTOP_ROOT / "results" / "live"
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.version = version_info(DESKTOP_ROOT)
        self._lock = asyncio.Lock()

    async def create(self, req: CreateSession) -> DesktopSession:
        async with self._lock:
            # Keep desktop memory tidy (max 4 concurrent sessions)
            while len(self.sessions) >= 4:
                oldest = min(self.sessions.values(), key=lambda s: s.last_access)
                await self._delete_unlocked(oldest.id)
            s = DesktopSession(req, self.output_dir, self.version)
            self.sessions[s.id] = s
            s.worker = asyncio.create_task(s.run())
            return s

    async def _delete_unlocked(self, sid: str) -> None:
        s = self.sessions.pop(sid, None)
        if s is None:
            return
        async with s.lock:
            s.paused = True
            if s.worker:
                s.worker.cancel()
        if s.worker:
            try:
                await s.worker
            except asyncio.CancelledError:
                pass

    async def delete(self, sid: str) -> None:
        async with self._lock:
            await self._delete_unlocked(sid)

    async def close(self) -> None:
        async with self._lock:
            for sid in list(self.sessions):
                await self._delete_unlocked(sid)


class ExperimentStartBody(BaseModel):
    scenario: str = Field(default="large_balanced", pattern=r"^[a-z0-9_]+$")
    warehouse_profile: str = Field(default="large_warehouse_v1")
    policies: list[str] = Field(
        default_factory=lambda: ["fifo", "order_aware", "gwo_conveyor", "local_search", "gwo_integrated"]
    )
    include_h3_repair: bool = True
    seeds: int = Field(default=5, ge=1, le=30)
    seed_start: int = Field(default=1001, ge=1, le=100000)
    search_budget: int = Field(default=8, ge=1, le=64)
    workers: int | None = Field(default=None, ge=1, le=14)


class WarpBenchmarkBody(BaseModel):
    session_id: str | None = None
    batch_sizes: list[int] | None = None


class OpenUsdExportBody(BaseModel):
    filename: str | None = None


registry = DesktopRegistry()
hw_monitor = HardwareMonitor(cache_ttl_s=0.8)
exp_manager = ParallelExperimentManager()
bridge_hub = VisualizationBridgeHub()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    await registry.close()


app = FastAPI(title="WareTwin Desktop Studio Engine", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_session(sid: str) -> DesktopSession:
    s = registry.sessions.get(sid)
    if s is None:
        raise HTTPException(404, "Unknown simulation session")
    return s


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "engine": "WareTwin Desktop Studio",
        "schema_version": "2.0",
        "desktop_root": str(DESKTOP_ROOT),
        "cpu_workers_max": exp_manager.max_workers,
    }


@app.get("/api/hardware")
async def hardware():
    return await asyncio.to_thread(hw_monitor.snapshot)


@app.get("/api/catalog", response_model=CatalogResponse)
async def catalog():
    return CatalogResponse(
        schema_version="2.0",
        policies=list(POLICIES),
        policy_details=[spec.to_dict() for spec in POLICY_SPECS],
        interruption_modes=list(INTERRUPTION_MODES),
        interruption_mode_details=[spec.to_dict() for spec in INTERRUPTION_MODE_SPECS],
        predictors=list(PREDICTORS),
        scenarios=list_available_scenarios(DESKTOP_ROOT),
        warehouse_profiles=list_warehouse_profiles(),
    )


@app.post("/api/sessions", response_model=SessionFrame, status_code=201)
async def create_session(body: CreateSession):
    try:
        session = await registry.create(body)
        return session.frame()
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/sessions/{sid}", response_model=SessionFrame)
async def get_session(sid: str):
    s = _get_session(sid)
    async with s.lock:
        return s.frame()


@app.get("/api/sessions/{sid}/diagnostics")
async def get_diagnostics(sid: str):
    s = _get_session(sid)
    async with s.lock:
        return s.diagnostics_payload()


@app.post("/api/sessions/{sid}/commands", response_model=SessionFrame)
async def run_command(sid: str, body: Command):
    try:
        return await _get_session(sid).command(body)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.delete("/api/sessions/{sid}", status_code=204)
async def delete_session(sid: str):
    _get_session(sid)
    await registry.delete(sid)


@app.websocket("/ws/sessions/{sid}")
async def session_ws(ws: WebSocket, sid: str):
    if sid not in registry.sessions:
        await ws.close(code=4404)
        return
    await ws.accept()
    last_rev = -1
    last_gen = -1
    try:
        while sid in registry.sessions:
            s = registry.sessions[sid]
            if s.revision != last_rev or s.generation != last_gen:
                async with s.lock:
                    frame = s.frame()
                    last_rev = s.revision
                    last_gen = s.generation
                await ws.send_json(frame)
            await asyncio.sleep(0.016)
    except WebSocketDisconnect:
        return
    except Exception:
        return


@app.get("/api/sessions/{sid}/export/json")
async def export_session_json(sid: str):
    s = _get_session(sid)
    async with s.lock:
        payload = {
            "session_id": s.id,
            "generation": s.generation,
            "revision": s.revision,
            "hardware": hw_monitor.snapshot(),
            "version": s.version,
            "snapshot": s.engine.snapshot(),
            "diagnostics": s.diagnostics_payload(),
        }
    return Response(
        json.dumps(payload, indent=2).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="waretwin-session-{sid}.json"'},
    )


@app.get("/api/sessions/{sid}/export/csv")
async def export_session_csv(sid: str):
    s = _get_session(sid)
    async with s.lock:
        snap = s.engine.snapshot()
    buf = StringIO()
    orders = snap.get("orders", [])
    fields = [
        "id",
        "status",
        "arrival_s",
        "due_s",
        "admitted_s",
        "ready_for_packing_s",
        "packing_started_s",
        "packing_station_id",
        "completed_s",
        "completion_duration_s",
        "item_count",
        "missing_count",
        "wait_reason",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for o in orders:
        comp = o.get("completed_s")
        arr = o.get("arrival_s", 0.0)
        writer.writerow(
            {
                "id": o.get("id"),
                "status": o.get("status"),
                "arrival_s": arr,
                "due_s": o.get("due_s"),
                "admitted_s": o.get("admitted_s"),
                "ready_for_packing_s": o.get("ready_for_packing_s"),
                "packing_started_s": o.get("packing_started_s"),
                "packing_station_id": o.get("packing_station_id"),
                "completed_s": comp,
                "completion_duration_s": round(comp - arr, 2) if comp is not None else "",
                "item_count": len(o.get("item_ids", [])),
                "missing_count": len(o.get("missing_item_ids", [])),
                "wait_reason": o.get("wait_reason") or "",
            }
        )
    return Response(
        buf.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="waretwin-orders-{sid}.csv"'},
    )


@app.get("/api/sessions/{sid}/export/zip")
async def export_session_zip(sid: str):
    s = _get_session(sid)
    async with s.lock:
        with tempfile.TemporaryDirectory(prefix="waretwin-desktop-zip-") as tmp:
            d = Path(tmp) / "run"
            save_run(s.engine, d, s.version)
            (d / "commands.jsonl").write_text("".join(json.dumps(c) + "\n" for c in s.commands), encoding="utf-8")
            out = BytesIO()
            with ZipFile(out, "w", ZIP_DEFLATED) as zf:
                for p in sorted(d.iterdir()):
                    zf.write(p, p.name)
            return Response(
                out.getvalue(),
                media_type="application/zip",
                headers={"Content-Disposition": f'attachment; filename="waretwin-archive-{sid}.zip"'},
            )


@app.post("/api/sessions/{sid}/export/usd")
async def export_session_usd(sid: str, body: OpenUsdExportBody | None = None):
    s = _get_session(sid)
    async with s.lock:
        snap = s.engine.snapshot()
        gen, rev = s.generation, s.revision
    try:
        return await asyncio.to_thread(
            export_live_openusd_stage,
            sid,
            gen,
            rev,
            snap,
            filename=body.filename if body else None,
        )
    except Exception as exc:
        raise HTTPException(500, f"OpenUSD export failed: {type(exc).__name__}: {exc}") from exc


@app.get("/api/openusd/status")
async def get_openusd_status():
    return await asyncio.to_thread(openusd_status)


# ------------------------------------------------------------------
# 14-Core Parallel Multi-Seed Experiment Studio
# ------------------------------------------------------------------
@app.post("/api/experiments/start", status_code=202)
async def start_experiment(body: ExperimentStartBody):
    try:
        return exp_manager.start_experiment(
            scenario=body.scenario,
            warehouse_profile=body.warehouse_profile,
            policies=body.policies,
            include_h3_repair=body.include_h3_repair,
            seeds=body.seeds,
            seed_start=body.seed_start,
            search_budget=body.search_budget,
            workers=body.workers,
        )
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/experiments")
async def list_experiments():
    return {"max_workers": exp_manager.max_workers, "jobs": exp_manager.list_jobs()}


@app.get("/api/experiments/{job_id}")
async def get_experiment(job_id: str):
    job = exp_manager.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Unknown experiment job")
    return job


@app.get("/api/experiments/{job_id}/export/{fmt}")
async def export_experiment(job_id: str, fmt: str):
    try:
        data, media, fname = exp_manager.export_job(job_id, fmt)
        return Response(
            data,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# ------------------------------------------------------------------
# NVIDIA Warp CUDA (RTX 5070 sm_120) Compute Lab
# ------------------------------------------------------------------
@app.post("/api/gpu/warp-benchmark")
async def warp_benchmark(body: WarpBenchmarkBody):
    snap = None
    if body.session_id and body.session_id in registry.sessions:
        s = registry.sessions[body.session_id]
        async with s.lock:
            snap = s.engine.snapshot()
    try:
        return await asyncio.to_thread(run_warp_gpu_benchmark, snap, body.batch_sizes)
    except Exception as exc:
        raise HTTPException(500, f"NVIDIA Warp benchmark failed: {type(exc).__name__}: {exc}") from exc


# ------------------------------------------------------------------
# Optional NVIDIA Omniverse Kit RTX Bridge Endpoints
# ------------------------------------------------------------------
@app.get("/api/visualization/capabilities")
async def vis_capabilities():
    return await asyncio.to_thread(detect_host_capabilities, probe_remote=True)


@app.websocket("/api/visualization/sessions/{sid}/bridge")
async def vis_bridge_ws(ws: WebSocket, sid: str):
    if sid not in registry.sessions:
        await ws.close(code=4404)
        return
    await ws.accept()
    seq = 0
    last_rev = -1
    last_gen = -1
    try:
        while sid in registry.sessions:
            s = registry.sessions[sid]
            if s.revision != last_rev or s.generation != last_gen:
                async with s.lock:
                    frame = s.frame()
                    gen, rev = s.generation, s.revision
                seq += 1
                msg = build_bridge_snapshot(frame, sequence=seq)
                await ws.send_json(msg)
                last_rev, last_gen = rev, gen
            await asyncio.sleep(0.05)
    except WebSocketDisconnect:
        return


# ------------------------------------------------------------------
# Serve Production Desktop Frontend Bundle (when built in frontend/dist)
# ------------------------------------------------------------------
FRONTEND_DIST = DESKTOP_ROOT / "frontend" / "dist"
if FRONTEND_DIST.is_dir():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.startswith(("api/", "ws/")):
            raise HTTPException(404, "Not found")
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST / "index.html"))


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("WARETWIN_PORT", "8765"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
