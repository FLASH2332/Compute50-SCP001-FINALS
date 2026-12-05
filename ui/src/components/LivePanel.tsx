import { useCallback, useEffect, useRef, useState } from 'react'
import { api, LIVE_DOWN } from '../core/api'
import type { LiveSpeeds } from '../types'
import { Tag } from './bits'

export const REFRESH_MS = 15 * 60 * 1000
// module-level: a default `() => Date.now()` in the signature was a new function every render,
// which re-created `load` and re-ran the fetch effect in an endless loop
const wallNow = () => Date.now()

/** Real (TomTom) speed beside simulated speed. Values stay in this component: nothing is stored. */
export function LivePanel({ now = wallNow }: { now?: () => number }) {
  const [data, setData] = useState<LiveSpeeds | null>(null)
  const [busy, setBusy] = useState(false)
  const lastAsk = useRef<number | null>(null)
  const [, tick] = useState(0)

  const load = useCallback(async () => {
    lastAsk.current = now()
    setBusy(true)
    try { setData(await api.liveSpeeds()) } catch { setData(LIVE_DOWN) } finally { setBusy(false) }
  }, [now])

  useEffect(() => { void load() }, [load])
  useEffect(() => { const t = setInterval(() => tick(n => n + 1), 30_000); return () => clearInterval(t) }, [])

  const wait = lastAsk.current === null ? 0 : Math.max(0, REFRESH_MS - (now() - lastAsk.current))
  const blocked = busy || wait > 0

  return (
    <section className="side-panel live" aria-label="Live reality">
      <h3>Live reality <span className="dim">real vs simulated speed</span></h3>
      {!data ? <div className="dim">Loading…</div> : !data.available ? (
        <div className="live-down" role="status">{data.reason ?? 'live data unavailable'}</div>
      ) : (
        <table className="tbl live-tbl">
          <thead><tr><th>Road</th><th>Real km/h</th><th>Sim km/h</th></tr></thead>
          <tbody>
            {data.roads.map(r => (
              <tr key={r.segment_id}>
                <td>{r.name}</td>
                <td>{r.real_kmh == null ? '–' : r.real_kmh.toFixed(0)} <Tag p={r.real_tag} /></td>
                <td>{r.sim_kmh == null ? 'n/a' : r.sim_kmh.toFixed(0)} <Tag p={r.sim_tag} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="row">
        <button onClick={() => void load()} disabled={blocked} title="TomTom is polled at most once every 15 minutes">
          {busy ? 'Refreshing…' : wait > 0 ? `Refresh in ${Math.ceil(wait / 60000)} min` : 'Refresh'}
        </button>
        <span className="dim">{data?.credit ?? '© TomTom'}{data?.polled_at ? ` · polled ${new Date(data.polled_at).toLocaleTimeString()}` : ''}</span>
      </div>
      {data && data.caveats.length > 0 && (
        <ul className="caveats">{data.caveats.map(c => <li key={c}>{c}</li>)}</ul>
      )}
    </section>
  )
}
