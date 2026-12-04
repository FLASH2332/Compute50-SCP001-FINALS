import { describe, it, expect, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { createSubmitter, reasonOk, sortCards } from '../src/core/cards'
import { ApprovalCard } from '../src/components/ApprovalColumn'
import type { Card } from '../src/types'

describe('approvals', () => {
  it('cards sorted urgency then age', () => {
    const c = (id: string, urgency: number, created_ts_wall: number): Card => ({ decision_id: id, urgency, created_ts_wall })
    const out = sortCards([c('old-low', 0.2, 1), c('new-high', 0.9, 50), c('old-high', 0.9, 10), c('mid', 0.5, 5)])
    expect(out.map(x => x.decision_id)).toEqual(['old-high', 'new-high', 'mid', 'old-low'])
  })

  it('double click sends once', async () => {
    const send = vi.fn(async (_r: string) => ({ status: 200, body: {} }))
    const go = createSubmitter(send)
    await Promise.all([go('approve'), go('approve')])
    await go('approve')
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('409 stays locked, a 400 unlocks for retry', async () => {
    const send = vi.fn<(...a: any[]) => Promise<any>>().mockResolvedValueOnce({ status: 400 }).mockResolvedValueOnce({ status: 409, body: { by: 'x' } })
    const go = createSubmitter(send)
    await go(); await go(); await go()
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('reject without reason blocked', () => {
    expect(reasonOk('')).toBe(false)
    expect(reasonOk('   ')).toBe(false)
    expect(reasonOk(undefined)).toBe(false)
    expect(reasonOk('school zone')).toBe(true)
  })

  it('card shows countdown from the server clock, on-timeout text and key hints', () => {
    const card: Card = { decision_id: 'd', what: 'DIVERSION', where: 'seg-1', why: 'crash', deadline_ts_wall: 90, on_timeout: 'runs safe part: VMS', confidence: 0.82, urgency: 0.8, rules_passed: 3, status: 'pending', actions: [{ action_id: 'a', kind: 'DIVERSION', tier: 'APPROVE', safe: false }] }
    // server is 5000 s behind the local clock; server now = 30, so 60 s remain
    const html = renderToStaticMarkup(<ApprovalCard card={card} offset={-5000} nowMs={5_030_000} />)
    expect(html).toContain('1:00')
    expect(html).toContain('runs safe part: VMS')
    expect(html).toContain('82%')
    expect(html).toContain('3 checks passed')
    expect(html).toMatch(/Approve safe part.*disabled|disabled.*Approve safe part/s)
  })
})
