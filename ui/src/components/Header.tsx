import { useState } from 'react'
import { api } from '../core/api'
import { fmtClock } from '../core/time'
import type { State } from '../core/store'
import { getOperator, Modal, PROV_HELP, setOperator, Tag } from './bits'

export const PAGES = { control: 'Control room', incidents: 'Incidents', reports: 'Reports', insights: 'Insights', demo: 'Demo tools' } as const
export type Page = keyof typeof PAGES

export function Header({ s, page, onPage, waiting }: { s: State; page: Page; onPage: (p: Page) => void; waiting: number }) {
  const [op, setOp] = useState(getOperator())
  const [modeAsk, setModeAsk] = useState(false)
  const [reason, setReason] = useState('')
  const [note, setNote] = useState('')
  const next = s.mode === 'auto' ? 'manual' : 'auto'

  const submitMode = async () => {
    if (!op.trim() || !reason.trim()) return setNote('Type your name and a reason')
    const r = await api.mode(next, op.trim(), reason.trim())
    setNote(r.status === 200 ? '' : `Mode change failed (${r.status})`)
    if (r.status === 200) { setModeAsk(false); setReason('') }
  }

  return (
    <header className="header">
      <h1>Traffic control room</h1>
      <nav className="nav" aria-label="Pages">
        {(Object.keys(PAGES) as Page[]).map(p => (
          <button key={p} aria-current={page === p ? 'page' : undefined} onClick={() => onPage(p)}>
            {PAGES[p]}{p === 'control' && waiting > 0 && <span className="waiting">{waiting} waiting</span>}
          </button>
        ))}
      </nav>
      <span className="spacer" />
      <span className="clock">Sim {fmtClock(s.ts_sim)} <Tag p="SIM" /></span>
      <details className="legend">
        <summary>What do the tags mean?</summary>
        <div>{(['REAL', 'SIM', 'SYNTHETIC'] as const).map(p => <p key={p}><Tag p={p} /> {PROV_HELP[p]}</p>)}</div>
      </details>
      <label className="op">Your name <input value={op} placeholder="for the record" onChange={e => { setOp(e.target.value); setOperator(e.target.value) }} /></label>
      <button className={`mode mode-${s.mode}`} onClick={() => setModeAsk(true)} title="Automatic: safe actions run by themselves. Manual: every action waits for you.">
        {s.mode === 'auto' ? 'Automatic' : 'Manual'} mode, switch to {next}
      </button>
      {note && <span className="note" role="status">{note}</span>}
      {modeAsk && (
        <Modal title={`Switch to ${next} mode`} onClose={() => setModeAsk(false)}>
          <label>Your name <input value={op} onChange={e => { setOp(e.target.value); setOperator(e.target.value) }} /></label>
          <label>Reason <textarea autoFocus value={reason} onChange={e => setReason(e.target.value)} /></label>
          <div className="row"><button className="primary" onClick={submitMode}>Switch to {next}</button><button onClick={() => setModeAsk(false)}>Cancel</button></div>
        </Modal>
      )}
    </header>
  )
}
