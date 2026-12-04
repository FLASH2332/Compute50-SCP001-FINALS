export type Step = { id: string; title: string; scenario: string | null; speaker: string; note: string; enabled: boolean; reason?: string }
export type Status = { scenario: string; llm_mode: string; world: string; brains: string; offline_ready: boolean }
type Result = { status: number; body: any }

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

export const demoApi = {
  steps: async (): Promise<Step[]> => (await call('GET', '/api/demo/steps')).body ?? [],
  status: async (): Promise<Status | null> => { const r = await call('GET', '/api/demo/status'); return r.status === 200 ? r.body : null },
  logs: async (): Promise<string[]> => (await call('GET', '/api/demo/logs')).body ?? [],
  step: (id: string) => call('POST', `/api/demo/step/${encodeURIComponent(id)}`),
  reset: (scenario?: string) => call('POST', '/api/demo/reset', { scenario: scenario ?? null }),
  replayLog: (name: string) => call('POST', '/api/demo/replay-log', { name }),
}
