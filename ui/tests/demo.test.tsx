import { describe, it, expect, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { StepList } from '../src/demo/DemoPanel'
import { demoApi, type Step } from '../src/demo/demoApi'

const steps: Step[] = [
  { id: 'crash', title: 'Crash', scenario: 'S02', speaker: 'A', note: 'Approve it.', enabled: true },
  { id: 'calm', title: 'Calm corridor', scenario: 'S01', speaker: 'A', note: 'Needs world.', enabled: false, reason: 'no fixture for S01' },
]

describe('demo panel', () => {
  it('disabled step shows its reason and is disabled', () => {
    const html = renderToStaticMarkup(<StepList steps={steps} onStep={() => {}} />)
    expect(html).toContain('Unavailable: no fixture for S01')
    expect(html).toMatch(/<button disabled=""[^>]*>Calm corridor/)
    expect(html).not.toMatch(/<button disabled=""[^>]*>Crash/)
  })

  it('clicking a step posts to /api/demo/step/<id>', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    const onStep = vi.fn((id: string) => demoApi.step(id))
    const list = StepList({ steps, onStep }) // plain function component: walk its elements to the button
    const li = (list.props.children as any[])[0]
    li.props.children[0].props.onClick()
    expect(onStep).toHaveBeenCalledWith('crash')
    expect(fetchMock).toHaveBeenCalledWith('/api/demo/step/crash', expect.objectContaining({ method: 'POST' }))
    vi.unstubAllGlobals()
  })
})
