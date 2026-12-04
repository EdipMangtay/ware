import { memo, useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import type { Carrier, ResearchSnapshot, SelectionTarget } from '../types/simulation';
import { LAYOUT, ZONE_BINDINGS, getCarrierWorldPose, orderColor } from './warehouseCoords';

type Part = { pos: [number, number, number]; scale: [number, number, number]; yaw: number };

function createBeltTexture() {
  const canvas = document.createElement('canvas');
  canvas.width = 128;
  canvas.height = 128;
  const ctx = canvas.getContext('2d')!;
  ctx.fillStyle = '#1e2630';
  ctx.fillRect(0, 0, 128, 128);
  // Ribbed industrial conveyor cleats
  for (let x = 0; x < 128; x += 16) {
    ctx.fillStyle = '#2d3947';
    ctx.fillRect(x, 0, 4, 128);
    ctx.fillStyle = '#11161d';
    ctx.fillRect(x + 4, 0, 2, 128);
  }
  // Subtle direction chevrons in center
  ctx.strokeStyle = 'rgba(56, 189, 248, 0.35)';
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.moveTo(46, 36);
  ctx.lineTo(74, 64);
  ctx.lineTo(46, 92);
  ctx.stroke();

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.anisotropy = 8;
  return tex;
}

const CarrierActor = memo(function CarrierActor({
  carrier,
  state,
  simSpeed,
  paused,
  selected,
  highlightedOrder,
  showHeadway,
  onSelect,
}: {
  carrier: Carrier;
  state: ResearchSnapshot;
  simSpeed: number;
  paused: boolean;
  selected: boolean;
  highlightedOrder: boolean;
  showHeadway: boolean;
  onSelect: (sel: SelectionTarget) => void;
}) {
  const groupRef = useRef<THREE.Group>(null!);
  const initialized = useRef(false);
  const motionRef = useRef({
    from: new THREE.Vector3(),
    to: new THREE.Vector3(),
    elapsed: 0,
    duration: 0.65,
    lastKey: '',
    yaw: 0,
  });

  const pose = getCarrierWorldPose(carrier, state);
  if (pose) {
    const key = `${state.tick}:${pose.pos[0].toFixed(3)},${pose.pos[1].toFixed(3)},${pose.pos[2].toFixed(3)}`;
    if (motionRef.current.lastKey !== key) {
      const m = motionRef.current;
      m.lastKey = key;
      const nextTo = new THREE.Vector3(pose.pos[0], pose.pos[1], pose.pos[2]);
      const expectedInterval = Math.max(0.08, Math.min(2.2, (state.tick_s || 1.0) / Math.max(0.25, simSpeed)));
      if (!initialized.current) {
        m.from.copy(nextTo);
        m.to.copy(nextTo);
        m.elapsed = 1;
        m.duration = expectedInterval;
      } else {
        const cur = groupRef.current ? groupRef.current.position.clone() : m.to.clone();
        if (cur.distanceTo(nextTo) > 12) {
          m.from.copy(nextTo);
          m.to.copy(nextTo);
          m.elapsed = 1;
        } else {
          m.from.copy(cur);
          m.to.copy(nextTo);
          m.elapsed = 0;
          m.duration = paused ? 0.2 : expectedInterval * 1.04;
        }
      }
      m.yaw = pose.yaw;
    }
  }

  useFrame((_, rawDelta) => {
    const g = groupRef.current;
    if (!g) return;
    const m = motionRef.current;
    const dt = Math.min(0.05, rawDelta);
    if (!initialized.current) {
      g.position.copy(m.to);
      g.rotation.y = m.yaw;
      initialized.current = true;
      return;
    }
    m.elapsed = Math.min(m.duration, m.elapsed + dt);
    const u = m.duration > 1e-4 ? Math.min(1, m.elapsed / m.duration) : 1;
    g.position.lerpVectors(m.from, m.to, u);
    g.rotation.y = m.yaw;
  });

  if (!pose) return null;

  const col = orderColor(carrier.order_id);
  const headwayRadius = (state.config.carrier_length_m + state.config.safe_gap_m) * 0.5;
  const activeGlow = selected || highlightedOrder;

  return (
    <group
      ref={groupRef}
      onClick={(e) => {
        e.stopPropagation();
        onSelect({ kind: 'carrier', id: carrier.id });
      }}
    >
      {/* Molded Polymer Conveyor Tote Base */}
      <mesh position={[0, 0.08, 0]} castShadow>
        <boxGeometry args={[1.05, 0.16, 0.78]} />
        <meshStandardMaterial color="#1f2937" roughness={0.38} metalness={0.32} />
      </mesh>
      {/* Order-Colored Shipping Package inside Tote */}
      <mesh position={[0, 0.34, 0]} castShadow>
        <boxGeometry args={[0.78, 0.38, 0.56]} />
        <meshStandardMaterial
          color={col}
          emissive={col}
          emissiveIntensity={activeGlow ? 1.5 : 0.28}
          roughness={0.42}
          metalness={0.14}
          toneMapped={!activeGlow}
        />
      </mesh>
      {/* Top RFID Barcode Tag Strip */}
      <mesh position={[0, 0.54, 0]}>
        <boxGeometry args={[0.32, 0.015, 0.22]} />
        <meshStandardMaterial color="#f8fafc" roughness={0.6} />
      </mesh>
      {/* Safe Headway Aura Ring when ON_BELT */}
      {showHeadway && carrier.state === 'ON_BELT' && (
        <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.02, 0]}>
          <ringGeometry args={[headwayRadius - 0.09, headwayRadius, 28]} />
          <meshBasicMaterial
            color={activeGlow ? '#fbbf24' : '#38bdf8'}
            transparent
            opacity={activeGlow ? 0.85 : 0.36}
            toneMapped={false}
          />
        </mesh>
      )}
    </group>
  );
});

export const ConveyorSystem3D = memo(function ConveyorSystem3D({
  state,
  simSpeed,
  paused,
  selection,
  showHeadway,
  onSelect,
}: {
  state: ResearchSnapshot | null;
  simSpeed: number;
  paused: boolean;
  selection: SelectionTarget | null;
  showHeadway: boolean;
  onSelect: (sel: SelectionTarget) => void;
}) {
  const baseTex = useMemo(() => createBeltTexture(), []);
  useEffect(() => () => baseTex.dispose(), [baseTex]);

  const geom = useMemo(() => {
    const rails: Part[] = [];
    const legs: Part[] = [];
    const belts: { pos: [number, number, number]; length: number; width: number; yaw: number; tex: THREE.CanvasTexture }[] = [];

    for (const conv of LAYOUT.conveyors) {
      for (let i = 0; i < conv.path.length - 1; i++) {
        const [ax, az] = conv.path[i];
        const [bx, bz] = conv.path[i + 1];
        const len = Math.hypot(bx - ax, bz - az);
        if (len < 0.05) continue;
        const angle = Math.atan2(bz - az, bx - ax);
        const cx = (ax + bx) / 2;
        const cz = (az + bz) / 2;
        const w = conv.width || 1.4;

        const tex = baseTex.clone();
        tex.needsUpdate = true;
        tex.repeat.set(Math.max(1, len / 1.6), 1);
        belts.push({ pos: [cx, 0.86, cz], length: len, width: w * 0.86, yaw: -angle, tex });

        // Brushed aluminum side rails
        for (const side of [-1, 1]) {
          const d = side * (w * 0.48);
          rails.push({
            pos: [cx - Math.sin(angle) * d, 0.94, cz + Math.cos(angle) * d],
            scale: [len, 0.24, 0.075],
            yaw: -angle,
          });
        }

        // Steel support trestles every ~4m
        const count = Math.max(2, Math.ceil(len / 4.2));
        for (let s = 0; s < count; s++) {
          const dist = (len * (s + 0.5)) / count;
          const sx = ax + Math.cos(angle) * dist;
          const sz = az + Math.sin(angle) * dist;
          for (const side of [-1, 1]) {
            legs.push({
              pos: [sx - Math.sin(angle) * side * w * 0.4, 0.41, sz + Math.cos(angle) * side * w * 0.4],
              scale: [0.11, 0.82, 0.11],
              yaw: -angle,
            });
          }
          legs.push({
            pos: [sx, 0.25, sz],
            scale: [0.09, 0.08, w * 0.85],
            yaw: -angle,
          });
        }
      }
    }
    return { rails, legs, belts };
  }, [baseTex]);

  useEffect(() => () => geom.belts.forEach((b) => b.tex.dispose()), [geom]);

  const railRef = useRef<THREE.InstancedMesh>(null!);
  const legRef = useRef<THREE.InstancedMesh>(null!);

  useLayoutEffect(() => {
    const obj = new THREE.Object3D();
    const fill = (ref: THREE.InstancedMesh | null, list: Part[]) => {
      if (!ref || !list.length) return;
      list.forEach((p, idx) => {
        obj.position.set(p.pos[0], p.pos[1], p.pos[2]);
        obj.scale.set(p.scale[0], p.scale[1], p.scale[2]);
        obj.rotation.set(0, p.yaw, 0);
        obj.updateMatrix();
        ref.setMatrixAt(idx, obj.matrix);
      });
      ref.instanceMatrix.needsUpdate = true;
      ref.computeBoundingSphere();
    };
    fill(railRef.current, geom.rails);
    fill(legRef.current, geom.legs);
  }, [geom]);

  const beltStopped = Boolean(state?.belt?.stopped);
  const beltSpeed = state?.config?.belt_speed_mps ?? 2.0;

  // Synchronize animated conveyor belt UV offset to real authoritative belt_speed_mps!
  useFrame((_, delta) => {
    if (paused || beltStopped) return;
    const step = delta * beltSpeed * 0.65;
    for (const b of geom.belts) {
      b.tex.offset.x = (b.tex.offset.x - step) % 1;
    }
  });

  const activeCarriers = useMemo(
    () => (state?.carriers ?? []).filter((c) => c.state === 'ON_BELT' || c.state === 'READY' || c.state === 'CONSOLIDATION'),
    [state?.carriers],
  );

  const selectedOrderId = selection?.kind === 'order' ? selection.id : null;

  return (
    <group name="shared-conveyor-523m">
      {/* Brushed Anodized Aluminum Side Guardrails */}
      <instancedMesh ref={railRef} args={[undefined, undefined, geom.rails.length]} castShadow receiveShadow>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial
          color={beltStopped ? '#dc2626' : '#aeb8c4'}
          emissive={beltStopped ? '#dc2626' : '#000000'}
          emissiveIntensity={beltStopped ? 0.8 : 0}
          roughness={0.34}
          metalness={0.76}
        />
      </instancedMesh>

      {/* Dark Powder-Coated Support Trestles */}
      <instancedMesh ref={legRef} args={[undefined, undefined, geom.legs.length]} castShadow receiveShadow>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial color="#334155" roughness={0.48} metalness={0.68} />
      </instancedMesh>

      {/* Moving Ribbed Conveyor Belt Surfaces */}
      {geom.belts.map((b, i) => (
        <mesh key={i} position={b.pos} rotation={[0, b.yaw, 0]} receiveShadow>
          <boxGeometry args={[b.length, 0.11, b.width]} />
          <meshStandardMaterial
            map={b.tex}
            color={beltStopped ? '#7f1d1d' : '#cbd5e1'}
            roughness={0.62}
            metalness={0.14}
          />
        </mesh>
      ))}

      {/* 4 Corporate Photo-Eye Induction Merge Portals (IND-A .. IND-D) */}
      {ZONE_BINDINGS.map((zb) => (
        <group key={zb.inductionId} position={[zb.mergePoint[0], 0, zb.mergePoint[2]]}>
          {[-0.95, 0.95].map((dz) => (
            <mesh key={dz} position={[0, 1.35, dz]} castShadow>
              <boxGeometry args={[0.18, 2.7, 0.18]} />
              <meshStandardMaterial color="#334155" roughness={0.42} metalness={0.68} />
            </mesh>
          ))}
          <mesh position={[0, 2.68, 0]} castShadow>
            <boxGeometry args={[0.32, 0.22, 2.1]} />
            <meshStandardMaterial color="#1e293b" roughness={0.36} metalness={0.75} />
          </mesh>
          <mesh position={[0, 2.55, 0]}>
            <boxGeometry args={[0.1, 0.07, 1.65]} />
            <meshStandardMaterial
              color={beltStopped ? '#dc2626' : '#10b981'}
              emissive={beltStopped ? '#dc2626' : '#10b981'}
              emissiveIntensity={1.25}
            />
          </mesh>
        </group>
      ))}

      {/* Live Authoritative Tote Carriers */}
      {state &&
        activeCarriers.map((c) => (
          <CarrierActor
            key={c.id}
            carrier={c}
            state={state}
            simSpeed={simSpeed}
            paused={paused}
            selected={selection?.kind === 'carrier' && selection.id === c.id}
            highlightedOrder={selectedOrderId === c.order_id}
            showHeadway={showHeadway}
            onSelect={onSelect}
          />
        ))}
    </group>
  );
});
