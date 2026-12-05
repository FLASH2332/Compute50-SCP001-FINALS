import { describe, expect, it } from 'vitest'
import { describe as plain } from '../src/core/describe'
import { initialState, reducer } from '../src/core/store'
import type { Frame, Msg } from '../src/types'

const msg = (m: Msg): Frame => ({ kind: 'msg', server_ts_wall: 1, topic: m.type, data: m })

describe('timeline', () => {
  it('keeps periodic world readings out of the rows but still records them', () => {
    let s = initialState()
    for (const type of ['twin.kpi', 'safety.conflicts', 'net.info', 'exec.result'])
      s = reducer(s, { type: 'frame', frame: msg({ type, ts_sim: 5, action_id: 'a', status: 'applied' }), nowMs: 0 })
    expect(s.timeline.map(t => t.type)).toEqual(['exec.result'])
    expect(s.latest['twin.kpi']).toBeTruthy()
    expect(s.latest['safety.conflicts']).toBeTruthy()
  })

  it('shows a simulated delay to at most one decimal', () => {
    const line = (delay_s: number) => plain({ type: 'eval.result', option_id: 'o', delay_s, queue_veh: 19 })
    expect(line(49085.43743878928)).toBe('Option o simulated: 49085.4s delay, 19 vehicles queued')
    expect(line(95)).toBe('Option o simulated: 95s delay, 19 vehicles queued')
  })
})
