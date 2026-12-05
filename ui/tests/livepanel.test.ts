import { describe, expect, it } from 'vitest'
import source from '../src/components/LivePanel.tsx?raw'

// The tests have no DOM, so effects cannot run here: this guards the cause of the request loop.
describe('live speed panel', () => {
  it('its default clock is one stable function, so loading does not repeat on every render', () => {
    expect(source).not.toMatch(/now\s*=\s*\(\)\s*=>/)
    expect(source).toMatch(/now\s*=\s*wallClock/)
  })
})
