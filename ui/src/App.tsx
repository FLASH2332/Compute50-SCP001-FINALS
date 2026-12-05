import { useStore } from './core/store'
import { Header } from './components/Header'
import { KpiStrip } from './components/Kpi'
import { MapView } from './components/MapView'
import { ApprovalColumn } from './components/ApprovalColumn'
import { Tabs } from './components/Tabs'

export function App({ mock }: { mock?: string | null }) {
  const s = useStore()
  return (
    <div className="app">
      {s.conn !== 'open' && (
        <div className="banner banner-down" role="alert">
          ⚠ {mock ? 'Mock data loading…' : s.conn === 'connecting' ? 'Connecting to server…' : 'Disconnected from server. Retrying automatically; data below may be out of date.'}
        </div>
      )}
      {mock && <div className="banner banner-mock">MOCK MODE ({mock}): recorded fixture, not live data</div>}
      <Header s={s} />
      <KpiStrip s={s} />
      <main className="main">
        <MapView s={s} />
        <ApprovalColumn key={s.run} s={s} />
      </main>
      <Tabs s={s} />
    </div>
  )
}
