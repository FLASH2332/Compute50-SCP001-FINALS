import { useEffect, useState } from 'react'

export interface Episode {
  incident_id: string; kind: string | null; verdict: string | null; confounded: boolean
  hour?: number; rain?: boolean; road_class?: string | null; action_kinds?: string[]
}

export function EpisodeList({ episodes }: { episodes: Episode[] }) {
  if (!episodes.length) return <p className="dim">No similar past episodes yet.</p>
  return (
    <ul className="tl">
      {episodes.map(e => (
        <li key={e.incident_id}>
          <b>{e.kind ?? '?'}</b> at {e.hour ?? '?'}h{e.rain ? ', rain' : ''}{e.road_class ? `, ${e.road_class} road` : ''}
          {' '}→ {e.verdict ?? 'no verdict'} {(e.action_kinds ?? []).join(', ')}
          {e.confounded && <span className="chip blocked" title="Another action was active at the same time">⚠ confounded</span>}
        </li>
      ))}
    </ul>
  )
}

export function SimilarEpisodes({ incidentId }: { incidentId: string }) {
  const [eps, setEps] = useState<Episode[] | null>(null)
  useEffect(() => {
    let live = true
    fetch(`/api/playbook/similar/${encodeURIComponent(incidentId)}`)
      .then(r => (r.ok ? r.json() : []))
      .catch(() => [])
      .then(b => live && setEps(b))
    return () => { live = false }
  }, [incidentId])
  return (
    <>
      <h4>Similar past episodes</h4>
      {eps === null ? <p className="dim">Loading similar episodes…</p> : <EpisodeList episodes={eps} />}
    </>
  )
}
