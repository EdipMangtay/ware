"""Standalone Local FastAPI + WebSocket Server for WareTwin 3D Warehouse Simulator."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import copy
import os
from pathlib import Path
import sys
from time import monotonic
from typing import Any, Literal

SIM_DIR = Path(__file__).resolve().parent
APP_ROOT = SIM_DIR.parent
if str(SIM_DIR) not in sys.path:
    sys.path.insert(0, str(SIM_DIR))

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from engine import SimConfig, WarehouseSimulator
from hardware import HardwareMonitor
from policies import POLICIES, PlannedGwoPolicy
from topology import WarehouseTopology


class ConfigUpdate(BaseModel):
    robots_per_zone: int | None = Field(default=None, ge=1, le=16)
    buffer_slots_per_zone: int | None = Field(default=None, ge=2, le=16)
    consolidation_slots: int | None = Field(default=None, ge=8, le=120)
    packing_stations: int | None = Field(default=None, ge=1, le=5)
    robot_speed_mps: float | None = Field(default=None, ge=0.8, le=6.0)
    belt_speed_mps: float | None = Field(default=None, ge=0.6, le=5.0)
    arrival_interval_s: float | None = Field(default=None, ge=3.0, le=60.0)
    policy: str | None = Field(default=None)
    robot_rule: Literal["earliest_finish", "first_idle"] | None = Field(default=None)
    auto_orders: bool | None = Field(default=None)
    initial_orders: bool | None = Field(default=None)
    max_open_orders: int | None = Field(default=None, ge=1, le=500)
    gwo_population: int | None = Field(default=None, ge=4, le=100)
    gwo_iterations: int | None = Field(default=None, ge=1, le=200)
    gwo_time_budget_s: float | None = Field(default=None, ge=0.05, le=30.0)
    gwo_budget_mode: Literal["wall", "iterations"] | None = Field(default=None)
    gwo_max_evaluations: int | None = Field(default=None, ge=3, le=10000)
    gwo_max_orders_in_plan: int | None = Field(default=None, ge=1, le=500)
    gwo_horizon_s: float | None = Field(default=None, ge=20.0, le=600.0)
    replan_interval_s: float | None = Field(default=None, ge=2.0, le=300.0)
    starvation_guard_s: float | None = Field(default=None, ge=10.0, le=3600.0)
    disruption_scenario: Literal["none", "standard"] | None = Field(default=None)

    @field_validator("policy")
    @classmethod
    def validate_policy(cls, value: str | None) -> str | None:
        if value is not None and value not in POLICIES:
            available = ", ".join(POLICIES.keys())
            raise ValueError(f"Unknown policy '{value}'. Available policies: {available}")
        return value


class SimCommand(BaseModel):
    action: Literal["PLAY", "PAUSE", "STEP", "RESET", "INJECT", "ADD_ORDER"]
    speed: float = Field(default=1.0, ge=0.25, le=8.0)
    ticks: int = Field(default=5, ge=1, le=500)
    kind: Literal["ROBOT_FAILURE", "BELT_STOP", "PACKING_FAILURE"] | None = None
    target: str | None = None
    duration_s: float = Field(default=25.0, ge=1.0, le=600.0)
    zones: list[str] | None = None


class SimRuntime:
    """Real-time simulation loop serving REST and WebSocket clients.

    Non-blocking GWO planning: when a rolling-horizon GWO policy (B3/P1) is active,
    ``defer_planning = True`` prevents ``on_tick()`` from stalling the 20 ms asyncio
    loop. Instead, ``SimRuntime`` clones the simulator state, runs GWO off-thread via
    ``asyncio.to_thread``, and applies the resulting plan under ``self.lock`` if the
    runtime epoch has not reset in the meantime. Headless simulations (tests and
    experiments) keep ``defer_planning = False`` for synchronous, deterministic runs.
    """

    def __init__(self) -> None:
        self.topo = WarehouseTopology()
        self.cfg = SimConfig()
        self._sim_epoch = 0
        self._plan_task: asyncio.Task | None = None
        self.sim = self._build_sim(self.cfg)
        self.paused = False
        self.speed = 1.0
        self.revision = 0
        self.lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        # Warm-start 12 seconds so robots & carriers are already active on launch
        self.sim.step(60)

    def _build_sim(self, cfg: SimConfig) -> WarehouseSimulator:
        sim = WarehouseSimulator(self.topo, cfg)
        if isinstance(sim.policy, PlannedGwoPolicy):
            sim.policy.defer_planning = True
        return sim

    def _cancel_plan_task(self) -> None:
        if self._plan_task and not self._plan_task.done():
            self._plan_task.cancel()
        self._plan_task = None

    def _maybe_schedule_plan(self) -> None:
        """If active policy is a GWO planner and a replan is due, launch worker off-thread."""
        if not isinstance(self.sim.policy, PlannedGwoPolicy):
            return
        if self._plan_task is not None and not self._plan_task.done():
            return
        trigger = self.sim.policy.replan_trigger(self.sim, self.sim.time_s)
        if trigger is None:
            return
        snap_sim = self.sim.clone(record_logs=False)
        policy_copy = copy.deepcopy(self.sim.policy)
        policy_copy.defer_planning = False
        epoch = self._sim_epoch
        self._plan_task = asyncio.create_task(
            self._run_background_plan(snap_sim, policy_copy, trigger, epoch)
        )

    async def _run_background_plan(
        self,
        snap_sim: WarehouseSimulator,
        policy_copy: PlannedGwoPolicy,
        trigger: str,
        epoch: int,
    ) -> None:
        try:
            gwo_res = await asyncio.to_thread(policy_copy.compute_plan, snap_sim)
            async with self.lock:
                if epoch != self._sim_epoch:
                    return
                if isinstance(self.sim.policy, PlannedGwoPolicy):
                    self.sim.policy.apply_plan(self.sim, gwo_res, trigger)
                    self.revision += 1
        except asyncio.CancelledError:
            return
        finally:
            if self._plan_task is asyncio.current_task():
                self._plan_task = None

    def frame(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "paused": self.paused,
            "speed": self.speed,
            "state": self.sim.snapshot(),
        }

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._cancel_plan_task()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        last = monotonic()
        acc = 0.0
        while True:
            await asyncio.sleep(0.02)
            now = monotonic()
            dt, last = min(0.1, now - last), now
            async with self.lock:
                if self.paused:
                    continue
                acc += dt * self.speed
                step_dt = self.sim.cfg.tick_s
                n = min(4, int(acc / step_dt))
                if n > 0:
                    self.sim.step(n)
                    acc -= n * step_dt
                    self.revision += 1
                self._maybe_schedule_plan()

    async def reset(self, new_cfg: SimConfig | None = None) -> dict[str, Any]:
        async with self.lock:
            self._cancel_plan_task()
            self._sim_epoch += 1
            if new_cfg is not None:
                self.cfg = new_cfg
            self.sim = self._build_sim(self.cfg)
            self.sim.step(40)
            self.revision += 1
            return self.frame()

    async def command(self, cmd: SimCommand) -> dict[str, Any]:
        async with self.lock:
            if cmd.action == "PLAY":
                self.paused = False
                self.speed = cmd.speed
            elif cmd.action == "PAUSE":
                self.paused = True
            elif cmd.action == "STEP":
                self.paused = True
                self.sim.step(cmd.ticks)
                self._maybe_schedule_plan()
            elif cmd.action == "RESET":
                self._cancel_plan_task()
                self._sim_epoch += 1
                self.sim = self._build_sim(self.cfg)
                self.sim.step(40)
            elif cmd.action == "INJECT":
                if not cmd.kind:
                    raise ValueError("Missing disruption kind")
                self.sim.inject(cmd.kind, cmd.target, cmd.duration_s)
            elif cmd.action == "ADD_ORDER":
                self.sim.add_order(cmd.zones or ["Z1", "Z2", "Z3", "Z4"])
            self.revision += 1
            return self.frame()


runtime = SimRuntime()
hw = HardwareMonitor()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await runtime.start()
    yield
    await runtime.stop()


app = FastAPI(title="WareTwin Standalone 3D Warehouse Simulator", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health():
    return {"status": "ok", "simulator": "WareTwin 3D Warehouse Simulator"}


@app.get("/api/hardware")
async def hardware():
    return await asyncio.to_thread(hw.snapshot)


@app.get("/api/policies")
async def get_policies():
    async with runtime.lock:
        return {
            "available": list(POLICIES.keys()),
            "active": runtime.cfg.policy,
        }


@app.get("/api/state")
async def get_state():
    async with runtime.lock:
        return runtime.frame()


@app.get("/api/orders")
async def get_orders(order_id: str | None = None):
    async with runtime.lock:
        return runtime.sim.order_tracking_view(order_id=order_id)


@app.get("/api/decisions")
async def get_decisions(limit: int = 120):
    async with runtime.lock:
        return runtime.sim.decision_review_view(limit=limit)


@app.post("/api/commands")
async def post_command(body: SimCommand):
    try:
        return await runtime.command(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/config")
async def update_config(body: ConfigUpdate):
    next_policy = body.policy if body.policy is not None else runtime.cfg.policy
    if body.starvation_guard_s is not None:
        next_guard: float | None = body.starvation_guard_s
    elif body.policy is not None and body.policy != runtime.cfg.policy:
        # Reset implicit policy default guard when switching policies so e.g. P1g -> B1 disables guard
        next_guard = None
    else:
        next_guard = runtime.cfg.starvation_guard_s

    if body.disruption_scenario is not None:
        next_disruption: str | None = None if body.disruption_scenario == "none" else body.disruption_scenario
    else:
        next_disruption = runtime.cfg.disruption_scenario

    cfg = SimConfig(
        robots_per_zone=body.robots_per_zone if body.robots_per_zone is not None else runtime.cfg.robots_per_zone,
        buffer_slots_per_zone=body.buffer_slots_per_zone if body.buffer_slots_per_zone is not None else runtime.cfg.buffer_slots_per_zone,
        consolidation_slots=body.consolidation_slots if body.consolidation_slots is not None else runtime.cfg.consolidation_slots,
        packing_stations=body.packing_stations if body.packing_stations is not None else runtime.cfg.packing_stations,
        robot_speed_mps=body.robot_speed_mps if body.robot_speed_mps is not None else runtime.cfg.robot_speed_mps,
        belt_speed_mps=body.belt_speed_mps if body.belt_speed_mps is not None else runtime.cfg.belt_speed_mps,
        arrival_interval_s=body.arrival_interval_s if body.arrival_interval_s is not None else runtime.cfg.arrival_interval_s,
        policy=next_policy,
        robot_rule=body.robot_rule if body.robot_rule is not None else runtime.cfg.robot_rule,
        auto_orders=body.auto_orders if body.auto_orders is not None else runtime.cfg.auto_orders,
        initial_orders=body.initial_orders if body.initial_orders is not None else runtime.cfg.initial_orders,
        max_open_orders=body.max_open_orders if body.max_open_orders is not None else runtime.cfg.max_open_orders,
        gwo_population=body.gwo_population if body.gwo_population is not None else runtime.cfg.gwo_population,
        gwo_iterations=body.gwo_iterations if body.gwo_iterations is not None else runtime.cfg.gwo_iterations,
        gwo_time_budget_s=body.gwo_time_budget_s if body.gwo_time_budget_s is not None else runtime.cfg.gwo_time_budget_s,
        gwo_budget_mode=body.gwo_budget_mode if body.gwo_budget_mode is not None else runtime.cfg.gwo_budget_mode,
        gwo_max_evaluations=body.gwo_max_evaluations if body.gwo_max_evaluations is not None else runtime.cfg.gwo_max_evaluations,
        gwo_max_orders_in_plan=body.gwo_max_orders_in_plan if body.gwo_max_orders_in_plan is not None else runtime.cfg.gwo_max_orders_in_plan,
        gwo_horizon_s=body.gwo_horizon_s if body.gwo_horizon_s is not None else runtime.cfg.gwo_horizon_s,
        replan_interval_s=body.replan_interval_s if body.replan_interval_s is not None else runtime.cfg.replan_interval_s,
        starvation_guard_s=next_guard,
        disruption_scenario=next_disruption,
        seed=runtime.cfg.seed,
        event_log_limit=runtime.cfg.event_log_limit,
        decision_log_limit=runtime.cfg.decision_log_limit,
    )
    return await runtime.reset(cfg)


@app.websocket("/ws/sim")
async def ws_sim(ws: WebSocket):
    await ws.accept()
    last_rev = -1
    try:
        while True:
            if runtime.revision != last_rev:
                async with runtime.lock:
                    frame = runtime.frame()
                    last_rev = runtime.revision
                await ws.send_json(frame)
            await asyncio.sleep(0.02)
    except WebSocketDisconnect:
        return


# Serve Built Production 3D Frontend Bundle
FRONTEND_DIST = APP_ROOT / "frontend" / "dist"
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
