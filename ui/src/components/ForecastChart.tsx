import { useState } from 'react'
import type { State } from '../core/store'
import { isStale } from '../core/time'
import { Tag } from './bits'
import type { Msg } from '../types'

export interface Pt { min: number; speed: number; low?: number; high?: number }

/** Forecast messages for one segment as chart points (km/h vs minutes ahead), sorted by horizon. */
export const forecastPoints = (byHorizon: Record<string, Msg> | undefined): Pt[] =>
  Object.values(byHorizon ?? {}).map(m => ({ min: (m.horizon_s ?? 0) / 60, speed: m.speed * 3.6, low: m.low != null ? m.low * 3.6 : undefined, high: m.high != null ? m.high * 3.6 : undefined })).sort((a, b) => a.min - b.min)

export function ForecastChart({ s }: { s: State }) {
  const segs = Object.keys(s.forecast)
  const [sel, setSel] = useState('')
  const seg = sel && s.forecast[sel] ? sel : segs[0]
  if (!seg) return <p className="dim">No forecast received yet. The predictor publishes predict.forecast per segment; none have arrived.</p>
  const now = s.latest['road.state']?.segments?.[seg]
  const pts: Pt[] = [...(now ? [{ min: 0, speed: now.speed_mps * 3.6 }] : []), ...forecastPoints(s.forecast[seg])]
  const msgs = Object.values(s.forecast[seg])
  const stale = msgs.every(m => isStale(m.ts_sim, s.ts_sim))
  const W = 460, H = 170, L = 40, B = 24, T = 20, R = 40
  const xmax = Math.max(10, ...pts.map(p => p.min)), ymax = Math.max(20, ...pts.map(p => (p.high ?? p.speed)))
  const x = (m: number) => L + (m / xmax) * (W - L - R)
  const y = (v: number) => H - B - (v / ymax) * (H - B - T)
  const band = pts.filter(p => p.low != null && p.high != null)
  const bandPath = band.length > 1 ? `M${band.map(p => `${x(p.min)},${y(p.high!)}`).join(' L')} L${[...band].reverse().map(p => `${x(p.min)},${y(p.low!)}`).join(' L')} Z` : ''
  return (
    <div className={stale ? 'stale-block' : undefined}>
      <div className="row flush">
        <select aria-label="Forecast segment" value={seg} onChange={e => setSel(e.target.value)}>{segs.map(k => <option key={k} value={k}>{k}</option>)}</select>
        <Tag p={msgs[0]?.provenance ?? 'SYNTHETIC'} /> <span className="dim">model {msgs[0]?.model_id ?? 'unknown'}{stale ? ' · ⏸ STALE' : ''}</span>
      </div>
      <svg className="chart" width={W} height={H} role="img" aria-label={`Speed forecast for ${seg}`}>
        <line x1={L} y1={H - B} x2={W - 8} y2={H - B} className="axis" /><line x1={L} y1={T} x2={L} y2={H - B} className="axis" />
        {bandPath && <path d={bandPath} className="band" />}
        <polyline points={pts.map(p => `${x(p.min)},${y(p.speed)}`).join(' ')} className="series" strokeDasharray={pts.length > 1 ? '6 4' : undefined} />
        {pts.map((p, i) => <g key={i}><circle cx={x(p.min)} cy={y(p.speed)} r={4} className={i === 0 && now ? 'point now' : 'point'} /><text x={x(p.min) + 5} y={y(p.speed) - 6} className="value">{p.speed.toFixed(0)}{i === 0 && now ? ' now' : ''}</text></g>)}
        <text x={L} y={H - 6}>0</text><text x={W - 40} y={H - 6}>{xmax.toFixed(0)} min</text>
        <text x={4} y={12}>km/h</text>
      </svg>
    </div>
  )
}
