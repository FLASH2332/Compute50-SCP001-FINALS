import { isStale } from '../core/time'
import type { State } from '../core/store'
import { pending } from '../core/cards'
import { Tag } from './bits'
import type { Provenance } from '../types'

const CONFLICT_WINDOW_S = 300

export function kpis(s: State) {
  const rs = s.latest['road.state']
  const segs = Object.values(rs?.segments ?? {}) as any[]
  const mean = segs.length ? (segs.reduce((a, x) => a + (x.speed_mps ?? 0), 0) / segs.length) * 3.6 : null
  const open = Object.values(s.incidents).filter(i => i.status === 'SUSPECTED' || i.status === 'CONFIRMED').length
  const recent = s.conflicts.filter(t => (s.ts_sim ?? 0) - t <= CONFLICT_WINDOW_S).length
  return {
    open, approvals: pending(s.approvals).length, active: s.active.length, mean, conflicts: recent,
    speedStale: isStale(rs?.ts_sim, s.ts_sim), speedProv: (rs?.provenance ?? 'SIM') as Provenance,
  }
}

function Tile({ label, value, prov, stale }: { label: string; value: string; prov: string; stale?: boolean }) {
  return (
    <div className={`kpi${stale ? ' stale' : ''}`}>
      <div className="kpi-label">{label} <Tag p={prov} /></div>
      <div className="kpi-value">{value}{stale && <small> ⏸ STALE</small>}</div>
    </div>
  )
}

const prov = (s: State, t: string) => (s.latest[t]?.provenance ?? 'SIM') as string

/** The three figures the control room needs at a glance. */
export function KpiStrip({ s }: { s: State }) {
  const k = kpis(s)
  return (
    <section className="kpis" aria-label="Key figures">
      <Tile label="Open incidents" value={String(k.open)} prov={Object.values(s.incidents)[0]?.provenance ?? 'SIM'} />
      <Tile label="Waiting for your decision" value={String(k.approvals)} prov={prov(s, 'decision.guarded')} />
      <Tile label="Average road speed" value={k.mean == null ? 'no data' : `${k.mean.toFixed(1)} km/h`} prov={k.speedProv} stale={k.speedStale} />
    </section>
  )
}

export function InsightFigures({ s }: { s: State }) {
  const k = kpis(s)
  return (
    <section className="kpis boxed" aria-label="Safety figures">
      <Tile label="Near-misses in the last 5 minutes" value={String(k.conflicts)} prov={prov(s, 'intervention.plan')} />
      <Tile label="Actions running" value={String(k.active)} prov={prov(s, 'exec.result')} />
    </section>
  )
}
