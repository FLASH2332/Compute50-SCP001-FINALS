import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { ApprovalCard } from '../src/components/ApprovalColumn'
import type { Card } from '../src/types'

describe('approval card impact', () => {
  it('rounds long floats to one decimal and keeps each comparison on its own line', () => {
    const card: Card = {
      decision_id: 'd', status: 'pending',
      impact: { with_action: { delay_s: 49085.43737878928, queue_veh: 19 }, vs_do_nothing: { delay_s: -189.8977460808892 } },
    }
    const html = renderToStaticMarkup(<ApprovalCard card={card} offset={0} nowMs={0} />)
    expect(html).toContain('delay s 49085.4, queue veh 19')
    expect(html).toContain('delay s -189.9')
    expect(html).not.toContain('49085.43')
    expect(html.match(/class="impact-line"/g)).toHaveLength(2)
  })
})
