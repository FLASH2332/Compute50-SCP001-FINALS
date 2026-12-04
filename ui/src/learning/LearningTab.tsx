import { useEffect, useState } from 'react'
import { Tag } from '../components/bits'

interface Learning {
  curve: { n: number; improved_share: number }[]
  approvals: { by_kind: Record<string, { approved: number; rejected: number; timed_out: number; mean_response_s: number }>; total: number }
  proposals: { msg_id?: string; summary?: string; [k: string]: any }[]
}

const W = 300, H = 100

function Curve({ points }: { points: Learning['curve'] }) {
  const x = (n: number) => 10 + (points.length < 2 ? 0 : ((n - 1) / (points.length - 1)) * (W - 20))
  const y = (s: number) => H - 10 - s * (H - 20)
  return (
    <svg width={W} height={H} role="img" aria-label="Share of improved outcomes over episodes">
      <polyline fill="none" stroke="#7fb7ff" strokeWidth="2" points={points.map(p => `${x(p.n)},${y(p.improved_share)}`).join(' ')} />
      {points.map(p => <circle key={p.n} cx={x(p.n)} cy={y(p.improved_share)} r="3" fill="#7fb7ff"><title>{`episode ${p.n}: ${Math.round(p.improved_share * 100)}% improved`}</title></circle>)}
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
        <div className="standing" key={p.msg_id ?? i}>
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
