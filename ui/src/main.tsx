import { createRoot } from 'react-dom/client'
import { App } from './App'
import { mockName, setApi } from './core/api'
import { connectLive } from './core/ws'
import { loadFixture, loadMockNet, startMock } from './core/mock'
import '@fontsource/overpass/400.css'
import '@fontsource/overpass/600.css'
import '@fontsource/overpass/800.css'
import './styles.css'

const mock = mockName()
createRoot(document.getElementById('root')!).render(<App mock={mock} />)

if (mock) {
  Promise.all([loadFixture(mock), loadMockNet()]).then(([msgs, net]) => {
    const h = startMock(mock, msgs, net)
    setApi(h.api)
  }).catch(e => console.error('mock mode failed', e))
} else {
  connectLive()
}
