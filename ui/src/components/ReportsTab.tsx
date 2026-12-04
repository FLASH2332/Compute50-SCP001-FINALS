import { useState } from 'react'
import type { State } from '../core/store'
import { api } from '../core/api'
import { getOperator, Tag } from './bits'

export function ReportsTab({ s }: { s: State }) {
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [note, setNote] = useState('')
  const send = async () => {
    if (!text.trim() || sending) return
    setSending(true)
    const r = await api.report(text.trim(), getOperator().trim() || 'console')
    setSending(false)
    if (r.status === 200) { setNote(`Report ${r.body?.report_id ?? ''} received`); setText('') } else setNote(`Failed (${r.status}): ${r.body?.detail ?? 'unknown error'}`)
  }
  return (
    <div>
      <div className="row" style={{ marginTop: 0 }}>
        <textarea style={{ flex: 1, minHeight: 40 }} placeholder="Type a citizen or field report, e.g. 'accident near Silk Board'" value={text} onChange={e => setText(e.target.value)} />
        <button disabled={sending || !text.trim()} onClick={send}>Submit report</button>
        {note && <span role="status" className="dim">{note}</span>}
      </div>
      <p className="dim">Reports are read as content only. They never trigger actions on their own.</p>
      {!s.parsed.length && <p className="dim">No parsed reports yet.</p>}
      <table className="tbl"><tbody>
        {[...s.parsed].reverse().map(p => (
          <tr key={p.msg_id}>
            <td><Tag p={p.provenance ?? 'REAL'} /></td>
            <td><b>{p.claim}</b>{p.severity ? ` (${p.severity})` : ''}</td>
            <td>{p.segment_id ?? <span className="err">place unknown</span>}</td>
            <td>{Math.round((p.parse_confidence ?? 0) * 100)}% via {p.parser}</td>
            <td>
              {p.suspicious && <span className="chip blocked">⚠ suspicious</span>}
              {p.duplicate_of && <span className="chip">⧉ duplicate of {p.duplicate_of}</span>}
              {p.question && <span className="chip llm">? {p.question}</span>}
            </td>
          </tr>
        ))}
      </tbody></table>
    </div>
  )
}
