import { memo, useLayoutEffect, useMemo, useRef } from 'react';
import * as THREE from 'three';
import { LAYOUT } from './warehouseCoords';

type BoxPart = { pos: [number, number, number]; scale: [number, number, number]; yaw: number; color?: THREE.Color };

/**
 * Zone-differentiated 247-rack industrial storage system (5 GPU InstancedMesh calls):
 * - ZONE_A (Z1 · Precision): Anthracite uprights + Steel-Teal load beams + Precision Polymer Totes
 * - ZONE_B (Z2 · Heavy Pallet): Heavy charcoal uprights + Industrial Terracotta beams + Kraft Pallets
 * - ZONE_C (Z3 · Fast-Mover): Dark slate uprights + Emerald-Steel beams + High-velocity Cases
 * - ZONE_D (Z4 · Multi-SKU): Deep titanium uprights + Royal-Indigo beams + Protective Equipment Cases
 */
const ZONE_BEAM_COLORS: Record<string, THREE.Color> = {
  ZONE_A: new THREE.Color('#0f766e'),
  ZONE_B: new THREE.Color('#c2591a'),
  ZONE_C: new THREE.Color('#059669'),
  ZONE_D: new THREE.Color('#4f46e5'),
};

const ZONE_TOTE_PALETTES: Record<string, THREE.Color[]> = {
  ZONE_A: [new THREE.Color('#0d9488'), new THREE.Color('#1e40af'), new THREE.Color('#475569')],
  ZONE_B: [new THREE.Color('#b45309'), new THREE.Color('#78350f'), new THREE.Color('#57534e')],
  ZONE_C: [new THREE.Color('#047857'), new THREE.Color('#0f766e'), new THREE.Color('#334155')],
  ZONE_D: [new THREE.Color('#4338ca'), new THREE.Color('#3730a3'), new THREE.Color('#475569')],
};

export const StockedRacksInstanced = memo(function StockedRacksInstanced({
  detailedCargo = true,
}: {
  detailedCargo?: boolean;
}) {
  const parts = useMemo(() => {
    const uprights: BoxPart[] = [];
    const beams: BoxPart[] = [];
    const pallets: BoxPart[] = [];
    const cartons: BoxPart[] = [];
    const totes: BoxPart[] = [];

    const cartonPalette = [
      new THREE.Color('#b08962'),
      new THREE.Color('#9c7650'),
      new THREE.Color('#bf9b74'),
      new THREE.Color('#8a6544'),
    ];

    let seed = 4242;
    const rand = () => {
      seed = (seed * 16807) % 2147483647;
      return (seed - 1) / 2147483646;
    };

    for (const rack of LAYOUT.racks) {
      const [rx, , rz] = rack.position;
      const [sx, sy, sz] = rack.size;
      const yaw = ((rack.rotation || 0) * Math.PI) / 180;
      const cos = Math.cos(yaw);
      const sin = Math.sin(yaw);
      const toWorld = (lx: number, ly: number, lz: number): [number, number, number] => [
        rx + lx * cos - lz * sin,
        ly,
        rz + lx * sin + lz * cos,
      ];

      const beamColor = ZONE_BEAM_COLORS[rack.zone] ?? ZONE_BEAM_COLORS.ZONE_B;
      const zoneTotes = ZONE_TOTE_PALETTES[rack.zone] ?? ZONE_TOTE_PALETTES.ZONE_A;
      const toteRatio = rack.zone === 'ZONE_A' || rack.zone === 'ZONE_D' ? 0.52 : rack.zone === 'ZONE_C' ? 0.38 : 0.16;

      const levels = Math.min(5, Math.max(3, rack.levels || 4));
      const bayCount = Math.max(1, Math.round(sx / 2.6));
      const halfX = sx / 2;
      const halfZ = sz / 2;

      for (let b = 0; b <= bayCount; b++) {
        const lx = -halfX + (sx * b) / bayCount;
        for (const side of [-1, 1]) {
          uprights.push({
            pos: toWorld(lx, sy / 2, side * (halfZ - 0.06)),
            scale: [0.11, sy, 0.11],
            yaw,
          });
        }
      }

      for (let lvl = 0; lvl < levels; lvl++) {
        const y = 0.25 + (lvl * (sy - 0.7)) / levels;
        for (const side of [-1, 1]) {
          beams.push({
            pos: toWorld(0, y, side * (halfZ - 0.05)),
            scale: [sx, 0.12, 0.085],
            yaw,
            color: beamColor,
          });
        }

        if (!detailedCargo) continue;

        const slots = Math.max(1, Math.floor(sx / 1.45));
        for (let s = 0; s < slots; s++) {
          if (rand() < 0.22) continue;
          const lx = -halfX + ((s + 0.5) * sx) / slots;
          const bw = Math.min(1.15, (sx / slots) * 0.78);
          const bd = Math.min(1.05, sz * 0.78);

          pallets.push({
            pos: toWorld(lx, y + 0.11, 0),
            scale: [bw, 0.11, bd],
            yaw,
          });

          const h = 0.44 + rand() * 0.5;
          if (rand() >= toteRatio) {
            cartons.push({
              pos: toWorld(lx + (rand() - 0.5) * 0.05, y + 0.17 + h / 2, (rand() - 0.5) * 0.04),
              scale: [bw * (0.78 + rand() * 0.16), h, bd * (0.76 + rand() * 0.16)],
              yaw,
              color: cartonPalette[Math.floor(rand() * cartonPalette.length)],
            });
          } else {
            totes.push({
              pos: toWorld(lx, y + 0.17 + h * 0.34, 0),
              scale: [bw * 0.84, h * 0.68, bd * 0.8],
              yaw,
              color: zoneTotes[Math.floor(rand() * zoneTotes.length)],
            });
          }
        }
      }
    }

    return { uprights, beams, pallets, cartons, totes };
  }, [detailedCargo]);

  const upRef = useRef<THREE.InstancedMesh>(null!);
  const beamRef = useRef<THREE.InstancedMesh>(null!);
  const palRef = useRef<THREE.InstancedMesh>(null!);
  const boxRef = useRef<THREE.InstancedMesh>(null!);
  const toteRef = useRef<THREE.InstancedMesh>(null!);

  useLayoutEffect(() => {
    const obj = new THREE.Object3D();
    const fill = (ref: THREE.InstancedMesh | null, list: BoxPart[], useColor = false) => {
      if (!ref || !list.length) return;
      for (let i = 0; i < list.length; i++) {
        const p = list[i];
        obj.position.set(p.pos[0], p.pos[1], p.pos[2]);
        obj.scale.set(p.scale[0], p.scale[1], p.scale[2]);
        obj.rotation.set(0, -p.yaw, 0);
        obj.updateMatrix();
        ref.setMatrixAt(i, obj.matrix);
        if (useColor && p.color) ref.setColorAt(i, p.color);
      }
      ref.instanceMatrix.needsUpdate = true;
      if (useColor && ref.instanceColor) ref.instanceColor.needsUpdate = true;
      ref.computeBoundingSphere();
    };
    fill(upRef.current, parts.uprights);
    fill(beamRef.current, parts.beams, true);
    fill(palRef.current, parts.pallets);
    fill(boxRef.current, parts.cartons, true);
    fill(toteRef.current, parts.totes, true);
  }, [parts]);

  return (
    <group name="stocked-racks-247">
      {/* Dark Brushed Structural Steel Uprights */}
      <instancedMesh ref={upRef} args={[undefined, undefined, parts.uprights.length]} castShadow receiveShadow>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial color="#3b495e" roughness={0.36} metalness={0.78} />
      </instancedMesh>
      {/* Zone-Differentiated Architectural Steel Load Beams */}
      <instancedMesh ref={beamRef} args={[undefined, undefined, parts.beams.length]} castShadow receiveShadow>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial roughness={0.42} metalness={0.42} />
      </instancedMesh>
      {/* Timber Pallets */}
      {parts.pallets.length > 0 && (
        <instancedMesh ref={palRef} args={[undefined, undefined, parts.pallets.length]} receiveShadow>
          <boxGeometry args={[1, 1, 1]} />
          <meshStandardMaterial color="#7d6245" roughness={0.86} metalness={0.05} />
        </instancedMesh>
      )}
      {/* Corrugated Shipping Cartons */}
      {parts.cartons.length > 0 && (
        <instancedMesh ref={boxRef} args={[undefined, undefined, parts.cartons.length]} castShadow receiveShadow>
          <boxGeometry args={[1, 1, 1]} />
          <meshStandardMaterial roughness={0.82} metalness={0.04} />
        </instancedMesh>
      )}
      {/* Zone-Specific Industrial Polymer Cases & Totes */}
      {parts.totes.length > 0 && (
        <instancedMesh ref={toteRef} args={[undefined, undefined, parts.totes.length]} castShadow receiveShadow>
          <boxGeometry args={[1, 1, 1]} />
          <meshStandardMaterial roughness={0.36} metalness={0.28} />
        </instancedMesh>
      )}
    </group>
  );
});
