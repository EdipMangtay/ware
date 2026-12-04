import { memo, useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import * as THREE from 'three';
import type { ResearchSnapshot, SelectionTarget } from '../types/simulation';
import { LAYOUT, ZONE_BINDINGS, orderColor } from './warehouseCoords';

/** Animated robotic packing arm mounted on each packing workstation. */
function PackingStationArm({ active, failed }: { active: boolean; failed: boolean }) {
  const armRef = useRef<THREE.Group>(null!);
  useFrame(({ clock }) => {
    if (!armRef.current) return;
    if (failed) {
      armRef.current.rotation.y = 0.6;
      return;
    }
    armRef.current.rotation.y = active ? Math.sin(clock.elapsedTime * 3.4) * 0.55 : 0;
  });

  return (
    <group ref={armRef} position={[1.35, 1.0, -0.55]}>
      <mesh position={[0, 0.25, 0]} castShadow>
        <cylinderGeometry args={[0.12, 0.16, 0.5, 12]} />
        <meshStandardMaterial color="#1e293b" roughness={0.35} metalness={0.82} />
      </mesh>
      <mesh position={[-0.35, 0.62, 0.22]} rotation={[0.3, 0, 0.45]} castShadow>
        <boxGeometry args={[0.11, 0.78, 0.11]} />
        <meshStandardMaterial color="#d97706" roughness={0.38} metalness={0.45} />
      </mesh>
      <mesh position={[-0.78, 0.84, 0.48]} rotation={[0, 0, 1.3]} castShadow>
        <boxGeometry args={[0.09, 0.62, 0.09]} />
        <meshStandardMaterial color="#94a3b8" roughness={0.32} metalness={0.78} />
      </mesh>
    </group>
  );
}

export const StationsAndZones3D = memo(function StationsAndZones3D({
  state,
  selection,
  showLabels,
  onSelect,
}: {
  state: ResearchSnapshot | null;
  selection: SelectionTarget | null;
  showLabels: boolean;
  onSelect: (sel: SelectionTarget) => void;
}) {
  const sortingStations = useMemo(() => LAYOUT.stations.filter((s) => s.kind === 'SORTING'), []);
  const packingStationsLayout = useMemo(() => LAYOUT.stations.filter((s) => s.kind === 'PACKING'), []);
  const outboundDocks = useMemo(() => LAYOUT.docks.filter((d) => d.kind === 'OUTBOUND'), []);

  const occupiedChargers = useMemo(() => {
    const map = new Map<string, string>();
    const bays = state?.topology?.charging_bays;
    if (bays) {
      for (const [chgId, robId] of Object.entries(bays)) map.set(chgId, robId);
    }
    return map;
  }, [state?.topology?.charging_bays]);

  const consRatio = state
    ? state.consolidation.reserved_slots / Math.max(1, state.consolidation.capacity_slots)
    : 0;

  return (
    <group name="industrial-stations-and-zones">
      {/* 1. Local Zone Buffer Staging Pads (Z1..Z4) */}
      {ZONE_BINDINGS.map((zb) => {
        const zState = state?.zones.find((z) => z.id === zb.researchZoneId);
        const claims = zState?.local_claims ?? 0;
        const cap = Math.max(1, zState?.buffer_slots ?? 6);
        const ratio = Math.min(1, claims / cap);
        const saturated = ratio >= 0.85;
        const padX = zb.inductionPoint[0] + (zb.researchZoneId === 'Z1' || zb.researchZoneId === 'Z3' ? 3.8 : -3.8);
        const padZ = zb.inductionPoint[1];

        return (
          <group
            key={zb.researchZoneId}
            position={[padX, 0, padZ]}
            onClick={(e) => {
              e.stopPropagation();
              onSelect({ kind: 'zone', id: zb.researchZoneId });
            }}
          >
            <mesh position={[0, 0.05, 0]} receiveShadow>
              <boxGeometry args={[3.4, 0.1, 7.2]} />
              <meshStandardMaterial color="#1e293b" roughness={0.48} metalness={0.5} />
            </mesh>
            <mesh position={[0, 0.12, -3.4 + 3.4 * ratio]}>
              <boxGeometry args={[0.32, 0.06, Math.max(0.25, 6.8 * ratio)]} />
              <meshStandardMaterial
                color={saturated ? '#ef4444' : zb.color}
                emissive={saturated ? '#ef4444' : zb.color}
                emissiveIntensity={saturated ? 1.8 : 0.7}
              />
            </mesh>
          </group>
        );
      })}

      {/* 2. Consolidation Staging Benches (SORT-01..05) — Dark Gunmetal & Brushed Steel */}
      {sortingStations.map((st) => {
        const [x0, z0, x1, z1] = st.rect;
        const cx = (x0 + x1) / 2;
        const cz = (z0 + z1) / 2;
        const w = x1 - x0;
        const d = z1 - z0;
        return (
          <group key={st.id} position={[cx, 0, cz]}>
            <mesh position={[0, 0.45, 0]} castShadow receiveShadow>
              <boxGeometry args={[w * 0.92, 0.88, d * 0.88]} />
              <meshStandardMaterial color="#1e2736" roughness={0.42} metalness={0.72} />
            </mesh>
            <mesh position={[0, 0.92, 0]} receiveShadow>
              <boxGeometry args={[w * 0.94, 0.08, d * 0.9]} />
              <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.78} />
            </mesh>
            <mesh position={[0, 0.97, d * 0.44]}>
              <boxGeometry args={[w * 0.88, 0.05, 0.08]} />
              <meshStandardMaterial
                color={consRatio > 0.85 ? '#ef4444' : '#38bdf8'}
                emissive={consRatio > 0.85 ? '#ef4444' : '#38bdf8'}
                emissiveIntensity={0.85}
              />
            </mesh>
          </group>
        );
      })}

      {/* 3. Robotic Industrial Packing Cells (P1..P5) */}
      {(state?.packing ?? []).map((pack, idx) => {
        const layoutSt = packingStationsLayout[idx];
        const pos = pack.world_position ?? (
          layoutSt
            ? [(layoutSt.rect[0] + layoutSt.rect[2]) / 2, 0, (layoutSt.rect[1] + layoutSt.rect[3]) / 2]
            : [82 + idx * 11, 0, 113]
        );
        const isBusy = Boolean(pack.order_id);
        const isFailed = pack.failed_until_s !== null && pack.failed_until_s > (state?.time_s ?? 0);
        const isSelected = selection?.kind === 'packing' && selection.id === pack.id;
        const statusCol = isFailed ? '#ef4444' : isBusy ? '#10b981' : '#38bdf8';

        return (
          <group
            key={pack.id}
            position={[pos[0], 0, pos[2]]}
            onClick={(e) => {
              e.stopPropagation();
              onSelect({ kind: 'packing', id: pack.id });
            }}
          >
            <mesh position={[0, 0.48, 0]} castShadow receiveShadow>
              <boxGeometry args={[4.4, 0.92, 2.5]} />
              <meshStandardMaterial color="#1f2937" roughness={0.42} metalness={0.72} />
            </mesh>
            <mesh position={[0, 0.96, 0]} receiveShadow>
              <boxGeometry args={[4.5, 0.08, 2.6]} />
              <meshStandardMaterial color="#526071" roughness={0.38} metalness={0.76} />
            </mesh>

            {/* Articulated Robotic Packing Arm */}
            <PackingStationArm active={isBusy} failed={isFailed} />

            {/* Overhead Industrial Gantry */}
            {[-2.0, 2.0].map((dx) => (
              <mesh key={dx} position={[dx, 1.85, -1.0]} castShadow>
                <boxGeometry args={[0.14, 1.9, 0.14]} />
                <meshStandardMaterial color="#334155" roughness={0.38} metalness={0.78} />
              </mesh>
            ))}
            <mesh position={[0, 2.75, -1.0]} castShadow>
              <boxGeometry args={[4.2, 0.24, 0.26]} />
              <meshStandardMaterial color="#111827" roughness={0.35} metalness={0.78} />
            </mesh>
            <mesh position={[0, 2.6, -0.9]}>
              <boxGeometry args={[3.4, 0.08, 0.08]} />
              <meshStandardMaterial
                color={statusCol}
                emissive={statusCol}
                emissiveIntensity={isFailed || isBusy ? 1.55 : 0.7}
                toneMapped={!isFailed}
              />
            </mesh>

            {isBusy && pack.order_id && (
              <mesh position={[-0.25, 1.28, 0]} castShadow>
                <boxGeometry args={[1.15, 0.56, 0.85]} />
                <meshStandardMaterial color={orderColor(pack.order_id)} roughness={0.5} metalness={0.08} />
              </mesh>
            )}

            {isSelected && (
              <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.05, 0]}>
                <ringGeometry args={[2.7, 3.0, 32]} />
                <meshBasicMaterial color="#f59e0b" />
              </mesh>
            )}

            {(showLabels || isBusy || isFailed || isSelected) && (
              <Html position={[0, 3.3, -0.8]} center zIndexRange={[10, 0]}>
                <div className={`wt-3d-station-tag ${isFailed ? 'failed' : isBusy ? 'busy' : ''}`}>
                  <strong>{pack.id}</strong>
                  <span>{isFailed ? 'ARIZALI' : pack.order_id ? `${pack.order_id} (${Math.ceil(pack.remaining_s)}s)` : 'HAZIR'}</span>
                </div>
              </Html>
            )}
          </group>
        );
      })}

      {/* 4. Completed Customer Packages at Outbound Dispatch Docks */}
      {(state?.packages ?? []).slice(-36).map((pkg, idx) => {
        const dock = outboundDocks[idx % Math.max(1, outboundDocks.length)];
        const fallbackX = dock ? (dock.rect[0] + dock.rect[2]) / 2 + ((idx % 6) - 2.5) * 0.95 : 138 + (idx % 6) * 0.95;
        const fallbackZ = dock ? (dock.rect[1] + dock.rect[3]) / 2 + (Math.floor(idx / 6) % 3 - 1) * 0.95 : 114;
        const pos = pkg.world_position ?? [fallbackX, 0.35 + Math.floor(idx / 18) * 0.55, fallbackZ];
        return (
          <mesh key={pkg.id} position={[pos[0], Math.max(0.32, pos[1]), pos[2]]} castShadow receiveShadow>
            <boxGeometry args={[0.72, 0.52, 0.64]} />
            <meshStandardMaterial color={orderColor(pkg.order_id)} roughness={0.55} metalness={0.08} />
          </mesh>
        );
      })}

      {/* 5. 16 Industrial Charging Bays (CHG-01..16) */}
      {LAYOUT.charging_stations.map((chg) => {
        const busy = occupiedChargers.has(chg.id);
        return (
          <group key={chg.id} position={[chg.position[0], 0, chg.position[2]]} rotation={[0, chg.heading || 0, 0]}>
            <mesh position={[0, 0.72, -0.45]} castShadow>
              <boxGeometry args={[0.68, 1.44, 0.42]} />
              <meshStandardMaterial color="#1e293b" roughness={0.38} metalness={0.76} />
            </mesh>
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.025, 0.25]}>
              <planeGeometry args={[1.35, 1.35]} />
              <meshStandardMaterial
                color={busy ? '#38bdf8' : '#1d4ed8'}
                emissive={busy ? '#38bdf8' : '#1d4ed8'}
                emissiveIntensity={busy ? 1.5 : 0.45}
                transparent
                opacity={busy ? 0.65 : 0.3}
              />
            </mesh>
          </group>
        );
      })}
    </group>
  );
});
