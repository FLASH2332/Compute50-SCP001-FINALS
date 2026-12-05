import { describe, expect, it } from 'vitest'
import { initialState, reducer } from '../src/core/store'
import type { State } from '../src/core/store'
import type { Frame, Net } from '../src/types'

const net = { segments: {}, junctions: {} } as unknown as Net

const busy = (): State => ({
  ...initialState(), conn: 'open', net, ts_sim: 54000, selectedCid: 'old',
  guarded: { d: { type: 'decision.guarded' } }, parsed: [{ type: 'obs.parsed_report' }],
  standing: [{ id: 's', decision_id: 'd', scope: {}, expires_ts_wall: 9 }],
})

const snapshot = (reset?: boolean) => ({ kind: 'snapshot', reset, server_ts_wall: 1, data: { ts_sim: 0, incidents: {} } }) as Frame

describe('demo reset', () => {
  it('a reset snapshot drops everything from the previous run but keeps the map', () => {
    const before = busy()
    const s = reducer(before, { type: 'frame', frame: snapshot(true), nowMs: 0 })
    expect(s.guarded).toEqual({})
    expect(s.parsed).toEqual([])
    expect(s.standing).toEqual([])
    expect(s.selectedCid).toBeUndefined()
    expect(s.ts_sim).toBe(0)
    expect(s.net).toBe(net)
    expect(s.conn).toBe('open')
    expect(s.run).toBe(before.run + 1)
  })

  it('an ordinary reconnect snapshot keeps what the server does not resend', () => {
    const s = reducer(busy(), { type: 'frame', frame: snapshot(), nowMs: 0 })
    expect(Object.keys(s.guarded)).toEqual(['d'])
    expect(s.parsed).toHaveLength(1)
    expect(s.run).toBe(0)
  })
})
