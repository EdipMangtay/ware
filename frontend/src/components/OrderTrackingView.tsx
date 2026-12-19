import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Box,
  CheckCircle2,
  Clock,
  Eye,
  Package,
  Pause,
  Play,
  Plus,
  Search,
  SkipForward,
} from 'lucide-react';
import { desktopApi } from '../services/desktopApi';
import { useStudioStore } from '../state/studioStore';
import { ZONE_BINDINGS } from '../scene/warehouseCoords';
import type { OrderTrackingResponse } from '../types/simulation';

type OrderFilter = 'all' | 'open' | 'completed' | 'late';

const ZONE_COLOR_MAP: Record<string, string> = Object.fromEntries(
  ZONE_BINDINGS.map((z) => [z.researchZoneId, z.color]),
);

function fmtSec(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return `${val.toFixed(1)} s`;
}

function statusLabel(status: string): string {
  switch (status) {
    case 'CREATED':
      return 'Oluşturuldu';
    case 'IN_PROGRESS':
      return 'Hazırlanıyor';
    case 'PACKING':
      return 'Paketleniyor';
    case 'COMPLETED':
      return 'Tamamlandı';
    default:
      return status;
  }
}

function locationLabel(loc: string): string {
  if (loc === 'SHELF') return 'Rafta';
  if (loc === 'ROBOT') return 'Robotta';
  if (loc === 'ON_BELT') return 'Konveyörde';
  if (loc === 'CONSOLIDATION') return 'Konsolidasyonda';
  if (loc === 'PACKAGE') return 'Paketlendi';
  if (loc.startsWith('BUFFER:')) return `Tampon (${loc.slice(7)})`;
  return loc;
}

export function OrderTrackingView() {
  const frame = useStudioStore((s) => s.frame);
  const trackedOrderId = useStudioStore((s) => s.trackedOrderId);
  const setTrackedOrderId = useStudioStore((s) => s.setTrackedOrderId);
  const focusOrderIn3D = useStudioStore((s) => s.focusOrderIn3D);
  const play = useStudioStore((s) => s.play);
  const pause = useStudioStore((s) => s.pause);
  const step = useStudioStore((s) => s.step);
  const addManualOrder = useStudioStore((s) => s.addManualOrder);

  const [data, setData] = useState<OrderTrackingResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [filter, setFilter] = useState<OrderFilter>('all');
  const [query, setQuery] = useState('');

  const lastFetchRef = useRef<number>(0);
  const inFlightRef = useRef<boolean>(false);

  const fetchOrders = useCallback(
    async (force = false) => {
      const now = Date.now();
      if (!force && (inFlightRef.current || now - lastFetchRef.current < 450)) {
        return;
      }
      inFlightRef.current = true;
      lastFetchRef.current = now;
      try {
        const res = await desktopApi.getOrders(trackedOrderId);
        setData(res);
        setErr(null);
      } catch (e) {
        setErr(String(e));
      } finally {
        inFlightRef.current = false;
      }
    },
    [trackedOrderId],
  );

  useEffect(() => {
    void fetchOrders(true);
  }, [fetchOrders]);

  useEffect(() => {
    if (frame?.revision !== undefined) {
      void fetchOrders(false);
    }
  }, [frame?.revision, fetchOrders]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      void fetchOrders(false);
    }, 900);
    return () => window.clearInterval(timer);
  }, [fetchOrders]);

  const filteredOrders = useMemo(() => {
    if (!data) return [];
    const q = query.trim().toLowerCase();
    return data.orders.filter((o) => {
      if (filter === 'open' && o.status === 'COMPLETED') return false;
      if (filter === 'completed' && o.status !== 'COMPLETED') return false;
      if (filter === 'late' && !o.is_late) return false;
      if (q) {
        const matchId = o.id.toLowerCase().includes(q);
        const matchZone = o.zones.some((z) => z.toLowerCase().includes(q));
        const matchStatus = o.status.toLowerCase().includes(q);
        if (!matchId && !matchZone && !matchStatus) return false;
      }
      return true;
    });
  }, [data, filter, query]);

  const selected = data?.selected_order ?? null;
  const summary = data?.summary;

  return (
    <div className="wt-view-pad">
      <div className="wt-stack">
        {/* Top Toolbar & Summary KPIs */}
        <div className="wt-panel wt-panel-compact">
          <div className="wt-panel-hdr wt-hdr-center">
            <div>
              <h2>
                <Package size={15} className="wt-ico-green" />
                Sipariş İzleme Ekranı
              </h2>
              <small>
                Gerçek simülasyon ve olay kayıtlarından ürün durumu, eksik bileşenler, bekleme süreleri ve konveyör rezervasyonları
              </small>
            </div>
            <div className="wt-btn-row">
              <button
                className={`wt-btn wt-btn-sm ${frame?.paused ? 'wt-btn-primary' : 'wt-btn-warn'}`}
                onClick={() => (frame?.paused ? play() : pause())}
              >
                {frame?.paused ? <Play size={13} /> : <Pause size={13} />}
                <span>{frame?.paused ? 'Başlat' : 'Duraklat'}</span>
              </button>
              <button className="wt-btn wt-btn-sm" onClick={() => step(5)} title="+1 sn">
                <SkipForward size={13} /> +1s
              </button>
              <button className="wt-btn wt-btn-sm" onClick={() => step(25)} title="+5 sn">
                +5s
              </button>
              <button
                className="wt-btn wt-btn-primary wt-btn-sm"
                onClick={async () => {
                  await addManualOrder(['Z1', 'Z2', 'Z3', 'Z4']);
                  void fetchOrders(true);
                }}
              >
                <Plus size={13} /> 4-Bölgeli Sipariş Ekle
              </button>
            </div>
          </div>

          <div className="wt-kpi-strip-6">
            <div className="wt-kpi">
              <label>Toplam Sipariş</label>
              <strong>{summary?.total_orders ?? '—'}</strong>
            </div>
            <div className="wt-kpi">
              <label>Açık / İşlemde</label>
              <strong style={{ color: '#38bdf8' }}>{summary?.open_orders ?? '—'}</strong>
            </div>
            <div className="wt-kpi">
              <label>Tamamlanan</label>
              <strong style={{ color: '#34d399' }}>{summary?.completed_orders ?? '—'}</strong>
            </div>
            <div className="wt-kpi">
              <label>Hedef Aşan (Geç)</label>
              <strong style={{ color: (summary?.late_orders ?? 0) > 0 ? '#f59e0b' : '#f8fafc' }}>
                {summary?.late_orders ?? '—'}
              </strong>
            </div>
            <div className="wt-kpi">
              <label>Ort. Tampon Bekleme</label>
              <strong>{fmtSec(summary?.mean_buffer_wait_s)}</strong>
            </div>
            <div className="wt-kpi">
              <label>Ort. Konsolidasyon Bekleme</label>
              <strong>{fmtSec(summary?.mean_consolidation_wait_s)}</strong>
            </div>
          </div>

          {err && <div className="wt-error-banner">Veri okuma hatası: {err}</div>}
        </div>

        {/* Split Layout: Left Order Table, Right Selected Order Detail */}
        <div className="wt-split-orders">
          {/* Left Panel: Order List */}
          <section className="wt-panel">
            <div className="wt-panel-hdr">
              <div>
                <h3>Sipariş Listesi ({filteredOrders.length})</h3>
                <small>Detaylarını görmek için bir sipariş seçin</small>
              </div>
              <span className="wt-tag-ok">Politika: {data?.policy ?? frame?.state.policy ?? 'B1'}</span>
            </div>

            <div className="wt-filter-row">
              <div className="wt-search-box">
                <Search size={13} className="wt-muted" />
                <input
                  placeholder="Sipariş ID veya bölge ara (örn. ORD-0001, Z2)..."
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <div className="wt-seg-group">
                {(
                  [
                    ['all', 'Tümü'],
                    ['open', 'Açık'],
                    ['completed', 'Biten'],
                    ['late', 'Geç'],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    className={`wt-btn wt-btn-sm ${filter === key ? 'active' : ''}`}
                    onClick={() => setFilter(key)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="wt-table-scroll wt-table-tall">
              <table className="wt-table">
                <thead>
                  <tr>
                    <th>Sipariş</th>
                    <th>Durum</th>
                    <th>Bölgeler</th>
                    <th>Hazır</th>
                    <th>Tampon</th>
                    <th>Konsol.</th>
                    <th>Süre / Hedef</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredOrders.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="wt-empty-cell">
                        Filtreye uyan sipariş bulunamadı.
                      </td>
                    </tr>
                  ) : (
                    filteredOrders.map((o) => {
                      const isSel = selected?.id === o.id;
                      return (
                        <tr
                          key={o.id}
                          className={isSel ? 'selected' : ''}
                          onClick={() => setTrackedOrderId(o.id)}
                        >
                          <td>
                            <strong>{o.id}</strong>
                            {o.is_late && <span className="wt-late-dot" title="Hedef süre aşıldı" />}
                          </td>
                          <td>
                            <span
                              className={`wt-status-pill ${o.status === 'COMPLETED' ? 'completed' : o.status === 'PACKING' ? 'packing' : ''}`}
                            >
                              {statusLabel(o.status)}
                            </span>
                          </td>
                          <td>
                            <div className="wt-zone-chip-row">
                              {o.zones.map((z) => (
                                <span
                                  key={z}
                                  className="wt-zone-mini"
                                  style={{ borderColor: ZONE_COLOR_MAP[z] ?? '#64748b', color: ZONE_COLOR_MAP[z] ?? '#cbd5e1' }}
                                >
                                  {z}
                                </span>
                              ))}
                            </div>
                          </td>
                          <td>
                            {o.ready_count}/{o.item_count}
                          </td>
                          <td>{fmtSec(o.mean_buffer_wait_s)}</td>
                          <td>{fmtSec(o.mean_consolidation_wait_s)}</td>
                          <td className={o.is_late ? 'wt-text-warn' : ''}>
                            {o.age_s.toFixed(0)}s / {(o.due_s - o.arrival_s).toFixed(0)}s
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {/* Right Panel: Selected Order Deep Inspection */}
          <section className="wt-panel">
            {!selected ? (
              <div className="wt-empty-box">İncelemek için soldaki listeden bir sipariş seçin.</div>
            ) : (
              <>
                <div className="wt-panel-hdr wt-hdr-center">
                  <div>
                    <h3>
                      <Box size={14} className="wt-ico-green" />
                      {selected.id}
                      <span
                        className={`wt-status-pill ${selected.status === 'COMPLETED' ? 'completed' : selected.status === 'PACKING' ? 'packing' : ''}`}
                      >
                        {statusLabel(selected.status)}
                      </span>
                      {selected.is_late ? (
                        <span className="wt-tag-warn">
                          <AlertTriangle size={11} /> Hedef Aşımı
                        </span>
                      ) : (
                        <span className="wt-tag-ok">
                          <CheckCircle2 size={11} /> Hedef İçinde
                        </span>
                      )}
                    </h3>
                    <small>
                      Bölgeler: {selected.zones.join(', ')} ·{' '}
                      {selected.admitted ? 'Konsolidasyon kabulü yapıldı' : 'Henüz konsolidasyona kabul edilmedi'}
                    </small>
                  </div>
                  <button
                    className="wt-btn wt-btn-sm active"
                    onClick={() => focusOrderIn3D(selected.id)}
                    title="Bu siparişi 3B sahnede vurgula"
                  >
                    <Eye size={13} /> 3B Sahnede Göster
                  </button>
                </div>

                {/* Order Key Metadata Chips */}
                <div className="wt-detail-card">
                  <div className="wt-detail-chips">
                    <span>
                      Geliş: <b>t={selected.arrival_s}s</b>
                    </span>
                    <span>
                      Hedef (Due): <b>t={selected.due_s}s</b>
                    </span>
                    <span>
                      {selected.completed_s !== null ? 'Tamamlanma:' : 'Geçen Süre:'}{' '}
                      <b>{selected.age_s.toFixed(1)}s</b>
                    </span>
                    <span>
                      Eksik Bileşen:{' '}
                      <b style={{ color: selected.missing_count > 0 ? '#f59e0b' : '#34d399' }}>
                        {selected.missing_count} / {selected.item_count}
                      </b>
                    </span>
                    <span>
                      Tampon Bekleme: <b>{fmtSec(selected.mean_buffer_wait_s)}</b>
                    </span>
                    <span>
                      Konsolidasyon Bekleme: <b>{fmtSec(selected.mean_consolidation_wait_s)}</b>
                    </span>
                    <span>
                      Paketleme İst.: <b>{selected.packing_station_id ?? '—'}</b>
                    </span>
                    {selected.reserved_consolidation_slots.length > 0 && (
                      <span>
                        Ayrılan Slotlar: <b>{selected.reserved_consolidation_slots.join(', ')}</b>
                      </span>
                    )}
                  </div>
                </div>

                {/* Items & Missing Components */}
                <div>
                  <div className="wt-subtable-title">
                    Ürünler ve Eksik Bileşenler ({selected.ready_count}/{selected.item_count} konsolidasyonda/pakette)
                  </div>
                  <div className="wt-item-pills">
                    {selected.items.map((it) => (
                      <div key={it.id} className={`wt-item-pill ${it.is_missing ? 'missing' : 'ready'}`}>
                        <div className="wt-item-pill-top">
                          <strong>{it.id}</strong>
                          <span
                            className="wt-zone-mini"
                            style={{
                              borderColor: ZONE_COLOR_MAP[it.zone_id] ?? '#64748b',
                              color: ZONE_COLOR_MAP[it.zone_id] ?? '#cbd5e1',
                            }}
                          >
                            {it.zone_id}
                          </span>
                        </div>
                        <small>
                          Konum: <b>{locationLabel(it.location)}</b> · Raf: {it.rack_id}
                        </small>
                        <small>
                          Görev: {it.task_status ?? '—'} · Robot: {it.robot_id ?? '—'}
                        </small>
                        <small>
                          Taşıyıcı: {it.carrier_state ?? 'Oluşmadı'}
                          {it.carrier_state === 'ON_BELT' && it.carrier_position_m !== null
                            ? ` (${it.carrier_position_m.toFixed(1)}m)`
                            : ''}
                          {it.consolidation_slot_id ? ` · ${it.consolidation_slot_id}` : ''}
                        </small>
                        <small>
                          <Clock size={10} style={{ verticalAlign: 'middle', marginRight: 3 }} />
                          Tampon: {fmtSec(it.buffer_wait_s)} · Konsol.: {fmtSec(it.consolidation_wait_s)}
                        </small>
                        {it.planned_reservation && (
                          <small className="wt-res-note">
                            Planlı Bant Girişi: t={it.planned_reservation.entry_time_s}s → t=
                            {it.planned_reservation.exit_time_s}s
                          </small>
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                {/* Conveyor Reservations & Realized Transfers */}
                <div>
                  <div className="wt-subtable-title">
                    Konveyör Rezervasyonları ve Geçiş Kayıtları ({selected.reservations.length})
                  </div>
                  <div className="wt-table-scroll wt-table-short">
                    <table className="wt-table">
                      <thead>
                        <tr>
                          <th>Ürün</th>
                          <th>Bölge</th>
                          <th>Kaynak</th>
                          <th>Giriş (m)</th>
                          <th>Giriş Zamanı</th>
                          <th>Çıkış Zamanı</th>
                          <th>Durum</th>
                        </tr>
                      </thead>
                      <tbody>
                        {selected.reservations.length === 0 ? (
                          <tr>
                            <td colSpan={7} className="wt-empty-cell">
                              Bu sipariş için henüz gerçekleşmiş bant geçişi veya aktif GWO plan rezervasyonu yok.
                            </td>
                          </tr>
                        ) : (
                          selected.reservations.map((r) => (
                            <tr key={`${r.source}-${r.item_id}`}>
                              <td>{r.item_id}</td>
                              <td>{r.zone_id}</td>
                              <td>
                                <span className={r.source === 'realized' ? 'wt-tag-ok' : 'wt-tag-info'}>
                                  {r.source === 'realized' ? 'Gerçekleşti' : 'Planlı Rez.'}
                                </span>
                              </td>
                              <td>{r.entry_position_m.toFixed(1)} m</td>
                              <td>t={r.entry_time_s.toFixed(1)}s</td>
                              <td>
                                t={r.exit_time_s.toFixed(1)}s{r.exit_realized ? '' : ' (tah.)'}
                              </td>
                              <td>{r.status}</td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Order Event Timeline */}
                <div>
                  <div className="wt-subtable-title">
                    Sipariş Olay Kayıtları ({selected.events.length} gerçek olay)
                  </div>
                  <div className="wt-event-stream">
                    {selected.events.length === 0 ? (
                      <div className="wt-empty-cell">Henüz olay kaydı yok.</div>
                    ) : (
                      selected.events.map((ev, idx) => (
                        <div key={`${ev.time_s}-${ev.type}-${idx}`} className="wt-event-row">
                          <span className="wt-ev-time">t={ev.time_s.toFixed(1)}s</span>
                          <span className="wt-ev-kind">{ev.type}</span>
                          <span className="wt-ev-meta">
                            {[
                              ev.item_id,
                              ev.resource_id,
                              ev.from_state && ev.to_state ? `${ev.from_state} → ${ev.to_state}` : ev.to_state,
                            ]
                              .filter(Boolean)
                              .join(' · ')}
                          </span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

