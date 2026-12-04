import { describe, it, expect } from 'vitest'
import { filterSegments, LOS, losFromSpeed, losInfo, locate } from '../src/core/net'
import { loadMockNet } from '../src/core/mock'

describe('map helpers', () => {
  it('los colour + label mapping', () => {
    for (const k of 'ABCDEF') expect(LOS[k].label).toContain(k) // text label for every colour
    expect(losInfo('F').color).not.toEqual(losInfo('A').color)
    expect(losInfo(undefined).label).toBe('no data')
    expect(losFromSpeed(1, 13.9)).toBe('F')
    expect(losFromSpeed(13, 13.9)).toBe('A')
  })

  it('segment filter keeps road.state segments', async () => {
    const net = await loadMockNet()
    const all = Object.keys(net.segments)
    // a far-away segment present in road.state must survive even though it is nowhere near a junction
    net.segments['far'] = { shape: [[78.5, 13.5], [78.51, 13.5]] }
    const kept = filterSegments(net, ['far', 'not-in-net'])
    expect(kept).toContain('far')
    expect(kept).not.toContain('not-in-net')
    expect(kept.length).toBeGreaterThan(0)
    expect(kept.length).toBeLessThanOrEqual(all.length + 1)
    expect(locate(net, 'far')).toEqual([78.51, 13.5])
  })

  it('segment filter drops far-off segments without road.state', async () => {
    const net = await loadMockNet()
    net.segments['far'] = { shape: [[78.5, 13.5], [78.51, 13.5]] }
    expect(filterSegments(net, [])).not.toContain('far')
  })
})
