import { describe, it, expect } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { LearningView } from '../src/learning/LearningTab'
import { EpisodeList } from '../src/learning/SimilarEpisodes'

const data = {
  curve: [{ n: 1, improved_share: 1, provenance: 'SIM' }, { n: 2, improved_share: 0.5, provenance: 'SIM' }, { n: 3, improved_share: 0.67, provenance: 'SIM' }],
  approvals: { by_kind: { VMS: { approved: 2, rejected: 1, timed_out: 0, mean_response_s: 4.5 } }, total: 3 },
  proposals: [{ msg_id: 'p1', summary: 'Auto-approve VMS' }],
}

describe('learning', () => {
  it('curve renders one point per episode and a SIM tag', () => {
    const html = renderToStaticMarkup(<LearningView data={data} />)
    expect(html.match(/<circle/g)).toHaveLength(3)
    expect(html).toContain('SIM')
    expect(html).toContain('VMS')
  })

  it('promote button is disabled with the note', () => {
    const html = renderToStaticMarkup(<LearningView data={data} />)
    expect(html).toMatch(/<button[^>]*disabled[^>]*>Promote\?/)
    expect(html).toContain('promotion needs B&#x27;s authority ladder (B11)')
  })

  it('confounded episodes are labelled in text', () => {
    const html = renderToStaticMarkup(<EpisodeList episodes={[
      { incident_id: 'a', kind: 'crash', verdict: 'improved', confounded: false, hour: 8 },
      { incident_id: 'b', kind: 'crash', verdict: 'improved', confounded: true, hour: 9 }]} />)
    expect(html.match(/confounded/g)).toHaveLength(1)
  })
})
