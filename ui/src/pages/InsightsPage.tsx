import type { State } from '../core/store'
import { ForecastChart } from '../components/ForecastChart'
import { InsightFigures } from '../components/Kpi'
import { LivePanel } from '../components/LivePanel'
import { LearningTab } from '../learning/LearningTab'
import { PageHead } from './PageHead'

export function InsightsPage({ s }: { s: State }) {
  return (
    <main className="page page-scroll">
      <PageHead title="Insights" about="Where traffic is heading, how real roads compare, and what the system has learned." />
      <InsightFigures s={s} />
      <div className="columns">
        <section className="panel"><h3>Forecast: speed in the next 15 minutes</h3><ForecastChart s={s} /></section>
        <LivePanel />
      </div>
      <section className="panel"><LearningTab /></section>
    </main>
  )
}
