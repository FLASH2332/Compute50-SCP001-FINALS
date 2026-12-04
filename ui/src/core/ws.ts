import type { Frame } from '../types'
import { dispatch } from './store'
import { api } from './api'
import { normaliseNet } from './net'

/** WebSocket client: auto-reconnect with capped backoff. Every (re)connect begins with a snapshot frame. */
export function connectLive(url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`) {
  let ws: WebSocket | null = null
  let stop = false
  let tries = 0
  let timer: ReturnType<typeof setTimeout> | undefined

  const open = () => {
    dispatch({ type: 'conn', status: tries ? 'down' : 'connecting' })
    ws = new WebSocket(url)
    ws.onopen = () => { tries = 0 } // banner clears when the fresh snapshot arrives
    ws.onmessage = ev => {
      try { dispatch({ type: 'frame', frame: JSON.parse(ev.data) as Frame, nowMs: Date.now() }) } catch { /* ignore bad frame */ }
    }
    ws.onclose = () => {
      dispatch({ type: 'conn', status: 'down' })
      if (!stop) timer = setTimeout(open, Math.min(5000, 500 * 2 ** tries++))
    }
    ws.onerror = () => ws?.close()
  }
  open()
  api.net().then(n => { const net = normaliseNet(n); if (net) dispatch({ type: 'net', net }) })
  return () => { stop = true; clearTimeout(timer); ws?.close() }
}
