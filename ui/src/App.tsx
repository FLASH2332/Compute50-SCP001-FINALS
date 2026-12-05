import { useEffect, useState } from 'react'
import { useStore } from './core/store'
import type { State } from './core/store'
import { api } from './core/api'
import { pending } from './core/cards'
import type { Camera, Clip } from './types'
import { Header } from './components/Header'
import type { Page } from './components/Header'
import { ControlPage } from './pages/ControlPage'
import { IncidentsPage } from './pages/IncidentsPage'
import { ReportsPage } from './pages/ReportsPage'
import { InsightsPage } from './pages/InsightsPage'
import { DemoPage } from './pages/DemoPage'

export function Console({ s, mock, initialPage = 'control' }: { s: State; mock?: string | null; initialPage?: Page }) {
  const [page, setPage] = useState<Page>(initialPage)
  const [cameras, setCameras] = useState<Camera[]>([])
  const [clips, setClips] = useState<Clip[]>([])
  useEffect(() => { void Promise.all([api.cameras(), api.clips()]).then(([a, b]) => { setCameras(a); setClips(b) }).catch(() => {}) }, [s.net])
  return (
    <div className="app">
      {s.conn !== 'open' && (
        <div className="banner banner-down" role="alert">
          ⚠ {mock ? 'Mock data loading…' : s.conn === 'connecting' ? 'Connecting to server…' : 'Disconnected from server. Retrying automatically; data below may be out of date.'}
        </div>
      )}
      {mock && <div className="banner banner-mock">MOCK MODE ({mock}): recorded fixture, not live data</div>}
      <Header s={s} page={page} onPage={setPage} waiting={pending(s.approvals).length} />
      {/* always mounted: approval cards keep their state while another page is open */}
      <ControlPage s={s} hidden={page !== 'control'} />
      {page === 'incidents' && <IncidentsPage s={s} />}
      {page === 'reports' && <ReportsPage s={s} />}
      {page === 'insights' && <InsightsPage s={s} />}
      {page === 'demo' && <DemoPage key={s.run} s={s} cameras={cameras} clips={clips} />}
    </div>
  )
}

export function App({ mock }: { mock?: string | null }) {
  return <Console s={useStore()} mock={mock} />
}
