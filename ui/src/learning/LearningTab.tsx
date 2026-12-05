import { useEffect, useState } from 'react'
import { Tag } from '../components/bits'

interface Learning {
  curve: { n: number; improved_share: number }[]
  approvals: { by_kind: Record<string, { approved: number; rejected: number; timed_out: number; mean_response_s: number }>; total: number }
  proposals: { msg_id?: string; summary?: string; [k: string]: any }[]
}

const W = 340, H = 110, L = 40

function Curve({ points }: { points: Learning['curve'] }) {
  const x = (n: number) => L + (points.length < 2 ? 0 : ((n - 1) / (points.length - 1)) * (W - L - 10))
  const y = (s: number) => H - 10 - s * (H - 20)
  return (
    <svg className="chart" width={W} height={H} role="img" aria-label="Share of improved outcomes over episodes">
      {[0, 1].map(s => <g key={s}><line className="axis" x1={L} y1={y(s)} x2={W - 10} y2={y(s)} /><text x={0} y={y(s) + 4}>{s * 100}%</text></g>)}
      <polyline className="series" points={points.map(p => `${x(p.n)},${y(p.improved_share)}`).join(' ')} />
      {points.map(p => <circle key={p.n} cx={x(p.n)} cy={y(p.improved_share)} r="3" className="point"><title>{`episode ${p.n}: ${Math.round(p.improved_share * 100)}% improved`}</title></circle>)}
    </svg>
  )
}

export function LearningView({ data }: { data: Learning }) {
  const kinds = Object.entries(data.approvals.by_kind)
  return (
    <div>
      <h4>Learning curve <Tag p="SIM" /></h4>
      {data.curve.length ? <Curve points={data.curve} /> : <p className="dim">No episodes recorded yet.</p>}
      <p className="dim">Share of outcomes judged "improved" over all episodes so far (simulated).</p>
      <h4>Approval statistics ({data.approvals.total} responses)</h4>
      {kinds.length ? (
        <table className="tbl">
          <thead><tr><th>Action</th><th>Approved</th><th>Rejected</th><th>Timed out</th><th>Mean response (s)</th></tr></thead>
          <tbody>{kinds.map(([k, s]) => <tr key={k}><td>{k}</td><td>{s.approved}</td><td>{s.rejected}</td><td>{s.timed_out}</td><td>{s.mean_response_s}</td></tr>)}</tbody>
        </table>
      ) : <p className="dim">No operator responses yet.</p>}
      <h4>Policy proposals</h4>
      {!data.proposals.length && <p className="dim">None.</p>}
      {data.proposals.map((p, i) => (
        <div className="callout" key={p.msg_id ?? i}>
          {p.summary ?? JSON.stringify(p)}{' '}
          <button disabled>Promote?</button> <span className="dim">promotion needs B's authority ladder (B11)</span>
        </div>
      ))}
    </div>
  )
}

export function LearningTab() {
  const [data, setData] = useState<Learning | null>(null)
  useEffect(() => {
    const load = () => fetch('/api/learning').then(r => r.json()).then(setData).catch(() => {})
    load()
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [])
  return data ? <LearningView data={data} /> : <p className="dim">Loading…</p>
}
