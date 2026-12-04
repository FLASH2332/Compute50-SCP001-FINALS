import type { Camera, Card, Clip, LiveSpeeds, Trace } from '../types'

export interface Result { status: number; body: any }

/** REST surface of spec 4.3. Mock mode swaps in an in-memory implementation (see mock.ts). */
export interface Api {
  net(): Promise<any>
  trace(cid: string): Promise<Trace | null>
  explanation(cid: string): Promise<{ text: string; source: string } | null>
  respond(body: Record<string, any>): Promise<Result>
  report(text: string, sender: string): Promise<Result>
  mode(mode: string, operator_id: string, reason: string): Promise<Result>
  adversarial(): Promise<Result>
  scenario(name: string): Promise<Result>
  approvals(): Promise<Card[]>
  cameras(): Promise<Camera[]>
  clips(): Promise<Clip[]>
  play(camera_id: string, clip_id: string): Promise<Result>
  liveSpeeds(): Promise<LiveSpeeds>
}

export const LIVE_DOWN: LiveSpeeds = { available: false, reason: 'live data unavailable', credit: '© TomTom', polled_at: null, caveats: [], roads: [] }

async function call(method: string, url: string, body?: unknown): Promise<Result> {
  try {
    const r = await fetch(url, { method, headers: body ? { 'content-type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined })
    let b: any = null
    try { b = await r.json() } catch { /* empty body */ }
    return { status: r.status, body: b }
  } catch (e) {
    return { status: 0, body: { detail: String(e) } }
  }
}

export const liveApi: Api = {
  net: async () => (await call('GET', '/api/net')).body,
  trace: async cid => { const r = await call('GET', `/api/traces/${encodeURIComponent(cid)}`); return r.status === 200 ? r.body : null },
  explanation: async cid => { const r = await call('GET', `/api/traces/${encodeURIComponent(cid)}/explanation`); return r.status === 200 ? r.body : null },
  respond: b => call('POST', '/api/operator/response', b),
  report: (text, sender) => call('POST', '/api/reports', { text, sender }),
  mode: (mode, operator_id, reason) => call('POST', '/api/mode', { mode, operator_id, reason }),
  adversarial: () => call('POST', '/api/demo/adversarial'),
  scenario: name => call('POST', '/api/demo/scenario', { name }),
  approvals: async () => (await call('GET', '/api/approvals')).body ?? [],
  cameras: async () => { const r = await call('GET', '/api/cameras'); return r.status === 200 && Array.isArray(r.body) ? r.body : [] },
  clips: async () => { const r = await call('GET', '/api/clips'); return r.status === 200 && Array.isArray(r.body) ? r.body : [] },
  play: (camera_id, clip_id) => call('POST', '/api/video/play', { camera_id, clip_id }),
  liveSpeeds: async () => { const r = await call('GET', '/api/live/speeds'); return r.status === 200 && r.body ? r.body : LIVE_DOWN },
}

let current: Api = liveApi
export const setApi = (a: Api) => { current = a }
export const api = new Proxy({} as Api, { get: (_, k) => (current as any)[k] })

export const SCENARIOS = ['S02', 'S03', 'S05', 'S07', 'S14', 'S15', 'S17', 'S19', 'S23']
export const mockName = (search = typeof location === 'undefined' ? '' : location.search) => new URLSearchParams(search).get('mock')
