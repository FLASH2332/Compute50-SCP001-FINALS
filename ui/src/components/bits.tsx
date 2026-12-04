import type { ReactNode } from 'react'
import type { Provenance } from '../types'

const GLYPH: Record<string, string> = { REAL: '●', SIM: '◆', SYNTHETIC: '▲' }
export const PROV_HELP: Record<string, string> = {
  REAL: 'Measured from real sensors or people',
  SIM: 'Produced by the traffic simulator',
  SYNTHETIC: 'Generated or estimated, not measured',
}

/** Provenance tag: glyph + text + colour, so colour is never the only signal. */
export function Tag({ p = 'SIM' }: { p?: Provenance | string }) {
  return <span className={`tag tag-${p}`} title={PROV_HELP[p] ?? p}>{GLYPH[p] ?? '?'} {p}</span>
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="modal-bg" role="dialog" aria-modal="true" aria-label={title} onKeyDown={e => e.key === 'Escape' && onClose()}>
      <div className="modal">
        <h3>{title}</h3>
        {children}
      </div>
    </div>
  )
}

export const OPERATOR_KEY = 'operator_id'
export const getOperator = () => (typeof localStorage === 'undefined' ? '' : localStorage.getItem(OPERATOR_KEY) ?? '')
export const setOperator = (v: string) => localStorage.setItem(OPERATOR_KEY, v)
