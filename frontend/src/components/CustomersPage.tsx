import { useLiveRead } from '../utils/useLiveRead'
import { useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { Search, RefreshCw, Upload, ChevronDown, ChevronRight, AlertTriangle, Phone } from 'lucide-react'
import { apiFetch, uploadFile } from '../utils/api'
import { useBackend } from '../utils/backendState'
import PhoneInput from './PhoneInput'

interface Status { key: 'active' | 'due' | 'expired' | 'renewed' | 'unknown', label: string, days?: number }
interface Card {
  key: string
  mobile: string
  names: string[]
  policies: number
  next_due: string
  next_status: Status | null
  terms?: { date: string, status: Status }[]
  flags: string[]
}
interface Policy {
  policy_no: string
  product: string
  proposer_name: string
  category: string
  premium: string
  sum_insured: string
  to_date: string
  issue_date: string
  dob: string
  claims_paid: string
  payment_term: string
  payment_mode: string
  mobile_source: string
  status: Status
  history: (Partial<Policy> & { policy_no: string, known: boolean })[]
  endorsements: { endorsement_no: string, type: string, date: string }[]
  members?: { label: string, name: string, relation: string, dob: string }[]
}
interface Detail { mobile: string, names: string[], policies: Policy[], flags: string[] }
interface Summary { customers: number, policies: number, due_30_days: number, renewed_30_days: number, no_mobile: number, last_update: string }

const BADGE: Record<Status['key'], string> = {
  active: 'badge-green', due: 'badge-amber', expired: 'badge-red', renewed: 'badge-blue', unknown: 'badge-grey',
}
// local date (not UTC: at 2 am in India it's still yesterday in UTC)
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const plusDays = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return iso(d) }
// '2026-10-20' → '20 Oct 2026'
const nice = (s?: string) => {
  if (!s) return '—'
  const d = new Date(s + 'T00:00:00')
  return isNaN(d.getTime()) ? s : d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
}
const rupees = (s?: string) => (s ? '₹' + Number(s).toLocaleString('en-IN') : '—')
const phone = (m: string) => (m ? `+91 ${m.slice(0, 5)} ${m.slice(5)}` : '')

export type CustomerFilter = 'all' | 'week' | 'month' | 'lapsed'
const FILTERS: [CustomerFilter, string][] = [['all', 'All'], ['week', 'Due this week'], ['month', 'Due in 30 days'],
                                            ['lapsed', 'Lapsed, not renewed']]
const matches = (st: Status, f: CustomerFilter) => {
  if (f === 'week') return st.key === 'due' && (st.days ?? 99) <= 7
  if (f === 'month') return st.key === 'due'
  if (f === 'lapsed') return st.key === 'expired' && (st.days ?? -999) >= -30
  return true
}

function matchingCards(cards: Card[], filter: CustomerFilter) {
  if (filter === 'all') return cards
  return cards.flatMap(c => {
    const terms = c.terms ?? (c.next_status ? [{ date: c.next_due, status: c.next_status }] : [])
    const matching = terms.filter(t => matches(t.status, filter))
    if (!matching.length) return []
    return [{ ...c, next_status: matching[0].status, next_due: matching[0].date }]
  })
}

/** The customer book: every customer and policy, kept up to date from the portal. */
export default function CustomersPage({ filter = 'all', onFilter }: { filter?: CustomerFilter, onFilter?: (f: CustomerFilter) => void }) {
  const { status } = useBackend()
  const [summary, setSummary] = useState<Summary | null>(null)
  const [cards, setCards] = useState<Card[]>([])
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState('')
  const [detail, setDetail] = useState<Detail | null>(null)
  const [from, setFrom] = useState(iso(new Date()))
  const [to, setTo] = useState(plusDays(90))
  const [note, setNote] = useState('')
  const [error, setError] = useState('')
  const [uploading, setUploading] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const [limit, setLimit] = useState(100)
  const shown = matchingCards(cards, filter)
  const running = !!status?.running
  const bookRunning = running && status?.mode === 'book'
  const { refresh, connected } = useBackend()
  const list = useLiveRead(`/api/customers?q=${encodeURIComponent(query)}`, (d: { summary: Summary, customers: Card[] }) => {
    setSummary(d.summary)
    setCards(d.customers || [])
  }, 250)
  const card = useLiveRead(open ? `/api/customers/${encodeURIComponent(open)}` : '', setDetail)
  const openCard = (key: string) => {
    setOpen(open === key ? '' : key)
    setDetail(null)
  }

  const updateBook = async () => {
    setError(''); setNote('')
    try {
      const d = await (await apiFetch('/api/run', { method: 'POST', body: JSON.stringify({ mode: 'book', from_date: from, to_date: to }) })).json()
      if (d.status === 'started') setNote('Reading customers from the portal — nothing is sent. You can leave this page; it carries on.')
      else setError(d.message || d.detail || 'Could not start')
    } catch { setError('Could not reach the server.') }
  }

  const upload = async (file: File) => {
    setError(''); setNote(''); setUploading(true)
    try {
      const d = await uploadFile('/api/customers/report', file)
      setNote(`Premium report added: ${d.added} new and ${d.updated} updated policies, ${d.renewals_linked} renewal(s) linked`
              + (d.mobiles_carried ? `, ${d.mobiles_carried} mobile number(s) carried forward` : '') + '.')
      refresh()
    } catch (e: any) {
      setError(e.message || 'Could not read that file')
    } finally {
      setUploading(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  return (
    <motion.div className="stack" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      {(list.failed || card.failed) && <div className="banner banner-warn" role="alert">Customer data may be out of date. <button className="outline-btn btn-sm" onClick={refresh}>Retry</button></div>}
      {error && <div className="banner banner-err"><AlertTriangle size={18} color="#ad3340" /><div className="grow"><div className="title">{error}</div></div></div>}
      {note && <div className="banner banner-ok"><div className="grow"><div className="title">{note}</div></div></div>}

      <div className="stat-grid">
        {[['Customers', summary?.customers, 'mobile numbers'], ['Policies', summary?.policies, 'current terms'],
          ['Due in 30 days', summary?.due_30_days, 'not renewed yet'], ['Renewed', summary?.renewed_30_days, 'last 30 days'],
          ['No mobile yet', summary?.no_mobile, 'new policies']].map(([label, value, sub]) => (
          <div key={label as string} className="glass-card stat-card compact">
            <div className="stat-header">{label}</div>
            <div className="stat-value">{value ?? '—'}</div>
            <div className="stat-sub">{sub}</div>
          </div>
        ))}
      </div>

      <div className="action-grid">
        <div className="glass-card action-card">
          <h4>Update customer book</h4>
          <p className="desc">Reads every customer due in these dates from the portal — mobile, plan, cover, date of birth and
            the renewal notice. <b>Nothing is sent</b>, and your current send list isn't touched.</p>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input className="input-field" type="date" value={from} onChange={e => setFrom(e.target.value)} style={{ flex: 1, minWidth: 140 }} />
            <input className="input-field" type="date" value={to} min={from} onChange={e => setTo(e.target.value)} style={{ flex: 1, minWidth: 140 }} />
          </div>
          <button className="premium-btn" onClick={updateBook} disabled={!connected || running || !from || !to || from > to}
            style={{ display: 'flex', alignItems: 'center', gap: 8, alignSelf: 'flex-start' }}>
            <RefreshCw size={16} className={bookRunning ? 'spin' : ''} />
            {bookRunning ? `Reading… ${status?.progress?.done || 0} customers` : running ? 'Another run is going' : 'Read from portal'}
          </button>
          <span className="desc" style={{ fontSize: '0.8rem' }}>Up to 3 months at a time. Start with the next 3 months, then add one more month each month.</span>
        </div>
        <div className="glass-card action-card">
          <h4>Add the premium report</h4>
          <p className="desc">Download the premium report from the portal's report section and add it here (.xlsx, .xls or .csv).
            Renewed policies are linked to last year's, so you see who renewed and their next due date.</p>
          <input ref={fileRef} type="file" accept=".xlsx,.xls,.xlsm,.csv" hidden
            onChange={e => e.target.files?.[0] && upload(e.target.files[0])} />
          <button className="outline-btn" onClick={() => fileRef.current?.click()} disabled={uploading}
            style={{ display: 'flex', alignItems: 'center', gap: 8, alignSelf: 'flex-start' }}>
            <Upload size={16} /> {uploading ? 'Reading the report…' : 'Upload premium report'}
          </button>
          {summary?.last_update && <span className="desc" style={{ fontSize: '0.8rem' }}>Book last updated {nice(summary.last_update.slice(0, 10))}</span>}
        </div>
      </div>

      <section>
        <div className="section-head" style={{ gap: 12 }}>
          <span className="section-title">Customers ({shown.length})</span>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {FILTERS.map(([id, label]) => (
              <button key={id} className={filter === id ? 'premium-btn btn-sm' : 'outline-btn btn-sm'} onClick={() => { setLimit(100); onFilter?.(id) }}>
                {label}{id !== 'all' ? ` (${matchingCards(cards, id).length})` : ''}
              </button>
            ))}
          </div>
          <div className="search-box" style={{ position: 'relative', flex: 1, maxWidth: 360, marginLeft: 'auto' }}>
            <Search size={16} style={{ position: 'absolute', left: 12, top: '50%', transform: 'translateY(-50%)', color: 'var(--text-muted)' }} />
            <input className="input-field" placeholder="Name, mobile or policy number" value={query} onChange={e => { setLimit(100); setQuery(e.target.value) }} />
          </div>
        </div>
        {filter !== 'all' && !!shown.length && <p className="desc" style={{ marginBottom: 12 }}>
          Each number appears once. The date shown is the first matching renewal. Expand a number to see all its policies.
        </p>}
        {shown.length === 0 && !list.failed && (
          <div className="glass-card" style={{ padding: '1.25rem', color: 'var(--text-muted)' }}>
            {query ? 'No customer matches that.' : cards.length ? 'Nobody in this group right now.'
              : 'The book is empty — use "Read from portal" above to fill it with the next 3 months of customers.'}
          </div>
        )}
        <div className="glass-card" style={{ padding: 0, overflow: 'hidden', display: shown.length ? 'block' : 'none' }}>
          {shown.slice(0, limit).map(c => (
            <div key={c.key} style={{ borderBottom: '1px solid var(--border-color, rgba(23, 57, 79, 0.06))' }}>
              <button onClick={() => openCard(c.key)}
                style={{ all: 'unset', boxSizing: 'border-box', width: '100%', cursor: 'pointer', padding: '0.8rem 1.1rem',
                         display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                {open === c.key ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                <span style={{ minWidth: 130, fontVariantNumeric: 'tabular-nums' }}>
                  {c.mobile ? phone(c.mobile) : <span className="badge badge-grey">No mobile yet</span>}
                </span>
                <span className="grow" style={{ fontWeight: 500 }}>{c.names.join(', ') || '—'}</span>
                <span className="desc" style={{ fontSize: '0.85rem' }}>{c.policies} polic{c.policies === 1 ? 'y' : 'ies'}</span>
                {c.next_status && <span className={`badge ${BADGE[c.next_status.key]}`}>{c.next_status.label} · {nice(c.next_due)}</span>}
                {c.flags.length > 0 && <AlertTriangle size={16} color="#925006" aria-label="Needs checking" />}
              </button>
              {open === c.key && (
                <div style={{ padding: '0 1.1rem 1rem 2.6rem', display: 'grid', gap: 12 }}>
                  {!detail && <span className="desc">Loading…</span>}
                  {detail?.flags.map(f => <div key={f} className="badge badge-amber" style={{ alignSelf: 'start' }}>{f}</div>)}
                  {detail?.policies.map(p => <PolicyBlock key={p.policy_no} p={p} needsMobile={!detail.mobile}
                    onMobileSet={() => { refresh(); setOpen(''); setDetail(null) }} />)}
                </div>
              )}
            </div>
          ))}
        </div>
        {shown.length > limit && <button className="outline-btn" style={{ margin: '12px auto' }} onClick={() => setLimit(n => n + 100)}>
          Show more ({shown.length - limit} remaining)
        </button>}
      </section>
    </motion.div>
  )
}

function PolicyBlock({ p, needsMobile, onMobileSet }: { p: Policy, needsMobile: boolean, onMobileSet: () => void }) {
  const [mobile, setMobile] = useState('')
  const [err, setErr] = useState('')
  const save = async () => {
    setErr('')
    try {
      const res = await apiFetch(`/api/customers/policy/${encodeURIComponent(p.policy_no)}/mobile`, { method: 'POST', body: JSON.stringify({ mobile }) })
      if (res.ok) onMobileSet(); else setErr((await res.json()).detail || 'Could not save')
    } catch { setErr('Could not save the mobile number. Check your connection.') }
  }
  const row = (label: string, value: React.ReactNode) => (
    <div style={{ display: 'flex', gap: 8, fontSize: '0.88rem' }}>
      <span style={{ color: 'var(--text-muted)', minWidth: 110 }}>{label}</span><span>{value}</span>
    </div>
  )
  return (
    <div className="glass-card" style={{ padding: '0.9rem 1rem', display: 'grid', gap: 6 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <b>{p.product || 'Policy'}</b>
        <span className={`badge ${BADGE[p.status.key]}`}>{p.status.label}</span>
        {p.category && <span className="badge badge-grey">{p.category}</span>}
      </div>
      {row('Policyholder', p.proposer_name || '—')}
      {row('Policy no', <span style={{ fontVariantNumeric: 'tabular-nums' }}>{p.policy_no}</span>)}
      {row('Due date', nice(p.to_date))}
      {row('Premium', rupees(p.premium))}
      {row('Cover', rupees(p.sum_insured))}
      {p.dob && !p.members?.length && row('Date of birth', p.dob)}
      {!!p.members?.length && row('Insured', (
        <div style={{ display: 'grid', gap: 2 }}>
          {p.members.map(m => (
            <span key={m.label}>
              {m.name ? m.name.replace(/\b\w+/g, w => w[0] + w.slice(1).toLowerCase()) : m.label}
              <span style={{ color: 'var(--text-muted)' }}> · {m.relation ? m.relation[0] + m.relation.slice(1).toLowerCase() : '—'}
                {' · '}{m.dob ? `DOB ${nice(m.dob)}` : 'no date of birth'}</span>
            </span>
          ))}
        </div>
      ))}
      {p.claims_paid && row('Claims paid', rupees(p.claims_paid))}
      {(p.payment_term || p.payment_mode) && row('Payment', [p.payment_term && `${p.payment_term} yr term`, p.payment_mode].filter(Boolean).join(' · '))}
      {p.history.length > 0 && row('Earlier terms', p.history.map(h => h.known
        ? `${h.policy_no} (due ${nice(h.to_date)}${h.premium ? `, ${rupees(h.premium)}` : ''})` : h.policy_no).join(' ← '))}
      {p.endorsements.length > 0 && row('Endorsements', p.endorsements.map(e => `${e.type || 'Change'}${e.date ? ` (${nice(e.date)})` : ''}`).join(', '))}
      {needsMobile && (
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 6 }}>
          <Phone size={15} color="var(--text-muted)" />
          <span className="desc" style={{ fontSize: '0.85rem' }}>New policy — add the customer's mobile:</span>
          <div style={{ width: 200 }}><PhoneInput value={mobile} onChange={setMobile} /></div>
          <button className="premium-btn btn-sm" onClick={save} disabled={mobile.length !== 10}>Save</button>
          {err && <span style={{ color: '#ad3340', fontSize: '0.85rem' }}>{err}</span>}
        </div>
      )}
    </div>
  )
}
