import rawLayout from '../data/large_layout.json';
import type { Carrier, ResearchSnapshot, Robot } from '../types/simulation';

export type Vec2 = [number, number];
export type Vec3 = [number, number, number];
export type Rect = [number, number, number, number];

export interface LayoutRack {
  id: string;
  zone: string;
  position: Vec3;
  size: Vec3;
  rotation: number;
  levels: number;
}

export interface LayoutConveyor {
  id: string;
  name: string;
  role?: string;
  zone: string;
  path: Vec2[];
  width: number;
  speed_mps: number;
  direction: string;
  length_m?: number;
}

export interface LayoutStation {
  id: string;
  kind: string;
  zone: string;
  rect: Rect;
  access_point: Vec2;
}

export interface LayoutCharging {
  id: string;
  zone: string;
  position: Vec3;
  heading: number;
  power_kw: number;
}

export interface LayoutDock {
  id: string;
  kind: string;
  zone: string;
  rect: Rect;
  door: Vec2;
}

export interface LayoutZone {
  id: string;
  name: string;
  color: string;
  polygon: Vec2[];
}

export interface WarehouseLayoutData {
  id: string;
  name: string;
  size: { width: number; depth: number; height: number };
  zones: LayoutZone[];
  racks: LayoutRack[];
  conveyors: LayoutConveyor[];
  stations: LayoutStation[];
  charging_stations: LayoutCharging[];
  docks: LayoutDock[];
  obstacles?: { id: string; kind: string; rect: Rect }[];
}

export const LAYOUT = rawLayout as unknown as WarehouseLayoutData;
export const W_WIDTH = LAYOUT.size.width; // 180
export const W_DEPTH = LAYOUT.size.depth; // 120
export const W_HEIGHT = LAYOUT.size.height; // 14

export interface ZoneVisualBinding {
  researchZoneId: string;
  layoutZoneId: string;
  label: string;
  shortTitle: string;
  color: string;
  inductionId: string;
  bounds: { x0: number; x1: number; z0: number; z1: number; cx: number; cz: number; w: number; d: number };
  inductionPoint: Vec2;
  mergePoint: Vec3;
  beltPolyline: Vec2[];
}

export const ZONE_BINDINGS: ZoneVisualBinding[] = [
  {
    researchZoneId: 'Z1',
    layoutZoneId: 'ZONE_A',
    label: 'ZONE 1 · Z1',
    shortTitle: 'Kuzeybatı · IND-A',
    color: '#14b8a6',
    inductionId: 'IND-A',
    bounds: { x0: 2, x1: 86, z0: 15, z1: 57, cx: 44, cz: 36, w: 84, d: 42 },
    inductionPoint: [2.5, 20.5],
    mergePoint: [-4, 1.05, 20.5],
    beltPolyline: [[-0.8, 20.5], [-4, 20.5], [-4, 124], [104, 124], [104, 120.8]],
  },
  {
    researchZoneId: 'Z2',
    layoutZoneId: 'ZONE_B',
    label: 'ZONE 2 · Z2',
    shortTitle: 'Kuzeydoğu · IND-B',
    color: '#f59e0b',
    inductionId: 'IND-B',
    bounds: { x0: 94, x1: 178, z0: 15, z1: 57, cx: 136, cz: 36, w: 84, d: 42 },
    inductionPoint: [177.5, 20.5],
    mergePoint: [184, 1.05, 20.5],
    beltPolyline: [[180.8, 20.5], [184, 20.5], [184, -4], [-4, -4], [-4, 124], [104, 124], [104, 120.8]],
  },
  {
    researchZoneId: 'Z3',
    layoutZoneId: 'ZONE_C',
    label: 'ZONE 3 · Z3',
    shortTitle: 'Güneybatı · IND-C',
    color: '#10b981',
    inductionId: 'IND-C',
    bounds: { x0: 2, x1: 86, z0: 57, z1: 99, cx: 44, cz: 78, w: 84, d: 42 },
    inductionPoint: [2.5, 92.5],
    mergePoint: [-4, 1.05, 92.5],
    beltPolyline: [[-0.8, 92.5], [-4, 92.5], [-4, 124], [104, 124], [104, 120.8]],
  },
  {
    researchZoneId: 'Z4',
    layoutZoneId: 'ZONE_D',
    label: 'ZONE 4 · Z4',
    shortTitle: 'Güneydoğu · IND-D',
    color: '#8b5cf6',
    inductionId: 'IND-D',
    bounds: { x0: 94, x1: 178, z0: 57, z1: 99, cx: 136, cz: 78, w: 84, d: 42 },
    inductionPoint: [177.5, 92.5],
    mergePoint: [184, 1.05, 92.5],
    beltPolyline: [[180.8, 92.5], [184, 92.5], [184, -4], [-4, -4], [-4, 124], [104, 124], [104, 120.8]],
  },
];

export const ZONE_BY_ID = new Map(ZONE_BINDINGS.map((z) => [z.researchZoneId, z]));

export function isLargePhysics(state: ResearchSnapshot | null): boolean {
  if (!state) return true;
  return state.topology?.profile_id === 'large_warehouse_v1' || state.config.warehouse_profile === 'large_warehouse_v1';
}

function samplePolyline(pts: Vec2[], uRaw: number): { x: number; z: number; yaw: number } {
  const u = Math.max(0, Math.min(1, uRaw));
  let total = 0;
  const segs: { ax: number; az: number; bx: number; bz: number; len: number; start: number }[] = [];
  for (let i = 0; i < pts.length - 1; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[i + 1];
    const len = Math.hypot(bx - ax, bz - az);
    segs.push({ ax, az, bx, bz, len, start: total });
    total += len;
  }
  const target = u * total;
  const seg = segs.find((s) => target <= s.start + s.len) ?? segs[segs.length - 1];
  const t = seg.len > 1e-6 ? (target - seg.start) / seg.len : 0;
  return {
    x: seg.ax + (seg.bx - seg.ax) * t,
    z: seg.az + (seg.bz - seg.az) * t,
    yaw: -Math.atan2(seg.bz - seg.az, seg.bx - seg.ax),
  };
}

export function getRobotWorldPose(robot: Robot, state: ResearchSnapshot): { pos: Vec3; yaw: number } {
  if (isLargePhysics(state)) {
    return {
      pos: [robot.position[0], 0, robot.position[2]],
      yaw: robot.heading ?? 0,
    };
  }
  const zb = ZONE_BY_ID.get(robot.zone_id) ?? ZONE_BINDINGS[0];
  const laneZ = zb.bounds.z0 + 5 + (robot.lane % 6) * 6;
  const norm = Math.max(0, Math.min(1, robot.distance_m / 6.0));
  const x = zb.researchZoneId === 'Z1' || zb.researchZoneId === 'Z3'
    ? zb.bounds.x0 + 4 + norm * 65
    : zb.bounds.x1 - 4 - norm * 65;
  return { pos: [x, 0, laneZ], yaw: zb.researchZoneId === 'Z1' || zb.researchZoneId === 'Z3' ? 0 : Math.PI };
}

export function getCarrierWorldPose(carrier: Carrier, state: ResearchSnapshot): { pos: Vec3; yaw: number } | null {
  if (carrier.world_position) {
    return {
      pos: [carrier.world_position[0], carrier.world_position[1], carrier.world_position[2]],
      yaw: carrier.world_yaw ?? 0,
    };
  }
  const zb = ZONE_BY_ID.get(carrier.zone_id) ?? ZONE_BINDINGS[0];
  if (carrier.state === 'ON_BELT') {
    const beltLen = Math.max(1, state.config.belt_length_m || 48);
    const zCfg = state.config.zones.find((z) => z.id === carrier.zone_id);
    const startM = zCfg?.entry_m ?? 0;
    const u = Math.max(0, Math.min(1, (carrier.position_m - startM) / Math.max(1, beltLen - startM)));
    const s = samplePolyline(zb.beltPolyline, u);
    return { pos: [s.x, 0.96, s.z], yaw: s.yaw };
  }
  if (carrier.state === 'READY') {
    const idx = carrier.buffer_slot_idx ?? 0;
    const dx = zb.researchZoneId === 'Z1' || zb.researchZoneId === 'Z3' ? 3.4 : -3.4;
    return { pos: [zb.inductionPoint[0] + dx, 0.92, zb.inductionPoint[1] + (idx - 2) * 1.15], yaw: 0 };
  }
  if (carrier.state === 'CONSOLIDATION') {
    const slotCoords = state.topology?.consolidation_slots_coords;
    if (carrier.consolidation_slot_id && slotCoords?.[carrier.consolidation_slot_id]) {
      return { pos: slotCoords[carrier.consolidation_slot_id], yaw: 0 };
    }
    const sortStation = LAYOUT.stations.find((s) => s.kind === 'SORTING');
    const hash = Array.from(carrier.id).reduce((a, c) => a + c.charCodeAt(0), 0);
    const cx = sortStation ? (sortStation.rect[0] + sortStation.rect[2]) / 2 : 95;
    const cz = sortStation ? (sortStation.rect[1] + sortStation.rect[3]) / 2 : 108;
    return { pos: [cx + ((hash % 8) - 4) * 1.1, 1.05, cz + ((Math.floor(hash / 8) % 3) - 1) * 0.9], yaw: 0 };
  }
  return null;
}

const ORDER_PALETTE = [
  '#38bdf8', '#2dd4bf', '#a78bfa', '#fbbf24', '#f472b6',
  '#4ade80', '#fb923c', '#60a5fa', '#e879f9', '#34d399',
];

export function orderColor(orderId: string): string {
  let h = 0;
  for (let i = 0; i < orderId.length; i++) h = (h * 31 + orderId.charCodeAt(i)) >>> 0;
  return ORDER_PALETTE[h % ORDER_PALETTE.length];
}
