import type { Api, Result } from './api'
import type { Card, Frame, Msg, Net } from '../types'
import { dispatch } from './store'
import { cardFromGuarded } from './cards'
import { buildTrace } from './trace'

// Lazy so the live build never pulls fixtures into the main bundle.
const fixtures = import.meta.glob('../../../fixtures/*.jsonl', { query: '?raw', import: 'default' }) as Record<string, () => Promise<string>>

export const parseJsonl = (text: string): Msg[] => text.split('\n').filter(l => l.trim()).map(l => JSON.parse(l))

const plansFile = import.meta.glob('../../../fixtures/mock/coordinator_plans.jsonl', { query: '?raw', import: 'default' }) as Record<string, () => Promise<string>>

/** Puts each Coordinator plan right after the last proposal of its incident (fixtures hold no plans). */
export function withPlans(msgs: Msg[], plans: Msg[]): Msg[] {
  const out = [...msgs]
  for (const p of plans) {
    const last = out.map(m => m.type === 'intervention.proposal' && m.correlation_id === p.correlation_id).lastIndexOf(true)
    if (last >= 0) out.splice(last + 1, 0, p)
  }
  return out
}

export async function loadFixture(name: string): Promise<Msg[]> {
  const key = Object.keys(fixtures).find(k => k.endsWith(`/${name}.jsonl`))
  if (!key) throw new Error(`no fixture ${name}`)
  const plans = await Promise.all(Object.values(plansFile).map(f => f())).then(t => t.flatMap(parseJsonl))
  return withPlans(parseJsonl(await fixtures[key]()), plans)
}
export const loadMockNet = async (): Promise<Net> => (await import('../../../fixtures/net_small.json')).default as unknown as Net

/** Synthetic frames for a fixture: each message with its sim-time gap to the previous one. */
export function framesFor(msgs: Msg[], nowSec: number): { frame: Frame; gapSim: number }[] {
  return msgs.map((m, i) => ({ frame: { kind: 'msg', server_ts_wall: nowSec, topic: m.type, data: m } as Frame, gapSim: i ? (m.ts_sim ?? 0) - (msgs[i - 1].ts_sim ?? 0) : 0 }))
}

export interface MockHandle { stop(): void; api: Api; done: Promise<void> }

/** Replays the fixture through the real reducer; builds approval cards with a minimal shim. */
export function startMock(name: string, msgs: Msg[], net: Net, opts: { paceMs?: (gapSim: number) => number; now?: () => number } = {}): MockHandle {
  const now = opts.now ?? (() => Date.now())
  const pace = opts.paceMs ?? (g => Math.min(1200, Math.max(120, g * 100)))
  const seen: Msg[] = []
  let cards: Card[] = []
  let stopped = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const wall = () => now() / 1000
  const send = (f: Frame) => dispatch({ type: 'frame', frame: f, nowMs: now() })
  const sendMsg = (m: Msg) => { seen.push(m); send({ kind: 'msg', server_ts_wall: wall(), topic: m.type, data: m }) }
  const sendCards = () => send({ kind: 'approvals', server_ts_wall: wall(), data: cards.map(c => ({ ...c })) })
  const synth = (type: string, body: Record<string, any>): Msg => ({
    msg_id: `mock-${type}-${seen.length}-${Math.round(now())}`, type, source: 'mock', ts_wall: wall(), ts_sim: undefined, provenance: 'SYNTHETIC', ...body,
  })

  dispatch({ type: 'reset' })
  dispatch({ type: 'net', net })
  send({ kind: 'snapshot', server_ts_wall: wall(), data: { server_ts_wall: wall(), mode: 'auto', net_loaded: true, timeline: [], approvals: [] } })

  const shim = (m: Msg) => {
    if (m.type !== 'decision.guarded') return
    const inc = [...seen].reverse().find(x => x.type === 'event.incident' && x.incident_id === m.incident_id)
    const ev = [...seen].reverse().find(x => x.type === 'eval.result' && x.option_id === m.option_id)
    const c = cardFromGuarded(m, { incident: inc, evalr: ev, nowWall: wall() })
    if (!c) return
    cards = cards.map(o => (o.incident_id === c.incident_id && o.status === 'pending' ? { ...o, status: 'superseded' as const } : o)).filter(o => o.status === 'pending')
    cards.push(c)
    sendCards()
  }

  const result: Promise<void> = new Promise(resolve => {
    const step = (i: number) => {
      if (stopped || i >= msgs.length) return resolve()
      const m = msgs[i]
      sendMsg(m)
      shim(m)
      const gap = i + 1 < msgs.length ? (msgs[i + 1].ts_sim ?? 0) - (m.ts_sim ?? 0) : 0
      timer = setTimeout(() => step(i + 1), pace(gap))
    }
    step(0)
  })

  const respond = async (b: Record<string, any>): Promise<Result> => {
    if (!b.operator_id) return { status: 400, body: { detail: 'operator_id required' } }
    const r = b.response
    if (r === 'reject' && !String(b.reason ?? '').trim()) return { status: 400, body: { detail: 'reason required' } }
    const known = seen.some(m => m.type === 'decision.guarded' && m.decision_id === b.decision_id)
    if (!known) return { status: 404, body: { detail: 'unknown decision' } }
    const card = cards.find(c => c.decision_id === b.decision_id)
    if (r === 'approve' || r === 'reject' || r === 'approve_safe') {
      if (!card) return { status: 404, body: { detail: 'unknown card' } }
      if (card.status !== 'pending') return { status: 409, body: { status: 'already_handled', by: card.handled_by, at_ts_wall: wall() } }
      card.status = r === 'reject' ? 'rejected' : 'approved'
      card.handled_by = b.operator_id
      sendCards()
    }
    sendMsg(synth('operator.response', { decision_id: b.decision_id, action_ids: b.action_ids ?? [], response: r, operator_id: b.operator_id, reason: b.reason ?? null, scope: b.scope ?? null, duration_s: b.duration_s ?? null, correlation_id: card?.correlation_id ?? null }))
    if ((r === 'approve' || r === 'approve_safe') && card) {
      const ids = r === 'approve_safe' ? card.actions!.filter(a => a.safe).map(a => a.action_id) : card.actions!.map(a => a.action_id)
      ids.forEach(id => sendMsg(synth('exec.result', { action_id: id, decision_id: card.decision_id, status: 'applied', detail: 'mock', correlation_id: card.correlation_id })))
    }
    if (r === 'revert') (b.action_ids ?? []).forEach((id: string) => sendMsg(synth('exec.result', { action_id: id, decision_id: b.decision_id, status: 'reverted', detail: 'mock', correlation_id: card?.correlation_id })))
    return { status: 200, body: { status: 'accepted' } }
  }

  const api: Api = {
    net: async () => net,
    trace: async cid => buildTrace(seen, cid),
    explanation: async cid => {
      const t = buildTrace(seen, cid)
      return t?.choice ? { text: `Mock explanation: option ${t.choice.chosen_option_id} scored highest on the recorded evidence.`, source: 'template' } : null
    },
    respond,
    report: async () => ({ status: 200, body: { report_id: `mock-${Math.round(now())}` } }),
    mode: async (mode, operator_id, reason) => { sendMsg(synth('system.mode', { mode, operator_id, reason })); return { status: 200, body: {} } },
    adversarial: async () => ({ status: 501, body: { detail: 'not available in mock mode' } }),
    scenario: async n => { location.search = `?mock=${n}`; return { status: 200, body: {} } },
    approvals: async () => cards,
  }
  return { stop: () => { stopped = true; clearTimeout(timer) }, api, done: result }
}
