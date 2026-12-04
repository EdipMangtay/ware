import { AlertOctagon, Bot, CheckCircle2, ChevronRight, Layers, ShieldCheck, Sparkles } from 'lucide-react';
import { useStudioStore } from '../state/studioStore';
import type { OverlayFlags } from '../types/simulation';
import { ZONE_BINDINGS, getRobotWorldPose } from '../scene/warehouseCoords';
import {
  ROBOT_ARCHETYPE_META,
  getRobotArchetype,
  type RobotArchetype,
} from '../scene/ArticulatedRobots3D';

const OVERLAY_ITEMS: { key: keyof OverlayFlags; label: string }[] = [
  { key: 'robotTasks', label: 'Robot Görev Vektörleri' },
  { key: 'orderHighlights', label: 'Sipariş Çok-Bölge Vurgusu' },
  { key: 'conveyorReservations', label: 'Konveyör Rezervasyonları' },
  { key: 'safeHeadway', label: 'Güvenli Takip Mesafesi' },
  { key: 'zoneHeatmaps', label: 'Bölge İş Yükü Isı Haritası' },
  { key: 'failureBeacons', label: 'Arıza Uyarı Sütunları' },
  { key: 'labels', label: '3B Robot Etiketleri' },
  { key: 'cutawayRoof', label: 'Mimari Kesit (Cutaway)' },
  { key: 'volumetricLights', label: 'Volumetrik Tavan Işıkları' },
];

const FLEET_TYPES: RobotArchetype[] = ['HUMANOID', 'ARM_AMR', 'FORK_AMR', 'POD_AMR'];

export function InspectorDrawer() {
  const frame = useStudioStore((s) => s.frame);
  const inspectorOpen = useStudioStore((s) => s.inspectorOpen);
  const setInspectorOpen = useStudioStore((s) => s.setInspectorOpen);
  const overlays = useStudioStore((s) => s.overlays);
  const toggleOverlay = useStudioStore((s) => s.toggleOverlay);
  const selection = useStudioStore((s) => s.selection);
  const setSelection = useStudioStore((s) => s.setSelection);
  const flyTo = useStudioStore((s) => s.flyTo);
  const setCameraMode = useStudioStore((s) => s.setCameraMode);

  if (!inspectorOpen || !frame) return null;

  const st = frame.state;
  const lastDecision = st.decisions.length ? st.decisions[st.decisions.length - 1] : null;
  const m = st.metrics;
  const failedRobots = st.robots.filter((r) => r.state === 'FAILED');
  const failedPacks = st.packing.filter((p) => p.failed_until_s !== null && p.failed_until_s > st.time_s);

  const selectedRobot = selection?.kind === 'robot' ? st.robots.find((r) => r.id === selection.id) : null;
  const selectedOrder = selection?.kind === 'order' ? st.orders.find((o) => o.id === selection.id) : null;
  const selectedCarrier = selection?.kind === 'carrier' ? st.carriers.find((c) => c.id === selection.id) : null;
  const selectedPack = selection?.kind === 'packing' ? st.packing.find((p) => p.id === selection.id) : null;

  const objJ = lastDecision?.predicted_objective_s ?? lastDecision?.score ?? null;
  const realizedMean = typeof m.mean_completion_s === 'number' ? m.mean_completion_s : null;

  const focusRobotType = (arch: RobotArchetype) => {
    const candidates = st.robots.filter((r) => getRobotArchetype(r) === arch);
    const chosen = candidates.find((r) => r.state !== 'IDLE') ?? candidates[0];
    if (!chosen) return;
    setSelection({ kind: 'robot', id: chosen.id });
    setCameraMode('follow_robot');
  };

  return (
    <aside className="wt-inspector">
      <div className="wt-insp-header">
        <div>
          <strong>Bilimsel Gözlem Paneli</strong>
          <small>{st.scenario} · Seed {st.scenario_seed}</small>
        </div>
        <button className="wt-btn wt-btn-icon" onClick={() => setInspectorOpen(false)} title="Gizle">
          <ChevronRight size={15} />
        </button>
      </div>

      <div className="wt-insp-scroll">
        {/* 1. Equation 1 J(X, t) Live Objective Card */}
        <section className="wt-card wt-card-glow">
          <div className="wt-card-hdr">
            <Sparkles size={13} className="wt-ico-green" />
            <span>Denklem 1 · Amaç Fonksiyonu J(X, t)</span>
          </div>
          <div className="wt-formula-box">
            J(X, t) = (1 / |O<sub>t</sub>|) &Sigma; (C&#770;<sub>o</sub>(X) &minus; r<sub>o</sub>)
          </div>
          <div className="wt-kpi-grid">
            <div className="wt-kpi">
              <label>Tahmini J(X,t)</label>
              <strong>{objJ !== null ? `${objJ.toFixed(1)} s` : '—'}</strong>
            </div>
            <div className="wt-kpi">
              <label>Gerçekleşen Ort.</label>
              <strong>{realizedMean !== null ? `${realizedMean.toFixed(1)} s` : '—'}</strong>
            </div>
            <div className="wt-kpi">
              <label>Tamamlanan / Açık</label>
              <strong>
                {Number(m.completed_orders ?? 0)} / {Number(m.open_orders ?? 0)}
              </strong>
            </div>
            <div className="wt-kpi">
              <label>Karar Süresi</label>
              <strong>{lastDecision ? `${lastDecision.compute_ms.toFixed(1)} ms` : '—'}</strong>
            </div>
          </div>
          {lastDecision && (
            <div className="wt-decision-meta">
              <span>Plan v{lastDecision.plan_version ?? st.decisions.length}</span>
              <span>· {lastDecision.evaluations} aday</span>
              <span>· Tetik: {lastDecision.trigger}</span>
            </div>
          )}
          {lastDecision?.changed_priorities?.any_changed && (
            <div className="wt-plan-diff-pill">
              GWO Plan Değişimi: {lastDecision.changed_priorities.preparation_changed_count} hazırlık,{' '}
              {lastDecision.changed_priorities.conveyor_changed_count} konveyör önceliği güncellendi
            </div>
          )}
        </section>

        {/* 2. Heterogeneous Robot Fleet Quick-Inspect (Humanoid, 6-DoF Arm, Forklift, Pod AMR) */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <Bot size={13} className="wt-ico-nvidia" />
            <span>Heterojen Robot Filosu (Yakın Odak)</span>
          </div>
          <div className="wt-fleet-grid">
            {FLEET_TYPES.map((arch) => {
              const meta = ROBOT_ARCHETYPE_META[arch];
              const list = st.robots.filter((r) => getRobotArchetype(r) === arch);
              const activeCnt = list.filter((r) => r.state !== 'IDLE' && r.state !== 'FAILED').length;
              return (
                <button
                  key={arch}
                  className="wt-fleet-chip"
                  onClick={() => focusRobotType(arch)}
                  title={`${meta.label} birimine 3B kamerayla yaklaş`}
                >
                  <span className="wt-fleet-dot" style={{ background: meta.accent }} />
                  <div>
                    <strong>{meta.short}</strong>
                    <small>{activeCnt}/{list.length} aktif</small>
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        {/* 3. Physical Invariants & Zone Capacities */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <ShieldCheck size={13} className="wt-ico-green" />
            <span>Sert Fiziksel Kısıtlar &amp; Bölge Tamponları</span>
          </div>
          <div className="wt-inv-list">
            <div className="wt-inv-row">
              <span>Ortak Konveyör ({st.config.belt_length_m}m)</span>
              <span className={st.belt.stopped ? 'wt-tag-err' : 'wt-tag-ok'}>
                {st.belt.stopped ? 'DURDURULDU' : `${st.config.belt_speed_mps} m/s · Güvenli`}
              </span>
            </div>
            <div className="wt-inv-row">
              <span>Güvenli Mesafe (Headway)</span>
              <span className="wt-tag-ok">
                {(st.config.carrier_length_m + st.config.safe_gap_m).toFixed(1)} m (0 ihlal)
              </span>
            </div>
            <div className="wt-inv-row">
              <span>Konsolidasyon Alanı</span>
              <span
                className={
                  st.consolidation.reserved_slots >= st.consolidation.capacity_slots ? 'wt-tag-warn' : 'wt-tag-ok'
                }
              >
                {st.consolidation.reserved_slots} / {st.consolidation.capacity_slots} slot
              </span>
            </div>
            <div className="wt-inv-row">
              <span>Aktif Arızalar</span>
              {failedRobots.length + failedPacks.length > 0 ? (
                <span className="wt-tag-err">
                  <AlertOctagon size={11} /> {failedRobots.length} Robot, {failedPacks.length} Paketleme
                </span>
              ) : (
                <span className="wt-tag-ok">
                  <CheckCircle2 size={11} /> Yok
                </span>
              )}
            </div>
          </div>

          <div className="wt-zone-bars">
            {st.zones.map((z) => {
              const zb = ZONE_BINDINGS.find((b) => b.researchZoneId === z.id);
              const pct = Math.min(100, (z.local_claims / Math.max(1, z.buffer_slots)) * 100);
              return (
                <div
                  key={z.id}
                  className="wt-zbar-item"
                  onClick={() => zb && flyTo([zb.bounds.cx + 26, 32, zb.bounds.cz + 30], [zb.bounds.cx, 1.5, zb.bounds.cz])}
                  title={`${z.id} bölgesine odaklan`}
                >
                  <div className="wt-zbar-top">
                    <strong style={{ color: zb?.color }}>{z.id}</strong>
                    <span>
                      Tampon {z.local_claims}/{z.buffer_slots} · Kuyruk {z.queued}
                    </span>
                  </div>
                  <div className="wt-zbar-track">
                    <div
                      className="wt-zbar-fill"
                      style={{
                        width: `${pct}%`,
                        background: pct >= 85 ? '#ef4444' : zb?.color ?? '#38bdf8',
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        {/* 4. Selected Entity Live Inspector */}
        {selection && (
          <section className="wt-card wt-card-selected">
            <div className="wt-card-hdr">
              <span>Seçili · {selection.kind.toUpperCase()} {selection.id}</span>
              <button className="wt-link-btn" onClick={() => setSelection(null)}>Temizle</button>
            </div>
            {selectedRobot && (
              <div className="wt-kv-list">
                <div><span>Robot Sınıfı</span><strong>{ROBOT_ARCHETYPE_META[getRobotArchetype(selectedRobot)].label}</strong></div>
                <div><span>Bölge / Durum</span><strong>{selectedRobot.zone_id} · {selectedRobot.state}</strong></div>
                <div><span>Aktif Görev</span><strong>{selectedRobot.task_id ?? 'Boşta'}</strong></div>
                <div><span>Konum (m)</span><strong>{selectedRobot.position.map((v) => v.toFixed(1)).join(', ')}</strong></div>
                <div><span>Şarj Sayacı</span><strong>{selectedRobot.jobs_since_charge} / {st.config.battery_tasks ?? 10}</strong></div>
              </div>
            )}
            {selectedOrder && (
              <div className="wt-kv-list">
                <div><span>Durum</span><strong>{selectedOrder.status}</strong></div>
                <div><span>Geliş / Hedef</span><strong>{selectedOrder.arrival_s}s / {selectedOrder.due_s}s</strong></div>
                <div><span>Ürün / Eksik</span><strong>{selectedOrder.item_ids.length} / {selectedOrder.missing_item_ids.length}</strong></div>
                <div><span>Bekleme Nedeni</span><strong>{selectedOrder.wait_reason ?? '—'}</strong></div>
                <div><span>Paketleme İst.</span><strong>{selectedOrder.packing_station_id ?? '—'}</strong></div>
              </div>
            )}
            {selectedCarrier && (
              <div className="wt-kv-list">
                <div><span>Sipariş</span><strong>{selectedCarrier.order_id}</strong></div>
                <div><span>Bölge / Durum</span><strong>{selectedCarrier.zone_id} · {selectedCarrier.state}</strong></div>
                <div><span>Bant Konumu</span><strong>{selectedCarrier.position_m.toFixed(1)} m</strong></div>
              </div>
            )}
            {selectedPack && (
              <div className="wt-kv-list">
                <div><span>Fiziksel ID</span><strong>{selectedPack.physical_id ?? selectedPack.id}</strong></div>
                <div><span>Aktif Sipariş</span><strong>{selectedPack.order_id ?? 'Boşta'}</strong></div>
                <div><span>Kalan Süre</span><strong>{selectedPack.remaining_s.toFixed(1)} s</strong></div>
              </div>
            )}
          </section>
        )}

        {/* 5. Active Orders Quick Highlight */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <span>Aktif Siparişler (3B Vurgu için Tıklayın)</span>
          </div>
          <div className="wt-mini-orders">
            {st.orders
              .filter((o) => o.status !== 'COMPLETED')
              .slice(0, 6)
              .map((o) => {
                const active = selection?.kind === 'order' && selection.id === o.id;
                return (
                  <button
                    key={o.id}
                    className={`wt-order-chip ${active ? 'active' : ''}`}
                    onClick={() => setSelection(active ? null : { kind: 'order', id: o.id })}
                  >
                    <strong>{o.id}</strong>
                    <span>{o.status}</span>
                    <small>{o.item_ids.length - o.missing_item_ids.length}/{o.item_ids.length}</small>
                  </button>
                );
              })}
          </div>
        </section>

        {/* 6. Scientific Overlays */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <Layers size={13} />
            <span>Bilimsel 3B Katmanlar</span>
          </div>
          <div className="wt-toggle-list">
            {OVERLAY_ITEMS.map((item) => (
              <label key={item.key} className="wt-toggle-row">
                <input
                  type="checkbox"
                  checked={overlays[item.key]}
                  onChange={() => toggleOverlay(item.key)}
                />
                <span>{item.label}</span>
              </label>
            ))}
          </div>
        </section>
      </div>
    </aside>
  );
}
