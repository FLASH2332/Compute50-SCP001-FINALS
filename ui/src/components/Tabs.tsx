import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { pending } from '../core/cards'
import type { State } from '../core/store'
import { dispatch } from '../core/store'
import { api } from '../core/api'
import { fmtClock } from '../core/time'
import type { Trace } from '../types'
import { DecisionCard } from './DecisionCard'
import type { Explanation } from './DecisionCard'
import { ReportsTab } from './ReportsTab'
import { ForecastChart } from './ForecastChart'
import { LearningTab } from '../learning/LearningTab'
import { SimilarEpisodes } from '../learning/SimilarEpisodes'
import { DemoPanel } from '../demo/DemoPanel'

const TABS = ['Console', 'Timeline', 'Decision card', 'Reports', 'Forecast', 'Learning', 'Demo'] as const
type Tab = (typeof TABS)[number]

const GLYPH: Record<string, string> = { 'event.incident': '⚑', 'intervention.proposal': '✎', 'intervention.plan': '▤', 'decision.guarded': '🛡', 'exec.command': '▶', 'exec.result': '✓', 'outcome.measure': '≈', 'operator.response': '☺', 'obs.parsed_report': '✉', 'system.mode': '⚙' }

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

/** Tab bar at the top; each tab is a full view. `console` (map + approvals rail) stays mounted while hidden
 *  so the map keeps its position and zoom. */
export function Tabs({ s, console: consoleView }: { s: State; console: ReactNode }) {
  const [tab, setTab] = useState<Tab>('Console')
  const waiting = pending(s.approvals).length
  const [onlySelected, setOnlySelected] = useState(false)
  const incs = Object.values(s.incidents)
  const cid = s.selectedCid ?? incs[incs.length - 1]?.incident_id
  const { trace, exp, loading } = useTrace(tab === 'Decision card' || onlySelected ? cid : undefined, s.timeline.length)
  const items = [...(onlySelected && cid ? s.timeline.filter(t => t.correlation_id === cid) : s.timeline)].reverse()
  // stable keys: an index into the reversed list changed for every row on every new message
  const seen = new Map<string, number>()
  const keyOf = (t: (typeof items)[number]) => {
    const base = `${t.ts_sim}|${t.ts_wall}|${t.source}|${t.text}`
    const n = (seen.get(base) ?? 0) + 1
    seen.set(base, n)
    return `${base}#${n}`
  }

  return (
    <>
      <div className="tabbar" role="tablist" aria-label="Views">
        {TABS.map(t => (
          <button key={t} role="tab" aria-selected={tab === t} aria-controls={`view-${t}`} onClick={() => setTab(t)}>
            {t}{t === 'Console' && waiting > 0 && <span className="tab-count" aria-label={`${waiting} approvals waiting`}>{waiting}</span>}
          </button>
        ))}
        <span className="spacer" style={{ flex: 1 }} />
        {incs.length > 0 && (
          <label className="dim">Incident{' '}
            <select value={cid} onChange={e => dispatch({ type: 'select', cid: e.target.value })}>
              {incs.map(i => <option key={i.incident_id} value={i.incident_id}>{i.incident_id} · {i.kind} · {i.status}</option>)}
            </select>
          </label>
        )}
      </div>
      <div className="view view-console" id="view-Console" role="tabpanel" hidden={tab !== 'Console'}>{consoleView}</div>
      {tab !== 'Console' && <div className="view tabbody" id={`view-${tab}`} role="tabpanel">
        {tab === 'Timeline' && (
          <>
            <label className="dim"><input type="checkbox" checked={onlySelected} onChange={e => setOnlySelected(e.target.checked)} /> only the selected incident</label>
            {!items.length && <p className="dim">Nothing has happened yet.</p>}
            <ul className="tl">{items.map(t => <li key={keyOf(t)}><span className="t">{fmtClock(t.ts_sim)}</span>{GLYPH[t.type ?? ''] ?? '•'} {t.text} <span className="dim">({t.source})</span></li>)}</ul>
          </>
        )}
        {tab === 'Decision card' && <DecisionCard trace={trace} explanation={exp} loadingExplanation={loading} />}
        {tab === 'Decision card' && cid && <SimilarEpisodes incidentId={cid} />}
        {tab === 'Reports' && <ReportsTab s={s} />}
        {tab === 'Forecast' && <ForecastChart s={s} />}
        {tab === 'Learning' && <LearningTab />}
        {tab === 'Demo' && <DemoPanel />}
      </div>}
    </>
  )
}
