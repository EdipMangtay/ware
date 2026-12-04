import { memo, useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import * as THREE from 'three';
import type { ResearchSnapshot, Robot, SelectionTarget } from '../types/simulation';
import { getRobotWorldPose, orderColor } from './warehouseCoords';

export type RobotArchetype = 'HUMANOID' | 'ARM_AMR' | 'FORK_AMR' | 'POD_AMR';

export const ROBOT_ARCHETYPE_META: Record<
  RobotArchetype,
  { label: string; short: string; accent: string }
> = {
  HUMANOID: { label: 'İnsansı Depo Robotu (Bipedal)', short: 'İNSANSI', accent: '#38bdf8' },
  ARM_AMR: { label: '6-DoF Robot Kollu Mobil Manipülatör', short: '6-DOF KOL', accent: '#f59e0b' },
  FORK_AMR: { label: 'Otonom Forklift / Reach AMR', short: 'FORKLİFT', accent: '#10b981' },
  POD_AMR: { label: 'Yüksek Hızlı Ağır Yük Pod AMR', short: 'POD AMR', accent: '#a78bfa' },
};

/**
 * Deterministic visual specialization per zone & unit so each zone deploys
 * realistic heterogeneous robotics while preserving 100% identical authoritative
 * Python physics and operational metrics.
 */
export function getRobotArchetype(robot: Robot): RobotArchetype {
  const num = parseInt(robot.id.split('-R')[1] || '1', 10) || 1;
  if (robot.zone_id === 'Z1') return num % 2 === 1 ? 'HUMANOID' : 'POD_AMR';
  if (robot.zone_id === 'Z2') return num % 2 === 1 ? 'ARM_AMR' : 'FORK_AMR';
  if (robot.zone_id === 'Z3') return num % 2 === 1 ? 'FORK_AMR' : 'POD_AMR';
  return num % 2 === 1 ? 'HUMANOID' : 'ARM_AMR';
}

/**
 * Live render-only interpolated world positions shared with StudioCameraRig
 * so Robot Follow tracks at buttery-smooth 180 FPS without tick jitter.
 */
export const SMOOTH_ROBOT_POSITIONS = new Map<string, THREE.Vector3>();

const ROBOT_STATE_COLORS: Record<string, string> = {
  IDLE: '#64748b',
  MOVING_TO_PICK: '#10b981',
  PICKING: '#f59e0b',
  CARRYING: '#14b8a6',
  DROPPING: '#38bdf8',
  CHARGING: '#3b82f6',
  FAILED: '#ef4444',
};

/** 1. Bipedal Industrial Humanoid Robot (Figure 02 / Agility Digit Style) */
function HumanoidModel({
  stateName,
  statusColor,
  isCarrying,
  isFailed,
  cargoColor,
  highlight,
}: {
  stateName: string;
  statusColor: string;
  isCarrying: boolean;
  isFailed: boolean;
  cargoColor: string;
  highlight: boolean;
}) {
  const leftLegRef = useRef<THREE.Group>(null!);
  const rightLegRef = useRef<THREE.Group>(null!);
  const leftArmRef = useRef<THREE.Group>(null!);
  const rightArmRef = useRef<THREE.Group>(null!);
  const torsoRef = useRef<THREE.Group>(null!);

  const isWalking = stateName === 'MOVING_TO_PICK' || stateName === 'CARRYING';
  const isPicking = stateName === 'PICKING' || stateName === 'DROPPING';

  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    if (leftLegRef.current && rightLegRef.current) {
      const swing = isWalking && !isFailed ? Math.sin(t * 7.5) * 0.42 : 0;
      leftLegRef.current.rotation.z = swing;
      rightLegRef.current.rotation.z = -swing;
    }
    if (torsoRef.current) {
      torsoRef.current.position.y = isWalking && !isFailed ? 1.18 + Math.abs(Math.sin(t * 7.5)) * 0.05 : 1.18;
      torsoRef.current.rotation.z = isFailed ? 0.22 : isPicking ? -0.14 : 0;
    }
    if (leftArmRef.current && rightArmRef.current) {
      if (isCarrying) {
        // Hold order carton firmly forward in both hands
        leftArmRef.current.rotation.z = 1.05;
        rightArmRef.current.rotation.z = 1.05;
      } else if (isPicking) {
        const reach = 1.15 + Math.sin(t * 5) * 0.25;
        leftArmRef.current.rotation.z = reach;
        rightArmRef.current.rotation.z = reach - 0.15;
      } else if (isWalking && !isFailed) {
        const armSwing = Math.sin(t * 7.5) * 0.35;
        leftArmRef.current.rotation.z = -armSwing;
        rightArmRef.current.rotation.z = armSwing;
      } else {
        leftArmRef.current.rotation.z = 0.08;
        rightArmRef.current.rotation.z = 0.08;
      }
    }
  });

  const shellColor = highlight ? '#f8fafc' : '#d8e0ea';

  return (
    <group scale={[1.15, 1.15, 1.15]}>
      {/* Pelvis / Hip Joint */}
      <mesh position={[0, 0.96, 0]} castShadow>
        <boxGeometry args={[0.28, 0.18, 0.42]} />
        <meshStandardMaterial color="#1e293b" roughness={0.35} metalness={0.78} />
      </mesh>

      {/* Left Articulated Leg */}
      <group ref={leftLegRef} position={[0, 0.92, -0.14]}>
        <mesh position={[0, -0.24, 0]} castShadow>
          <boxGeometry args={[0.16, 0.44, 0.15]} />
          <meshStandardMaterial color={shellColor} roughness={0.3} metalness={0.45} />
        </mesh>
        <mesh position={[0.02, -0.48, 0]}>
          <cylinderGeometry args={[0.075, 0.075, 0.16, 12]} />
          <meshStandardMaterial color="#0f172a" roughness={0.3} metalness={0.85} />
        </mesh>
        <mesh position={[-0.02, -0.68, 0]} castShadow>
          <boxGeometry args={[0.13, 0.42, 0.13]} />
          <meshStandardMaterial color="#334155" roughness={0.35} metalness={0.75} />
        </mesh>
        <mesh position={[0.07, -0.89, 0]} castShadow>
          <boxGeometry args={[0.3, 0.08, 0.16]} />
          <meshStandardMaterial color="#0f172a" roughness={0.5} metalness={0.6} />
        </mesh>
      </group>

      {/* Right Articulated Leg */}
      <group ref={rightLegRef} position={[0, 0.92, 0.14]}>
        <mesh position={[0, -0.24, 0]} castShadow>
          <boxGeometry args={[0.16, 0.44, 0.15]} />
          <meshStandardMaterial color={shellColor} roughness={0.3} metalness={0.45} />
        </mesh>
        <mesh position={[0.02, -0.48, 0]}>
          <cylinderGeometry args={[0.075, 0.075, 0.16, 12]} />
          <meshStandardMaterial color="#0f172a" roughness={0.3} metalness={0.85} />
        </mesh>
        <mesh position={[-0.02, -0.68, 0]} castShadow>
          <boxGeometry args={[0.13, 0.42, 0.13]} />
          <meshStandardMaterial color="#334155" roughness={0.35} metalness={0.75} />
        </mesh>
        <mesh position={[0.07, -0.89, 0]} castShadow>
          <boxGeometry args={[0.3, 0.08, 0.16]} />
          <meshStandardMaterial color="#0f172a" roughness={0.5} metalness={0.6} />
        </mesh>
      </group>

      {/* Sculpted Upper Torso + Arms + Optical Visor Head */}
      <group ref={torsoRef} position={[0, 1.18, 0]}>
        {/* Main Titanium/Silver Chest Chassis */}
        <mesh position={[0, 0.22, 0]} castShadow>
          <boxGeometry args={[0.34, 0.56, 0.52]} />
          <meshStandardMaterial color={shellColor} roughness={0.26} metalness={0.52} />
        </mesh>
        {/* Rear Battery Backpack */}
        <mesh position={[-0.22, 0.24, 0]} castShadow>
          <boxGeometry args={[0.16, 0.44, 0.38]} />
          <meshStandardMaterial color="#1e293b" roughness={0.38} metalness={0.75} />
        </mesh>
        {/* Glowing Chest Status Telemetry Bar */}
        <mesh position={[0.18, 0.3, 0]}>
          <boxGeometry args={[0.03, 0.08, 0.36]} />
          <meshStandardMaterial
            color={statusColor}
            emissive={statusColor}
            emissiveIntensity={1.65}
            toneMapped={false}
          />
        </mesh>

        {/* Neck & Sleek Visor Head */}
        <mesh position={[0.02, 0.56, 0]}>
          <cylinderGeometry args={[0.06, 0.08, 0.12, 12]} />
          <meshStandardMaterial color="#1e293b" roughness={0.3} metalness={0.85} />
        </mesh>
        <mesh position={[0.04, 0.72, 0]} castShadow>
          <boxGeometry args={[0.26, 0.26, 0.24]} />
          <meshStandardMaterial color="#0f172a" roughness={0.2} metalness={0.85} />
        </mesh>
        {/* Glowing Binocular Optical Visor Strip */}
        <mesh position={[0.175, 0.73, 0]}>
          <boxGeometry args={[0.02, 0.075, 0.2]} />
          <meshStandardMaterial
            color={isFailed ? '#ef4444' : '#38bdf8'}
            emissive={isFailed ? '#ef4444' : '#38bdf8'}
            emissiveIntensity={1.8}
            toneMapped={false}
          />
        </mesh>

        {/* Left & Right Articulated Arms */}
        <group ref={leftArmRef} position={[0.02, 0.42, -0.34]}>
          <mesh position={[0, -0.26, 0]} castShadow>
            <boxGeometry args={[0.12, 0.56, 0.12]} />
            <meshStandardMaterial color="#334155" roughness={0.32} metalness={0.78} />
          </mesh>
        </group>
        <group ref={rightArmRef} position={[0.02, 0.42, 0.34]}>
          <mesh position={[0, -0.26, 0]} castShadow>
            <boxGeometry args={[0.12, 0.56, 0.12]} />
            <meshStandardMaterial color="#334155" roughness={0.32} metalness={0.78} />
          </mesh>
        </group>

        {/* Carried Parcel Held Directly in Humanoid Hands */}
        {isCarrying && (
          <mesh position={[0.46, 0.18, 0]} castShadow>
            <boxGeometry args={[0.46, 0.36, 0.48]} />
            <meshStandardMaterial color={cargoColor} roughness={0.55} metalness={0.08} />
          </mesh>
        )}
      </group>
    </group>
  );
}

/** 2. Mobile Manipulator Cobot (AMR Base + Animated 6-DoF Robotic Picking Arm) */
function ArmAmrModel({
  stateName,
  statusColor,
  isCarrying,
  isFailed,
  cargoColor,
  highlight,
}: {
  stateName: string;
  statusColor: string;
  isCarrying: boolean;
  isFailed: boolean;
  cargoColor: string;
  highlight: boolean;
}) {
  const turretRef = useRef<THREE.Group>(null!);
  const boomRef = useRef<THREE.Group>(null!);
  const foreRef = useRef<THREE.Group>(null!);

  const isPicking = stateName === 'PICKING' || stateName === 'DROPPING';

  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    if (turretRef.current) {
      turretRef.current.rotation.y = isPicking && !isFailed ? Math.sin(t * 2.8) * 0.55 : 0;
    }
    if (boomRef.current) {
      boomRef.current.rotation.z = isPicking && !isFailed ? -0.48 + Math.sin(t * 4.2) * 0.22 : -0.18;
    }
    if (foreRef.current) {
      foreRef.current.rotation.z = isPicking && !isFailed ? 0.9 + Math.cos(t * 4.2) * 0.25 : 0.65;
    }
  });

  return (
    <group>
      {/* Heavy Mobile Platform Base */}
      <mesh position={[0, 0.22, 0]} castShadow receiveShadow>
        <boxGeometry args={[1.45, 0.32, 1.08]} />
        <meshStandardMaterial color="#18202c" roughness={0.45} metalness={0.62} />
      </mesh>
      <mesh position={[0, 0.44, 0]} castShadow receiveShadow>
        <boxGeometry args={[1.34, 0.16, 0.96]} />
        <meshStandardMaterial color={highlight ? '#e2e8f0' : '#334155'} roughness={0.34} metalness={0.78} />
      </mesh>
      {/* Glowing Perimeter Status Band */}
      <mesh position={[0, 0.53, 0]}>
        <boxGeometry args={[1.38, 0.05, 0.99]} />
        <meshStandardMaterial color={statusColor} emissive={statusColor} emissiveIntensity={1.5} toneMapped={false} />
      </mesh>

      {/* Rear Carried Crate Tray */}
      {isCarrying && (
        <mesh position={[-0.34, 0.82, 0]} castShadow>
          <boxGeometry args={[0.62, 0.44, 0.58]} />
          <meshStandardMaterial color={cargoColor} roughness={0.5} metalness={0.1} />
        </mesh>
      )}

      {/* Mounted 6-DoF Industrial Robotic Arm */}
      <group ref={turretRef} position={[0.25, 0.56, 0]}>
        <mesh position={[0, 0.14, 0]} castShadow>
          <cylinderGeometry args={[0.18, 0.22, 0.28, 16]} />
          <meshStandardMaterial color="#0f172a" roughness={0.3} metalness={0.85} />
        </mesh>
        {/* Shoulder Boom (Industrial Amber-Orange Finish) */}
        <group ref={boomRef} position={[0, 0.28, 0]}>
          <mesh position={[0, 0.42, 0]} castShadow>
            <boxGeometry args={[0.15, 0.86, 0.15]} />
            <meshStandardMaterial color="#d97706" roughness={0.34} metalness={0.45} />
          </mesh>
          {/* Elbow + Forearm + Gripper */}
          <group ref={foreRef} position={[0, 0.84, 0]}>
            <mesh>
              <cylinderGeometry args={[0.1, 0.1, 0.2, 12]} />
              <meshStandardMaterial color="#0f172a" roughness={0.3} metalness={0.85} />
            </mesh>
            <mesh position={[0.34, 0, 0]} castShadow>
              <boxGeometry args={[0.68, 0.11, 0.11]} />
              <meshStandardMaterial color="#e2e8f0" roughness={0.3} metalness={0.72} />
            </mesh>
            {/* Gripper Head */}
            <mesh position={[0.72, 0, 0]}>
              <boxGeometry args={[0.14, 0.22, 0.22]} />
              <meshStandardMaterial color="#1e293b" roughness={0.35} metalness={0.82} />
            </mesh>
          </group>
        </group>
      </group>
    </group>
  );
}

/** 3. Autonomous Counterbalanced Forklift / Reach AMR */
function ForkAmrModel({
  stateName,
  statusColor,
  isCarrying,
  cargoColor,
  highlight,
}: {
  stateName: string;
  statusColor: string;
  isCarrying: boolean;
  cargoColor: string;
  highlight: boolean;
}) {
  const carriageRef = useRef<THREE.Group>(null!);
  const isLifting = stateName === 'PICKING' || stateName === 'DROPPING';

  useFrame(({ clock }) => {
    if (!carriageRef.current) return;
    const targetY = isLifting ? 0.95 + Math.sin(clock.elapsedTime * 3.2) * 0.45 : isCarrying ? 0.42 : 0.14;
    carriageRef.current.position.y = THREE.MathUtils.lerp(carriageRef.current.position.y, targetY, 0.12);
  });

  return (
    <group>
      {/* Heavy Counterweight Chassis */}
      <mesh position={[-0.22, 0.36, 0]} castShadow receiveShadow>
        <boxGeometry args={[1.18, 0.56, 0.98]} />
        <meshStandardMaterial color={highlight ? '#e2e8f0' : '#2c3849'} roughness={0.38} metalness={0.68} />
      </mesh>
      {/* Industrial Safety-Amber Counterweight Trim */}
      <mesh position={[-0.76, 0.38, 0]} castShadow>
        <boxGeometry args={[0.16, 0.46, 0.96]} />
        <meshStandardMaterial color="#d97706" roughness={0.4} metalness={0.25} />
      </mesh>
      {/* Overhead Safety Roll-Cage Frame & Beacon */}
      <mesh position={[-0.25, 1.38, 0]} castShadow>
        <boxGeometry args={[0.96, 0.08, 0.9]} />
        <meshStandardMaterial color="#1e293b" roughness={0.4} metalness={0.78} />
      </mesh>
      <mesh position={[-0.25, 1.48, 0]}>
        <cylinderGeometry args={[0.09, 0.11, 0.12, 12]} />
        <meshStandardMaterial color={statusColor} emissive={statusColor} emissiveIntensity={1.65} toneMapped={false} />
      </mesh>

      {/* Twin Vertical Telescopic Steel Mast Rails (Front) */}
      {[-0.32, 0.32].map((dz) => (
        <mesh key={dz} position={[0.46, 1.15, dz]} castShadow>
          <boxGeometry args={[0.1, 2.15, 0.1]} />
          <meshStandardMaterial color="#0f172a" roughness={0.32} metalness={0.86} />
        </mesh>
      ))}

      {/* Motorized Elevating Fork Carriage */}
      <group ref={carriageRef} position={[0.56, 0.25, 0]}>
        <mesh position={[0, 0.2, 0]} castShadow>
          <boxGeometry args={[0.08, 0.42, 0.78]} />
          <meshStandardMaterial color="#475569" roughness={0.35} metalness={0.8} />
        </mesh>
        {[-0.24, 0.24].map((dz) => (
          <mesh key={dz} position={[0.42, 0, dz]} castShadow>
            <boxGeometry args={[0.82, 0.05, 0.12]} />
            <meshStandardMaterial color="#94a3b8" roughness={0.3} metalness={0.85} />
          </mesh>
        ))}
        {isCarrying && (
          <group position={[0.44, 0.28, 0]}>
            <mesh position={[0, -0.2, 0]} castShadow>
              <boxGeometry args={[0.78, 0.09, 0.78]} />
              <meshStandardMaterial color="#7d6245" roughness={0.85} />
            </mesh>
            <mesh position={[0, 0.1, 0]} castShadow>
              <boxGeometry args={[0.68, 0.48, 0.64]} />
              <meshStandardMaterial color={cargoColor} roughness={0.5} metalness={0.08} />
            </mesh>
          </group>
        )}
      </group>
    </group>
  );
}

/** 4. High-Speed Heavy-Lift Pod AMR (Proteus / MiR Autonomous Shuttle) */
function PodAmrModel({
  statusColor,
  isCarrying,
  isFailed,
  cargoColor,
  highlight,
}: {
  statusColor: string;
  isCarrying: boolean;
  isFailed: boolean;
  cargoColor: string;
  highlight: boolean;
}) {
  const lidarRef = useRef<THREE.Mesh>(null!);
  useFrame((_, delta) => {
    if (lidarRef.current && !isFailed) lidarRef.current.rotation.y += delta * 5.2;
  });

  return (
    <group>
      <mesh position={[0, 0.17, 0]} castShadow receiveShadow>
        <boxGeometry args={[1.32, 0.22, 1.02]} />
        <meshStandardMaterial color="#0f172a" roughness={0.58} metalness={0.4} />
      </mesh>
      <mesh position={[0, 0.42, 0]} castShadow receiveShadow>
        <boxGeometry args={[1.2, 0.32, 0.9]} />
        <meshStandardMaterial color={highlight ? '#f8fafc' : '#475569'} roughness={0.28} metalness={0.8} />
      </mesh>
      <mesh position={[0, 0.6, 0]}>
        <boxGeometry args={[1.22, 0.055, 0.92]} />
        <meshStandardMaterial color={statusColor} emissive={statusColor} emissiveIntensity={1.6} toneMapped={false} />
      </mesh>
      <mesh ref={lidarRef} position={[0.42, 0.72, 0]} castShadow>
        <cylinderGeometry args={[0.13, 0.15, 0.2, 16]} />
        <meshStandardMaterial color="#0f172a" roughness={0.22} metalness={0.9} />
      </mesh>
      <mesh position={[-0.08, isCarrying ? 0.86 : 0.68, 0]} castShadow>
        <boxGeometry args={[0.84, 0.08, 0.74]} />
        <meshStandardMaterial color="#94a3b8" roughness={0.3} metalness={0.82} />
      </mesh>
      {isCarrying && (
        <mesh position={[-0.08, 1.14, 0]} castShadow>
          <boxGeometry args={[0.68, 0.44, 0.54]} />
          <meshStandardMaterial color={cargoColor} roughness={0.48} metalness={0.1} />
        </mesh>
      )}
    </group>
  );
}

const HeterogeneousRobotUnit = memo(function HeterogeneousRobotUnit({
  robot,
  state,
  simSpeed,
  paused,
  selected,
  highlightedOrder,
  showLabels,
  onSelect,
}: {
  robot: Robot;
  state: ResearchSnapshot;
  simSpeed: number;
  paused: boolean;
  selected: boolean;
  highlightedOrder: boolean;
  showLabels: boolean;
  onSelect: (sel: SelectionTarget) => void;
}) {
  const groupRef = useRef<THREE.Group>(null!);
  const initialized = useRef(false);

  // Constant-velocity tick-interval interpolation state (render-only, eliminates 1Hz leaping/stuttering!)
  const motionRef = useRef({
    from: new THREE.Vector3(),
    mid: new THREE.Vector3(),
    to: new THREE.Vector3(),
    useCorner: false,
    elapsed: 0,
    duration: 0.65,
    lastKey: '',
    lastUpdateWall: performance.now(),
    emaTickInterval: 0.65,
    fallbackYaw: 0,
    renderedYaw: 0,
  });

  const pose = getRobotWorldPose(robot, state);
  const poseKey = `${state.tick}:${pose.pos[0].toFixed(3)},${pose.pos[2].toFixed(3)}`;
  if (motionRef.current.lastKey !== poseKey) {
    const nowWall = performance.now();
    const m = motionRef.current;
    const expectedInterval = Math.max(0.08, Math.min(2.2, (state.tick_s || 1.0) / Math.max(0.25, simSpeed)));
    if (m.lastKey !== '') {
      const measured = (nowWall - m.lastUpdateWall) / 1000;
      if (measured > 0.04 && measured < 2.5) {
        m.emaTickInterval = m.emaTickInterval * 0.65 + measured * 0.35;
      }
    } else {
      m.emaTickInterval = expectedInterval;
    }
    m.lastUpdateWall = nowWall;
    m.lastKey = poseKey;

    const nextTo = new THREE.Vector3(pose.pos[0], pose.pos[1], pose.pos[2]);
    if (!initialized.current) {
      m.from.copy(nextTo);
      m.mid.copy(nextTo);
      m.to.copy(nextTo);
      m.useCorner = false;
      m.elapsed = 1;
      m.duration = expectedInterval;
      m.fallbackYaw = pose.yaw;
      m.renderedYaw = pose.yaw;
    } else {
      // Seamless continuation from exact current rendered position (zero pop!)
      const curPos = groupRef.current ? groupRef.current.position.clone() : m.to.clone();
      const jumpDist = curPos.distanceTo(nextTo);
      // If session reset teleported > 25m in 1 tick, snap cleanly instead of flying across the whole depot
      if (jumpDist > 25) {
        m.from.copy(nextTo);
        m.mid.copy(nextTo);
        m.to.copy(nextTo);
        m.useCorner = false;
        m.elapsed = 1;
        m.duration = expectedInterval;
      } else {
        m.from.copy(curPos);
        m.to.copy(nextTo);
        const dx = Math.abs(nextTo.x - curPos.x);
        const dz = Math.abs(nextTo.z - curPos.z);
        // Smooth orthogonal aisle corner turn if robot changed both X and Z in one discrete tick
        if (dx > 0.25 && dz > 0.25) {
          m.useCorner = true;
          m.mid.set(dx >= dz ? nextTo.x : curPos.x, 0, dx >= dz ? curPos.z : nextTo.z);
        } else {
          m.useCorner = false;
          m.mid.copy(nextTo);
        }
        m.elapsed = 0;
        // Blend expected simulation step time with observed WS cadence so arrival matches next tick seamlessly!
        m.duration = Math.max(0.08, Math.min(2.2, paused ? 0.22 : (expectedInterval * 0.65 + m.emaTickInterval * 0.35) * 1.04));
      }
      m.fallbackYaw = pose.yaw;
    }
  }

  const archetype = getRobotArchetype(robot);
  const task = useMemo(
    () => (robot.task_id ? state.tasks.find((t) => t.id === robot.task_id) ?? null : null),
    [robot.task_id, state.tasks],
  );

  const isFailed = robot.state === 'FAILED';
  const isCarrying = robot.state === 'CARRYING' || robot.state === 'DROPPING';
  const statusColor = ROBOT_STATE_COLORS[robot.state] ?? '#38bdf8';
  const cargoColor = task ? orderColor(task.order_id) : '#b8956e';

  useFrame((_, rawDelta) => {
    const g = groupRef.current;
    if (!g) return;
    const dt = Math.min(0.05, rawDelta);
    const m = motionRef.current;

    if (!initialized.current) {
      g.position.copy(m.to);
      g.rotation.y = m.fallbackYaw;
      m.renderedYaw = m.fallbackYaw;
      initialized.current = true;
    } else {
      m.elapsed = Math.min(m.duration, m.elapsed + dt);
      const u = m.duration > 1e-4 ? Math.min(1, m.elapsed / m.duration) : 1;

      const prevX = g.position.x;
      const prevZ = g.position.z;

      if (m.useCorner) {
        const d1 = m.from.distanceTo(m.mid);
        const d2 = m.mid.distanceTo(m.to);
        const split = d1 / Math.max(1e-4, d1 + d2);
        if (u <= split) {
          g.position.lerpVectors(m.from, m.mid, u / Math.max(1e-4, split));
        } else {
          g.position.lerpVectors(m.mid, m.to, (u - split) / Math.max(1e-4, 1 - split));
        }
      } else {
        g.position.lerpVectors(m.from, m.to, u);
      }

      // Smooth velocity-aligned orientation (faces exact glide direction with zero snap)
      const vx = g.position.x - prevX;
      const vz = g.position.z - prevZ;
      const desiredYaw = Math.hypot(vx, vz) > 0.002 ? Math.atan2(-vz, vx) : m.fallbackYaw;
      const yawDiff = ((desiredYaw - m.renderedYaw + Math.PI * 3) % (Math.PI * 2)) - Math.PI;
      m.renderedYaw += yawDiff * (1 - Math.exp(-12 * dt));
      g.rotation.y = m.renderedYaw;
    }

    let tracked = SMOOTH_ROBOT_POSITIONS.get(robot.id);
    if (!tracked) {
      tracked = new THREE.Vector3();
      SMOOTH_ROBOT_POSITIONS.set(robot.id, tracked);
    }
    tracked.copy(g.position);
  });

  const highlight = selected || highlightedOrder;
  const meta = ROBOT_ARCHETYPE_META[archetype];

  return (
    <group
      ref={groupRef}
      onClick={(e) => {
        e.stopPropagation();
        onSelect({ kind: 'robot', id: robot.id });
      }}
    >
      {archetype === 'HUMANOID' && (
        <HumanoidModel
          stateName={robot.state}
          statusColor={statusColor}
          isCarrying={isCarrying}
          isFailed={isFailed}
          cargoColor={cargoColor}
          highlight={highlight}
        />
      )}
      {archetype === 'ARM_AMR' && (
        <ArmAmrModel
          stateName={robot.state}
          statusColor={statusColor}
          isCarrying={isCarrying}
          isFailed={isFailed}
          cargoColor={cargoColor}
          highlight={highlight}
        />
      )}
      {archetype === 'FORK_AMR' && (
        <ForkAmrModel
          stateName={robot.state}
          statusColor={statusColor}
          isCarrying={isCarrying}
          cargoColor={cargoColor}
          highlight={highlight}
        />
      )}
      {archetype === 'POD_AMR' && (
        <PodAmrModel
          statusColor={statusColor}
          isCarrying={isCarrying}
          isFailed={isFailed}
          cargoColor={cargoColor}
          highlight={highlight}
        />
      )}

      {/* Subtle Ground Accent Halo for Instant Visibility in Dark Showroom */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.035, 0]}>
        <ringGeometry args={[highlight ? 0.96 : 0.72, highlight ? 1.24 : 0.86, 28]} />
        <meshBasicMaterial
          color={selected ? '#fbbf24' : isFailed ? '#ef4444' : meta.accent}
          transparent
          opacity={highlight || isFailed ? 0.92 : 0.36}
        />
      </mesh>

      {(selected || isFailed || showLabels) && (
        <Html position={[0, archetype === 'HUMANOID' || archetype === 'FORK_AMR' ? 2.55 : 1.85, 0]} center zIndexRange={[15, 0]}>
          <div className={`wt-3d-robot-tag ${isFailed ? 'failed' : ''} ${selected ? 'selected' : ''}`}>
            <span>{robot.id}</span>
            <em style={{ color: meta.accent }}>{meta.short}</em>
            <small>{isFailed ? 'ARIZA' : robot.state.replace('MOVING_TO_', '')}</small>
          </div>
        </Html>
      )}
    </group>
  );
});

export const ArticulatedRobots3D = memo(function ArticulatedRobots3D({
  state,
  simSpeed,
  paused,
  selection,
  showLabels,
  onSelect,
}: {
  state: ResearchSnapshot | null;
  simSpeed: number;
  paused: boolean;
  selection: SelectionTarget | null;
  showLabels: boolean;
  onSelect: (sel: SelectionTarget) => void;
}) {
  const highlightedRobotIds = useMemo(() => {
    const set = new Set<string>();
    if (!state || selection?.kind !== 'order') return set;
    for (const t of state.tasks) {
      if (t.order_id === selection.id && t.robot_id) set.add(t.robot_id);
    }
    return set;
  }, [state, selection]);

  if (!state) return null;

  return (
    <group name="heterogeneous-robot-fleet">
      {state.robots.map((r) => (
        <HeterogeneousRobotUnit
          key={r.id}
          robot={r}
          state={state}
          simSpeed={simSpeed}
          paused={paused}
          selected={selection?.kind === 'robot' && selection.id === r.id}
          highlightedOrder={highlightedRobotIds.has(r.id)}
          showLabels={showLabels}
          onSelect={onSelect}
        />
      ))}
    </group>
  );
});
