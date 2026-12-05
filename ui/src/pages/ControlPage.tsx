import type { State } from '../core/store'
import { KpiStrip } from '../components/Kpi'
import { MapView } from '../components/MapView'
import { ApprovalColumn } from '../components/ApprovalColumn'

export function ControlPage({ s, hidden }: { s: State; hidden: boolean }) {
  return (
    <main className="page" hidden={hidden}>
      <KpiStrip s={s} />
      <div className="main">
        <MapView s={s} />
        <ApprovalColumn key={s.run} s={s} />
      </div>
    </main>
  )
}
