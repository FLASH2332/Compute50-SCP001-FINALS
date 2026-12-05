import { useEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import type { State } from '../core/store'
import type { Card, Standing } from '../types'
import { api } from '../core/api'
import { createSubmitter, reasonOk } from '../core/cards'
import { countdown, fmtCountdown } from '../core/time'
import { getOperator, Modal, Tag } from './bits'
import { actionName, measureLine, plainText, tierName } from '../core/words'

const useNow = (ms = 1000) => {
  const [n, setN] = useState(Date.now())
  useEffect(() => { const t = setInterval(() => setN(Date.now()), ms); return () => clearInterval(t) }, [ms])
  return n
}

const words = (k: string) => k.replace(/_/g, ' ')
const num = (v: unknown) => (typeof v === 'number' ? Math.round(v * 10) / 10 : String(v))

const fmtImpact = (impact: Record<string, any> | null | undefined) => {
  if (!impact) return 'not yet estimated'
  return Object.entries(impact).filter(([, v]) => v != null).map(([k, v]) => (
    <div key={k} className="impact-line">{typeof v === 'object' ? `${words(k)}: ${Object.entries(v).map(([a, b]) => `${words(a)} ${num(b)}`).join(', ')}` : measureLine(k, num(v))}</div>
  ))
}

export const urgencyLabel = (u = 0) => (u >= 0.7 ? '▲▲ HIGH urgency' : u >= 0.4 ? '▲ MEDIUM urgency' : '▽ LOW urgency')

export function ApprovalCard({ card, offset, nowMs }: { card: Card; offset: number; nowMs: number }) {
  const [busy, setBusy] = useState<string | null>(null)
  const [msg, setMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const isPending = card.status === undefined || card.status === 'pending'
  const left = countdown(card.deadline_ts_wall, offset, nowMs)
  const ids = (card.actions ?? []).map(a => a.action_id)
  const safeIds = (card.actions ?? []).filter(a => a.safe).map(a => a.action_id)

  const submit = useRef(createSubmitter(async (response: string, action_ids: string[], why?: string) => {
    const op = getOperator().trim()
    if (!op) return { status: 400, body: { detail: 'Type your name at the top first' } }
    return api.respond({ decision_id: card.decision_id, action_ids, response, operator_id: op, ...(why ? { reason: why } : {}) })
  })).current

  const act = async (label: string, response: string, action_ids: string[], why?: string) => {
    if (busy) return
    setBusy(label)
    try {
      const r = await submit(response, action_ids, why)
      if (!r) return
      if (r.status === 200) setMsg({ kind: 'ok', text: `Sent: ${label}` })
      else if (r.status === 409) setMsg({ kind: 'err', text: `Already handled by ${r.body?.by ?? 'another operator'}` })
      else { setMsg({ kind: 'err', text: r.body?.detail ?? `Failed (${r.status})` }); setBusy(null) }
    } catch { setMsg({ kind: 'err', text: 'Network error, try again' }); setBusy(null) }
  }
  const approve = () => act('approve', 'approve', ids)
  const safe = () => safeIds.length && act('approve safe part', 'approve_safe', safeIds)
  const reject = () => { if (!reasonOk(reason)) return; setRejecting(false); act('reject', 'reject', ids, reason.trim()) }

  const onKey = (e: KeyboardEvent) => {
    if (!isPending || (e.target as HTMLElement).closest('input,textarea,select') || e.ctrlKey || e.metaKey || e.altKey) return
    const k = e.key.toLowerCase()
    if (k === 'a') { e.preventDefault(); approve() }
    else if (k === 'r' && !busy) { e.preventDefault(); setRejecting(true) }
    else if (k === 's') { e.preventDefault(); safe() }
  }
  const off = !!busy || !isPending

  return (
    <article className={`card${isPending ? '' : ' done'}`} tabIndex={0} onKeyDown={onKey} aria-label={`Approval ${card.what}`}>
      <header className="card-head">
        <div>
          <h4>{card.what ? plainText(card.what) : 'Approval needed'}</h4>
          <span className="card-urgency">{urgencyLabel(card.urgency)}</span>
        </div>
        {isPending && <span className={`countdown${left != null && left < 15 ? ' urgent' : ''}`} title="Time left to respond" aria-live="off">{fmtCountdown(left)}</span>}
      </header>
      <div className="card-body">
        {!isPending && <p><b>{card.status?.replace('_', ' ').toUpperCase()}</b>{card.handled_by && <span> by {card.handled_by}</span>}</p>}
        <dl>
          <dt>Where</dt><dd>{card.where ?? '-'}</dd>
          <dt>Why</dt><dd>{card.why ?? '-'}</dd>
          <dt>Effect</dt><dd>{fmtImpact(card.impact)} <Tag p="SIM" /></dd>
          <dt>Safety</dt><dd>{card.rules_passed ?? 0} checks passed</dd>
          <dt>How sure</dt><dd>{card.confidence == null ? 'n/a' : `${Math.round(card.confidence * 100)}%`} <Tag p="SYNTHETIC" /></dd>
        </dl>
        <ul className="tl actions">{(card.actions ?? []).map(a => <li key={a.action_id}>{actionName(a.kind)}: {tierName(a.tier)}{a.safe ? ' (✓ safe part)' : ''} <small className="code">{a.kind}</small></li>)}</ul>
        <div className="timeout">If nobody answers: {plainText(card.on_timeout)}</div>
        {!!card.attempts?.length && <div className="dim">Also tried by {card.attempts.map(a => a.operator_id).join(', ')}</div>}
        {isPending && (
          <div className="row card-actions">
            <button className="primary" disabled={off} onClick={approve}>Approve <kbd>A</kbd></button>
            <button className="danger" disabled={off} onClick={() => setRejecting(true)}>Reject <kbd>R</kbd></button>
            <button disabled={off || !safeIds.length} onClick={safe} title={safeIds.length ? 'Run only the safe actions' : 'No safe part available'}>Approve safe part <kbd>S</kbd></button>
          </div>
        )}
        {msg && <div className={msg.kind === 'ok' ? 'ok' : 'err'} role="status">{msg.kind === 'ok' ? '✓ ' : '✕ '}{msg.text}</div>}
      </div>
      {rejecting && (
        <Modal title="Reject: give a reason" onClose={() => setRejecting(false)}>
          <label>Reason (required)<textarea autoFocus value={reason} onChange={e => setReason(e.target.value)} /></label>
          {!reasonOk(reason) && <span className="dim">A reason is needed so the decision can be audited.</span>}
          <div className="row"><button className="danger" disabled={!reasonOk(reason)} onClick={reject}>Reject</button><button onClick={() => setRejecting(false)}>Cancel</button></div>
        </Modal>
      )}
    </article>
  )
}

const KINDS = ['SIGNAL_RETIME', 'GREEN_CORRIDOR', 'DIVERSION', 'VMS_TEMPLATE', 'SPEED_ADVISORY', 'VSL']

function StandingForm({ decisionId, onDone }: { decisionId?: string; onDone: () => void }) {
  const [kinds, setKinds] = useState<string[]>([])
  const [inc, setInc] = useState('')
  const [area, setArea] = useState('')
  const [mins, setMins] = useState(30)
  const [err, setErr] = useState('')
  const send = async () => {
    const op = getOperator().trim()
    if (!op) return setErr('Type your name at the top first')
    if (!decisionId) return setErr('No decision seen yet to attach the grant to')
    if (!kinds.length) return setErr('Pick at least one action kind')
    if (!(mins > 0 && mins <= 120)) return setErr('Duration must be 1 to 120 minutes')
    const scope = { kinds, incident_kinds: inc.split(',').map(x => x.trim()).filter(Boolean), area: area.trim() || null }
    const r = await api.respond({ decision_id: decisionId, action_ids: [], response: 'standing_grant', operator_id: op, scope, duration_s: mins * 60 })
    if (r.status === 200) onDone(); else setErr(r.body?.detail ?? `Failed (${r.status})`)
  }
  return (
    <Modal title="Pre-approve actions (up to 2 hours)" onClose={onDone}>
      <fieldset><legend>Which actions may run without asking</legend>{KINDS.map(k => <label key={k}><input type="checkbox" checked={kinds.includes(k)} onChange={e => setKinds(e.target.checked ? [...kinds, k] : kinds.filter(x => x !== k))} />{actionName(k)}</label>)}</fieldset>
      <label>Incident kinds (comma separated, blank = any)<input value={inc} onChange={e => setInc(e.target.value)} placeholder="crash, breakdown" /></label>
      <label>Area (blank = anywhere)<input value={area} onChange={e => setArea(e.target.value)} placeholder="corridor" /></label>
      <label>Duration, minutes (1 to 120)<input type="number" min={1} max={120} value={mins} onChange={e => setMins(Number(e.target.value))} /></label>
      {err && <span className="err">{err}</span>}
      <div className="row"><button className="primary" onClick={send}>Pre-approve</button><button onClick={onDone}>Cancel</button></div>
    </Modal>
  )
}

function StandingBanner({ st, offset, nowMs }: { st: Standing; offset: number; nowMs: number }) {
  const [busy, setBusy] = useState(false)
  const left = countdown(st.expires_ts_wall, offset, nowMs) ?? 0
  const revoke = async () => {
    const op = getOperator().trim()
    if (!op || busy) return
    setBusy(true)
    const r = await api.respond({ decision_id: st.decision_id, action_ids: [], response: 'standing_revoke', operator_id: op, scope: st.scope })
    if (r.status !== 200) setBusy(false)
  }
  return (
    <div className="callout" role="status">
      <b>Pre-approved</b> {(st.scope.kinds ?? []).map(actionName).join(', ') || 'any action'}
      {st.scope.incident_kinds?.length ? `, incidents: ${st.scope.incident_kinds.join(', ')}` : ''}{st.scope.area ? `, area ${st.scope.area}` : ''}, expires in {fmtCountdown(left)}{' '}
      <button disabled={busy || left <= 0} onClick={revoke}>Revoke</button>
    </div>
  )
}

export function ApprovalColumn({ s }: { s: State }) {
  const nowMs = useNow()
  const [standing, setStanding] = useState(false)
  const [revErr, setRevErr] = useState('')
  const [reverted, setReverted] = useState<Set<string>>(new Set())
  const cards = s.approvals
  const decisionId = useMemo(() => cards.find(c => c.status === 'pending')?.decision_id ?? Object.keys(s.guarded).pop(), [cards, s.guarded])

  const revert = async (id: string, decision: string | undefined) => {
    const op = getOperator().trim()
    if (!op) return setRevErr('Type your name at the top first')
    if (!decision || reverted.has(id)) return
    setReverted(new Set(reverted).add(id))
    const r = await api.respond({ decision_id: decision, action_ids: [id], response: 'revert', operator_id: op, reason: 'operator revert' })
    if (r.status !== 200) { setRevErr(r.body?.detail ?? `Revert failed (${r.status})`); setReverted(new Set([...reverted].filter(x => x !== id))) } else setRevErr('')
  }

  return (
    <aside className="approvals" aria-label="Needs your decision">
      <div className="column-head">
        <h3>Needs your decision ({cards.filter(c => c.status === undefined || c.status === 'pending').length})</h3>
        <button onClick={() => setStanding(true)} title="Let chosen actions run without asking, for a limited time">Pre-approve…</button>
      </div>
      {s.standing.map(st => <StandingBanner key={st.id} st={st} offset={s.offset} nowMs={nowMs} />)}
      {standing && <StandingForm decisionId={decisionId} onDone={() => setStanding(false)} />}
      {!cards.length && <p className="dim">Nothing needs you right now. Actions that need approval appear here.</p>}
      {cards.map(c => <ApprovalCard key={c.decision_id} card={c} offset={s.offset} nowMs={nowMs} />)}
      <h3 className="section">Running now ({s.active.length})</h3>
      {!s.active.length && <p className="dim">No actions are running.</p>}
      {revErr && <div className="err">{revErr}</div>}
      {s.active.map(a => (
        <div key={a.action_id} className="active-row"><span className="ok">✓ {actionName(a.kind)}</span><span className="dim id" title={a.action_id}>{a.action_id}</span>
          <button disabled={reverted.has(a.action_id)} onClick={() => revert(a.action_id, a.decision_id)}>Undo</button></div>
      ))}
    </aside>
  )
}
