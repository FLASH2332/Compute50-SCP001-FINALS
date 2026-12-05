import type { State } from '../core/store'
import { ReportsTab } from '../components/ReportsTab'
import { PageHead } from './PageHead'

export function ReportsPage({ s }: { s: State }) {
  return (
    <main className="page page-scroll">
      <PageHead title="Reports" about="What people tell us. A report is checked against sensors before anything is done." />
      <section className="panel"><ReportsTab s={s} /></section>
    </main>
  )
}
