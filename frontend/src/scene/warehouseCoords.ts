import rawLayout from '../data/large_layout.json';
import type { Carrier, Robot, SimSnapshot } from '../types/simulation';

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
    inductionPoint: [3.0, 20.5],
    mergePoint: [-4, 1.05, 20.5],
  },
  {
    researchZoneId: 'Z2',
    layoutZoneId: 'ZONE_B',
    label: 'ZONE 2 · Z2',
    shortTitle: 'Kuzeydoğu · IND-B',
    color: '#d97706',
    inductionId: 'IND-B',
    bounds: { x0: 94, x1: 178, z0: 15, z1: 57, cx: 136, cz: 36, w: 84, d: 42 },
    inductionPoint: [177.0, 20.5],
    mergePoint: [184, 1.05, 20.5],
  },
  {
    researchZoneId: 'Z3',
    layoutZoneId: 'ZONE_C',
    label: 'ZONE 3 · Z3',
    shortTitle: 'Güneybatı · IND-C',
    color: '#10b981',
    inductionId: 'IND-C',
    bounds: { x0: 2, x1: 86, z0: 57, z1: 99, cx: 44, cz: 78, w: 84, d: 42 },
    inductionPoint: [3.0, 92.5],
    mergePoint: [-4, 1.05, 92.5],
  },
  {
    researchZoneId: 'Z4',
    layoutZoneId: 'ZONE_D',
    label: 'ZONE 4 · Z4',
    shortTitle: 'Güneydoğu · IND-D',
    color: '#6366f1',
    inductionId: 'IND-D',
    bounds: { x0: 94, x1: 178, z0: 57, z1: 99, cx: 136, cz: 78, w: 84, d: 42 },
    inductionPoint: [177.0, 92.5],
    mergePoint: [184, 1.05, 92.5],
  },
];

export function getRobotWorldPose(robot: Robot, _state?: SimSnapshot): { pos: Vec3; yaw: number } {
  return {
    pos: [robot.position[0], 0, robot.position[2]],
    yaw: robot.heading ?? 0,
  };
}

export function getCarrierWorldPose(carrier: Carrier, _state?: SimSnapshot): { pos: Vec3; yaw: number } {
  return {
    pos: [carrier.world_position[0], carrier.world_position[1], carrier.world_position[2]],
    yaw: carrier.world_yaw ?? 0,
  };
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
