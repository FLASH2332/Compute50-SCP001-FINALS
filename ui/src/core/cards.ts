import type { Card, Msg } from '../types'

/** Urgency desc, then oldest first (age). */
export const sortCards = (cards: Card[]) =>
  [...cards].sort((a, b) => (b.urgency ?? 0) - (a.urgency ?? 0) || (a.created_ts_wall ?? 0) - (b.created_ts_wall ?? 0))

export const pending = (cards: Card[]) => cards.filter(c => c.status === undefined || c.status === 'pending')

/**
 * One response per click-through: ignores calls while one is in flight or after it was accepted/409.
 * A failed attempt (400, network) unlocks so the operator can retry. Buttons also disable; this is the backstop.
 */
export function createSubmitter<A extends any[]>(send: (...a: A) => Promise<{ status: number; body?: any }>) {
  let locked = false
  return async (...a: A) => {
    if (locked) return null
    locked = true
    try {
      const r = await send(...a)
      if (r.status !== 200 && r.status !== 409) locked = false
      return r
    } catch (e) {
      locked = false
      throw e
    }
  }
}

export const reasonOk = (r: string | undefined | null) => !!r && r.trim().length > 0

export function actionTarget(a: { params?: Record<string, any> }): string | undefined {
  const p = a.params ?? {}
  return p.segment ?? p.from_segment ?? p.segments?.[0] ?? p.junction_id ?? p.junction_ids?.[0] ?? p.sign_id ?? p.location
}

/** Minimal mock-mode shim: one card per decision.guarded (real semantics live on the server). */
export function cardFromGuarded(g: Msg, ctx: { incident?: Msg; evalr?: Msg; nowWall: number }): Card | null {
  const acts = (g.actions ?? []) as any[]
  const need = acts.filter(a => a.tier === 'APPROVE' || a.tier === 'HUMAN_ONLY')
  if (!need.length) return null
  const safe = new Set<string>(g.fallback_action_ids ?? [])
  const checks = acts.flatMap(a => a.checks ?? [])
  const e = ctx.evalr
  const conf = g.confidence ?? 0
  const safeActs = acts.filter(a => safe.has(a.action.action_id))
  return {
    decision_id: g.decision_id, correlation_id: g.correlation_id, incident_id: g.incident_id, plan_id: g.plan_id, option_id: g.option_id,
    actions: need.map(a => ({ action_id: a.action.action_id, kind: a.action.kind, params: a.action.params, tier: a.tier, checks: a.checks, safe: safe.has(a.action.action_id) })),
    what: need.map(a => a.action.kind).join(' + '),
    where: need.map(a => actionTarget(a.action)).filter(Boolean).join(', '),
    why: ctx.incident ? `${ctx.incident.kind} ${String(ctx.incident.status).toLowerCase()} on ${ctx.incident.segment_id}` : 'operator approval required',
    impact: e ? { with_action: { delay_s: e.delay_s, queue_veh: e.queue_veh } } : null,
    rules_passed: checks.filter((c: any) => c.passed).length,
    confidence: conf, urgency: g.urgency ?? 0, created_ts_wall: ctx.nowWall, deadline_ts_wall: ctx.nowWall + (g.timeout_s ?? 120),
    on_timeout: conf >= 0.6 && safeActs.length ? `runs safe part: ${safeActs.map(a => a.action.kind).join(', ')}` : 'nothing runs, escalated',
    status: 'pending', handled_by: null, attempts: [],
  }
}
