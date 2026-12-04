import type { State } from '../core/store'

export function MapView({ s }: { s: State }) {
  return <section className="map" aria-label="Map">Map: {s.net ? Object.keys(s.net.segments).length : 0} segments loaded</section>
}
