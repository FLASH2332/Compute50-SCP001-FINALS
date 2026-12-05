import { useState } from 'react'
import { api, mockName, SCENARIOS } from '../core/api'
import { fmtClock } from '../core/time'
import type { State } from '../core/store'
import { getOperator, Modal, PROV_HELP, setOperator, Tag } from './bits'

export function Header({ s }: { s: State }) {
  const [op, setOp] = useState(getOperator())
  const [modeAsk, setModeAsk] = useState(false)
  const [reason, setReason] = useState('')
  const [note, setNote] = useState('')
  const next = s.mode === 'auto' ? 'manual' : 'auto'

  const submitMode = async () => {
    if (!op.trim() || !reason.trim()) return setNote('Operator id and reason are required')
    const r = await api.mode(next, op.trim(), reason.trim())
    setNote(r.status === 200 ? '' : `Mode change failed (${r.status})`)
    if (r.status === 200) { setModeAsk(false); setReason('') }
  }
  const demo = async (f: () => Promise<{ status: number }>) => { const r = await f(); setNote(r.status >= 400 ? `Demo action unavailable (${r.status})` : '') }

  return (
    <header className="header">
      <h1>Traffic control room</h1>
      <span className="clock">Sim {fmtClock(s.ts_sim)} <Tag p="SIM" /></span>
      <span className="legend" aria-label="Provenance legend">
        {(['REAL', 'SIM', 'SYNTHETIC'] as const).map(p => <span key={p}><Tag p={p} /> <span className="help">{PROV_HELP[p]}</span></span>)}
      </span>
      <span className="spacer" />
      <div className="controls">
      <label className="op">Operator <input value={op} placeholder="id" onChange={e => { setOp(e.target.value); setOperator(e.target.value) }} /></label>
      <button className={`mode mode-${s.mode}`} onClick={() => setModeAsk(true)} title="Switch between automatic and manual control">
        {s.mode === 'auto' ? 'AUTO' : 'MANUAL'} mode, switch to {next}
      </button>
      <button onClick={() => demo(api.adversarial)}>⚠ Adversarial test</button>
      <select aria-label="Scenario" value={mockName() ?? ''} onChange={e => e.target.value && demo(() => api.scenario(e.target.value))}>
        <option value="">Scenario…</option>
        {SCENARIOS.map(n => <option key={n} value={n}>{n}</option>)}
      </select>
      {note && <span className="note" role="status">{note}</span>}
      </div>
      {modeAsk && (
        <Modal title={`Switch to ${next} mode`} onClose={() => setModeAsk(false)}>
          <label>Operator id <input value={op} onChange={e => { setOp(e.target.value); setOperator(e.target.value) }} /></label>
          <label>Reason <textarea autoFocus value={reason} onChange={e => setReason(e.target.value)} /></label>
          <div className="row"><button className="primary" onClick={submitMode}>Confirm</button><button onClick={() => setModeAsk(false)}>Cancel</button></div>
        </Modal>
      )}
    </header>
  )
}
