import type { State } from '../core/store'

export function ApprovalColumn({ s }: { s: State }) {
  return <aside className="approvals" aria-label="Approvals">{s.approvals.length} cards</aside>
}
