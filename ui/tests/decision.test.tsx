import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { DecisionCard } from '../src/components/DecisionCard'
import { forecastPoints } from '../src/components/ForecastChart'
import { buildTrace } from '../src/core/trace'
import { loadFixture } from '../src/core/mock'

describe('decision card', () => {
  it('missing outcome shows not yet measured', async () => {
    const msgs = (await loadFixture('S02')).filter(m => m.type !== 'outcome.measure')
    const html = renderToStaticMarkup(<DecisionCard trace={buildTrace(msgs, 'inc-S02-1')} />)
    expect(html).toContain('not yet measured')
    const full = renderToStaticMarkup(<DecisionCard trace={buildTrace(await loadFixture('S02'), 'inc-S02-1')} />)
    expect(full).not.toContain('not yet measured')
    expect(full).toContain('improved')
  })

  it('blocked option shows rule id', async () => {
    const msgs = await loadFixture('S07')
    const t = buildTrace(msgs, msgs.find(m => m.correlation_id)!.correlation_id!)
    const blocked = t!.options!.find(o => o.blocked_by?.length)
    expect(blocked).toBeTruthy()
    const html = renderToStaticMarkup(<DecisionCard trace={t} />)
    expect(html).toContain(`blocked by ${blocked!.blocked_by![0]}`)
    expect(html).toContain('R08')
  })

  it('sections appear in spec order with origin badge', async () => {
    const msgs = await loadFixture('S02')
    const html = renderToStaticMarkup(<DecisionCard trace={buildTrace(msgs, 'inc-S02-1')} explanation={{ text: 'because', source: 'template' }} />)
    const order = ['1. Trigger', '2. Evidence', '3. Options', '4. Constraints', '5. Why', '6. Expected'].map(h => html.indexOf(h))
    expect(order.every(i => i >= 0)).toBe(true)
    expect([...order].sort((a, b) => a - b)).toEqual(order)
    expect(html).toContain('template wording')
    expect(html).toContain('chip rules')
  })

  it('forecast points sorted by horizon in km/h', () => {
    const pts = forecastPoints({ '600': { type: 'predict.forecast', horizon_s: 600, speed: 10, low: 5, high: 12 }, '300': { type: 'predict.forecast', horizon_s: 300, speed: 5 } })
    expect(pts.map(p => p.min)).toEqual([5, 10])
    expect(pts[1].speed).toBeCloseTo(36)
  })
})
