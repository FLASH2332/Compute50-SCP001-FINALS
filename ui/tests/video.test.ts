import { describe, it, expect } from 'vitest'
import { mockMedia, loadMockNet } from '../src/core/mock'
import { viewCone, CAM_TIP } from '../src/components/MapView'

describe('cameras, clips, live (mock fixtures)', () => {
  it('mock media has OSM and placed cameras, a crash clip and tagged live roads', async () => {
    const m = mockMedia(await loadMockNet())
    expect(m.cameras.map(c => c.source)).toEqual(expect.arrayContaining(['osm', 'placed']))
    expect(m.clips.some(c => c.kind === 'crash' && c.media_url === null)).toBe(true)
    expect(m.live.roads.every(r => r.real_tag === 'REAL' && r.sim_tag === 'SIM')).toBe(true)
    expect(m.live.credit).toBe('© TomTom')
  })

  it('play: crash clip gives an event on a watched segment; unknown ids 404', async () => {
    const m = mockMedia(await loadMockNet())
    const ok = m.play(m.cameras[0].id, 'mock-crash')
    expect(ok.status).toBe(200)
    expect((ok.body as any).segment_id).toBe(m.cameras[0].sees[0])
    expect((m.play(m.cameras[0].id, 'mock-normal').body as any).event).toBeNull()
    expect(m.play('nope', 'mock-crash').status).toBe(404)
  })

  it('view cone only when direction is known, and points the right way', async () => {
    const cam = { id: 'c', lon: 77.6, lat: 12.9, source: 'osm' as const, sees: [], direction_deg: 90 }
    const poly = viewCone(cam)!
    expect(poly[3][0]).toBeGreaterThan(cam.lon) // facing east
    expect(Math.abs(poly[3][1] - cam.lat)).toBeLessThan(1e-9)
    expect(viewCone({ ...cam, direction_deg: null })).toBeNull()
    expect(CAM_TIP).toContain('not that it works')
  })
})
