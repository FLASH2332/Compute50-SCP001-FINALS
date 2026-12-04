import type { Net } from '../types'

export const LOS: Record<string, { color: [number, number, number]; label: string }> = {
  A: { color: [46, 160, 67], label: 'A free flow' },
  B: { color: [96, 182, 60], label: 'B' },
  C: { color: [214, 200, 40], label: 'C' },
  D: { color: [240, 160, 30], label: 'D' },
  E: { color: [230, 100, 30], label: 'E' },
  F: { color: [215, 45, 45], label: 'F jammed' },
}
export const losInfo = (los?: string) => LOS[los ?? ''] ?? { color: [120, 120, 130] as [number, number, number], label: 'no data' }

/** LOS letter for a speed relative to free speed (used for forecast overlay). */
export function losFromSpeed(speed: number, free: number): string {
  const r = free > 0 ? speed / free : 1
  return r > 0.85 ? 'A' : r > 0.7 ? 'B' : r > 0.55 ? 'C' : r > 0.4 ? 'D' : r > 0.25 ? 'E' : 'F'
}

const mid = (shape: [number, number][]) => shape[Math.floor(shape.length / 2)]

/** Point (lon,lat) for a segment or junction id. */
export function locate(net: Net | null, id?: string): [number, number] | undefined {
  if (!net || !id) return undefined
  const j = net.junctions[id]
  if (j) return [j.lon, j.lat]
  const s = net.segments[id]
  return s?.shape?.length ? mid(s.shape) : undefined
}

const near = (p: [number, number], c: [number, number], r: number) => {
  const dx = (p[0] - c[0]) * 111320 * Math.cos((c[1] * Math.PI) / 180)
  const dy = (p[1] - c[1]) * 110540
  return dx * dx + dy * dy <= r * r
}

/** Keep segments present in road.state or near a junction, so 3,440 segments stay fast. */
export function filterSegments(net: Net, roadStateIds: Iterable<string>, radiusM = 450): string[] {
  const keep = new Set<string>()
  const js = Object.values(net.junctions).map(j => [j.lon, j.lat] as [number, number])
  for (const id of roadStateIds) if (net.segments[id]) keep.add(id)
  for (const [id, s] of Object.entries(net.segments)) {
    if (keep.has(id) || !s.shape?.length) continue
    const m = mid(s.shape)
    if (js.some(c => near(m, c, radiusM))) keep.add(id)
  }
  return [...keep]
}

export function netCenter(net: Net | null): { longitude: number; latitude: number } {
  const js = net ? Object.values(net.junctions) : []
  if (!js.length) return { longitude: 77.62, latitude: 12.92 }
  return { longitude: js.reduce((a, j) => a + j.lon, 0) / js.length, latitude: js.reduce((a, j) => a + j.lat, 0) / js.length }
}

export const normaliseNet = (raw: any): Net | null => {
  const n = raw?.data ?? raw
  return n?.segments && n?.junctions ? (n as Net) : null
}
