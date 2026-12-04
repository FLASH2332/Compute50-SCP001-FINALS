import type { Msg, Trace, TraceOption } from '../types'
import { toTimelineItem, NOISY } from './describe'

const last = <T,>(a: T[]) => (a.length ? a[a.length - 1] : null)

/** Mock-mode only: assembles the spec 4.4 Trace shape from raw messages. The real one is built server-side. */
export function buildTrace(all: Msg[], cid: string): Trace | null {
  const ms = all.filter(m => m.correlation_id === cid)
  if (!ms.length) return null
  const of = (t: string) => ms.filter(m => m.type === t)
  const incidents = of('event.incident')
  const plan = last(of('intervention.plan'))
  const choice = last(of('decision.choice'))
  const guarded = last(of('decision.guarded'))
  const evals = of('eval.result')
  const options: TraceOption[] = (plan?.options ?? []).map((o: any) => {
    const sc = choice?.scores?.[o.option_id]
    const ev = evals.filter(e => e.option_id === o.option_id).pop() ?? null
    return {
      option_id: o.option_id, label: o.label, origin: o.origin, actions: o.actions,
      eval: ev, score: sc ? { total: sc.total, breakdown: sc.breakdown } : null, blocked_by: sc?.blocked_by ?? [],
    }
  })
  const incident = last(incidents)
  const responses = of('operator.response')
  return {
    correlation_id: cid,
    incident,
    trigger: incidents[0] ?? null,
    evidence: incident?.evidence ?? [],
    reports: of('obs.parsed_report'),
    forecast: last(all.filter(m => m.type === 'predict.forecast' && m.segment_id === incident?.segment_id)),
    plan,
    options,
    conflicts_resolved: plan?.conflicts_resolved ?? [],
    choice,
    guarded: guarded && {
      decision_id: guarded.decision_id, confidence: guarded.confidence, timeout_s: guarded.timeout_s,
      actions: guarded.actions,
    },
    responses,
    commands: of('exec.command'),
    results: of('exec.result'),
    outcome: last(of('outcome.measure')),
    overrides: responses.filter(r => r.response === 'reject' || r.response === 'revert'),
    timeline: ms.filter(m => !NOISY.has(m.type)).map(toTimelineItem),
  }
}
