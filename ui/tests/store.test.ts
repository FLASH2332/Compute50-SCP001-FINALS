import { describe, it, expect } from 'vitest'
import { initialState, reducer } from '../src/core/store'
import { countdown, isStale, serverOffset, serverNow } from '../src/core/time'
import { framesFor, loadFixture, loadMockNet, startMock } from '../src/core/mock'
import type { Frame, Msg } from '../src/types'

const snap = (extra = {}): Frame => ({ kind: 'snapshot', server_ts_wall: 1000, data: { ts_sim: 100, mode: 'manual', incidents: { a: { type: 'event.incident', incident_id: 'a', status: 'SUSPECTED' } }, ...extra } })
const msg = (m: Msg, t = 1001): Frame => ({ kind: 'msg', server_ts_wall: t, topic: m.type, data: m })

describe('store', () => {
  it('reducer applies snapshot then msg frames', () => {
    let s = reducer(initialState(), { type: 'frame', frame: snap(), nowMs: 0 })
    expect(s.conn).toBe('open')
    expect(s.mode).toBe('manual')
    s = reducer(s, { type: 'frame', frame: msg({ type: 'event.incident', incident_id: 'a', status: 'CONFIRMED', kind: 'crash', segment_id: 's1', ts_sim: 130 }), nowMs: 0 })
    s = reducer(s, { type: 'frame', frame: msg({ type: 'road.state', ts_sim: 131, segments: {} }), nowMs: 0 })
    expect(s.incidents.a.status).toBe('CONFIRMED')
    expect(s.ts_sim).toBe(131)
    expect(s.timeline.map(t => t.type)).toEqual(['event.incident']) // road.state is noise
  })

  it('server time offset from server_ts_wall', () => {
    const off = serverOffset(1000, 5_000_000) // local clock is far ahead of the server
    expect(off).toBeCloseTo(1000 - 5000)
    expect(serverNow(off, 5_002_000)).toBeCloseTo(1002)
    expect(countdown(1060, off, 5_002_000)).toBeCloseTo(58)
    expect(countdown(1060, off, 5_100_000)).toBe(0)
    const s = reducer(initialState(), { type: 'frame', frame: snap(), nowMs: 5_000_000 })
    expect(s.offset).toBeCloseTo(-4000)
  })

  it('stale after 15 sim s', () => {
    expect(isStale(100, 115)).toBe(false)
    expect(isStale(100, 115.5)).toBe(true)
    expect(isStale(undefined, 200)).toBe(false)
  })

  it('reconnect sets banner then clears on snapshot', () => {
    let s = reducer(initialState(), { type: 'frame', frame: snap(), nowMs: 0 })
    s = reducer(s, { type: 'conn', status: 'down' })
    expect(s.conn).toBe('down')
    s = reducer(s, { type: 'frame', frame: snap(), nowMs: 0 })
    expect(s.conn).toBe('open')
  })

  it('exec.result applied/reverted updates active actions', () => {
    let s = reducer(initialState(), { type: 'frame', frame: msg({ type: 'decision.guarded', decision_id: 'd', actions: [{ action: { action_id: 'x', kind: 'VMS_TEMPLATE' }, tier: 'AUTO' }] }), nowMs: 0 })
    s = reducer(s, { type: 'frame', frame: msg({ type: 'exec.result', action_id: 'x', decision_id: 'd', status: 'applied', ts_sim: 5 }), nowMs: 0 })
    expect(s.active).toHaveLength(1)
    expect(s.active[0].kind).toBe('VMS_TEMPLATE')
    s = reducer(s, { type: 'frame', frame: msg({ type: 'exec.result', action_id: 'x', decision_id: 'd', status: 'reverted' }), nowMs: 0 })
    expect(s.active).toHaveLength(0)
  })
})

describe('mock mode', () => {
  it('mock mode loads S02 frames', async () => {
    const msgs = await loadFixture('S02')
    const frames = framesFor(msgs, 1)
    expect(frames).toHaveLength(msgs.length)
    expect(frames.some(f => f.frame.kind === 'msg' && f.frame.topic === 'decision.guarded')).toBe(true)
    const net = await loadMockNet()
    expect(Object.keys(net.junctions)).toHaveLength(7)
  })

  it('shim builds one card per decision.guarded and a second respond gets 409', async () => {
    const msgs = (await loadFixture('S02')).filter(m => m.type !== 'road.state')
    const net = await loadMockNet()
    const h = startMock('S02', msgs, net, { paceMs: () => 0 })
    await h.done
    const cards = await h.api.approvals()
    expect(cards).toHaveLength(1)
    expect(cards[0].actions![0].kind).toBe('DIVERSION')
    const a = await h.api.respond({ decision_id: 'dec-S02-1', response: 'approve', operator_id: 'o1', action_ids: ['act-S02-divert'] })
    const b = await h.api.respond({ decision_id: 'dec-S02-1', response: 'approve', operator_id: 'o2', action_ids: ['act-S02-divert'] })
    expect(a.status).toBe(200)
    expect(b.status).toBe(409)
    expect(b.body.by).toBe('o1')
    h.stop()
  })
})
