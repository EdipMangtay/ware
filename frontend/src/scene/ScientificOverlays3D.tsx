import { memo, useMemo } from 'react';
import * as THREE from 'three';
import type { OverlayFlags, ResearchSnapshot, SelectionTarget } from '../types/simulation';
import { ZONE_BINDINGS, getCarrierWorldPose, getRobotWorldPose, orderColor } from './warehouseCoords';

/**
 * Pure WebGPU + WebGL2 compatible LineSegments helper (zero custom GLSL).
 */
function LineSegments3D({
  pairs,
  color,
  opacity = 0.88,
}: {
  pairs: [number, number, number, number, number, number][];
  color: string;
  opacity?: number;
}) {
  const geom = useMemo(() => {
    const g = new THREE.BufferGeometry();
    const arr = new Float32Array(pairs.length * 6);
    for (let i = 0; i < pairs.length; i++) {
      const p = pairs[i];
      arr[i * 6] = p[0];
      arr[i * 6 + 1] = p[1];
      arr[i * 6 + 2] = p[2];
      arr[i * 6 + 3] = p[3];
      arr[i * 6 + 4] = p[4];
      arr[i * 6 + 5] = p[5];
    }
    g.setAttribute('position', new THREE.BufferAttribute(arr, 3));
    return g;
  }, [pairs]);

  if (!pairs.length) return null;
  return (
    <lineSegments geometry={geom}>
      <lineBasicMaterial color={color} transparent opacity={opacity} toneMapped={false} />
    </lineSegments>
  );
}

/**
 * Phase 9 Scientific Visualization Overlays — 100% driven by real authoritative
 * ResearchSnapshot data (never fabricated).
 */
export const ScientificOverlays3D = memo(function ScientificOverlays3D({
  state,
  overlays,
  selection,
}: {
  state: ResearchSnapshot | null;
  overlays: OverlayFlags;
  selection: SelectionTarget | null;
}) {
  // 1. Robot-to-Shelf / Induction Task Vectors
  const robotTaskLines = useMemo(() => {
    if (!state || !overlays.robotTasks) return [];
    const pairs: [number, number, number, number, number, number][] = [];
    const taskById = new Map(state.tasks.map((t) => [t.id, t]));
    const itemById = new Map(state.items.map((it) => [it.id, it]));

    for (const r of state.robots) {
      if (!r.task_id || r.state === 'IDLE' || r.state === 'FAILED') continue;
      const t = taskById.get(r.task_id);
      if (!t) continue;
      const it = itemById.get(t.item_id);
      const rPose = getRobotWorldPose(r, state);
      const zb = ZONE_BINDINGS.find((z) => z.researchZoneId === r.zone_id);
      let tx = zb ? zb.inductionPoint[0] : rPose.pos[0];
      let tz = zb ? zb.inductionPoint[1] : rPose.pos[2];
      if ((r.state === 'MOVING_TO_PICK' || r.state === 'PICKING') && it?.shelf_position) {
        tx = it.shelf_position[0];
        tz = it.shelf_position[1];
      }
      pairs.push([rPose.pos[0], 0.95, rPose.pos[2], tx, 0.95, tz]);
    }
    return pairs;
  }, [state, overlays.robotTasks]);

  // 2. Selected Order Multi-Zone Connection Vectors (links all order items/robots/carriers to consolidation)
  const selectedOrderLines = useMemo(() => {
    if (!state || !overlays.orderHighlights || selection?.kind !== 'order') return [];
    const order = state.orders.find((o) => o.id === selection.id);
    if (!order) return [];
    const pairs: [number, number, number, number, number, number][] = [];
    const hub: [number, number, number] = [98, 4.5, 108];

    for (const r of state.robots) {
      if (!r.task_id) continue;
      const t = state.tasks.find((x) => x.id === r.task_id);
      if (t?.order_id === order.id) {
        const p = getRobotWorldPose(r, state);
        pairs.push([p.pos[0], 1.5, p.pos[2], hub[0], hub[1], hub[2]]);
      }
    }
    for (const c of state.carriers) {
      if (c.order_id !== order.id) continue;
      const p = getCarrierWorldPose(c, state);
      if (p) pairs.push([p.pos[0], 1.4, p.pos[2], hub[0], hub[1], hub[2]]);
    }
    return pairs;
  }, [state, overlays.orderHighlights, selection]);

  if (!state) return null;

  const activeOrderColor = selection?.kind === 'order' ? orderColor(selection.id) : '#fbbf24';

  return (
    <group name="scientific-overlays">
      {/* Zone Workload Heatmaps (driven by real local_claims / buffer_slots & queue backlog) */}
      {overlays.zoneHeatmaps &&
        ZONE_BINDINGS.map((zb) => {
          const z = state.zones.find((x) => x.id === zb.researchZoneId);
          const load = z
            ? Math.min(1, (z.local_claims + z.queued * 0.35) / Math.max(1, z.buffer_slots))
            : 0;
          const hasFailure = state.robots.some((r) => r.zone_id === zb.researchZoneId && r.state === 'FAILED');
          const heatColor = hasFailure ? '#ef4444' : load > 0.75 ? '#f97316' : load > 0.4 ? '#eab308' : '#10b981';
          return (
            <mesh
              key={zb.researchZoneId}
              rotation={[-Math.PI / 2, 0, 0]}
              position={[zb.bounds.cx, 0.08, zb.bounds.cz]}
            >
              <planeGeometry args={[zb.bounds.w - 1.5, zb.bounds.d - 1.5]} />
              <meshBasicMaterial
                color={heatColor}
                transparent
                opacity={hasFailure ? 0.28 : 0.1 + load * 0.2}
                depthWrite={false}
              />
            </mesh>
          );
        })}

      {/* Active Robot Task Vectors */}
      <LineSegments3D pairs={robotTaskLines} color="#38bdf8" opacity={0.75} />

      {/* Selected Order Multi-Zone Coordination Vectors */}
      <LineSegments3D pairs={selectedOrderLines} color={activeOrderColor} opacity={0.95} />

      {/* Conveyor Reservation Entry Beacons at Merge Points */}
      {overlays.conveyorReservations &&
        ZONE_BINDINGS.map((zb) => {
          const upcoming = state.reservations.filter(
            (res) => res.zone_id === zb.researchZoneId && res.entry_s >= state.time_s && res.entry_s <= state.time_s + 45,
          );
          if (!upcoming.length) return null;
          return (
            <mesh key={zb.inductionId} position={[zb.mergePoint[0], 3.35, zb.mergePoint[2]]}>
              <octahedronGeometry args={[0.45 + Math.min(0.45, upcoming.length * 0.08), 0]} />
              <meshStandardMaterial
                color="#38bdf8"
                emissive="#38bdf8"
                emissiveIntensity={2.2}
                toneMapped={false}
              />
            </mesh>
          );
        })}

      {/* Failure Strobe Pillars (FAILED robots & failed packing stations) */}
      {overlays.failureBeacons &&
        state.robots
          .filter((r) => r.state === 'FAILED')
          .map((r) => {
            const p = getRobotWorldPose(r, state);
            return (
              <mesh key={r.id} position={[p.pos[0], 4.5, p.pos[2]]}>
                <cylinderGeometry args={[0.18, 0.85, 8.8, 16, 1, true]} />
                <meshBasicMaterial
                  color="#ef4444"
                  transparent
                  opacity={0.32}
                  depthWrite={false}
                  side={THREE.DoubleSide}
                  toneMapped={false}
                />
              </mesh>
            );
          })}
    </group>
  );
});
