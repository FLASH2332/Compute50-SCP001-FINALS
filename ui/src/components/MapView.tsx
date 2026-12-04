import { useMemo, useState } from 'react'
import DeckGL from '@deck.gl/react'
import { PathLayer, ScatterplotLayer, TextLayer } from '@deck.gl/layers'
import { PathStyleExtension } from '@deck.gl/extensions'
import { Map } from 'react-map-gl/maplibre'
import 'maplibre-gl/dist/maplibre-gl.css'
import type { State } from '../core/store'
import { actionTarget } from '../core/cards'
import { filterSegments, LOS, locate, losFromSpeed, losInfo, netCenter } from '../core/net'
import { isStale } from '../core/time'
import { Tag } from './bits'

const STYLE: any = {
  version: 8,
  sources: { osm: { type: 'raster', tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], tileSize: 256, maxzoom: 19, attribution: '© OpenStreetMap contributors' } },
  // dark background stays visible when tiles cannot load (offline fallback)
  layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#101820' } }, { id: 'osm', type: 'raster', source: 'osm', paint: { 'raster-opacity': 0.55, 'raster-saturation': -0.6 } }],
}
const GREY: [number, number, number] = [110, 115, 125]
const AMBER: [number, number, number] = [227, 160, 8]
const GREEN: [number, number, number] = [63, 185, 80]
const RED: [number, number, number] = [248, 81, 73]

interface Seg { id: string; path: [number, number][]; los?: string; stale: boolean; free: number; speed?: number; tip: string }

export function MapView({ s }: { s: State }) {
  const [offline, setOffline] = useState(typeof navigator !== 'undefined' && navigator.onLine === false)
  const net = s.net
  const rs = s.latest['road.state']
  const rsSegs = (rs?.segments ?? {}) as Record<string, any>
  const rsKey = Object.keys(rsSegs).join('|')

  const ids = useMemo(() => (net ? filterSegments(net, Object.keys(rsSegs)) : []), [net, rsKey]) // eslint-disable-line react-hooks/exhaustive-deps
  const segs: Seg[] = useMemo(() => {
    if (!net) return []
    return ids.map(id => {
      const seg = net.segments[id]
      const r = rsSegs[id]
      const stale = r ? isStale(r.last_update, s.ts_sim) : false
      const free = seg.free_speed_mps ?? 13.9
      const info = losInfo(r?.los)
      return {
        id, path: seg.shape as [number, number][], los: r?.los, stale, free, speed: r?.speed_mps,
        tip: `${seg.name || id}\nLOS ${info.label}${r ? `, ${(r.speed_mps * 3.6).toFixed(0)} km/h, queue ${r.queue_veh}` : ''}${stale ? '\nSTALE data' : ''}\n[${rs?.provenance ?? 'SIM'}]`,
      }
    })
  }, [net, ids, rs]) // eslint-disable-line react-hooks/exhaustive-deps

  const layers = useMemo(() => {
    if (!net) return []
    const fc = s.perSegment['predict.forecast'] ?? {}
    const forecastSegs = segs.filter(x => fc[x.id])
    const risk = Object.values(s.perSegment['risk.score'] ?? {}).map(m => ({ pos: locate(net, m.segment_id), m })).filter(x => x.pos)
    const incs = Object.values(s.incidents).filter(i => i.status === 'SUSPECTED' || i.status === 'CONFIRMED').map(i => ({ pos: locate(net, i.segment_id), i })).filter(x => x.pos)
    const cams = Object.values((net.cameras ?? {}) as Record<string, any>).filter(c => c && c.lon != null)
    const markers: { pos: [number, number]; label: string; color: [number, number, number]; tip: string }[] = []
    const add = (a: any, label: string, color: [number, number, number]) => { const pos = locate(net, actionTarget(a)); if (pos) markers.push({ pos, label, color, tip: `${a.kind} ${label}` }) }
    s.approvals.filter(c => c.status === undefined || c.status === 'pending').forEach(c => (c.actions ?? []).forEach(a => add(a, '… PENDING', AMBER)))
    s.active.forEach(a => {
      const act = s.guarded[a.decision_id ?? '']?.actions?.find((x: any) => x.action?.action_id === a.action_id)?.action
      if (act) add(act, '✓ ' + act.kind, GREEN)
    })
    Object.values(s.guarded).forEach(g => (g.actions ?? []).filter((x: any) => x.tier === 'BLOCKED').forEach((x: any) => add(x.action, '✕ BLOCKED ' + (x.checks ?? []).filter((c: any) => !c.passed).map((c: any) => c.rule_id).join(','), RED)))

    return [
      new PathLayer<Seg>({
        id: 'forecast', data: forecastSegs, getPath: (d: Seg) => d.path, widthUnits: 'pixels', getWidth: 9, capRounded: true,
        getColor: (d: Seg) => { const f = fc[d.id]; return [...(LOS[losFromSpeed(f.speed, d.free)].color), 200] as any },
        getDashArray: [3, 3], dashJustified: true, extensions: [new PathStyleExtension({ dash: true })], pickable: false,
      } as any),
      new PathLayer<Seg>({
        id: 'segments', data: segs, getPath: (d: Seg) => d.path, widthUnits: 'pixels', capRounded: true, pickable: true,
        getWidth: (d: Seg) => (d.los === 'F' || d.los === 'E' ? 5 : 3),
        getColor: (d: Seg) => (d.stale ? [...GREY, 140] : [...losInfo(d.los).color, d.los ? 255 : 120]) as any,
        updateTriggers: { getColor: [rs?.ts_sim], getWidth: [rs?.ts_sim] },
      }),
      new ScatterplotLayer({
        id: 'risk', data: risk, getPosition: (d: any) => d.pos, getRadius: (d: any) => 30 + 120 * (d.m.score ?? 0), radiusUnits: 'meters',
        getFillColor: (d: any) => [248, 81, 73, 40 + 100 * (d.m.score ?? 0)], getLineColor: [248, 81, 73, 220], stroked: true, lineWidthMinPixels: 1, pickable: true,
      }),
      new ScatterplotLayer({ id: 'cameras', data: cams, getPosition: (d: any) => [d.lon, d.lat], getRadius: 6, radiusUnits: 'pixels', getFillColor: [160, 170, 255] }),
      new ScatterplotLayer({
        id: 'incidents', data: incs, getPosition: (d: any) => d.pos, radiusUnits: 'pixels', getRadius: 13, stroked: true, filled: true, lineWidthUnits: 'pixels', getLineWidth: 3,
        getFillColor: (d: any) => (d.i.status === 'CONFIRMED' ? [248, 81, 73, 255] : [13, 17, 23, 200]), // hollow = only suspected
        getLineColor: [248, 81, 73, 255], pickable: true,
      }),
      new TextLayer({ id: 'inc-glyph', data: incs, getPosition: (d: any) => d.pos, getText: (d: any) => (d.i.status === 'CONFIRMED' ? '!' : '?'), getSize: 16, getColor: [255, 255, 255, 255], fontWeight: 700, characterSet: 'auto' } as any),
      new TextLayer({
        id: 'actions', data: markers, getPosition: (d: any) => d.pos, getText: (d: any) => d.label, getColor: [255, 255, 255, 255], getSize: 13, getPixelOffset: [0, 24],
        background: true, getBackgroundColor: (d: any) => [...d.color, 230], backgroundPadding: [4, 2], characterSet: 'auto', fontWeight: 700, pickable: true,
      } as any),
    ]
  }, [net, segs, s.perSegment, s.incidents, s.approvals, s.active, s.guarded, rs]) // eslint-disable-line react-hooks/exhaustive-deps

  const center = useMemo(() => netCenter(net), [net])
  const prov = (rs?.provenance ?? 'SIM') as string

  const getTooltip = ({ object, layer }: any) => {
    if (!object) return null
    if (layer.id === 'segments') return object.tip
    if (layer.id === 'risk') {
      const f = Object.entries(object.m.factors ?? {}).map(([k, v]) => `${k}: ${Number(v).toFixed(2)}`).join('\n')
      return `Risk ${(object.m.score ?? 0).toFixed(2)} on ${object.m.segment_id}\n${f}\n[${object.m.provenance ?? 'SIM'}]`
    }
    if (layer.id === 'incidents') return `${object.i.kind} (${object.i.status}${object.i.status === 'SUSPECTED' ? ', hollow pin' : ''}) confidence ${Math.round((object.i.confidence ?? 0) * 100)}%`
    if (layer.id === 'actions') return object.tip
    return null
  }

  return (
    <section className="map" aria-label="Map">
      <div className="mapbadge"><Tag p={prov} /> {offline ? '⚠ Offline: map tiles unavailable, showing road geometry only' : 'road data'}</div>
      <div className="maplegend" aria-label="Congestion legend">
        {Object.entries(LOS).map(([k, v]) => <span key={k}><i style={{ background: `rgb(${v.color})` }} />{v.label}</span>)}
        <span><i style={{ border: '1px dashed #ccc' }} />dashed = predicted 10 min</span>
        <span>◯ ? suspected</span><span>● ! confirmed</span>
      </div>
      {!net ? <div style={{ padding: 16 }}>Loading network…</div> : (
        <DeckGL key="deck" initialViewState={{ ...center, zoom: 14, pitch: 0, bearing: 0 }} controller layers={layers} getTooltip={getTooltip as any}>
          <Map mapStyle={STYLE} attributionControl={true} onError={() => setOffline(true)} onData={e => { if ((e as any).tile) setOffline(false) }} />
        </DeckGL>
      )}
    </section>
  )
}
