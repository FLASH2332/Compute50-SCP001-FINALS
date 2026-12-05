import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { Console } from '../src/App'
import { ApprovalCard } from '../src/components/ApprovalColumn'
import { initialState } from '../src/core/store'
import type { State } from '../src/core/store'
import type { Card } from '../src/types'

const card: Card = { decision_id: 'd', what: 'DIVERSION', status: 'pending', actions: [{ action_id: 'a', kind: 'DIVERSION', tier: 'APPROVE', safe: false }] }
const waiting = (): State => ({ ...initialState(), approvals: [card] })
const render = (page: 'control' | 'incidents' | 'reports' | 'insights' | 'demo', s: State = initialState()) =>
  renderToStaticMarkup(<Console s={s} initialPage={page} />)

describe('separate pages', () => {
  it('offers five named pages and marks the current one', () => {
    const html = render('reports')
    for (const name of ['Control room', 'Incidents', 'Reports', 'Insights', 'Demo tools']) expect(html).toContain(name)
    expect(html).toMatch(/aria-current="page"[^>]*>Reports/)
  })

  it('the control room holds only the map, three figures and what needs you', () => {
    const html = render('control')
    expect(html).toContain('Needs your decision')
    expect(html).toContain('Running now')
    expect(html.match(/class="kpi-label"/g)).toHaveLength(3)
    for (const elsewhere of ['Demo video', 'Live reality', 'Try an unsafe plan', 'Type a citizen']) expect(html).not.toContain(elsewhere)
  })

  it('every other panel has its own page', () => {
    expect(render('incidents')).toContain('What happened')
    expect(render('reports')).toContain('Type a citizen')
    const insights = render('insights')
    expect(insights).toContain('Live reality')
    expect(insights).toContain('Forecast')
    const demo = render('demo')
    expect(demo).toContain('Demo video')
    expect(demo).toContain('Try an unsafe plan')
    expect(demo).toContain('aria-label="Scenario"')
  })

  it('a waiting approval is announced from every page', () => {
    expect(render('insights', waiting())).toContain('1 waiting')
    expect(render('insights')).not.toContain('waiting</')
  })

  it('the effect of an action is read in plain words, without empty values', () => {
    const impact = { delay_s: 95, queue_veh: 6, ev_eta_s: null }
    const html = renderToStaticMarkup(<ApprovalCard card={{ ...card, impact }} offset={0} nowMs={0} />)
    expect(html).toContain('Total delay: 95 seconds')
    expect(html).toContain('Vehicles queued: 6')
    expect(html).not.toContain('null')
    expect(html).not.toContain('ev eta')
  })

  it('an approval card names the action in plain words and keeps the code', () => {
    const html = renderToStaticMarkup(<ApprovalCard card={card} offset={0} nowMs={0} />)
    expect(html).toContain('<h4>Divert traffic</h4>')
    expect(html).toContain('DIVERSION')
    expect(html).toContain('needs your approval')
  })
})
