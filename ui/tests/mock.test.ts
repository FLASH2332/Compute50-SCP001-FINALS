import { describe, expect, it } from 'vitest'
import { withPlans } from '../src/core/mock'

describe('mock mode plans', () => {
  it('inserts the coordinator plan right after the last proposal of its incident', () => {
    const msgs = [
      { type: 'intervention.proposal', correlation_id: 'inc-1' },
      { type: 'intervention.proposal', correlation_id: 'inc-1' },
      { type: 'eval.result', correlation_id: 'inc-1' },
    ] as any[]
    const plan = { type: 'intervention.plan', correlation_id: 'inc-1' } as any
    const other = { type: 'intervention.plan', correlation_id: 'inc-2' } as any
    expect(withPlans(msgs, [plan, other]).map(m => m.type)).toEqual(
      ['intervention.proposal', 'intervention.proposal', 'intervention.plan', 'eval.result'])
  })
})
