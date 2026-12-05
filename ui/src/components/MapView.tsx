import { useMemo, useState } from 'react'
import DeckGL from '@deck.gl/react'
import { PathLayer, PolygonLayer, ScatterplotLayer, TextLayer } from '@deck.gl/layers'
import { PathStyleExtension } from '@deck.gl/extensions'
import { Map } from 'react-map-gl/maplibre'
import 'maplibre-gl/dist/maplibre-gl.css'
import type { State } from '../core/store'
import { actionTarget } from '../core/cards'
import { filterSegments, LOS, locate, losFromSpeed, losInfo, netCenter } from '../core/net'
import { isStale } from '../core/time'
import type { Camera } from '../types'
import { PROV_HELP, Tag } from './bits'

const STYLE: any = {
  version: 8,
  sources: { osm: { type: 'raster', tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], tileSize: 256, maxzoom: 19, attribution: '© OpenStreetMap contributors' } },
  // dark background stays visible when tiles cannot load (offline fallback)
  layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#1A1D21' } }, { id: 'osm', type: 'raster', source: 'osm', paint: { 'raster-opacity': 0.5, 'raster-saturation': -0.75, 'raster-brightness-max': 0.85 } }],
}
const GREY: [number, number, number] = [110, 115, 125]
const AMBER: [number, number, number] = [227, 160, 8]
const GREEN: [number, number, number] = [63, 185, 80]
const RED: [number, number, number] = [248, 81, 73]

const CONE_M = 70, CONE_HALF_DEG = 28
const CAM_OSM: [number, number, number] = [160, 170, 255]
const CAM_PLACED: [number, number, number] = [255, 190, 110]
export const CAM_TIP = 'A pin means someone mapped a camera, not that it works.'
// short words for the map legend; the full sentence (PROV_HELP) is the tooltip
const PROV_SHORT: Record<string, string> = { REAL: 'measured', SIM: 'simulated', SYNTHETIC: 'estimated' }

/** Wedge polygon (lon/lat) of the view cone for a camera with a known direction (degrees clockwise from north). */
export function viewCone(c: Camera): [number, number][] | null {
  if (c.direction_deg == null) return null
  const kLat = 111_320, kLon = 111_320 * Math.cos(c.lat * Math.PI / 180)
  const pt = (deg: number): [number, number] => { const r = deg * Math.PI / 180; return [c.lon + CONE_M * Math.sin(r) / kLon, c.lat + CONE_M * Math.cos(r) / kLat] }
  const d = c.direction_deg
  return [[c.lon, c.lat], pt(d - CONE_HALF_DEG), pt(d - CONE_HALF_DEG / 2), pt(d), pt(d + CONE_HALF_DEG / 2), pt(d + CONE_HALF_DEG)]
}

interface Seg { id: string; path: [number, number][]; los?: string; stale: boolean; free: number; speed?: number; tip: string }

export function MapView({ s, cameras = [], selectedCamera = null, onPickCamera }: { s: State; cameras?: Camera[]; selectedCamera?: string | null; onPickCamera?: (id: string) => void }) {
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
    const cams = cameras.filter(c => c.lon != null && c.lat != null)
    const cones = cams.map(c => ({ c, poly: viewCone(c) })).filter(x => x.poly)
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
      new PolygonLayer({
        id: 'cam-cones', data: cones, getPolygon: (d: any) => d.poly, pickable: false, stroked: true, lineWidthMinPixels: 1,
        getFillColor: (d: any) => [...(d.c.source === 'osm' ? CAM_OSM : CAM_PLACED), d.c.id === selectedCamera ? 90 : 40] as any,
        getLineColor: (d: any) => [...(d.c.source === 'osm' ? CAM_OSM : CAM_PLACED), 160] as any,
        updateTriggers: { getFillColor: [selectedCamera] },
      } as any),
      new ScatterplotLayer<Camera>({
        id: 'cam-pins', data: cams, pickable: true, getPosition: d => [d.lon, d.lat], radiusUnits: 'pixels', stroked: true, lineWidthUnits: 'pixels',
        getRadius: d => (d.id === selectedCamera ? 9 : 6),
        // OSM: filled blue-violet disc; placed: hollow amber ring
        filled: true, getFillColor: d => (d.source === 'osm' ? [...CAM_OSM, 255] : [...CAM_PLACED, 60]) as any,
        getLineColor: d => (d.id === selectedCamera ? [255, 255, 255, 255] : d.source === 'osm' ? [20, 24, 40, 255] : [...CAM_PLACED, 255]) as any,
        getLineWidth: d => (d.source === 'placed' || d.id === selectedCamera ? 2 : 1),
        updateTriggers: { getRadius: [selectedCamera], getLineColor: [selectedCamera] },
      }),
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
  }, [net, segs, s.perSegment, s.incidents, s.approvals, s.active, s.guarded, rs, cameras, selectedCamera]) // eslint-disable-line react-hooks/exhaustive-deps

  const center = useMemo(() => netCenter(net), [net])
  // one object per network: a fresh object each render can make deck.gl re-apply the starting view
  const initialView = useMemo(() => ({ ...center, zoom: 14, pitch: 0, bearing: 0 }), [center])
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
    if (layer.id === 'cam-pins') return `Camera ${object.id} (${object.source === 'osm' ? 'OSM' : 'placed'}${object.direction_deg == null ? ', direction unknown' : `, facing ${Math.round(object.direction_deg)}°`})\n${CAM_TIP}\n© OpenStreetMap contributors`
    return null
  }

  return (
    <section className="map" aria-label="Map">
      <div className="mapbadge"><Tag p={prov} /> {offline ? '⚠ Offline: map tiles unavailable, showing road geometry only' : 'road data'}</div>
      <div className="maplegend" aria-label="Map legend">
        <div className="legend-row" aria-label="Congestion legend">
          {Object.entries(LOS).map(([k, v]) => <span key={k}><i style={{ background: `rgb(${v.color})` }} />{v.label}</span>)}
          <span><i className="dash" />predicted in 10 min</span>
        </div>
        <div className="legend-row">
          <span>◯ ? suspected</span><span>● ! confirmed</span>
          {cameras.length > 0 && <><span><i className="cam-osm" />OSM camera</span><span><i className="cam-placed" />placed camera</span></>}
        </div>
        <div className="legend-row" aria-label="Provenance legend">
          {(['REAL', 'SIM', 'SYNTHETIC'] as const).map(p => <span key={p} title={PROV_HELP[p]}><Tag p={p} /> {PROV_SHORT[p]}</span>)}
        </div>
        {cameras.length > 0 && <div className="legend-credit">Cameras © OpenStreetMap contributors</div>}
      </div>
      {!net ? <div style={{ padding: 16 }}>Loading network…</div> : (
        <DeckGL key="deck" initialViewState={initialView} controller layers={layers} getTooltip={getTooltip as any}
          onClick={(i: any) => { if (i?.layer?.id === 'cam-pins' && i.object && onPickCamera) onPickCamera(i.object.id) }}>
          <Map mapStyle={STYLE} attributionControl={true} onError={() => setOffline(true)} onData={e => { if ((e as any).tile) setOffline(false) }} />
        </DeckGL>
      )}
    </section>
  )
}
