"""Deterministic OpenUSD Industrial Warehouse Authoring & Validation Pipeline.

Generates WareTwin's layered, instanced, physically-based OpenUSD warehouse stage
directly from `shared/layouts/large.json` (`waretwin-large-conveyor-v2`, 180 x 120 x 14 m,
247 racks, 24 perimeter/induction/exit conveyors, SORT-01..05, PACK-01..05, 16 chargers,
4 docks, walkways, structural columns, roof trusses, high-bay lighting, and cutaway variant).

Conventions:
- Up axis: Y (`UsdGeom.Tokens.y`)
- Linear units: Metric meters (`metersPerUnit = 1.0`) — 1:1 parity with Python `warehouse_core`
- Every operational prim carries:
    * `custom string waretwin:resourceId`
    * `custom string waretwin:resourceKind`
    * `custom string waretwin:assetRole = "operational"`
- Every decorative architectural prim carries:
    * `custom string waretwin:assetRole = "decorative"`
  ensuring decorative assets are never mistaken for simulated operational resources.

Usage:
    .venv-nvidia/Scripts/python.exe assets/usd/generate_warehouse_usd.py --validate
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LAYOUT = REPO_ROOT / "shared" / "layouts" / "large.json"
USD_ROOT = Path(__file__).resolve().parent
LAYERS_DIR = USD_ROOT / "layers"
PROTO_DIR = USD_ROOT / "prototypes"

ZONE_META = {
    "ZONE_A": ("Z1", "Zone 1", (0.051, 0.580, 0.533), "IND-A", (-4.0, 1.05, 20.5), (2.5, 20.5)),
    "ZONE_B": ("Z2", "Zone 2", (0.851, 0.467, 0.024), "IND-B", (184.0, 1.05, 20.5), (177.5, 20.5)),
    "ZONE_C": ("Z3", "Zone 3", (0.020, 0.588, 0.412), "IND-C", (-4.0, 1.05, 92.5), (2.5, 92.5)),
    "ZONE_D": ("Z4", "Zone 4", (0.486, 0.227, 0.929), "IND-D", (184.0, 1.05, 92.5), (177.5, 92.5)),
}


def _safe_name(raw: str) -> str:
    out = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in raw)
    return f"N_{out}" if out and out[0].isdigit() else (out or "Prim")


def _tag_prim(
    prim: Usd.Prim,
    *,
    role: str,
    resource_id: str | None = None,
    resource_kind: str | None = None,
    extra: dict[str, str] | None = None,
) -> None:
    prim.CreateAttribute("waretwin:assetRole", Sdf.ValueTypeNames.String, custom=True).Set(role)
    if resource_id is not None:
        prim.CreateAttribute("waretwin:resourceId", Sdf.ValueTypeNames.String, custom=True).Set(resource_id)
    if resource_kind is not None:
        prim.CreateAttribute("waretwin:resourceKind", Sdf.ValueTypeNames.String, custom=True).Set(resource_kind)
    if extra:
        for k, v in extra.items():
            prim.CreateAttribute(f"waretwin:{k}", Sdf.ValueTypeNames.String, custom=True).Set(v)


def _init_stage(path: Path) -> Usd.Stage:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    return stage


def _define_box(
    stage: Usd.Stage,
    prim_path: str,
    *,
    translate: tuple[float, float, float],
    scale: tuple[float, float, float],
    rotate_y_deg: float = 0.0,
    material_path: str | None = None,
    display_color: tuple[float, float, float] | None = None,
) -> UsdGeom.Cube:
    cube = UsdGeom.Cube.Define(stage, prim_path)
    cube.CreateSizeAttr(1.0)
    cube.CreateExtentAttr([Gf.Vec3f(-0.5, -0.5, -0.5), Gf.Vec3f(0.5, 0.5, 0.5)])
    xapi = UsdGeom.XformCommonAPI(cube)
    xapi.SetTranslate(Gf.Vec3d(*translate))
    if abs(rotate_y_deg) > 1e-4:
        xapi.SetRotate(Gf.Vec3f(0.0, float(rotate_y_deg), 0.0))
    xapi.SetScale(Gf.Vec3f(*scale))
    if display_color is not None:
        cube.CreateDisplayColorAttr([Gf.Vec3f(*display_color)])
    if material_path:
        mat_prim = stage.GetPrimAtPath(material_path)
        if mat_prim:
            UsdShade.MaterialBindingAPI.Apply(cube.GetPrim()).Bind(UsdShade.Material(mat_prim))
        else:
            rel = cube.GetPrim().CreateRelationship("material:binding", custom=False)
            rel.SetTargets([Sdf.Path(material_path)])
    return cube


def _define_cylinder(
    stage: Usd.Stage,
    prim_path: str,
    *,
    radius: float,
    height: float,
    translate: tuple[float, float, float],
    axis: str = "Y",
    material_path: str | None = None,
    display_color: tuple[float, float, float] | None = None,
) -> UsdGeom.Cylinder:
    cyl = UsdGeom.Cylinder.Define(stage, prim_path)
    cyl.CreateRadiusAttr(radius)
    cyl.CreateHeightAttr(height)
    cyl.CreateAxisAttr(axis)
    h2 = height * 0.5
    cyl.CreateExtentAttr([Gf.Vec3f(-radius, -h2, -radius), Gf.Vec3f(radius, h2, radius)])
    UsdGeom.XformCommonAPI(cyl).SetTranslate(Gf.Vec3d(*translate))
    if display_color is not None:
        cyl.CreateDisplayColorAttr([Gf.Vec3f(*display_color)])
    if material_path:
        rel = cyl.GetPrim().CreateRelationship("material:binding", custom=False)
        rel.SetTargets([Sdf.Path(material_path)])
    return cyl


def _create_pbr_material(
    stage: Usd.Stage,
    path: str,
    *,
    color: tuple[float, float, float],
    roughness: float = 0.55,
    metallic: float = 0.0,
    opacity: float = 1.0,
    emissive: tuple[float, float, float] | None = None,
    ior: float = 1.5,
) -> UsdShade.Material:
    mat = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, f"{path}/PreviewSurface")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(roughness))
    shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(metallic))
    shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(opacity))
    shader.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(float(ior))
    if emissive is not None:
        shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emissive))
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return mat


_MAT_SPECS: dict[str, dict[str, Any]] = {
    "ConcreteFloor": dict(color=(0.38, 0.41, 0.43), roughness=0.78, metallic=0.04),
    "ExteriorApron": dict(color=(0.24, 0.27, 0.29), roughness=0.88, metallic=0.02),
    "WallCladding": dict(color=(0.48, 0.53, 0.57), roughness=0.62, metallic=0.28),
    "RoofDeck": dict(color=(0.32, 0.37, 0.41), roughness=0.68, metallic=0.35),
    "StructuralSteel": dict(color=(0.23, 0.30, 0.35), roughness=0.42, metallic=0.78),
    "RackUprightBlue": dict(color=(0.11, 0.28, 0.46), roughness=0.38, metallic=0.62),
    "RackBeamOrange": dict(color=(0.86, 0.41, 0.08), roughness=0.36, metallic=0.45),
    "PalletWood": dict(color=(0.64, 0.49, 0.31), roughness=0.82, metallic=0.02),
    "CartonBrown": dict(color=(0.76, 0.59, 0.36), roughness=0.76, metallic=0.0),
    "ConveyorBeltRubber": dict(color=(0.17, 0.21, 0.24), roughness=0.72, metallic=0.12),
    "ConveyorBeltStopped": dict(color=(0.48, 0.14, 0.19), roughness=0.68, metallic=0.14),
    "ConveyorRailGold": dict(color=(0.80, 0.65, 0.36), roughness=0.35, metallic=0.76),
    "ConveyorRailSteel": dict(color=(0.56, 0.63, 0.67), roughness=0.38, metallic=0.74),
    "ConveyorLegDark": dict(color=(0.22, 0.30, 0.34), roughness=0.46, metallic=0.68),
    "WorkbenchTop": dict(color=(0.70, 0.75, 0.75), roughness=0.45, metallic=0.35),
    "WorkbenchCabinet": dict(color=(0.19, 0.31, 0.38), roughness=0.48, metallic=0.42),
    "ChargerBody": dict(color=(0.20, 0.31, 0.36), roughness=0.40, metallic=0.58),
    "RobotChassis": dict(color=(0.15, 0.20, 0.25), roughness=0.34, metallic=0.68),
    "RobotShell": dict(color=(0.86, 0.90, 0.93), roughness=0.28, metallic=0.22),
    "RobotAccentTeal": dict(color=(0.08, 0.72, 0.65), roughness=0.30, metallic=0.25, emissive=(0.05, 0.45, 0.40)),
    "SafetyYellow": dict(color=(0.91, 0.73, 0.19), roughness=0.52, metallic=0.08),
    "HazardAmber": dict(color=(0.86, 0.52, 0.12), roughness=0.48, metallic=0.10),
    "DockDoor": dict(color=(0.30, 0.37, 0.42), roughness=0.45, metallic=0.55),
    "EmissiveLedWhite": dict(color=(0.95, 0.98, 1.0), roughness=0.2, metallic=0.0, emissive=(3.2, 3.4, 3.6)),
    "EmissiveGreen": dict(color=(0.18, 0.85, 0.58), roughness=0.25, metallic=0.0, emissive=(0.45, 1.8, 1.1)),
    "EmissiveRed": dict(color=(0.95, 0.22, 0.32), roughness=0.25, metallic=0.0, emissive=(2.2, 0.35, 0.45)),
    "EmissiveCyan": dict(color=(0.22, 0.74, 0.97), roughness=0.25, metallic=0.0, emissive=(0.45, 1.4, 2.0)),
    "EmissiveSelection": dict(color=(0.98, 0.85, 0.28), roughness=0.22, metallic=0.0, emissive=(2.0, 1.6, 0.35)),
    "Zone1Mat": dict(color=(0.051, 0.580, 0.533), roughness=0.62, metallic=0.08, opacity=0.24),
    "Zone2Mat": dict(color=(0.851, 0.467, 0.024), roughness=0.62, metallic=0.08, opacity=0.24),
    "Zone3Mat": dict(color=(0.020, 0.588, 0.412), roughness=0.62, metallic=0.08, opacity=0.24),
    "Zone4Mat": dict(color=(0.486, 0.227, 0.929), roughness=0.62, metallic=0.08, opacity=0.24),
    "OverlayHeatmapLow": dict(color=(0.10, 0.78, 0.52), roughness=0.5, metallic=0.0, opacity=0.28),
    "OverlayHeatmapHigh": dict(color=(0.95, 0.25, 0.28), roughness=0.5, metallic=0.0, opacity=0.45),
    "OverlayReservation": dict(color=(0.20, 0.82, 0.96), roughness=0.3, metallic=0.1, opacity=0.42, emissive=(0.25, 0.9, 1.2)),
}


def _define_local_materials(stage: Usd.Stage, scope_root: str, names: tuple[str, ...]) -> dict[str, str]:
    UsdGeom.Scope.Define(stage, f"{scope_root}/Materials")
    paths: dict[str, str] = {}
    for name in names:
        mpath = f"{scope_root}/Materials/{name}"
        _create_pbr_material(stage, mpath, **_MAT_SPECS[name])
        paths[name] = mpath
    return paths


def build_materials_layer() -> Path:
    path = LAYERS_DIR / "materials.usda"
    stage = _init_stage(path)
    UsdGeom.Xform.Define(stage, "/World")
    UsdGeom.Scope.Define(stage, "/World/Materials")
    for name, kwargs in _MAT_SPECS.items():
        _create_pbr_material(stage, f"/World/Materials/{name}", **kwargs)
    stage.GetRootLayer().Save()
    return path


def build_prototypes() -> list[Path]:
    created: list[Path] = []

    # 1. Five-level industrial pallet rack prototype (unit-normalized to 4 x 8 x 2 m base, self-contained materials for USD instancing)
    rack_path = PROTO_DIR / "pallet_rack.usda"
    st = _init_stage(rack_path)
    root = UsdGeom.Xform.Define(st, "/PalletRack")
    st.SetDefaultPrim(root.GetPrim())
    rm = _define_local_materials(st, "/PalletRack", ("RackUprightBlue", "RackBeamOrange", "PalletWood", "CartonBrown"))
    w, h, d = 4.0, 8.0, 2.0
    for sx in (-1, 1):
        for sz in (-1, 1):
            _define_box(
                st,
                f"/PalletRack/Upright_{'P' if sx > 0 else 'N'}{'P' if sz > 0 else 'N'}",
                translate=(sx * (w * 0.5 - 0.08), h * 0.5, sz * (d * 0.5 - 0.08)),
                scale=(0.12, h, 0.12),
                material_path=rm["RackUprightBlue"],
                display_color=(0.11, 0.28, 0.46),
            )
    for level in range(5):
        y = 0.65 + level * 1.55
        for sz in (-1, 1):
            _define_box(
                st,
                f"/PalletRack/Beam_L{level}_{'F' if sz > 0 else 'B'}",
                translate=(0.0, y, sz * (d * 0.5 - 0.08)),
                scale=(w - 0.16, 0.12, 0.08),
                material_path=rm["RackBeamOrange"],
                display_color=(0.86, 0.41, 0.08),
            )
        for slot in (-1, 1):
            px = slot * (w * 0.24)
            _define_box(
                st,
                f"/PalletRack/Pallet_L{level}_{'R' if slot > 0 else 'L'}",
                translate=(px, y + 0.12, 0.0),
                scale=(1.55, 0.12, d * 0.82),
                material_path=rm["PalletWood"],
                display_color=(0.64, 0.49, 0.31),
            )
            _define_box(
                st,
                f"/PalletRack/Carton_L{level}_{'R' if slot > 0 else 'L'}",
                translate=(px, y + 0.58, 0.0),
                scale=(1.35, 0.78, d * 0.72),
                material_path=rm["CartonBrown"],
                display_color=(0.76, 0.59, 0.36),
            )
    st.GetRootLayer().Save()
    created.append(rack_path)

    # 2. Industrial autonomous warehouse picking robot prototype
    robot_path = PROTO_DIR / "robot.usda"
    st = _init_stage(robot_path)
    root = UsdGeom.Xform.Define(st, "/WarehouseRobot")
    st.SetDefaultPrim(root.GetPrim())
    rbm = _define_local_materials(st, "/WarehouseRobot", ("RobotChassis", "RobotShell", "RobotAccentTeal", "EmissiveGreen", "CartonBrown"))
    _define_box(st, "/WarehouseRobot/Chassis", translate=(0.0, 0.22, 0.0), scale=(0.92, 0.32, 0.72), material_path=rbm["RobotChassis"], display_color=(0.15, 0.20, 0.25))
    _define_box(st, "/WarehouseRobot/Torso", translate=(0.0, 0.92, 0.0), scale=(0.56, 1.05, 0.46), material_path=rbm["RobotShell"], display_color=(0.86, 0.90, 0.93))
    _define_cylinder(st, "/WarehouseRobot/Head", radius=0.19, height=0.28, translate=(0.0, 1.62, 0.0), material_path=rbm["RobotShell"], display_color=(0.86, 0.90, 0.93))
    _define_box(st, "/WarehouseRobot/Visor", translate=(0.16, 1.63, 0.0), scale=(0.08, 0.10, 0.28), material_path=rbm["RobotAccentTeal"], display_color=(0.08, 0.72, 0.65))
    for side, name in ((-1, "LeftArm"), (1, "RightArm")):
        _define_box(st, f"/WarehouseRobot/{name}", translate=(0.18, 0.98, side * 0.34), scale=(0.54, 0.14, 0.12), material_path=rbm["RobotChassis"], display_color=(0.15, 0.20, 0.25))
    _define_cylinder(st, "/WarehouseRobot/StatusRing", radius=0.68, height=0.04, translate=(0.0, 0.04, 0.0), material_path=rbm["EmissiveGreen"], display_color=(0.08, 0.72, 0.65))
    _define_box(st, "/WarehouseRobot/PayloadCarton", translate=(0.32, 1.08, 0.0), scale=(0.48, 0.36, 0.44), material_path=rbm["CartonBrown"], display_color=(0.76, 0.59, 0.36))
    st.GetRootLayer().Save()
    created.append(robot_path)

    # 3. Conveyor tote carrier prototype
    carrier_path = PROTO_DIR / "carrier.usda"
    st = _init_stage(carrier_path)
    root = UsdGeom.Xform.Define(st, "/ConveyorCarrier")
    st.SetDefaultPrim(root.GetPrim())
    cm = _define_local_materials(st, "/ConveyorCarrier", ("RobotAccentTeal", "RobotChassis", "CartonBrown"))
    _define_box(st, "/ConveyorCarrier/Tote", translate=(0.0, 0.0, 0.0), scale=(1.2, 0.44, 0.84), material_path=cm["RobotAccentTeal"], display_color=(0.08, 0.72, 0.65))
    _define_box(st, "/ConveyorCarrier/Tray", translate=(0.0, 0.24, 0.0), scale=(0.98, 0.04, 0.64), material_path=cm["RobotChassis"], display_color=(0.15, 0.20, 0.25))
    _define_box(st, "/ConveyorCarrier/ItemCarton", translate=(0.0, 0.36, 0.0), scale=(0.76, 0.28, 0.52), material_path=cm["CartonBrown"], display_color=(0.76, 0.59, 0.36))
    st.GetRootLayer().Save()
    created.append(carrier_path)

    # 4. Completed customer package prototype
    pkg_path = PROTO_DIR / "package.usda"
    st = _init_stage(pkg_path)
    root = UsdGeom.Xform.Define(st, "/CompletedPackage")
    st.SetDefaultPrim(root.GetPrim())
    pm = _define_local_materials(st, "/CompletedPackage", ("CartonBrown", "SafetyYellow"))
    _define_box(st, "/CompletedPackage/Box", translate=(0.0, 0.0, 0.0), scale=(1.22, 0.82, 1.02), material_path=pm["CartonBrown"], display_color=(0.85, 0.61, 0.26))
    _define_box(st, "/CompletedPackage/Tape", translate=(0.0, 0.415, 0.0), scale=(1.22, 0.02, 0.14), material_path=pm["SafetyYellow"], display_color=(0.91, 0.73, 0.19))
    st.GetRootLayer().Save()
    created.append(pkg_path)

    # 5. Industrial charging station prototype
    chg_path = PROTO_DIR / "charger.usda"
    st = _init_stage(chg_path)
    root = UsdGeom.Xform.Define(st, "/ChargingStation")
    st.SetDefaultPrim(root.GetPrim())
    chm = _define_local_materials(st, "/ChargingStation", ("ChargerBody", "StructuralSteel", "EmissiveGreen"))
    _define_box(st, "/ChargingStation/Pedestal", translate=(0.0, 0.62, 0.0), scale=(0.72, 1.24, 0.40), material_path=chm["ChargerBody"], display_color=(0.20, 0.31, 0.36))
    _define_box(st, "/ChargingStation/BasePlate", translate=(0.0, 0.08, 0.10), scale=(0.84, 0.16, 0.64), material_path=chm["StructuralSteel"], display_color=(0.23, 0.30, 0.35))
    _define_box(st, "/ChargingStation/StatusPanel", translate=(0.0, 0.88, 0.21), scale=(0.40, 0.20, 0.03), material_path=chm["EmissiveGreen"], display_color=(0.18, 0.85, 0.58))
    st.GetRootLayer().Save()
    created.append(chg_path)

    # 6. Industrial consolidation / packing workbench prototype
    bench_path = PROTO_DIR / "workbench.usda"
    st = _init_stage(bench_path)
    root = UsdGeom.Xform.Define(st, "/IndustrialWorkbench")
    st.SetDefaultPrim(root.GetPrim())
    wm = _define_local_materials(st, "/IndustrialWorkbench", ("WorkbenchTop", "WorkbenchCabinet", "StructuralSteel", "EmissiveLedWhite", "EmissiveCyan"))
    _define_box(st, "/IndustrialWorkbench/Worktop", translate=(0.0, 1.0, 0.0), scale=(2.8, 0.12, 1.4), material_path=wm["WorkbenchTop"], display_color=(0.70, 0.75, 0.75))
    _define_box(st, "/IndustrialWorkbench/Cabinet", translate=(0.0, 0.44, 0.0), scale=(2.1, 0.72, 1.15), material_path=wm["WorkbenchCabinet"], display_color=(0.19, 0.31, 0.38))
    for sx in (-1, 1):
        _define_box(st, f"/IndustrialWorkbench/Leg_{'R' if sx > 0 else 'L'}", translate=(sx * 1.24, 0.50, 0.0), scale=(0.10, 1.0, 1.1), material_path=wm["StructuralSteel"], display_color=(0.23, 0.30, 0.35))
        _define_box(st, f"/IndustrialWorkbench/Upright_{'R' if sx > 0 else 'L'}", translate=(sx * 1.24, 1.62, 0.52), scale=(0.06, 1.20, 0.06), material_path=wm["StructuralSteel"], display_color=(0.23, 0.30, 0.35))
    _define_box(st, "/IndustrialWorkbench/LightBar", translate=(0.0, 2.20, 0.52), scale=(2.5, 0.06, 0.16), material_path=wm["EmissiveLedWhite"], display_color=(0.95, 0.98, 1.0))
    _define_box(st, "/IndustrialWorkbench/Monitor", translate=(-0.78, 1.36, 0.32), scale=(0.48, 0.34, 0.06), material_path=wm["EmissiveCyan"], display_color=(0.22, 0.74, 0.97))
    st.GetRootLayer().Save()
    created.append(bench_path)

    return created


def build_architecture_layer(layout: dict[str, Any]) -> Path:
    path = LAYERS_DIR / "architecture.usda"
    stage = _init_stage(path)
    UsdGeom.Xform.Define(stage, "/World")
    arch = UsdGeom.Xform.Define(stage, "/World/Architecture")
    _tag_prim(arch.GetPrim(), role="decorative")

    w = float(layout["size"]["width"])
    d = float(layout["size"]["depth"])
    h = float(layout["size"]["height"])

    # Exterior concrete apron & main industrial concrete floor slab
    slab = _define_box(
        stage,
        "/World/Architecture/ConcreteFloor",
        translate=(w * 0.5, -0.15, d * 0.5),
        scale=(w, 0.30, d),
        material_path="/World/Materials/ConcreteFloor",
        display_color=(0.38, 0.41, 0.43),
    )
    _tag_prim(slab.GetPrim(), role="decorative")
    apron = _define_box(
        stage,
        "/World/Architecture/ExteriorApron",
        translate=(w * 0.5, -0.26, d * 0.5),
        scale=(w + 26.0, 0.20, d + 26.0),
        material_path="/World/Materials/ExteriorApron",
        display_color=(0.24, 0.27, 0.29),
    )
    _tag_prim(apron.GetPrim(), role="decorative")

    # Structural steel columns from layout
    cols_scope = UsdGeom.Scope.Define(stage, "/World/Architecture/StructuralColumns")
    _tag_prim(cols_scope.GetPrim(), role="decorative")
    columns = layout.get("columns") or []
    if not columns:
        # Generate industrial structural bay columns along perimeter & central spine
        columns = [
            {"id": f"COL-{ix}-{iz}", "position": [x, 0.0, z]}
            for ix, x in enumerate((0.5, 45.0, 90.0, 135.0, w - 0.5))
            for iz, z in enumerate((0.5, 60.0, d - 0.5))
        ]
    for idx, col in enumerate(columns):
        pos = col.get("position") or [col.get("x", 0.0), 0.0, col.get("z", 0.0)]
        cid = _safe_name(col.get("id", f"COL_{idx:03d}"))
        cprim = _define_box(
            stage,
            f"/World/Architecture/StructuralColumns/{cid}",
            translate=(float(pos[0]), h * 0.5, float(pos[2])),
            scale=(0.55, h, 0.55),
            material_path="/World/Materials/StructuralSteel",
            display_color=(0.23, 0.30, 0.35),
        )
        _tag_prim(cprim.GetPrim(), role="decorative")

    # Overhead steel roof trusses & ceiling high-bay luminaires
    truss_scope = UsdGeom.Scope.Define(stage, "/World/Architecture/RoofTrusses")
    _tag_prim(truss_scope.GetPrim(), role="decorative")
    lights_scope = UsdGeom.Scope.Define(stage, "/World/Architecture/IndustrialLighting")
    _tag_prim(lights_scope.GetPrim(), role="decorative")

    # Environmental DomeLight + Key DistantLight for physically plausible RTX lighting
    dome = UsdLux.DomeLight.Define(stage, "/World/Architecture/IndustrialLighting/AmbientDome")
    dome.CreateIntensityAttr(0.42)
    dome.CreateColorAttr(Gf.Vec3f(0.84, 0.90, 0.96))
    _tag_prim(dome.GetPrim(), role="decorative")

    sun = UsdLux.DistantLight.Define(stage, "/World/Architecture/IndustrialLighting/SkylightKey")
    sun.CreateIntensityAttr(1.65)
    sun.CreateAngleAttr(2.5)
    sun.CreateColorAttr(Gf.Vec3f(1.0, 0.96, 0.90))
    UsdGeom.XformCommonAPI(sun).SetRotate(Gf.Vec3f(-52.0, 28.0, 0.0))
    _tag_prim(sun.GetPrim(), role="decorative")

    for ix in range(1, 9):
        x = (w / 9.0) * ix
        truss = _define_box(
            stage,
            f"/World/Architecture/RoofTrusses/Truss_{ix:02d}",
            translate=(x, h - 0.8, d * 0.5),
            scale=(0.32, 0.65, d - 1.0),
            material_path="/World/Materials/StructuralSteel",
            display_color=(0.23, 0.30, 0.35),
        )
        _tag_prim(truss.GetPrim(), role="decorative")
        for iz in range(1, 6):
            z = (d / 6.0) * iz
            housing = _define_box(
                stage,
                f"/World/Architecture/IndustrialLighting/HighBayHousing_{ix}_{iz}",
                translate=(x, h - 1.25, z),
                scale=(1.4, 0.14, 0.65),
                material_path="/World/Materials/EmissiveLedWhite",
                display_color=(0.95, 0.98, 1.0),
            )
            _tag_prim(housing.GetPrim(), role="decorative")
            # Sparse physical UsdLux.RectLights on a clean grid to balance path-traced GI quality & VRAM
            if ix % 2 == 1 and iz % 2 == 1:
                rl = UsdLux.RectLight.Define(stage, f"/World/Architecture/IndustrialLighting/HighBayLight_{ix}_{iz}")
                rl.CreateWidthAttr(2.2)
                rl.CreateHeightAttr(1.0)
                rl.CreateIntensityAttr(420.0)
                rl.CreateExposureAttr(0.0)
                rl.CreateColorAttr(Gf.Vec3f(0.95, 0.98, 1.0))
                xapi = UsdGeom.XformCommonAPI(rl)
                xapi.SetTranslate(Gf.Vec3d(x, h - 1.38, z))
                xapi.SetRotate(Gf.Vec3f(-90.0, 0.0, 0.0))
                _tag_prim(rl.GetPrim(), role="decorative")

    # Safety markings: walkways, parking bays, and maintenance signage
    markings = UsdGeom.Scope.Define(stage, "/World/Architecture/SafetyMarkings")
    _tag_prim(markings.GetPrim(), role="decorative")
    for w_idx, walk in enumerate(layout.get("walkways", [])):
        poly = walk.get("polygon", [])
        if len(poly) >= 3:
            xs = [p[0] for p in poly]
            zs = [p[1] for p in poly]
            x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
            wp = _define_box(
                stage,
                f"/World/Architecture/SafetyMarkings/Walkway_{w_idx:02d}",
                translate=((x0 + x1) * 0.5, 0.012, (z0 + z1) * 0.5),
                scale=(x1 - x0, 0.01, z1 - z0),
                material_path="/World/Materials/SafetyYellow",
                display_color=(0.91, 0.73, 0.19),
            )
            _tag_prim(wp.GetPrim(), role="decorative")
    for p_idx, park in enumerate(layout.get("parking", [])):
        x0, z0, x1, z1 = park["rect"]
        pp = _define_box(
            stage,
            f"/World/Architecture/SafetyMarkings/Parking_{p_idx:02d}",
            translate=((x0 + x1) * 0.5, 0.01, (z0 + z1) * 0.5),
            scale=(x1 - x0, 0.01, z1 - z0),
            material_path="/World/Materials/ConveyorRailSteel",
            display_color=(0.56, 0.63, 0.67),
        )
        _tag_prim(pp.GetPrim(), role="decorative")

    # Maintenance signage placards at main spine & north/south headers
    signs = UsdGeom.Scope.Define(stage, "/World/Architecture/MaintenanceSignage")
    _tag_prim(signs.GetPrim(), role="decorative")
    for s_idx, (sx, sy, sz, text) in enumerate(
        [
            (90.0, 9.5, 1.2, "WARETWIN INDUSTRIAL AUTOMATION HALL · 180x120M"),
            (90.0, 9.5, d - 1.2, "CONSOLIDATION & PACKING OPERATIONS · HARD HAT & HIGH-VIS ZONE"),
            (1.2, 7.5, 58.0, "WEST CONVEYOR INDUCTION · KEEP CLEAR"),
            (w - 1.2, 7.5, 58.0, "EAST CONVEYOR INDUCTION · KEEP CLEAR"),
        ]
    ):
        sp = _define_box(
            stage,
            f"/World/Architecture/MaintenanceSignage/Sign_{s_idx:02d}",
            translate=(sx, sy, sz),
            scale=(8.0 if sx == 90.0 else 0.18, 1.2, 0.18 if sx == 90.0 else 8.0),
            material_path="/World/Materials/SafetyYellow",
            display_color=(0.91, 0.73, 0.19),
        )
        _tag_prim(sp.GetPrim(), role="decorative", extra={"signText": text})

    # Optional cutaway Walls & Roof with native OpenUSD VariantSet (`cutaway` vs `enclosed`)
    walls = UsdGeom.Xform.Define(stage, "/World/Architecture/Walls")
    _tag_prim(walls.GetPrim(), role="decorative")
    _define_box(stage, "/World/Architecture/Walls/NorthWall", translate=(w * 0.5, h * 0.5, -0.18), scale=(w, h, 0.36), material_path="/World/Materials/WallCladding")
    _define_box(stage, "/World/Architecture/Walls/SouthWall", translate=(w * 0.5, h * 0.5, d + 0.18), scale=(w, h, 0.36), material_path="/World/Materials/WallCladding")
    _define_box(stage, "/World/Architecture/Walls/WestWall", translate=(-0.18, h * 0.5, d * 0.5), scale=(0.36, h, d), material_path="/World/Materials/WallCladding")
    _define_box(stage, "/World/Architecture/Walls/EastWall", translate=(w + 0.18, h * 0.5, d * 0.5), scale=(0.36, h, d), material_path="/World/Materials/WallCladding")

    roof = UsdGeom.Xform.Define(stage, "/World/Architecture/Roof")
    _tag_prim(roof.GetPrim(), role="decorative")
    _define_box(stage, "/World/Architecture/Roof/RoofDeck", translate=(w * 0.5, h + 0.15, d * 0.5), scale=(w + 0.8, 0.30, d + 0.8), material_path="/World/Materials/RoofDeck")

    vset = arch.GetPrim().GetVariantSets().AddVariantSet("cutawayMode")
    vset.AddVariant("cutaway")
    vset.AddVariant("enclosed")
    vset.SetVariantSelection("cutaway")
    with vset.GetVariantEditContext():
        UsdGeom.Imageable(roof.GetPrim()).MakeInvisible()
        UsdGeom.Imageable(stage.GetPrimAtPath("/World/Architecture/Walls/SouthWall")).MakeInvisible()
        UsdGeom.Imageable(stage.GetPrimAtPath("/World/Architecture/Walls/EastWall")).MakeInvisible()
    vset.SetVariantSelection("enclosed")
    with vset.GetVariantEditContext():
        UsdGeom.Imageable(roof.GetPrim()).MakeVisible()
        UsdGeom.Imageable(stage.GetPrimAtPath("/World/Architecture/Walls/SouthWall")).MakeVisible()
        UsdGeom.Imageable(stage.GetPrimAtPath("/World/Architecture/Walls/EastWall")).MakeVisible()
    # Default to cutaway so industrial interior is immediately legible on load
    vset.SetVariantSelection("cutaway")

    stage.GetRootLayer().Save()
    return path


def build_static_facility_layer(layout: dict[str, Any]) -> Path:
    path = LAYERS_DIR / "static_facility.usda"
    stage = _init_stage(path)
    UsdGeom.Xform.Define(stage, "/World")
    fac = UsdGeom.Xform.Define(stage, "/World/Facility")
    _tag_prim(fac.GetPrim(), role="operational", resource_id=layout["id"], resource_kind="warehouse_facility")

    # 1. Configurable Zones (Z1..Z4) + Service Lanes + Local Buffers + Merge Points
    UsdGeom.Scope.Define(stage, "/World/Facility/Zones")
    UsdGeom.Scope.Define(stage, "/World/Facility/LocalBuffers")
    UsdGeom.Scope.Define(stage, "/World/Facility/MergePoints")
    UsdGeom.Scope.Define(stage, "/World/Facility/ServiceLanes")

    for z in layout.get("zones", []):
        lid = z["id"]
        if lid not in ZONE_META:
            continue
        zid, display_name, rgb, ind_id, merge_pt, ind_pt = ZONE_META[lid]
        poly = z["polygon"]
        xs = [p[0] for p in poly]
        zs = [p[1] for p in poly]
        x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
        mat_path = f"/World/Materials/Zone{zid[1:]}Mat"
        zprim = _define_box(
            stage,
            f"/World/Facility/Zones/{zid}",
            translate=((x0 + x1) * 0.5, 0.02, (z0 + z1) * 0.5),
            scale=(x1 - x0, 0.015, z1 - z0),
            material_path=mat_path,
            display_color=rgb,
        )
        _tag_prim(
            zprim.GetPrim(),
            role="operational",
            resource_id=zid,
            resource_kind="zone",
            extra={"layoutZoneId": lid, "displayName": display_name, "inductionId": ind_id},
        )
        # Local staging buffer pad near zone induction point
        buf = _define_box(
            stage,
            f"/World/Facility/LocalBuffers/BUF_{zid}",
            translate=(ind_pt[0] + (3.2 if ind_pt[0] < 90.0 else -3.2), 0.06, ind_pt[1]),
            scale=(6.5, 0.10, 4.2),
            material_path=mat_path,
            display_color=rgb,
        )
        _tag_prim(buf.GetPrim(), role="operational", resource_id=f"BUFFER:{zid}", resource_kind="local_buffer")
        # Physical merge point portal marker
        mp = _define_box(
            stage,
            f"/World/Facility/MergePoints/{_safe_name(ind_id)}",
            translate=merge_pt,
            scale=(1.5, 0.45, 1.5),
            material_path="/World/Materials/EmissiveCyan",
            display_color=rgb,
        )
        _tag_prim(
            mp.GetPrim(),
            role="operational",
            resource_id=f"MERGE:{ind_id}",
            resource_kind="merge_point",
            extra={"zoneId": zid, "inductionId": ind_id},
        )
        # Physical robot service corridor spine along zone induction axis
        lane_x = 5.5 if ind_pt[0] < 90.0 else 174.5
        lane = _define_box(
            stage,
            f"/World/Facility/ServiceLanes/Lane_{zid}",
            translate=(lane_x, 0.018, (z0 + z1) * 0.5),
            scale=(3.2, 0.008, z1 - z0 - 2.0),
            material_path="/World/Materials/SafetyYellow",
            display_color=(0.91, 0.73, 0.19),
        )
        _tag_prim(lane.GetPrim(), role="operational", resource_id=f"LANE:{zid}", resource_kind="service_lane")

    # 2. All 247 Five-Level Industrial Racks using USD References + Scenegraph Instancing
    racks_scope = UsdGeom.Scope.Define(stage, "/World/Facility/Racks")
    _tag_prim(racks_scope.GetPrim(), role="operational", resource_kind="rack_collection")
    for rack in layout.get("racks", []):
        rid = rack["id"]
        pos = rack["position"]
        size = rack["size"]
        rot_deg = math.degrees(float(rack.get("rotation", 0.0)))
        r_xform = UsdGeom.Xform.Define(stage, f"/World/Facility/Racks/{_safe_name(rid)}")
        r_prim = r_xform.GetPrim()
        r_prim.GetReferences().AddReference("../prototypes/pallet_rack.usda")
        r_prim.SetInstanceable(True)
        xapi = UsdGeom.XformCommonAPI(r_xform)
        xapi.SetTranslate(Gf.Vec3d(float(pos[0]), float(pos[1]), float(pos[2])))
        if abs(rot_deg) > 1e-4:
            xapi.SetRotate(Gf.Vec3f(0.0, -rot_deg, 0.0))
        # Scale relative to prototype (4 x 8 x 2 m)
        xapi.SetScale(Gf.Vec3f(float(size[0]) / 4.0, float(size[1]) / 8.0, float(size[2]) / 2.0))
        _tag_prim(
            r_prim,
            role="operational",
            resource_id=rid,
            resource_kind="rack",
            extra={"layoutZoneId": str(rack.get("zone", ""))},
        )

    # 3. All 24 Detailed Conveyor Segments (Belt, Side Rails, Support Legs, Scanner Gantries)
    conv_scope = UsdGeom.Scope.Define(stage, "/World/Facility/Conveyor")
    _tag_prim(conv_scope.GetPrim(), role="operational", resource_id="BELT", resource_kind="conveyor_network")
    for seg in layout.get("conveyors", []):
        cid = seg["id"]
        seg_xform = UsdGeom.Xform.Define(stage, f"/World/Facility/Conveyor/{_safe_name(cid)}")
        _tag_prim(
            seg_xform.GetPrim(),
            role="operational",
            resource_id=cid,
            resource_kind="conveyor_segment",
            extra={"role": str(seg.get("role", "")), "direction": str(seg.get("direction", "FORWARD"))},
        )
        pts = seg["path"]
        w_seg = float(seg.get("width", 1.2))
        rail_mat = "/World/Materials/ConveyorRailGold" if seg.get("role") == "perimeter" else "/World/Materials/ConveyorRailSteel"
        for i in range(len(pts) - 1):
            ax, az = float(pts[i][0]), float(pts[i][1])
            bx, bz = float(pts[i + 1][0]), float(pts[i + 1][1])
            length = math.hypot(bx - ax, bz - az)
            if length < 0.01:
                continue
            angle_rad = math.atan2(bz - az, bx - ax)
            yaw_deg = -math.degrees(angle_rad)
            mx, mz = (ax + bx) * 0.5, (az + bz) * 0.5
            _define_box(
                stage,
                f"/World/Facility/Conveyor/{_safe_name(cid)}/Belt_{i}",
                translate=(mx, 0.82, mz),
                scale=(length, 0.12, w_seg * 0.88),
                rotate_y_deg=yaw_deg,
                material_path="/World/Materials/ConveyorBeltRubber",
                display_color=(0.17, 0.21, 0.24),
            )
            for side, sname in ((-1, "L"), (1, "R")):
                off = side * (w_seg * 0.5 - 0.04)
                rx = mx - math.sin(angle_rad) * off
                rz = mz + math.cos(angle_rad) * off
                _define_box(
                    stage,
                    f"/World/Facility/Conveyor/{_safe_name(cid)}/Rail_{i}_{sname}",
                    translate=(rx, 0.88, rz),
                    scale=(length, 0.24, 0.07),
                    rotate_y_deg=yaw_deg,
                    material_path=rail_mat,
                )
            supports = max(2, int(math.ceil(length / 8.0)))
            for s_idx in range(supports):
                dist = length * (s_idx + 0.5) / supports
                lx = ax + math.cos(angle_rad) * dist
                lz = az + math.sin(angle_rad) * dist
                _define_box(
                    stage,
                    f"/World/Facility/Conveyor/{_safe_name(cid)}/Support_{i}_{s_idx}",
                    translate=(lx, 0.39, lz),
                    scale=(0.14, 0.78, w_seg * 0.86),
                    rotate_y_deg=yaw_deg,
                    material_path="/World/Materials/ConveyorLegDark",
                )
            if cid.startswith("IND-") or cid.startswith("EXIT-"):
                _define_box(
                    stage,
                    f"/World/Facility/Conveyor/{_safe_name(cid)}/ScannerGantry_{i}",
                    translate=(mx, 1.72, mz),
                    scale=(0.16, 0.12, w_seg + 0.24),
                    rotate_y_deg=yaw_deg,
                    material_path="/World/Materials/EmissiveCyan",
                )

    # 4. Consolidation (SORT-01..05) & Packing Stations (PACK-01..05 -> P1..P5)
    UsdGeom.Scope.Define(stage, "/World/Facility/Consolidation")
    UsdGeom.Scope.Define(stage, "/World/Facility/Packing")
    pack_idx = 0
    for st_obj in layout.get("stations", []):
        sid = st_obj["id"]
        kind = st_obj.get("kind", "")
        x0, z0, x1, z1 = [float(v) for v in st_obj["rect"]]
        cx, cz = (x0 + x1) * 0.5, (z0 + z1) * 0.5
        if kind == "SORTING":
            grp = UsdGeom.Xform.Define(stage, f"/World/Facility/Consolidation/{_safe_name(sid)}")
            _tag_prim(grp.GetPrim(), role="operational", resource_id=sid, resource_kind="consolidation_station")
            width = x1 - x0
            count = max(1, int(width // 4))
            for b_i in range(count):
                bx = x0 + width * (b_i + 0.5) / count
                bench = UsdGeom.Xform.Define(stage, f"/World/Facility/Consolidation/{_safe_name(sid)}/Bench_{b_i}")
                bench.GetPrim().GetReferences().AddReference("../prototypes/workbench.usda")
                bench.GetPrim().SetInstanceable(True)
                UsdGeom.XformCommonAPI(bench).SetTranslate(Gf.Vec3d(bx, 0.0, cz))
        elif kind == "PACKING":
            pack_idx += 1
            logical_id = f"P{pack_idx}"
            grp = UsdGeom.Xform.Define(stage, f"/World/Facility/Packing/{logical_id}")
            _tag_prim(
                grp.GetPrim(),
                role="operational",
                resource_id=logical_id,
                resource_kind="packing_station",
                extra={"physicalId": sid},
            )
            width = x1 - x0
            count = max(1, int(width // 4))
            for b_i in range(count):
                bx = x0 + width * (b_i + 0.5) / count
                bench = UsdGeom.Xform.Define(stage, f"/World/Facility/Packing/{logical_id}/Bench_{b_i}")
                bench.GetPrim().GetReferences().AddReference("../prototypes/workbench.usda")
                bench.GetPrim().SetInstanceable(True)
                UsdGeom.XformCommonAPI(bench).SetTranslate(Gf.Vec3d(bx, 0.0, cz))
            # Stack-light beacon mast (color updated dynamically by State Bridge)
            _define_cylinder(
                stage,
                f"/World/Facility/Packing/{logical_id}/StatusMast",
                radius=0.10,
                height=4.2,
                translate=(cx + 4.2, 2.1, cz),
                material_path="/World/Materials/StructuralSteel",
            )
            _define_cylinder(
                stage,
                f"/World/Facility/Packing/{logical_id}/StatusBeacon",
                radius=0.28,
                height=0.55,
                translate=(cx + 4.2, 4.45, cz),
                material_path="/World/Materials/EmissiveGreen",
                display_color=(0.39, 0.45, 0.55),
            )

    # 5. All 16 Modeled Charging Stations (instanced)
    UsdGeom.Scope.Define(stage, "/World/Facility/ChargingStations")
    for chg in layout.get("charging_stations", []):
        cid = chg["id"]
        pos = chg["position"]
        heading_deg = math.degrees(float(chg.get("heading", 0.0)))
        c_xform = UsdGeom.Xform.Define(stage, f"/World/Facility/ChargingStations/{_safe_name(cid)}")
        c_xform.GetPrim().GetReferences().AddReference("../prototypes/charger.usda")
        c_xform.GetPrim().SetInstanceable(True)
        xapi = UsdGeom.XformCommonAPI(c_xform)
        xapi.SetTranslate(Gf.Vec3d(float(pos[0]), float(pos[1]), float(pos[2])))
        if abs(heading_deg) > 1e-4:
            xapi.SetRotate(Gf.Vec3f(0.0, heading_deg, 0.0))
        _tag_prim(c_xform.GetPrim(), role="operational", resource_id=cid, resource_kind="charger")

    # 6. Inbound & Outbound Docks
    UsdGeom.Scope.Define(stage, "/World/Facility/Docks")
    for dock in layout.get("docks", []):
        did = dock["id"]
        x0, z0, x1, z1 = [float(v) for v in dock["rect"]]
        dprim = _define_box(
            stage,
            f"/World/Facility/Docks/{_safe_name(did)}",
            translate=((x0 + x1) * 0.5, 0.03, (z0 + z1) * 0.5),
            scale=(x1 - x0, 0.04, z1 - z0),
            material_path="/World/Materials/DockDoor",
        )
        _tag_prim(dprim.GetPrim(), role="operational", resource_id=did, resource_kind=f"dock_{dock.get('kind', 'GEN').lower()}")

    stage.GetRootLayer().Save()
    return path


def build_dynamic_layers() -> tuple[Path, Path]:
    # Dynamic Actors Layer (populated & updated live by Digital Twin State Bridge)
    dyn_path = LAYERS_DIR / "dynamic_actors.usda"
    st = _init_stage(dyn_path)
    UsdGeom.Xform.Define(st, "/World")
    actors = UsdGeom.Xform.Define(st, "/World/Actors")
    _tag_prim(actors.GetPrim(), role="operational", resource_kind="dynamic_actors_root")
    UsdGeom.Scope.Define(st, "/World/Actors/Robots")
    UsdGeom.Scope.Define(st, "/World/Actors/Carriers")
    UsdGeom.Scope.Define(st, "/World/Actors/Packages")
    st.GetRootLayer().Save()

    # Scientific Overlays Layer (populated strictly from authoritative optimization/sim records)
    ov_path = LAYERS_DIR / "scientific_overlays.usda"
    st2 = _init_stage(ov_path)
    UsdGeom.Xform.Define(st2, "/World")
    ov = UsdGeom.Xform.Define(st2, "/World/ScientificOverlays")
    _tag_prim(ov.GetPrim(), role="scientific_overlay", resource_kind="scientific_overlays_root")
    for scope_name in (
        "RobotTaskLinks",
        "OrderHighlights",
        "ConveyorReservations",
        "SafeDistanceEnvelopes",
        "ZoneHeatmaps",
        "BufferSaturation",
        "ConsolidationOccupancy",
        "FailureAlerts",
        "GwoPlanDiff",
    ):
        UsdGeom.Scope.Define(st2, f"/World/ScientificOverlays/{scope_name}")
    st2.GetRootLayer().Save()

    return dyn_path, ov_path


def build_root_stage(layout: dict[str, Any], layout_sha256: str) -> Path:
    root_path = USD_ROOT / "waretwin_warehouse.usda"
    stage = _init_stage(root_path)

    # Strongest-to-weakest sublayer composition stack
    sublayers = [
        "./layers/scientific_overlays.usda",
        "./layers/dynamic_actors.usda",
        "./layers/static_facility.usda",
        "./layers/architecture.usda",
        "./layers/materials.usda",
    ]
    stage.GetRootLayer().subLayerPaths = sublayers

    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    world.GetPrim().SetMetadata(
        "comment",
        f"WareTwin Authoritative Industrial Digital Twin Stage | layout_id={layout['id']} | layout_sha256={layout_sha256}",
    )

    # Default calibrated industrial perspective camera matching Three.js overview
    cam = UsdGeom.Camera.Define(stage, "/World/Cameras/OverviewCamera")
    cam.CreateFocalLengthAttr(35.0)
    cam.CreateClippingRangeAttr(Gf.Vec2f(0.2, 2000.0))
    xapi = UsdGeom.XformCommonAPI(cam)
    xapi.SetTranslate(Gf.Vec3d(148.0, 128.0, 206.0))
    xapi.SetRotate(Gf.Vec3f(-36.0, 21.0, 0.0))

    stage.GetRootLayer().Save()
    return root_path


def validate_composed_stage(root_path: Path, expected_racks: int, expected_chargers: int, expected_conveyors: int) -> dict[str, Any]:
    """Open the composed root USD stage with pxr and verify all invariants & identities."""
    stage = Usd.Stage.Open(str(root_path))
    assert stage is not None, f"Failed to open USD stage {root_path}"
    assert UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.y
    assert abs(UsdGeom.GetStageMetersPerUnit(stage) - 1.0) < 1e-6

    counts = {
        "total_prims": 0,
        "instance_prims": 0,
        "operational_prims": 0,
        "decorative_prims": 0,
        "racks": 0,
        "chargers": 0,
        "conveyor_segments": 0,
        "zones": 0,
        "packing_stations": 0,
        "consolidation_stations": 0,
        "merge_points": 0,
    }
    resource_ids: set[str] = set()
    for prim in stage.Traverse():
        counts["total_prims"] += 1
        if prim.IsInstance():
            counts["instance_prims"] += 1
        role_attr = prim.GetAttribute("waretwin:assetRole")
        role = role_attr.Get() if role_attr else None
        if role == "operational":
            counts["operational_prims"] += 1
            rid_attr = prim.GetAttribute("waretwin:resourceId")
            kind_attr = prim.GetAttribute("waretwin:resourceKind")
            rid = rid_attr.Get() if rid_attr else None
            kind = kind_attr.Get() if kind_attr else None
            if rid:
                assert rid not in resource_ids, f"Duplicate operational waretwin:resourceId: {rid}"
                resource_ids.add(rid)
            if kind == "rack":
                counts["racks"] += 1
            elif kind == "charger":
                counts["chargers"] += 1
            elif kind == "conveyor_segment":
                counts["conveyor_segments"] += 1
            elif kind == "zone":
                counts["zones"] += 1
            elif kind == "packing_station":
                counts["packing_stations"] += 1
            elif kind == "consolidation_station":
                counts["consolidation_stations"] += 1
            elif kind == "merge_point":
                counts["merge_points"] += 1
        elif role == "decorative":
            counts["decorative_prims"] += 1
            # Guarantee decorative assets never carry an operational resourceId
            rid_attr = prim.GetAttribute("waretwin:resourceId")
            assert not (rid_attr and rid_attr.Get()), f"Decorative prim {prim.GetPath()} must not carry waretwin:resourceId"

    assert counts["racks"] == expected_racks, f"Expected {expected_racks} racks, got {counts['racks']}"
    assert counts["chargers"] == expected_chargers, f"Expected {expected_chargers} chargers, got {counts['chargers']}"
    assert counts["conveyor_segments"] == expected_conveyors, f"Expected {expected_conveyors} conveyors, got {counts['conveyor_segments']}"
    assert counts["zones"] == 4, f"Expected 4 zones, got {counts['zones']}"
    assert counts["packing_stations"] == 5, f"Expected 5 packing stations, got {counts['packing_stations']}"
    assert counts["consolidation_stations"] == 5, f"Expected 5 consolidation stations, got {counts['consolidation_stations']}"
    assert counts["merge_points"] == 4, f"Expected 4 zone merge points, got {counts['merge_points']}"
    assert counts["instance_prims"] >= expected_racks + expected_chargers, "Expected USD instancing on racks and chargers"
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate and validate WareTwin OpenUSD warehouse environment.")
    parser.add_argument("--layout", type=Path, default=DEFAULT_LAYOUT)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--export-usdc", action="store_true", help="Also flatten/export binary waretwin_warehouse.usdc")
    args = parser.parse_args()

    raw = args.layout.read_bytes()
    layout_sha256 = hashlib.sha256(raw).hexdigest()
    layout = json.loads(raw.decode("utf-8"))

    build_materials_layer()
    build_prototypes()
    build_architecture_layer(layout)
    build_static_facility_layer(layout)
    build_dynamic_layers()
    root_path = build_root_stage(layout, layout_sha256)

    result: dict[str, Any] = {
        "root_stage": str(root_path),
        "layout_id": layout["id"],
        "layout_sha256": layout_sha256,
        "usd_version": ".".join(str(x) for x in Usd.GetVersion()),
    }
    if args.validate:
        result["validation"] = validate_composed_stage(
            root_path,
            expected_racks=len(layout.get("racks", [])),
            expected_chargers=len(layout.get("charging_stations", [])),
            expected_conveyors=len(layout.get("conveyors", [])),
        )
    if args.export_usdc:
        stage = Usd.Stage.Open(str(root_path))
        usdc_path = USD_ROOT / "waretwin_warehouse.usdc"
        stage.Export(str(usdc_path))
        result["usdc_export"] = str(usdc_path)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
