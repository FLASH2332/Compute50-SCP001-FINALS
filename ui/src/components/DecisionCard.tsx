import type { Trace } from '../types'
import { Tag } from './bits'
import { actionName, ruleName, statusName, tierName } from '../core/words'

export interface Explanation { text: string; source: string }

const pct = (x?: number) => (x == null ? 'n/a' : `${Math.round(x * 100)}%`)
const measures = (o?: Record<string, any>) => (o && Object.keys(o).length ? Object.entries(o).map(([k, v]) => `${k.replace(/_/g, ' ')} ${v}`).join(', ') : null)

/** Decision card in spec order: trigger, evidence, options, constraints, why chosen, expected vs measured. */
export function DecisionCard({ trace, explanation, loadingExplanation }: { trace: Trace | null; explanation?: Explanation | null; loadingExplanation?: boolean }) {
  if (!trace) return <p className="dim">Select an incident to see how the decision was made.</p>
  const chosen = trace.choice?.chosen_option_id as string | undefined
  const chosenOpt = trace.options?.find(o => o.option_id === chosen)
  const out = trace.outcome
  const expected = measures(chosenOpt?.eval ? { delay_s: chosenOpt.eval.delay_s, queue_veh: chosenOpt.eval.queue_veh } : out?.predicted)

  return (
    <div className="dc">
      <section>
        <h4>1. Trigger</h4>
        {trace.trigger
          ? <div>{trace.trigger.kind} on {trace.trigger.segment_id}: first seen as {statusName(trace.trigger.status)}, confidence {pct(trace.trigger.confidence)} <Tag p={trace.trigger.provenance ?? 'SIM'} /></div>
          : <div className="dim">No trigger recorded yet</div>}
      </section>

      <section>
        <h4>2. Evidence</h4>
        {trace.evidence?.length
          ? <ul className="tl">{trace.evidence.map((e, i) => <li key={i}>{e.source_type} {e.ref}: strength {pct(e.strength)}{e.stale ? ' ⏸ STALE' : ''}</li>)}</ul>
          : <div className="dim">No evidence recorded</div>}
        {!!trace.reports?.length && <div>{trace.reports.length} citizen report(s) linked <Tag p="REAL" /></div>}
      </section>

      <section>
        <h4>3. Options considered</h4>
        {trace.options?.length ? (
          <table><tbody>
            {trace.options.map(o => (
              <tr key={o.option_id} className={o.option_id === chosen ? 'chosen' : undefined}>
                <td>{o.option_id === chosen ? '★ chosen' : ''}</td>
                <td><b>{o.label ?? o.option_id}</b> <span className={`chip ${o.origin ?? 'rules'}`}>{o.origin ?? 'rules'}</span></td>
                <td>{o.score?.total != null ? `score ${o.score.total}` : 'not scored'}</td>
                <td>{o.eval ? `${o.eval.delay_s}s delay, ${o.eval.queue_veh} queued` : 'not simulated'}</td>
                <td>{(o.blocked_by ?? []).map(r => <span key={r} className="chip blocked">✕ blocked by {r}{ruleName(r) === r ? '' : ` (${ruleName(r)})`}</span>)}</td>
              </tr>
            ))}
          </tbody></table>
        ) : <div className="dim">No plan yet</div>}
        {!!trace.conflicts_resolved?.length && <div className="dim">Conflicts settled: {trace.conflicts_resolved.map(c => `${c.target}: ${c.winner} won (${c.reason})`).join('; ')}</div>}
      </section>

      <section>
        <h4>4. Constraints (safety rules)</h4>
        {trace.guarded?.actions?.length ? (
          <table><tbody>
            {trace.guarded.actions.map(a => (
              <tr key={a.action.action_id}><th>{actionName(a.action.kind)}: {tierName(a.tier)} <small className="code">{a.action.kind}</small></th><td>
                {(a.checks ?? []).map(c => <span key={c.rule_id} className={`chip ${c.passed ? '' : 'blocked'}`} title={c.detail}>{c.passed ? '✓' : '✕'} {ruleName(c.rule_id)} <small className="code">{c.rule_id}</small>{c.margin != null ? ` margin ${c.margin}` : ''}{c.detail ? ` (${c.detail})` : ''}</span>)}
              </td></tr>
            ))}
          </tbody></table>
        ) : <div className="dim">Not checked yet</div>}
      </section>

      <section>
        <h4>5. Why this option {explanation && <span className="chip">{explanation.source === 'llm' ? 'LLM wording' : 'template wording'}</span>}</h4>
        {explanation ? <div>{explanation.text}</div> : <div className="dim">{loadingExplanation ? 'Loading explanation…' : 'No explanation available yet'}</div>}
      </section>

      <section>
        <h4>6. Expected vs measured</h4>
        <table><tbody>
          <tr><th>Expected</th><td>{expected ?? 'no estimate'} <Tag p="SIM" /></td></tr>
          <tr><th>Measured</th><td>{out ? <>{measures(out.after) ?? 'no values'} (before: {measures(out.before) ?? 'n/a'}) verdict: <b>{out.verdict}</b> <Tag p={out.provenance ?? 'SIM'} /></> : <span className="dim">not yet measured</span>}</td></tr>
        </tbody></table>
      </section>

      <section>
        <h4>After-action</h4>
        {trace.responses?.length || trace.results?.length
          ? <ul className="tl">
              {(trace.responses ?? []).map((r, i) => <li key={`r${i}`}>{r.operator_id} {String(r.response).replace('_', ' ')}{r.reason ? `: ${r.reason}` : ''}{r.response_time_s != null ? ` after ${r.response_time_s}s` : ''}</li>)}
              {(trace.results ?? []).map((r, i) => <li key={`x${i}`}>Action {r.action_id}: {r.status}</li>)}
              {!!trace.overrides?.length && <li className="err">{trace.overrides.length} operator override(s)</li>}
            </ul>
          : <div className="dim">Nothing executed yet</div>}
      </section>
    </div>
  )
}
