import { useEffect, useState } from 'react'
import { useStore } from './core/store'
import { api } from './core/api'
import type { Camera, Clip } from './types'
import { LivePanel } from './components/LivePanel'
import { VideoPanel } from './components/VideoPanel'
import { Header } from './components/Header'
import { KpiStrip } from './components/Kpi'
import { MapView } from './components/MapView'
import { ApprovalColumn } from './components/ApprovalColumn'
import { Tabs } from './components/Tabs'

export function App({ mock }: { mock?: string | null }) {
  const s = useStore()
  const [cameras, setCameras] = useState<Camera[]>([])
  const [clips, setClips] = useState<Clip[]>([])
  const [cam, setCam] = useState<string | null>(null)
  useEffect(() => { void Promise.all([api.cameras(), api.clips()]).then(([a, b]) => { setCameras(a); setClips(b) }).catch(() => {}) }, [s.net])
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
        <MapView s={s} cameras={cameras} selectedCamera={cam} onPickCamera={setCam} />
        <aside className="side" aria-label="Live and video">
          <LivePanel />
          <VideoPanel key={s.run} cameras={cameras} clips={clips} selected={cam} onSelect={setCam} />
        </aside>
        <ApprovalColumn key={s.run} s={s} />
      </main>
      <Tabs s={s} />
    </div>
  )
}
