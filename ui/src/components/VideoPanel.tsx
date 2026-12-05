import { useEffect, useState } from 'react'
import { api } from '../core/api'
import type { Camera, Clip, PlayResult } from '../types'
import { Tag } from './bits'

const VIDEO_EXT = /\.(mp4|webm|ogg|mov)(\?|$)/i

export function ClipView({ clip }: { clip: Clip }) {
  const s = clip.summary ?? {}
  const url = clip.media_url
  // `/api/clips/<id>/media` has no extension, so try it as an image and fall back to a video player
  // if it isn't one (every clip today is a still photo; a <video> element showed nothing for them)
  const [asVideo, setAsVideo] = useState(() => url != null && VIDEO_EXT.test(url))
  useEffect(() => { setAsVideo(url != null && VIDEO_EXT.test(url)) }, [url])
  return (
    <div className="clipview">
      {url == null
        ? <div className="clip-missing" role="status">media not downloaded</div>
        : asVideo
          ? <video src={url} controls muted loop playsInline aria-label={`clip ${clip.clip_id}`} />
          : <img src={url} alt={`clip ${clip.clip_id}`} onError={() => setAsVideo(true)} />}
      <p className="note">clip from {clip.source}, not filmed at this camera</p>
      <div className="dim">
        Model output <Tag p="SYNTHETIC" />: crash confidence {s.crash_confidence == null ? 'n/a' : s.crash_confidence.toFixed(2)}
        , stopped vehicles {s.stopped_vehicles ?? 'n/a'}
        {s.counts_by_class && Object.keys(s.counts_by_class).length > 0 && <>, {Object.entries(s.counts_by_class).map(([k, v]) => `${v} ${k}`).join(', ')}</>}
      </div>
      <div className="dim">Credit: {clip.credit} · Licence: {clip.licence}</div>
    </div>
  )
}

/** Pick a camera (map or list) and a clip, press Play: the simulation gets an event on a road that camera watches. */
export function VideoPanel({ cameras, clips, selected, onSelect }: { cameras: Camera[]; clips: Clip[]; selected: string | null; onSelect: (id: string | null) => void }) {
  const [clipId, setClipId] = useState<string>('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; r?: PlayResult; error?: string; kind?: string } | null>(null)
  const clip = clips.find(c => c.clip_id === clipId)
  const cam = cameras.find(c => c.id === selected)

  const play = async () => {
    if (!cam || !clip) return
    setBusy(true)
    const res = await api.play(cam.id, clip.clip_id)
    setBusy(false)
    setResult(res.status === 200 && res.body?.status === 'played'
      ? { ok: true, r: res.body, kind: clip.kind }
      : { ok: false, error: res.body?.detail ? String(res.body.detail) : `failed (${res.status})` })
  }

  return (
    <section className="side-panel video" aria-label="Demo video">
      <h3>Demo video <span className="dim">camera + clip</span></h3>
      <label>Camera
        <select value={selected ?? ''} onChange={e => { onSelect(e.target.value || null); setResult(null) }}>
          <option value="">pick on the map or here…</option>
          {cameras.map(c => <option key={c.id} value={c.id}>{c.id} ({c.source === 'osm' ? 'OSM' : 'placed'}{c.zone ? `, ${c.zone}` : ''})</option>)}
        </select>
      </label>
      <label>Clip
        <select value={clipId} onChange={e => { setClipId(e.target.value); setResult(null) }}>
          <option value="">pick a clip…</option>
          {clips.map(c => <option key={c.clip_id} value={c.clip_id}>{c.clip_id} ({c.kind})</option>)}
        </select>
      </label>
      {cameras.length === 0 && <div className="dim">No cameras loaded.</div>}
      {clip && <ClipView clip={clip} />}
      <div className="row">
        <button onClick={() => void play()} disabled={!cam || !clip || busy}>{busy ? 'Playing…' : '▶ Play'}</button>
        {cam && <span className="dim">{cam.source === 'osm' ? 'OSM camera' : 'placed camera'} watching {cam.sees.length} road{cam.sees.length === 1 ? '' : 's'}</span>}
      </div>
      {result && (result.ok
        ? <div className="ok" role="status">
            {result.r?.event
              ? <>The simulation now has {result.kind === 'pothole' ? 'a pothole' : 'a crash'} on the road this camera watches{result.r.segment_id ? ` (${result.r.segment_id})` : ''}.</>
              : <>Played. This clip did not create an event.</>}
            {result.r?.note && <div className="dim">{result.r.note}</div>}
          </div>
        : <div className="err" role="alert">{result.error}</div>)}
    </section>
  )
}
