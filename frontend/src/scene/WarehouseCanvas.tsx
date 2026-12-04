import { useEffect, useRef } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { EffectComposer, Bloom, ToneMapping } from '@react-three/postprocessing';
import { ToneMappingMode } from 'postprocessing';
import * as THREE from 'three';
import { useStudioStore } from '../state/studioStore';
import { IndustrialEnvironment } from './IndustrialEnvironment';
import { StockedRacksInstanced } from './StockedRacksInstanced';
import { ConveyorSystem3D } from './ConveyorSystem3D';
import { ArticulatedRobots3D } from './ArticulatedRobots3D';
import { StationsAndZones3D } from './StationsAndZones3D';
import { ScientificOverlays3D } from './ScientificOverlays3D';
import { StudioCameraRig } from './StudioCameraRig';

function RendererStatsProbe({ activeApiLabel }: { activeApiLabel: string }) {
  const { gl } = useThree();
  const setRendererStats = useStudioStore((s) => s.setRendererStats);
  const frames = useRef(0);
  const lastTs = useRef(performance.now());

  useFrame(() => {
    frames.current += 1;
    const now = performance.now();
    const elapsed = now - lastTs.current;
    if (elapsed >= 500) {
      const fps = Math.round((frames.current * 1000) / elapsed);
      const frameTimeMs = Number((elapsed / Math.max(1, frames.current)).toFixed(1));
      const info = gl.info;
      const perfMem = (performance as unknown as { memory?: { usedJSHeapSize: number } }).memory;
      setRendererStats({
        activeApi: activeApiLabel,
        fps,
        frameTimeMs,
        drawCalls: info?.render?.calls ?? 0,
        triangles: info?.render?.triangles ?? 0,
        dpr: Number(gl.getPixelRatio().toFixed(2)),
        geometries: info?.memory?.geometries ?? 0,
        textures: info?.memory?.textures ?? 0,
        jsHeapMb: perfMem ? Number((perfMem.usedJSHeapSize / (1024 * 1024)).toFixed(1)) : null,
        fallbackNote: null,
      });
      frames.current = 0;
      lastTs.current = now;
    }
  });

  return null;
}

export function WarehouseCanvas({
  canvasRef,
}: {
  canvasRef: React.MutableRefObject<HTMLCanvasElement | null>;
}) {
  const frame = useStudioStore((s) => s.frame);
  const renderMode = useStudioStore((s) => s.renderMode);
  const overlays = useStudioStore((s) => s.overlays);
  const selection = useStudioStore((s) => s.selection);
  const setSelection = useStudioStore((s) => s.setSelection);
  const rtxBridgeAvailable = useStudioStore((s) => s.rtxBridgeAvailable);
  const rtxBridgeReason = useStudioStore((s) => s.rtxBridgeReason);

  const isUltra = renderMode === 'desktop_ultra_pbr';
  const isPerf = renderMode === 'desktop_performance';
  const dpr: [number, number] = isUltra ? [1.25, 2.0] : isPerf ? [1, 1] : [1, 1.5];
  const shadowSize = isUltra ? 4096 : 2048;

  const activeApiLabel =
    renderMode === 'desktop_ultra_pbr'
      ? 'RTX 5070 Studio PBR · 4K Shadows · ACES (WebGL 2)'
      : renderMode === 'desktop_balanced'
        ? 'Desktop Balanced PBR · 2K Shadows (WebGL 2)'
        : renderMode === 'desktop_performance'
          ? 'Desktop Performance · Low Overhead (WebGL 2)'
          : renderMode === 'desktop_webgpu'
            ? 'Desktop WebGPU Preview · Fallback Ready'
            : 'NVIDIA Omniverse Kit RTX Stream';

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSelection(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [setSelection]);

  if (renderMode === 'omniverse_rtx' && !rtxBridgeAvailable) {
    return (
      <div className="wt-rtx-offline-view">
        <div className="wt-rtx-offline-card">
          <div className="wt-badge-nvidia">NVIDIA OMNIVERSE KIT RTX</div>
          <h2>Omniverse Kit RTX Sunucusu Bekleniyor</h2>
          <p>{rtxBridgeReason}</p>
          <p className="wt-muted">
            Omniverse Kit 109.x ikilisi başlatıldığında (port 49100 / 8211) bu ekran otomatik olarak canlı
            RTX Real-Time 2.0 / Path Tracing WebRTC akışına bağlanır. O zamana kadar yerel RTX 5070 GPU
            üzerinde <strong>RTX Studio PBR</strong> modunu kullanabilirsiniz.
          </p>
          <button
            className="wt-btn wt-btn-primary"
            onClick={() => useStudioStore.getState().setRenderMode('desktop_ultra_pbr')}
          >
            RTX Studio PBR (Yerel GPU) Moduna Dön
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="wt-canvas-wrap">
      <Canvas
        shadows={!isPerf}
        dpr={dpr}
        camera={{ position: [134, 72, 178], fov: 40, near: 0.4, far: 950 }}
        gl={{
          antialias: true,
          powerPreference: 'high-performance',
          preserveDrawingBuffer: true,
          toneMapping: THREE.ACESFilmicToneMapping,
          toneMappingExposure: 1.06,
        }}
        onCreated={({ gl }) => {
          canvasRef.current = gl.domElement;
        }}
        onPointerMissed={() => setSelection(null)}
      >
        <RendererStatsProbe activeApiLabel={activeApiLabel} />
        <IndustrialEnvironment
          shadows={!isPerf}
          shadowSize={shadowSize}
          cutawayRoof={overlays.cutawayRoof}
          volumetricLights={overlays.volumetricLights && !isPerf}
          showLabels={overlays.labels}
        />
        <StockedRacksInstanced detailedCargo={!isPerf} />
        <ConveyorSystem3D
          state={frame?.state ?? null}
          simSpeed={frame?.speed ?? 1.5}
          paused={Boolean(frame?.paused)}
          selection={selection}
          showHeadway={overlays.safeHeadway}
          onSelect={setSelection}
        />
        <ArticulatedRobots3D
          state={frame?.state ?? null}
          simSpeed={frame?.speed ?? 1.5}
          paused={Boolean(frame?.paused)}
          selection={selection}
          showLabels={overlays.labels}
          onSelect={setSelection}
        />
        <StationsAndZones3D
          state={frame?.state ?? null}
          selection={selection}
          showLabels={overlays.labels}
          onSelect={setSelection}
        />
        <ScientificOverlays3D
          state={frame?.state ?? null}
          overlays={overlays}
          selection={selection}
        />
        <StudioCameraRig />

        {/* Luxury Dark-Theme Restrained HDR Bloom */}
        {isUltra && (
          <EffectComposer multisampling={4}>
            <Bloom
              luminanceThreshold={1.38}
              mipmapBlur
              intensity={0.28}
              radius={0.5}
            />
            <ToneMapping mode={ToneMappingMode.ACES_FILMIC} />
          </EffectComposer>
        )}
      </Canvas>
    </div>
  );
}
