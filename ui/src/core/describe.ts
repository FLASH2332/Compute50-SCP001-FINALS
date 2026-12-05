import type { Msg, TimelineItem } from '../types'

const oneDecimal = (v: unknown) => (typeof v === 'number' ? Math.round(v * 10) / 10 : v)

const first = (a?: any[]) => (a && a.length ? a[0] : undefined)

/** Plain-words line for a bus message (mirrors api/snapshot.py describe; used for live frames). */
export function describe(m: Msg): string {
  switch (m.type) {
    case 'road.state': return 'Road sensors updated'
    case 'event.incident': {
      const st = m.status === 'SUSPECTED' ? 'Possible' : m.status === 'CONFIRMED' ? 'Confirmed' : m.status === 'CLEARED' ? 'Cleared' : String(m.status)
      return `${st} ${m.kind} on ${m.segment_id} (confidence ${Math.round((m.confidence ?? 0) * 100)}%)`
    }
    case 'intervention.proposal': {
      const kinds = (m.actions ?? []).map((a: any) => a.kind).join(', ')
      return `${m.agent} agent proposes ${kinds || 'no actions'}`
    }
    case 'intervention.plan': return `Coordinator built a plan with ${(m.options ?? []).length} option(s)` + ((m.conflicts_resolved ?? []).length ? ` and settled ${(m.conflicts_resolved ?? []).length} conflict(s)` : '')
    case 'eval.result': return `Option ${m.option_id} simulated: ${oneDecimal(m.delay_s)}s delay, ${m.queue_veh} vehicles queued`
    case 'decision.choice': return `Chose option ${m.chosen_option_id}`
    case 'decision.guarded': {
      const acts = m.actions ?? []
      const need = acts.filter((a: any) => a.tier === 'APPROVE' || a.tier === 'HUMAN_ONLY').length
      const blocked = acts.filter((a: any) => a.tier === 'BLOCKED').length
      return `Safety guard checked ${acts.length} action(s): ${need} need approval${blocked ? `, ${blocked} blocked` : ''}`
    }
    case 'exec.command': return `${m.op === 'revert' ? 'Reverting' : 'Applying'} ${m.action?.kind} (${m.authorised_by})`
    case 'exec.result': return `Action ${m.action_id} ${m.status}${m.detail ? `: ${m.detail}` : ''}`
    case 'outcome.measure': return `Outcome measured: ${m.verdict}`
    case 'operator.response': return `${m.operator_id} ${String(m.response).replace('_', ' ')}${m.reason ? ` (${m.reason})` : ''}`
    case 'obs.report': return 'Citizen report received'
    case 'obs.parsed_report': return `Report read as ${m.claim}${m.suspicious ? ' (flagged suspicious)' : ''}${m.duplicate_of ? ' (duplicate)' : ''}`
    case 'obs.weather': return `Weather: ${m.condition ?? 'update'}`
    case 'obs.emergency': return `Emergency vehicle ${m.vehicle_id ?? ''} en route`
    case 'system.mode': return `Mode set to ${m.mode} by ${m.operator_id}: ${m.reason}`
    case 'system.health': return `${m.module} is ${m.status}${m.detail ? `: ${m.detail}` : ''}`
    default: return m.type
  }
}

export const toTimelineItem = (m: Msg): TimelineItem => ({
  ts_sim: m.ts_sim, ts_wall: m.ts_wall, source: m.source, type: m.type, correlation_id: m.correlation_id, text: describe(m),
})

// The same topics api/snapshot.py leaves out (tests/c/test_timeline.py checks)
export const NOISY = new Set(['net.info', 'road.state', 'safety.conflicts', 'obs.camera', 'obs.weather', 'twin.kpi', 'predict.forecast', 'risk.score', 'system.health'])
export { first }
