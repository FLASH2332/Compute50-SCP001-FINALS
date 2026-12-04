import type { State } from '../core/store'

export function Tabs({ s }: { s: State }) {
  return (
    <section className="tabs" aria-label="Details">
      <ul>{s.timeline.slice(-50).reverse().map((t, i) => <li key={i}>{t.text}</li>)}</ul>
    </section>
  )
}
