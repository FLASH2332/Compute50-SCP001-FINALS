import { useEffect, useState } from 'react'
import type { State } from '../core/store'
import { dispatch } from '../core/store'
import { api } from '../core/api'
import { fmtClock } from '../core/time'
import { plainText, statusName } from '../core/words'
import type { Trace } from '../types'
import { DecisionCard } from '../components/DecisionCard'
import type { Explanation } from '../components/DecisionCard'
import { SimilarEpisodes } from '../learning/SimilarEpisodes'
import { PageHead } from './PageHead'

const GLYPH: Record<string, string> = { 'event.incident': '⚑', 'intervention.proposal': '✎', 'intervention.plan': '▤', 'decision.guarded': '◈', 'exec.command': '▶', 'exec.result': '✓', 'outcome.measure': '≈', 'operator.response': '◉', 'obs.parsed_report': '❝', 'system.mode': '◐' }

function useTrace(cid: string | undefined, tick: number) {
  const [trace, setTrace] = useState<Trace | null>(null)
  const [exp, setExp] = useState<Explanation | null>(null)
  const [loading, setLoading] = useState(false)
  useEffect(() => { setTrace(null); setExp(null) }, [cid])
  useEffect(() => { // refresh trace as new messages arrive (debounced)
    if (!cid) return
    const t = setTimeout(() => { api.trace(cid).then(setTrace) }, 300)
    return () => clearTimeout(t)
  }, [cid, tick])
  const key = `${cid}:${trace?.choice ? 1 : 0}:${trace?.responses?.length ?? 0}:${trace?.outcome ? 1 : 0}`
  useEffect(() => { // explanation is fetched lazily, once the decision exists
    if (!cid || !trace?.choice) return
    let live = true
    setLoading(true)
    api.explanation(cid).then(e => { if (live) { setExp(e); setLoading(false) } })
    return () => { live = false }
  }, [key]) // eslint-disable-line react-hooks/exhaustive-deps
  return { trace, exp, loading }
}

export function IncidentsPage({ s }: { s: State }) {
  const [onlySelected, setOnlySelected] = useState(false)
  const incs = Object.values(s.incidents)
  const cid = s.selectedCid ?? incs[incs.length - 1]?.incident_id
  const { trace, exp, loading } = useTrace(cid, s.timeline.length)
  const items = [...(onlySelected && cid ? s.timeline.filter(t => t.correlation_id === cid) : s.timeline)].reverse()

  return (
    <main className="page page-scroll">
      <PageHead title="Incidents" about="Pick an incident to see why the system did what it did." />
      {!incs.length && <p className="dim">No incidents yet. They appear here when sensors or reports show a problem.</p>}
      <div className="picker">
        {incs.map(i => (
          <button key={i.incident_id} aria-pressed={i.incident_id === cid} onClick={() => dispatch({ type: 'select', cid: i.incident_id })}>
            {i.kind}, {statusName(i.status)} <small className="code">{i.incident_id}</small>
          </button>
        ))}
      </div>
      <div className="columns">
        <section className="panel">
          <h3>Why we decided this</h3>
          <DecisionCard trace={trace} explanation={exp} loadingExplanation={loading} />
          {cid && <SimilarEpisodes incidentId={cid} />}
        </section>
        <section className="panel">
          <h3>What happened</h3>
          <label className="check dim"><input type="checkbox" checked={onlySelected} onChange={e => setOnlySelected(e.target.checked)} /> Only the selected incident</label>
          {!items.length && <p className="dim">Nothing has happened yet.</p>}
          <ul className="tl timeline">{items.map((t, i) => <li key={i}><span className="t">{fmtClock(t.ts_sim)}</span><span className="glyph" aria-hidden="true">{GLYPH[t.type ?? ''] ?? '•'}</span><span>{plainText(t.text)}</span><span className="dim source">{t.source}</span></li>)}</ul>
        </section>
      </div>
    </main>
  )
}
