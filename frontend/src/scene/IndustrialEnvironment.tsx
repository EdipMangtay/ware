import { memo, useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { useThree } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import * as THREE from 'three';
import { LAYOUT, W_DEPTH, W_HEIGHT, W_WIDTH, ZONE_BINDINGS } from './warehouseCoords';

/**
 * Rich, balanced Dark Industrial Architectural Studio PMREM IBL environment.
 * Gives brushed steel, dark basalt epoxy concrete, titanium robot shells,
 * and anodized aluminum rails deep NVIDIA Omniverse showroom reflections
 * without overexposing the scene.
 */
function buildDarkIndustrialEnv(gl: THREE.WebGLRenderer): {
  envMap: THREE.Texture;
  pmrem: THREE.PMREMGenerator;
} {
  const pmrem = new THREE.PMREMGenerator(gl);
  pmrem.compileEquirectangularShader();

  const envScene = new THREE.Scene();
  envScene.background = new THREE.Color('#0e141e');

  const warmBay = new THREE.MeshBasicMaterial({ color: new THREE.Color(2.4, 2.25, 2.0) });
  const coolRim = new THREE.MeshBasicMaterial({ color: new THREE.Color(0.85, 1.35, 1.8) });
  const floorBounce = new THREE.MeshBasicMaterial({ color: new THREE.Color(0.18, 0.22, 0.28) });

  const floor = new THREE.Mesh(new THREE.PlaneGeometry(44, 44), floorBounce);
  floor.position.set(0, -7, 0);
  floor.rotation.x = -Math.PI / 2;
  envScene.add(floor);

  for (let x = -12; x <= 12; x += 6) {
    for (let z = -10; z <= 10; z += 10) {
      const strip = new THREE.Mesh(new THREE.PlaneGeometry(3.6, 0.55), warmBay);
      strip.position.set(x, 8.5, z);
      strip.rotation.x = Math.PI / 2;
      envScene.add(strip);
    }
  }
  const sideCool = new THREE.Mesh(new THREE.PlaneGeometry(18, 5), coolRim);
  sideCool.position.set(15, 2.5, 0);
  sideCool.rotation.y = -Math.PI / 2;
  envScene.add(sideCool);

  const rt = pmrem.fromScene(envScene, 0.04);
  warmBay.dispose();
  coolRim.dispose();
  floorBounce.dispose();
  return { envMap: rt.texture, pmrem };
}

/** Procedural satin dark basalt-concrete industrial warehouse floor texture. */
function useDarkConcreteTextures() {
  return useMemo(() => {
    const size = 512;
    const colorCanvas = document.createElement('canvas');
    colorCanvas.width = size;
    colorCanvas.height = size;
    const ctx = colorCanvas.getContext('2d')!;

    ctx.fillStyle = '#242d3a';
    ctx.fillRect(0, 0, size, size);

    let seed = 2026;
    const rand = () => {
      seed = (seed * 16807) % 2147483647;
      return (seed - 1) / 2147483646;
    };

    for (let i = 0; i < 4200; i++) {
      const x = rand() * size;
      const y = rand() * size;
      const r = 1.5 + rand() * 4.5;
      const lum = Math.floor(30 + rand() * 24);
      ctx.fillStyle = `rgba(${lum}, ${lum + 7}, ${lum + 15}, 0.30)`;
      ctx.fillRect(x, y, r, r);
    }

    // Precision architectural concrete slab seams
    ctx.strokeStyle = 'rgba(10, 14, 20, 0.72)';
    ctx.lineWidth = 1.8;
    const step = size / 4;
    for (let k = 0; k <= 4; k++) {
      ctx.beginPath();
      ctx.moveTo(k * step, 0);
      ctx.lineTo(k * step, size);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(0, k * step);
      ctx.lineTo(size, k * step);
      ctx.stroke();
    }
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.07)';
    ctx.lineWidth = 1;
    for (let k = 0; k < 4; k++) {
      ctx.beginPath();
      ctx.moveTo(k * step + 2, 0);
      ctx.lineTo(k * step + 2, size);
      ctx.stroke();
    }

    const albedo = new THREE.CanvasTexture(colorCanvas);
    albedo.wrapS = albedo.wrapT = THREE.RepeatWrapping;
    albedo.repeat.set(18, 12);
    albedo.anisotropy = 8;
    albedo.colorSpace = THREE.SRGBColorSpace;

    const roughCanvas = document.createElement('canvas');
    roughCanvas.width = 256;
    roughCanvas.height = 256;
    const rctx = roughCanvas.getContext('2d')!;
    rctx.fillStyle = '#707070'; // ~0.44 satin sealed epoxy concrete
    rctx.fillRect(0, 0, 256, 256);
    for (let i = 0; i < 800; i++) {
      const x = rand() * 256;
      const y = rand() * 256;
      const v = Math.floor(85 + rand() * 75);
      rctx.fillStyle = `rgba(${v},${v},${v},0.3)`;
      rctx.fillRect(x, y, 6 + rand() * 14, 6 + rand() * 14);
    }
    const roughness = new THREE.CanvasTexture(roughCanvas);
    roughness.wrapS = roughness.wrapT = THREE.RepeatWrapping;
    roughness.repeat.set(18, 12);

    return { albedo, roughness };
  }, []);
}

export const ZONE_SPECIALTY: Record<
  string,
  { color: string; floorTint: string; title: string; subtitle: string }
> = {
  Z1: {
    color: '#14b8a6',
    floorTint: '#112a2c',
    title: 'ZONE 1 · Hassas Toplama',
    subtitle: 'İnsansı + Pod AMR · IND-A',
  },
  Z2: {
    color: '#d97706',
    floorTint: '#2b2217',
    title: 'ZONE 2 · Ağır Palet & Yük',
    subtitle: '6-DoF Kol + Forklift · IND-B',
  },
  Z3: {
    color: '#10b981',
    floorTint: '#122920',
    title: 'ZONE 3 · Hızlı Akış (Fast-Mover)',
    subtitle: 'Forklift + Hızlı Pod · IND-C',
  },
  Z4: {
    color: '#6366f1',
    floorTint: '#1c1d33',
    title: 'ZONE 4 · Çoklu-SKU & Hassas',
    subtitle: 'İnsansı + 6-DoF Kol · IND-D',
  },
};

export const IndustrialEnvironment = memo(function IndustrialEnvironment({
  shadows,
  shadowSize,
  cutawayRoof,
  volumetricLights,
}: {
  shadows: boolean;
  shadowSize: number;
  cutawayRoof: boolean;
  volumetricLights: boolean;
  showLabels?: boolean;
}) {
  const { scene, gl } = useThree();
  const isWebGpu = Boolean((gl as unknown as { isWebGPURenderer?: boolean }).isWebGPURenderer);
  const floorTex = useDarkConcreteTextures();

  useEffect(() => {
    // Executive Dark Obsidian Architectural Backdrop (zero eye strain, maximum asset contrast)
    scene.background = new THREE.Color('#0f151f');
    scene.fog = new THREE.Fog('#0f151f', 260, 580);
    if (isWebGpu) {
      scene.environment = null;
      return;
    }
    const { envMap, pmrem } = buildDarkIndustrialEnv(gl);
    scene.environment = envMap;
    scene.environmentIntensity = 0.78;
    return () => {
      scene.environment = null;
      envMap.dispose();
      pmrem.dispose();
    };
  }, [scene, gl, isWebGpu]);

  useEffect(() => {
    return () => {
      floorTex.albedo.dispose();
      floorTex.roughness.dispose();
    };
  }, [floorTex]);

  const sunTarget = useMemo(() => {
    const o = new THREE.Object3D();
    o.position.set(W_WIDTH / 2, 0, W_DEPTH / 2);
    return o;
  }, []);

  const archData = useMemo(() => {
    const columns: [number, number, number][] = [];
    const colXs = [0, 30, 60, 86, 94, 120, 150, 180];
    const colZs = [0, 30, 60, 90, 120];
    for (const x of colXs) {
      for (const z of colZs) {
        if (x === 0 || x === 180 || z === 0 || z === 120 || x === 86 || x === 94) {
          columns.push([x, W_HEIGHT / 2, z]);
        }
      }
    }

    const lights: [number, number, number][] = [];
    for (let x = 22; x <= 158; x += 28) {
      for (let z = 20; z <= 100; z += 26) {
        lights.push([x, W_HEIGHT - 0.55, z]);
      }
    }

    const trusses: number[] = [0, 20, 40, 60, 80, 100, 120];
    return { columns, lights, trusses };
  }, []);

  const colRef = useRef<THREE.InstancedMesh>(null!);
  const bollardRef = useRef<THREE.InstancedMesh>(null!);
  const lightRef = useRef<THREE.InstancedMesh>(null!);
  const coneRef = useRef<THREE.InstancedMesh>(null!);

  useLayoutEffect(() => {
    const obj = new THREE.Object3D();
    if (colRef.current) {
      archData.columns.forEach(([x, y, z], i) => {
        obj.position.set(x, y, z);
        obj.scale.set(0.5, W_HEIGHT, 0.5);
        obj.rotation.set(0, 0, 0);
        obj.updateMatrix();
        colRef.current.setMatrixAt(i, obj.matrix);
      });
      colRef.current.instanceMatrix.needsUpdate = true;
    }
    if (bollardRef.current) {
      archData.columns.forEach(([x, , z], i) => {
        obj.position.set(x, 0.65, z);
        obj.scale.set(0.64, 1.3, 0.64);
        obj.rotation.set(0, 0, 0);
        obj.updateMatrix();
        bollardRef.current.setMatrixAt(i, obj.matrix);
      });
      bollardRef.current.instanceMatrix.needsUpdate = true;
    }
    if (lightRef.current) {
      archData.lights.forEach(([x, y, z], i) => {
        obj.position.set(x, y, z);
        obj.scale.set(4.0, 0.14, 0.52);
        obj.rotation.set(0, 0, 0);
        obj.updateMatrix();
        lightRef.current.setMatrixAt(i, obj.matrix);
      });
      lightRef.current.instanceMatrix.needsUpdate = true;
    }
    if (coneRef.current) {
      archData.lights.forEach(([x, , z], i) => {
        obj.position.set(x, W_HEIGHT * 0.52, z);
        obj.scale.set(1, 1, 1);
        obj.rotation.set(0, 0, 0);
        obj.updateMatrix();
        coneRef.current.setMatrixAt(i, obj.matrix);
      });
      coneRef.current.instanceMatrix.needsUpdate = true;
    }
  }, [archData]);

  return (
    <group name="industrial-environment">
      {/* Balanced Executive Dark Showroom Lighting (Warm 4500K Key + Cool Slate Fill) */}
      <ambientLight intensity={0.34} color="#cbd5e1" />
      <hemisphereLight args={['#dce7f5', '#1a222e', 0.85]} />
      <directionalLight
        target={sunTarget}
        position={[36, 126, -26]}
        intensity={1.95}
        color="#fff6e6"
        castShadow={shadows}
        shadow-mapSize={[shadowSize, shadowSize]}
        shadow-bias={-0.00014}
        shadow-normalBias={0.035}
        shadow-radius={2.2}
        shadow-camera-left={-128}
        shadow-camera-right={128}
        shadow-camera-top={96}
        shadow-camera-bottom={-96}
        shadow-camera-near={10}
        shadow-camera-far={340}
      />
      <primitive object={sunTarget} />
      {/* Cool Steel Architectural Rim Light */}
      <directionalLight position={[215, 58, 165]} intensity={0.78} color="#93c5fd" />
      {/* Subtle Warm Back-Fill on West Zone */}
      <directionalLight position={[-55, 42, 35]} intensity={0.42} color="#fde68a" />

      {/* Outer Dark Asphalt Industrial Site Apron */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[W_WIDTH / 2, -0.06, W_DEPTH / 2]} receiveShadow>
        <planeGeometry args={[W_WIDTH + 160, W_DEPTH + 160]} />
        <meshStandardMaterial color="#141b25" roughness={0.9} metalness={0.08} />
      </mesh>

      {/* Main 180 x 120 m Velvety Matte-Satin Dark Basalt-Concrete Warehouse Floor (Zero Glare Hot-Spots) */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[W_WIDTH / 2, 0, W_DEPTH / 2]} receiveShadow>
        <planeGeometry args={[W_WIDTH, W_DEPTH]} />
        <meshStandardMaterial
          map={floorTex.albedo}
          roughnessMap={floorTex.roughness}
          roughness={0.72}
          metalness={0.08}
        />
      </mesh>

      {/* Central AMR Transit Highway & Cross-Corridors */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[90, 0.012, 60]} receiveShadow>
        <planeGeometry args={[7.6, 114]} />
        <meshStandardMaterial color="#2d3848" roughness={0.5} metalness={0.2} />
      </mesh>
      {/* Authentic Safety-Gold Logistics Lane Markings */}
      {[-3.65, 3.65].map((dx) => (
        <mesh key={dx} rotation={[-Math.PI / 2, 0, 0]} position={[90 + dx, 0.022, 60]}>
          <planeGeometry args={[0.16, 112]} />
          <meshStandardMaterial color="#d4a017" roughness={0.45} metalness={0.12} />
        </mesh>
      ))}
      {[14.5, 109.5].map((z) => (
        <mesh key={z} rotation={[-Math.PI / 2, 0, 0]} position={[90, 0.011, z]} receiveShadow>
          <planeGeometry args={[176, 3.4]} />
          <meshStandardMaterial color="#2b3645" roughness={0.52} metalness={0.18} />
        </mesh>
      ))}

      {/* 4 Architecturally Distinct Operational Zones (Z1..Z4) */}
      {ZONE_BINDINGS.map((zb) => {
        const spec = ZONE_SPECIALTY[zb.researchZoneId] ?? ZONE_SPECIALTY.Z1;
        return (
          <group key={zb.researchZoneId}>
            {/* Subtle specialized epoxy floor finish per zone */}
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[zb.bounds.cx, 0.01, zb.bounds.cz]} receiveShadow>
              <planeGeometry args={[zb.bounds.w, zb.bounds.d]} />
              <meshStandardMaterial color={spec.floorTint} transparent opacity={0.42} roughness={0.46} metalness={0.18} />
            </mesh>
            {/* Architectural metallic border strip (subtle, non-neon) */}
            {[
              [zb.bounds.cx, 0.02, zb.bounds.z0, zb.bounds.w, 0.18],
              [zb.bounds.cx, 0.02, zb.bounds.z1, zb.bounds.w, 0.18],
              [zb.bounds.x0, 0.02, zb.bounds.cz, 0.18, zb.bounds.d],
              [zb.bounds.x1, 0.02, zb.bounds.cz, 0.18, zb.bounds.d],
            ].map(([x, y, z, w, d], idx) => (
              <mesh key={idx} rotation={[-Math.PI / 2, 0, 0]} position={[x, y, z]}>
                <planeGeometry args={[w, d]} />
                <meshStandardMaterial
                  color={spec.color}
                  emissive={spec.color}
                  emissiveIntensity={0.42}
                  roughness={0.4}
                />
              </mesh>
            ))}
            {/* Suspended Industrial Zone Gantry Banner */}
            <Html position={[zb.bounds.cx, 10.8, zb.bounds.cz]} center zIndexRange={[10, 0]}>
              <div className="wt-3d-zone-sign" style={{ borderLeftColor: spec.color }}>
                <span className="wt-3d-zone-dot" style={{ background: spec.color }} />
                <div>
                  <strong>{spec.title}</strong>
                  <small>{spec.subtitle}</small>
                </div>
              </div>
            </Html>
          </group>
        );
      })}

      {/* Dark Architectural Gunmetal Structural Steel Columns + Safety-Gold Impact Collars */}
      <instancedMesh ref={colRef} args={[undefined, undefined, archData.columns.length]} castShadow receiveShadow>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial color="#364356" roughness={0.38} metalness={0.78} />
      </instancedMesh>
      <instancedMesh ref={bollardRef} args={[undefined, undefined, archData.columns.length]} castShadow receiveShadow>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial color="#c99312" roughness={0.42} metalness={0.28} />
      </instancedMesh>

      {/* Industrial Concrete Perimeter Curb Wall */}
      {[
        [W_WIDTH / 2, 0.65, 0, W_WIDTH, 1.3, 0.36],
        [W_WIDTH / 2, 0.65, W_DEPTH, W_WIDTH, 1.3, 0.36],
        [0, 0.65, W_DEPTH / 2, 0.36, 1.3, W_DEPTH],
        [W_WIDTH, 0.65, W_DEPTH / 2, 0.36, 1.3, W_DEPTH],
      ].map(([x, y, z, w, h, d], idx) => (
        <mesh key={idx} position={[x, y, z]} castShadow receiveShadow>
          <boxGeometry args={[w, h, d]} />
          <meshStandardMaterial color="#273344" roughness={0.58} metalness={0.48} />
        </mesh>
      ))}

      {/* Overhead Steel Roof Trusses */}
      {archData.trusses.map((z) => (
        <mesh key={z} position={[W_WIDTH / 2, W_HEIGHT - 0.16, z]}>
          <boxGeometry args={[W_WIDTH, 0.28, 0.2]} />
          <meshStandardMaterial
            color="#475569"
            roughness={0.36}
            metalness={0.82}
            transparent={cutawayRoof}
            opacity={cutawayRoof ? 0.26 : 0.96}
          />
        </mesh>
      ))}

      {/* Full Enclosed Building Shell when Cutaway Mode is OFF */}
      {!cutawayRoof && (
        <group>
          <mesh position={[W_WIDTH / 2, W_HEIGHT + 0.14, W_DEPTH / 2]}>
            <boxGeometry args={[W_WIDTH + 0.6, 0.26, W_DEPTH + 0.6]} />
            <meshStandardMaterial color="#18202c" roughness={0.62} metalness={0.48} />
          </mesh>
          <mesh position={[W_WIDTH / 2, W_HEIGHT / 2, 0]}>
            <boxGeometry args={[W_WIDTH, W_HEIGHT, 0.28]} />
            <meshStandardMaterial color="#1e293b" roughness={0.6} metalness={0.4} />
          </mesh>
          <mesh position={[0, W_HEIGHT / 2, W_DEPTH / 2]}>
            <boxGeometry args={[0.28, W_HEIGHT, W_DEPTH]} />
            <meshStandardMaterial color="#1e293b" roughness={0.6} transparent opacity={0.35} />
          </mesh>
          <mesh position={[W_WIDTH, W_HEIGHT / 2, W_DEPTH / 2]}>
            <boxGeometry args={[0.28, W_HEIGHT, W_DEPTH]} />
            <meshStandardMaterial color="#1e293b" roughness={0.6} transparent opacity={0.35} />
          </mesh>
        </group>
      )}

      {/* Refined 4500K Warm-White High-Bay Luminaires (Restrained Architectural Glow) */}
      <instancedMesh ref={lightRef} args={[undefined, undefined, archData.lights.length]}>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial
          color="#f8fafc"
          emissive="#fef3c7"
          emissiveIntensity={1.25}
          roughness={0.25}
        />
      </instancedMesh>

      {/* Optional Volumetric High-Bay Light Shafts */}
      {volumetricLights && (
        <instancedMesh ref={coneRef} args={[undefined, undefined, archData.lights.length]}>
          <coneGeometry args={[5.8, W_HEIGHT * 0.85, 12, 1, true]} />
          <meshBasicMaterial
            color="#fef3c7"
            transparent
            opacity={0.018}
            depthWrite={false}
            side={THREE.DoubleSide}
            blending={THREE.AdditiveBlending}
          />
        </instancedMesh>
      )}

      {/* Flush Industrial Loading Dock Bays (Strictly inside dock.rect — Zero Conveyor/Rack Clipping) */}
      {LAYOUT.docks.map((dock) => {
        const [x0, z0, x1, z1] = dock.rect;
        const cx = (x0 + x1) / 2;
        const cz = (z0 + z1) / 2;
        const w = Math.max(2, x1 - x0);
        const d = Math.max(2, z1 - z0);
        const isOutbound = dock.kind === 'OUTBOUND';
        return (
          <group key={dock.id} position={[cx, 0, cz]}>
            {/* Flush recessed dock floor apron */}
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.018, 0]} receiveShadow>
              <planeGeometry args={[w, d]} />
              <meshStandardMaterial
                color={isOutbound ? '#172b28' : '#1a2536'}
                roughness={0.72}
                metalness={0.1}
              />
            </mesh>
            {/* Subtle safety threshold bar at dock edge */}
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.024, isOutbound ? d / 2 - 0.15 : -d / 2 + 0.15]}>
              <planeGeometry args={[w * 0.9, 0.22]} />
              <meshStandardMaterial color="#c99312" roughness={0.55} />
            </mesh>
            {/* Recessed Dark Steel Roll-Up Dock Door Frame */}
            <mesh position={[0, 1.9, isOutbound ? d / 2 - 0.12 : -d / 2 + 0.12]} castShadow>
              <boxGeometry args={[Math.min(4.8, w - 0.8), 3.6, 0.18]} />
              <meshStandardMaterial color="#273344" roughness={0.5} metalness={0.62} />
            </mesh>
          </group>
        );
      })}
    </group>
  );
});
