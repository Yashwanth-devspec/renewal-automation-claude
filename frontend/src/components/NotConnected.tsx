import type { ReactNode } from 'react'
import { AUTO_TRIES, contactGroups, day, dueText, groupName, maxTries, rupees, seenText, totalPremium, when, type PlanPolicy } from '../utils/calls'

type Props<T extends PlanPolicy> = {
  /** Contacts that can be called now, each with every policy its one call will cover. */
  ready: T[][]
  /** Called before, but something must happen first. */
  blocked: PlanPolicy[]
  ticked: Set<string>
  onTick: (rows: PlanPolicy[], on: boolean) => void
  callButton: (rows: T[]) => ReactNode
  onScrape: () => void
  onQueue: () => void
  onVerify: () => void
}

function NextStep({ p, onScrape, onQueue, onVerify }: { p: PlanPolicy } & Pick<Props<PlanPolicy>, 'onScrape' | 'onQueue' | 'onVerify'>) {
  switch (p.reason) {
    case 'portal_old':
    case 'portal_missing':
      return <><div>{p.reason === 'portal_old' ? 'Portal check is too old' : 'Missing from the last portal check'}</div>
        <div className="row-sub">{seenText(p)}</div><button className="outline-btn btn-sm" onClick={onScrape}>Scrape first</button></>
    case 'contact_today':
      return <>{p.ready_at ? `Ready after ${when(p.ready_at)}` : p.history?.last === 'waiting' ? 'Waiting for the result' : 'Called today. Ready on another day'}</>
    case 'retry_scheduled':
      return <><div>{p.ready_at ? `Next try booked: ${when(p.ready_at)}` : 'Next try booked'}</div><button className="link-btn" onClick={onQueue}>Review queue</button></>
    case 'in_active_batch':
      return <><div>Already in an open batch</div><button className="link-btn" onClick={onQueue}>Review queue</button></>
    case 'call_status_unknown':
      return <><div>No result came back for the last call</div><button className="link-btn" onClick={onVerify}>Settle it in Follow-ups</button></>
    case 'greeting_cuts':
      return <><b>Dad should call</b><div className="row-sub">AI calls stop after 2 calls end in the greeting</div></>
    case 'attempts':
      return <><b>Dad should call</b><div className="row-sub">All {maxTries([p])} tries are used</div></>
    default:
      return <>{(p.reason ?? '').replaceAll('_', ' ')}</>
  }
}

/** Customers we called without getting an answer. They stay here, with what happened, until they are reached or renew. */
export default function NotConnected<T extends PlanPolicy>({ ready, blocked, ticked, onTick, callButton, onScrape, onQueue, onVerify }: Props<T>) {
  const readyNos = new Set(ready.flatMap(g => g.map(p => p.policy_no)))
  // Another policy on a mobile that can be called is told on that contact's row, never as a second row.
  const contacts = contactGroups<PlanPolicy>([...ready.flat(), ...blocked])
    .sort((a, b) => (a[0].to_date ?? '').localeCompare(b[0].to_date ?? ''))
  if (!contacts.length) return null
  const allTicked = ready.length > 0 && ready.every(g => g.every(p => ticked.has(p.policy_no)))
  return (
    <div id="not-connected" className="plan-group">
      <div className="reason-head">
        <div><b>Not connected ({contacts.length})</b>
          <div className="desc">Called, but no clear answer yet. Nobody here is ticked for you: choose who to call again.</div></div>
        {ready.length > 0 && <button className="outline-btn btn-sm" onClick={() => onTick(ready.flat(), !allTicked)}>
          {allTicked ? 'Untick all' : `Select all ready (${ready.length})`}</button>}
      </div>
      <div className="call-table"><table>
        <thead><tr><th style={{ width: 36 }} /><th>Customer</th><th>Due</th><th>Premium</th><th>Tries</th><th>Remarks</th><th>Next step</th></tr></thead>
        <tbody>
          {contacts.map(rows => {
            const callable = ready.find(g => readyNos.has(rows[0].policy_no) && g.some(p => p.policy_no === rows[0].policy_no))
            const waiting = rows.filter(p => !readyNos.has(p.policy_no))
            const main = [...rows].sort((a, b) => (b.history?.dialled ?? 0) - (a.history?.dialled ?? 0))[0]
            const tries = Math.max(...rows.map(p => p.tries ?? 0))
            const attempts = main.history?.attempts ?? []
            const last = attempts[attempts.length - 1]
            return (
              <tr key={rows[0].policy_no}>
                <td>{callable && <input type="checkbox" aria-label={`Call ${rows[0].name} again`} checked={callable.every(p => ticked.has(p.policy_no))}
                  onChange={e => onTick(callable, e.target.checked)} />}</td>
                <td><b>{groupName(rows)}</b>
                  {rows.length > 1 ? <details className="policy-detail"><summary>{rows.length} policies · one contact</summary>
                    {rows.map(p => <div key={p.policy_no}>{p.name} · {p.product || p.policy_no} · {day(p.to_date ?? null)} · {rupees(p.premium ?? '')}</div>)}</details>
                    : <div className="row-sub">{rows[0].product || rows[0].policy_no}</div>}</td>
                <td className="nowrap">{day(rows[0].to_date ?? null)}{rows[0].to_date && <div className="row-sub">{dueText(rows[0].to_date)}</div>}</td>
                <td>{rupees(totalPremium(rows))}</td>
                <td className="nowrap">{tries} of {maxTries(rows)}</td>
                <td className="remark"><div>{main.history?.remark}</div>
                  {last && <div className="row-sub">Last call: {when(last.at)}</div>}
                  {attempts.length > 1 && <details className="policy-detail"><summary>All tries</summary>
                    {attempts.map(a => <div key={a.at}>{when(a.at)} · {a.remark}{a.seconds && !a.remark.includes(' sec)') ? ` (${Math.round(a.seconds)} sec)` : ''}</div>)}</details>}</td>
                <td>{callable
                  ? <><div>{tries >= AUTO_TRIES ? 'Ready · extra try' : 'Ready'}</div>{callButton(callable)}
                    {waiting.map(p => <div key={p.policy_no} className="row-sub">{p.product || p.policy_no}: not in this call</div>)}</>
                  : <NextStep p={waiting.find(p => p.reason?.startsWith('portal_')) ?? main} onScrape={onScrape} onQueue={onQueue} onVerify={onVerify} />}</td>
              </tr>
            )
          })}
        </tbody>
      </table></div>
    </div>
  )
}
