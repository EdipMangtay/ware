import { memo } from 'react';
import { useStudioStore } from '../state/studioStore';
import { W_DEPTH, W_WIDTH, ZONE_BINDINGS, getCarrierWorldPose, getRobotWorldPose } from './warehouseCoords';

const CORP_RADAR_COLORS: Record<string, string> = {
  Z1: '#0d9488',
  Z2: '#d97706',
  Z3: '#16a34a',
  Z4: '#6366f1',
};

export const MiniMapHUD = memo(function MiniMapHUD() {
  const frame = useStudioStore((s) => s.frame);
  const showMiniMap = useStudioStore((s) => s.showMiniMap);
  const presentationMode = useStudioStore((s) => s.presentationMode);
  const flyTo = useStudioStore((s) => s.flyTo);
  const selection = useStudioStore((s) => s.selection);

  if (!showMiniMap || presentationMode || !frame) return null;

  const state = frame.state;
  const pad = 12;
  const vbW = W_WIDTH + pad * 2;
  const vbH = W_DEPTH + pad * 2;
  const beltCount = state.carriers.filter((c) => c.state === 'ON_BELT').length;

  const handleClick = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const rx = (e.clientX - rect.left) / rect.width;
    const rz = (e.clientY - rect.top) / rect.height;
    const wx = rx * vbW - pad;
    const wz = rz * vbH - pad;
    flyTo([wx + 24, 34, wz + 28], [wx, 1.5, wz]);
  };

  return (
    <div className="wt-minimap" title="3B kamerayı odaklamak için haritada bir noktaya tıklayın">
      <div className="wt-minimap-hdr">
        <span>RADAR · 180×120m</span>
        <span>{state.robots.length} AMR · {beltCount} BANT</span>
      </div>
      <svg viewBox={`${-pad} ${-pad} ${vbW} ${vbH}`} className="wt-minimap-svg" onClick={handleClick}>
        <rect x={0} y={0} width={W_WIDTH} height={W_DEPTH} fill="#0e141e" stroke="#334155" strokeWidth={1.2} />
        <rect
          x={-4}
          y={-4}
          width={W_WIDTH + 8}
          height={W_DEPTH + 8}
          fill="none"
          stroke={state.belt.stopped ? '#ef4444' : '#64748b'}
          strokeWidth={2}
          strokeDasharray={state.belt.stopped ? '5 4' : undefined}
        />
        {ZONE_BINDINGS.map((zb) => {
          const c = CORP_RADAR_COLORS[zb.researchZoneId] ?? zb.color;
          return (
            <g key={zb.researchZoneId}>
              <rect
                x={zb.bounds.x0}
                y={zb.bounds.z0}
                width={zb.bounds.w}
                height={zb.bounds.d}
                fill={c}
                fillOpacity={0.12}
                stroke={c}
                strokeWidth={0.9}
              />
              <text
                x={zb.bounds.x0 + 5}
                y={zb.bounds.z0 + 12}
                fill={c}
                fontSize={10}
                fontWeight={700}
                opacity={0.9}
              >
                {zb.researchZoneId}
              </text>
            </g>
          );
        })}
        <rect x={68} y={102} width={66} height={15} fill="#334155" fillOpacity={0.35} stroke="#64748b" strokeWidth={0.8} />
        {state.carriers
          .filter((c) => c.state === 'ON_BELT')
          .map((c) => {
            const p = getCarrierWorldPose(c, state);
            if (!p) return null;
            return <circle key={c.id} cx={p.pos[0]} cy={p.pos[2]} r={2.4} fill="#f59e0b" />;
          })}
        {state.robots.map((r) => {
          const p = getRobotWorldPose(r, state);
          const sel = selection?.kind === 'robot' && selection.id === r.id;
          const fill =
            r.state === 'FAILED'
              ? '#ef4444'
              : r.state === 'CARRYING'
                ? '#14b8a6'
                : r.state === 'PICKING'
                  ? '#f59e0b'
                  : r.state === 'IDLE'
                    ? '#94a3b8'
                    : '#10b981';
          return (
            <circle
              key={r.id}
              cx={p.pos[0]}
              cy={p.pos[2]}
              r={sel ? 4.4 : 2.9}
              fill={fill}
              stroke={sel ? '#fbbf24' : '#0f172a'}
              strokeWidth={sel ? 1.4 : 0.7}
            />
          );
        })}
      </svg>
    </div>
  );
});
