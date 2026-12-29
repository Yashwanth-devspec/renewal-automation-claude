import { AlertCircle, CheckCircle2, ListChecks } from 'lucide-react'

/** One thing a person has to do today, in the Worker's words (cloud/src/health.ts). */
export type CheckItem = { id: string, level: 'stop' | 'act', text: string, action: string, tab: 'plan' | 'queue' | 'followups' | 'scrape' | 'settings' | null }

const OPEN: Record<NonNullable<CheckItem['tab']>, string> = {
  plan: 'Open Plan calls', queue: 'Open Call queue', followups: 'Open Follow-ups', scrape: 'Scrape again', settings: 'Open Voice settings',
}

/** The first thing to read each day: either nothing to do, or exactly what to do. */
export default function TodaysCheck({ items, onOpen }: { items: CheckItem[], onOpen: (tab: NonNullable<CheckItem['tab']>) => void }) {
  if (!items.length) {
    return <div id="todays-check" className="banner banner-ok"><CheckCircle2 size={16} /> Today's check: all good. Calling is working and nobody due today or tomorrow is waiting for a call.</div>
  }
  return (
    <section id="todays-check" className="glass-card settings-section">
      <h3 style={{ margin: 0 }}><ListChecks size={18} color="#925006" /> Today's check ({items.length} to do)</h3>
      <ul className="todays-check">
        {items.map(i => (
          <li key={i.id}>
            <AlertCircle size={18} color={i.level === 'stop' ? '#ad3340' : '#925006'} aria-hidden="true" />
            <div><b>{i.level === 'stop' ? 'Calling problem: ' : ''}{i.text}</b><div className="row-sub">{i.action}</div></div>
            {i.tab && <button className="outline-btn btn-sm" onClick={() => onOpen(i.tab!)}>{OPEN[i.tab]}</button>}
          </li>
        ))}
      </ul>
    </section>
  )
}
