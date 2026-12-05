import { useState } from 'react'
import type { State } from '../core/store'
import { api, mockName, SCENARIOS } from '../core/api'
import type { Camera, Clip } from '../types'
import { MapView } from '../components/MapView'
import { VideoPanel } from '../components/VideoPanel'
import { DemoPanel } from '../demo/DemoPanel'
import { PageHead } from './PageHead'

export function DemoPage({ s, cameras, clips }: { s: State; cameras: Camera[]; clips: Clip[] }) {
  const [cam, setCam] = useState<string | null>(null)
  const [note, setNote] = useState('')
  const run = async (f: () => Promise<{ status: number }>) => { const r = await f(); setNote(r.status >= 400 ? `Not available right now (${r.status})` : '') }
  return (
    <main className="page page-scroll">
      <PageHead title="Demo tools" about="For presenting only. These buttons make things happen in the simulation." />
      <section className="panel">
        <div className="row flush">
          <label className="check">Load a scenario
            <select aria-label="Scenario" value={mockName() ?? ''} onChange={e => e.target.value && run(() => api.scenario(e.target.value))}>
              <option value="">Choose…</option>
              {SCENARIOS.map(n => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          <button onClick={() => run(api.adversarial)} title="Sends an illegal plan so you can watch the safety rules refuse it">⚠ Try an unsafe plan</button>
          {note && <span className="note" role="status">{note}</span>}
        </div>
      </section>
      <section className="panel"><DemoPanel /></section>
      <div className="columns">
        <VideoPanel cameras={cameras} clips={clips} selected={cam} onSelect={setCam} />
        <div className="camera-map"><MapView s={s} cameras={cameras} selectedCamera={cam} onPickCamera={setCam} /></div>
      </div>
    </main>
  )
}
