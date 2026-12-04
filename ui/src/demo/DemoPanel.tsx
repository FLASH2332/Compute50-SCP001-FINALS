import { useEffect, useState } from 'react'
import { demoApi, type Status, type Step } from './demoApi'

export function StepList({ steps, onStep }: { steps: Step[]; onStep: (id: string) => void }) {
  return (
    <ol className="demo-steps">
      {steps.map(s => (
        <li key={s.id}>
          <button disabled={!s.enabled} onClick={() => onStep(s.id)} title={s.reason}>{s.title}</button>
          <span className="speaker"> [{s.speaker}]</span> <span>{s.note}</span>
          {!s.enabled && <em className="note"> Unavailable: {s.reason}</em>}
        </li>
      ))}
    </ol>
  )
}

export function DemoPanel() {
  const [steps, setSteps] = useState<Step[]>([])
  const [status, setStatus] = useState<Status | null>(null)
  const [logs, setLogs] = useState<string[]>([])
  const [log, setLog] = useState('')
  const [note, setNote] = useState('')

  const refresh = async () => { setStatus(await demoApi.status()) }
  useEffect(() => {
    demoApi.steps().then(setSteps)
    demoApi.logs().then(setLogs)
    refresh()
  }, [])

  const act = async (f: () => Promise<{ status: number }>) => {
    const r = await f()
    setNote(r.status === 200 ? '' : `Demo action failed (${r.status})`)
    refresh()
  }

  return (
    <section className="demo-panel" aria-label="Demo director">
      <h2>Demo director</h2>
      <div className="row">
        <span className="badge" title="LLM mode: off = rules only, cache = recorded answers, live = network">LLM: {status?.llm_mode ?? '?'}</span>
        <span>{status ? `${status.world} world, ${status.brains} brains, scenario ${status.scenario}` : 'status unavailable'}</span>
        {status && !status.offline_ready && <span className="note">Offline run is not ready (fixtures or LLM cache missing)</span>}
      </div>
      <StepList steps={steps} onStep={id => act(() => demoApi.step(id))} />
      <div className="row">
        <button onClick={() => act(() => demoApi.reset())}>Reset (clear trace and cards)</button>
        <select aria-label="Recorded log" value={log} onChange={e => setLog(e.target.value)}>
          <option value="">Recorded log…</option>
          {logs.map(n => <option key={n} value={n}>{n}</option>)}
        </select>
        <button disabled={!log} onClick={() => act(() => demoApi.replayLog(log))}>Replay log</button>
      </div>
      <p className="note">Recording the fallback video: Win+Alt+R (Game Bar) or OBS.</p>
      {note && <span className="note" role="status">{note}</span>}
    </section>
  )
}
