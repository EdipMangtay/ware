import { Activity, AlertOctagon, Bot, CheckCircle2, ChevronRight, Layers, ShieldCheck } from 'lucide-react';
import { useStudioStore } from '../state/studioStore';
import type { OverlayFlags } from '../types/simulation';
import { ZONE_BINDINGS } from '../scene/warehouseCoords';
import {
  ROBOT_ARCHETYPE_META,
  getRobotArchetype,
  type RobotArchetype,
} from '../scene/ArticulatedRobots3D';

const OVERLAY_ITEMS: { key: keyof OverlayFlags; label: string }[] = [
  { key: 'robotTasks', label: 'Robot Rota Çizgileri' },
  { key: 'orderHighlights', label: 'Sipariş Çok-Bölge Vurgusu' },
  { key: 'safeHeadway', label: 'Konveyör Güvenli Mesafe' },
  { key: 'zoneHeatmaps', label: 'Bölge Yoğunluk Isı Haritası' },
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
  const setActiveTab = useStudioStore((s) => s.setActiveTab);
  const openOrderTracking = useStudioStore((s) => s.openOrderTracking);

  if (!inspectorOpen || !frame) return null;

  const st = frame.state;
  const m = st.metrics;
  const failedRobots = st.robots.filter((r) => r.state === 'FAILED');
  const failedPacks = st.packing.filter((p) => p.failed_until_s !== null && p.failed_until_s > st.time_s);

  const selectedRobot = selection?.kind === 'robot' ? st.robots.find((r) => r.id === selection.id) : null;
  const selectedOrder = selection?.kind === 'order' ? st.orders.find((o) => o.id === selection.id) : null;
  const selectedCarrier = selection?.kind === 'carrier' ? st.carriers.find((c) => c.id === selection.id) : null;
  const selectedPack = selection?.kind === 'packing' ? st.packing.find((p) => p.id === selection.id) : null;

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
          <strong>Canlı Depo Durumu</strong>
          <small>180×120m · 4 Bölge · {st.config.belt_length_m}m Bant</small>
        </div>
        <button className="wt-btn wt-btn-icon" onClick={() => setInspectorOpen(false)} title="Gizle">
          <ChevronRight size={15} />
        </button>
      </div>

      <div className="wt-insp-scroll">
        {/* 1. Live Operational KPIs */}
        <section className="wt-card wt-card-glow">
          <div className="wt-card-hdr">
            <Activity size={13} className="wt-ico-green" />
            <span>Depo Operasyon Özeti</span>
          </div>
          <div className="wt-kpi-grid">
            <div className="wt-kpi">
              <label>Tamamlanan / Açık</label>
              <strong>
                {m.completed_orders} / {m.open_orders}
              </strong>
            </div>
            <div className="wt-kpi">
              <label>Ort. Tamamlanma</label>
              <strong>{m.mean_completion_s !== null ? `${m.mean_completion_s} s` : '—'}</strong>
            </div>
            <div className="wt-kpi">
              <label>Banttaki Taşıyıcı</label>
              <strong>{m.on_belt_carriers} adet</strong>
            </div>
            <div className="wt-kpi">
              <label>Saatlik Verim</label>
              <strong>{m.throughput_per_hour} sip/sa</strong>
            </div>
          </div>
        </section>

        {/* 2. Heterogeneous Robot Fleet Live Focus */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <Bot size={13} className="wt-ico-nvidia" />
            <span>Heterojen Robot Filosu (Canlı Takip)</span>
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
                  title={`${meta.label} birimini koridorda canlı takip et`}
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

        {/* 3. Physical Constraints & Zone Buffers */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <ShieldCheck size={13} className="wt-ico-green" />
              <span>Fiziksel Durum &amp; Bölge Tamponları</span>
            </span>
            <button className="wt-link-btn" onClick={() => setActiveTab('decisions')}>
              Karar İncele →
            </button>
          </div>
          <div className="wt-inv-list">
            <div className="wt-inv-row">
              <span>Decision Policy</span>
              <span className="wt-tag-ok">
                {st.policy ?? 'B1'} · {st.robot_rule ?? 'earliest_finish'}
              </span>
            </div>
            {(st.policy === 'B3' || st.policy === 'P1' || st.policy === 'P1g' || st.policy === 'P1r' || st.planner) && (
              <div className="wt-inv-row">
                <span>GWO Planner</span>
                {st.planner ? (
                  <span className={st.planner.accepted ? 'wt-tag-ok' : 'wt-tag-warn'}>
                    J={st.planner.J_best !== null ? `${st.planner.J_best.toFixed(1)}s` : '—'} ·{' '}
                    {st.planner.accepted ? 'accepted' : 'kept'} · {st.planner.wall_ms.toFixed(0)}ms
                  </span>
                ) : (
                  <span className="wt-tag-warn">Waiting for first plan…</span>
                )}
              </div>
            )}
            <div className="wt-inv-row">
              <span>Ortak Konveyör ({st.config.belt_length_m}m)</span>
              <span className={st.belt.stopped ? 'wt-tag-err' : 'wt-tag-ok'}>
                {st.belt.stopped ? 'DURDURULDU' : `${st.config.belt_speed_mps} m/s · Aktif`}
              </span>
            </div>
            <div className="wt-inv-row">
              <span>Güvenli Mesafe</span>
              <span className="wt-tag-ok">
                {(st.config.carrier_length_m + st.config.safe_gap_m).toFixed(1)} m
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

        {/* 4. Selected Entity Inspector */}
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
                <div><span>Şarj Sayacı</span><strong>{selectedRobot.jobs_since_charge} / {st.config.battery_tasks}</strong></div>
              </div>
            )}
            {selectedOrder && (
              <div className="wt-kv-list">
                <div><span>Durum</span><strong>{selectedOrder.status}</strong></div>
                <div><span>Geliş / Hedef</span><strong>{selectedOrder.arrival_s}s / {selectedOrder.due_s}s</strong></div>
                <div><span>Ürün / Kalan</span><strong>{selectedOrder.item_ids.length} / {selectedOrder.missing_count}</strong></div>
                <div><span>Paketleme İst.</span><strong>{selectedOrder.packing_station_id ?? '—'}</strong></div>
                <button
                  className="wt-btn wt-btn-sm active"
                  style={{ marginTop: 4, width: '100%' }}
                  onClick={() => openOrderTracking(selectedOrder.id)}
                >
                  Sipariş İzleme Ekranında Aç →
                </button>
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
                <div><span>Fiziksel ID</span><strong>{selectedPack.physical_id}</strong></div>
                <div><span>Aktif Sipariş</span><strong>{selectedPack.order_id ?? 'Boşta'}</strong></div>
                <div><span>Kalan Süre</span><strong>{selectedPack.remaining_s.toFixed(1)} s</strong></div>
              </div>
            )}
          </section>
        )}

        {/* 5. Active Orders Quick Highlight */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <span>Aktif Siparişler (3B Vurgu)</span>
            <button className="wt-link-btn" onClick={() => openOrderTracking()}>
              Tümü &amp; Detay →
            </button>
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
                    <small>{o.item_ids.length - o.missing_count}/{o.item_ids.length} ürün</small>
                  </button>
                );
              })}
          </div>
        </section>

        {/* 6. Visual Layer Toggles */}
        <section className="wt-card">
          <div className="wt-card-hdr">
            <Layers size={13} />
            <span>Görünüm Katmanları</span>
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
