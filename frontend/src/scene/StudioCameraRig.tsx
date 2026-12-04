import { useEffect, useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import { OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import type { OrbitControls as OrbitControlsImpl } from 'three-stdlib';
import { useStudioStore } from '../state/studioStore';
import { W_DEPTH, W_WIDTH, getRobotWorldPose } from './warehouseCoords';
import { SMOOTH_ROBOT_POSITIONS } from './ArticulatedRobots3D';

const TOUR_WAYPOINTS: { pos: [number, number, number]; target: [number, number, number] }[] = [
  { pos: [148, 92, 182], target: [90, 2, 60] },
  { pos: [-24, 24, 38], target: [26, 2, 26] },
  { pos: [90, 8.5, 108], target: [90, 2, 24] },
  { pos: [115, 24, 152], target: [98, 2, 112] },
  { pos: [204, 28, 72], target: [145, 2, 68] },
  { pos: [90, 145, 62], target: [90, 0, 60] },
];

export function StudioCameraRig() {
  const controlsRef = useRef<OrbitControlsImpl>(null!);
  const { camera, gl } = useThree();

  const cameraMode = useStudioStore((s) => s.cameraMode);
  const cameraCommand = useStudioStore((s) => s.cameraCommand);
  const frame = useStudioStore((s) => s.frame);
  const selection = useStudioStore((s) => s.selection);
  const updateLiveCameraPose = useStudioStore((s) => s.updateLiveCameraPose);

  const keysRef = useRef<Set<string>>(new Set());
  const draggingRef = useRef(false);
  const eulerRef = useRef(new THREE.Euler(0, 0, 0, 'YXZ'));
  const tourClockRef = useRef(0);
  const poseSaveTimerRef = useRef(0);
  const goalPosRef = useRef<THREE.Vector3 | null>(null);
  const goalTargetRef = useRef<THREE.Vector3 | null>(null);

  // Trigger smooth camera fly-to when user clicks a bookmark or zone preset
  useEffect(() => {
    if (!cameraCommand) return;
    goalPosRef.current = new THREE.Vector3(...cameraCommand.position);
    goalTargetRef.current = new THREE.Vector3(...cameraCommand.target);
  }, [cameraCommand]);

  // Preset transitions on cameraMode change
  useEffect(() => {
    if (cameraMode === 'top') {
      goalPosRef.current = new THREE.Vector3(W_WIDTH / 2, 175, W_DEPTH / 2 + 0.5);
      goalTargetRef.current = new THREE.Vector3(W_WIDTH / 2, 0, W_DEPTH / 2);
    } else if (cameraMode === 'fpv') {
      goalPosRef.current = new THREE.Vector3(90, 2.4, 106);
      goalTargetRef.current = new THREE.Vector3(90, 2.0, 40);
    } else if (cameraMode === 'freefly') {
      goalPosRef.current = null;
      goalTargetRef.current = null;
      eulerRef.current.setFromQuaternion(camera.quaternion, 'YXZ');
    } else if (cameraMode === 'tour') {
      tourClockRef.current = 0;
    }
  }, [cameraMode, camera]);

  // Keyboard & drag listeners for 6-DoF Free-Fly & FPV navigation
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === 'INPUT' || (e.target as HTMLElement)?.tagName === 'SELECT') return;
      keysRef.current.add(e.code);
    };
    const onKeyUp = (e: KeyboardEvent) => keysRef.current.delete(e.code);
    const dom = gl.domElement;
    const onDown = (e: PointerEvent) => {
      if (cameraMode === 'freefly' && e.button === 0) draggingRef.current = true;
    };
    const onUp = () => {
      draggingRef.current = false;
    };
    const onMove = (e: PointerEvent) => {
      if (cameraMode !== 'freefly' || !draggingRef.current) return;
      eulerRef.current.y -= e.movementX * 0.0032;
      eulerRef.current.x = Math.max(-1.45, Math.min(1.45, eulerRef.current.x - e.movementY * 0.0032));
      camera.quaternion.setFromEuler(eulerRef.current);
    };

    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    dom.addEventListener('pointerdown', onDown);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointermove', onMove);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      dom.removeEventListener('pointerdown', onDown);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointermove', onMove);
    };
  }, [cameraMode, camera, gl]);

  useFrame((_, rawDelta) => {
    const dt = Math.min(0.05, rawDelta);
    const ctrl = controlsRef.current;

    // 1. Smooth Fly-To transition
    if (goalPosRef.current && goalTargetRef.current && ctrl) {
      const alpha = 1 - Math.exp(-6.5 * dt);
      camera.position.lerp(goalPosRef.current, alpha);
      ctrl.target.lerp(goalTargetRef.current, alpha);
      ctrl.update();
      if (camera.position.distanceTo(goalPosRef.current) < 0.35) {
        goalPosRef.current = null;
        goalTargetRef.current = null;
      }
    }

    // 2. 6-DoF Free-Fly (WASD + Q/E + Shift Boost)
    if (cameraMode === 'freefly') {
      const speed = (keysRef.current.has('ShiftLeft') ? 68 : 26) * dt;
      const fwd = new THREE.Vector3(0, 0, -1).applyQuaternion(camera.quaternion);
      const right = new THREE.Vector3(1, 0, 0).applyQuaternion(camera.quaternion);
      if (keysRef.current.has('KeyW') || keysRef.current.has('ArrowUp')) camera.position.addScaledVector(fwd, speed);
      if (keysRef.current.has('KeyS') || keysRef.current.has('ArrowDown')) camera.position.addScaledVector(fwd, -speed);
      if (keysRef.current.has('KeyD') || keysRef.current.has('ArrowRight')) camera.position.addScaledVector(right, speed);
      if (keysRef.current.has('KeyA') || keysRef.current.has('ArrowLeft')) camera.position.addScaledVector(right, -speed);
      if (keysRef.current.has('KeyE') || keysRef.current.has('Space')) camera.position.y += speed;
      if (keysRef.current.has('KeyQ') || keysRef.current.has('KeyC')) camera.position.y = Math.max(1.2, camera.position.y - speed);
      if (ctrl) {
        const look = camera.position.clone().addScaledVector(fwd, 15);
        ctrl.target.copy(look);
      }
    }

    // 3. Robot Follow Camera (tracks robot cleanly down the open aisle & slightly elevated above low racks)
    if (cameraMode === 'follow_robot' && frame && ctrl) {
      const targetRobot =
        (selection?.kind === 'robot'
          ? frame.state.robots.find((r) => r.id === selection.id)
          : frame.state.robots.find((r) => r.state !== 'IDLE')) ?? frame.state.robots[0];
      if (targetRobot) {
        const smooth = SMOOTH_ROBOT_POSITIONS.get(targetRobot.id);
        const fallback = getRobotWorldPose(targetRobot, frame.state);
        const rx = smooth ? smooth.x : fallback.pos[0];
        const rz = smooth ? smooth.z : fallback.pos[2];
        const sideX = rx > 90 ? 5.2 : -5.2;
        const desiredTarget = new THREE.Vector3(rx, 1.25, rz);
        const desiredPos = new THREE.Vector3(rx + sideX, 4.2, rz + 1.4);
        const alpha = 1 - Math.exp(-6.0 * dt);
        ctrl.target.lerp(desiredTarget, alpha);
        camera.position.lerp(desiredPos, alpha);
        ctrl.update();
      }
    }

    // 4. Cinematic Slow Orbit
    if (cameraMode === 'cinematic' && ctrl) {
      tourClockRef.current += dt * 0.14;
      const ang = tourClockRef.current;
      const r = 138;
      const desired = new THREE.Vector3(
        W_WIDTH / 2 + Math.cos(ang) * r,
        56 + Math.sin(ang * 0.7) * 18,
        W_DEPTH / 2 + Math.sin(ang) * r,
      );
      camera.position.lerp(desired, 1 - Math.exp(-2.5 * dt));
      ctrl.target.lerp(new THREE.Vector3(W_WIDTH / 2, 2.5, W_DEPTH / 2), 1 - Math.exp(-3 * dt));
      ctrl.update();
    }

    // 5. Guided Multi-Zone Warehouse Tour
    if (cameraMode === 'tour' && ctrl) {
      tourClockRef.current += dt;
      const segDur = 6.5;
      const idx = Math.floor(tourClockRef.current / segDur) % TOUR_WAYPOINTS.length;
      const wp = TOUR_WAYPOINTS[idx];
      const alpha = 1 - Math.exp(-1.8 * dt);
      camera.position.lerp(new THREE.Vector3(...wp.pos), alpha);
      ctrl.target.lerp(new THREE.Vector3(...wp.target), alpha);
      ctrl.update();
    }

    // Persist live pose every ~0.5s for bookmark capture
    poseSaveTimerRef.current += dt;
    if (poseSaveTimerRef.current > 0.5 && ctrl) {
      poseSaveTimerRef.current = 0;
      updateLiveCameraPose(
        [Number(camera.position.x.toFixed(1)), Number(camera.position.y.toFixed(1)), Number(camera.position.z.toFixed(1))],
        [Number(ctrl.target.x.toFixed(1)), Number(ctrl.target.y.toFixed(1)), Number(ctrl.target.z.toFixed(1))],
      );
    }
  });

  return (
    <OrbitControls
      ref={controlsRef}
      makeDefault
      enabled={cameraMode !== 'freefly'}
      target={[108, 2, 60]}
      enableDamping
      dampingFactor={0.075}
      maxPolarAngle={Math.PI / 2 - 0.03}
      minDistance={5}
      maxDistance={320}
    />
  );
}
