import { useSyncExternalStore } from 'react'
import type { ActiveAction, Card, Frame, Msg, Net, Snapshot, Standing, TimelineItem } from '../types'
import { NOISY, toTimelineItem } from './describe'
import { serverOffset } from './time'
import { sortCards } from './cards'

export interface State {
  conn: 'connecting' | 'open' | 'down'
  offset: number
  ts_sim?: number
  mode: 'auto' | 'manual'
  health: Record<string, Msg>
  latest: Record<string, Msg>
  perSegment: Record<string, Record<string, Msg>> // type -> segment_id -> msg
  forecast: Record<string, Record<string, Msg>> // segment_id -> horizon_s -> msg
  incidents: Record<string, Msg>
  approvals: Card[]
  active: ActiveAction[]
  timeline: TimelineItem[]
  guarded: Record<string, Msg> // decision_id -> decision.guarded (for blocked markers)
  parsed: Msg[]
  standing: Standing[]
  conflicts: number[] // ts_sim of each resolved conflict
  net: Net | null
  selectedCid?: string
  run: number // counts demo resets, so panels can drop their own state
}

export const initialState = (): State => ({
  conn: 'connecting', offset: 0, mode: 'auto', health: {}, latest: {}, perSegment: {}, forecast: {}, incidents: {},
  approvals: [], active: [], timeline: [], guarded: {}, parsed: [], standing: [], conflicts: [], net: null, run: 0,
})

export type Action =
  | { type: 'frame'; frame: Frame; nowMs: number }
  | { type: 'conn'; status: State['conn'] }
  | { type: 'net'; net: Net }
  | { type: 'select'; cid?: string }
  | { type: 'reset' }

const cap = <T,>(a: T[], n: number) => (a.length > n ? a.slice(a.length - n) : a)

function applySnapshot(s: State, d: Snapshot): State {
  const perSegment = d.per_segment ?? {}
  const forecast: State['forecast'] = {}
  for (const [seg, m] of Object.entries(perSegment['predict.forecast'] ?? {})) forecast[seg] = { [String(m.horizon_s)]: m }
  const latest = d.latest ?? {}
  const conflicts = (latest['safety.conflicts']?.conflicts ?? []).map(() => latest['safety.conflicts']?.ts_sim ?? d.ts_sim ?? 0)
  return {
    ...s, conn: 'open', ts_sim: d.ts_sim ?? s.ts_sim, mode: d.mode ?? 'auto', health: d.health ?? {}, latest, perSegment, forecast,
    incidents: d.incidents ?? {}, approvals: sortCards(d.approvals ?? []), active: d.active_actions ?? [],
    timeline: cap(d.timeline ?? [], 200), conflicts,
  }
}

export function applyMsg(s: State, m: Msg): State {
  const n: State = { ...s }
  if (m.ts_sim != null && (n.ts_sim == null || m.ts_sim > n.ts_sim)) n.ts_sim = m.ts_sim
  n.latest = { ...s.latest, [m.type]: m }
  switch (m.type) {
    case 'system.health': n.health = { ...s.health, [m.module]: m }; break
    case 'system.mode': n.mode = m.mode; break
    case 'event.incident': n.incidents = { ...s.incidents, [m.incident_id]: m }; break
    case 'predict.forecast':
    case 'risk.score':
      n.perSegment = { ...s.perSegment, [m.type]: { ...s.perSegment[m.type], [m.segment_id]: m } }
      if (m.type === 'predict.forecast') n.forecast = { ...s.forecast, [m.segment_id]: { ...s.forecast[m.segment_id], [String(m.horizon_s)]: m } }
      break
    case 'decision.guarded': n.guarded = { ...s.guarded, [m.decision_id]: m }; break
    case 'intervention.plan': {
      const k = (m.conflicts_resolved ?? []).length
      if (k) n.conflicts = [...s.conflicts, ...Array(k).fill(m.ts_sim ?? 0)]
      break
    }
    case 'exec.result': {
      const id = m.action_id
      if (m.status === 'applied') {
        const g = s.guarded[m.decision_id]
        const kind = g?.actions?.find((a: any) => a.action?.action_id === id)?.action?.kind ?? m.kind ?? 'ACTION'
        n.active = [...s.active.filter(a => a.action_id !== id), { action_id: id, kind, decision_id: m.decision_id, incident_id: m.correlation_id, since_ts_sim: m.ts_sim }]
      } else if (m.status === 'reverted' || m.status === 'expired') n.active = s.active.filter(a => a.action_id !== id)
      break
    }
    case 'obs.parsed_report': n.parsed = cap([...s.parsed.filter(p => p.msg_id !== m.msg_id), m], 100); break
    case 'operator.response':
      if (m.response === 'standing_grant') {
        const id = m.msg_id ?? `${m.decision_id}-${m.ts_wall}`
        n.standing = [...s.standing.filter(x => x.id !== id), { id, decision_id: m.decision_id, scope: m.scope ?? {}, expires_ts_wall: (m.ts_wall ?? 0) + (m.duration_s ?? 0), operator_id: m.operator_id }]
      } else if (m.response === 'standing_revoke') n.standing = s.standing.filter(x => x.decision_id !== m.decision_id)
      break
  }
  if (!NOISY.has(m.type)) n.timeline = cap([...s.timeline, toTimelineItem(m)], 200)
  return n
}

export function reducer(s: State, a: Action): State {
  switch (a.type) {
    case 'conn': return { ...s, conn: a.status }
    case 'net': return { ...s, net: a.net }
    case 'select': return { ...s, selectedCid: a.cid }
    case 'reset': return { ...initialState(), net: s.net, selectedCid: undefined }
    case 'frame': {
      const f = a.frame
      const withOffset = { ...s, offset: serverOffset(f.server_ts_wall, a.nowMs) }
      if (f.kind === 'snapshot') {
        // after a demo reset, start empty: the snapshot does not cover blocked markers, reports or standing approvals
        const base = f.reset ? { ...initialState(), net: s.net, offset: withOffset.offset, run: s.run + 1 } : withOffset
        return applySnapshot(base, f.data)
      }
      if (f.kind === 'approvals') return { ...withOffset, approvals: sortCards(f.data) }
      return applyMsg(withOffset, { ...f.data, type: f.data.type ?? f.topic })
    }
  }
}

// --- tiny external store (no state library needed) ---
let state = initialState()
const subs = new Set<() => void>()
export const getState = () => state
export function dispatch(a: Action) { state = reducer(state, a); subs.forEach(f => f()) }
export const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f) } }
export const useStore = () => useSyncExternalStore(subscribe, getState)
export const resetStore = () => { state = initialState(); subs.forEach(f => f()) }
