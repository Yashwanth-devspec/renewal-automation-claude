import RunIssues from './RunIssues'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import {
  PhoneCall, RefreshCw, Send, CheckCircle2, AlertCircle, Copy, Wallet, PhoneIncoming, ListChecks, Clock,
  History, ChevronDown, ChevronRight, Smartphone, FlaskConical,
} from 'lucide-react'
import { voice } from '../utils/api'
import { useBackend } from '../utils/backendState'
import RemoteScreen from './RemoteScreen'

// ── what the cloud helper sends (see cloud/src/api.ts) ──
type Outcome = { disposition: string | null, at: string } | null
type Candidate = {
  portal_seen_at: string
  product?: string
  whatsapp_reminder?: string
  policy_no: string, mobile: string, name: string, display_name: string, premium: string, to_date: string,
  preferred_language: string | null, call_consent: string, last_outcome: Outcome, claimed_paid_but_pending: boolean,
}
type Excluded = { portal_seen_at?: string | null, portal_age_days?: number | null, policy_no: string, name: string, mobile: string, reason: string, to_date?: string, premium?: string }
type BatchPolicy = { mobile?: string, product?: string, batch_status?: string, needs_review?: number, portal_skipped?: boolean, policy_no: string, name: string, premium: string, to_date: string, renewed: number,
  earliest_call_at?: string, call_hold?: string, cycle_attempts: number, next_try_at: string | null, dad_excluded: string | null, last_outcome: Outcome,
  test_outcome?: string | null }
type Batch = {
  id: string, state: string, dad_approval: string, created_at: string, expires_at: string | null,
  approval_url: string | null, fyi_text: string | null,
  progress?: { total: number, completed: number, calling: number, pending: number, skipped: number, failed: number },
  estimated_next_call_at?: string | null,
  estimated_completion_start?: string | null,
  estimated_completion_end?: string | null,
  eta_reason?: string | null,
}
type Payment = { policy_no: string, name: string, mobile: string, premium: string, to_date: string,
  promised_date: string | null, after_expiry: number, source: string, said: string, overdue: boolean }
type Todo = { id: string, kind: string, mobile: string | null, name: string, detail: string, created_at: string }
type RecentCall = { id: string, kind: string, name: string, placed_at: string, connected: number | null,
  duration_sec: number | null, disposition: string | null, summary: string | null, language: string | null,
  needs_review: number, try_no: number | null, test?: boolean }
type Overview = {
  contact_workflow_version?: number,
  payments_due: Payment[], call_back: Todo[], todos: Todo[], recent_calls: RecentCall[],
  month_spend_inr: number, in_flight_spend_inr?: number, pending_calls_est_inr?: number,
  budget_inr: number, cost_per_minute_inr?: number,
  sarvam_balance_inr?: number | null, sarvam_balance_entered_inr?: number | null,
  sarvam_balance_at?: string | null, sarvam_low_balance_inr?: number, sarvam_exhausted_at?: string | null,
  customer_agent_version?: number, dad_agent_version?: number,
  missing_voice_config?: string[],
  test_mode: boolean, last_scrape_at: string | null,
}
type Upcoming = { mobile?: string, product?: string, policy_no: string, name: string, try_no: number, next_try_at: string, slot: string }

function contactGroups<T extends { mobile?: string, policy_no: string }>(rows: T[]): T[][] {
  const groups = new Map<string, T[]>()
  for (const row of rows) {
    const digits = row.mobile?.replace(/\D/g, '') ?? ''
    const key = digits.length === 12 && digits.startsWith('91') ? digits.slice(2) : digits.length === 10 ? digits : row.policy_no
    groups.set(key, [...(groups.get(key) ?? []), row])
  }
  return [...groups.values()]
}
function groupName(rows: { name: string }[]) { return [...new Set(rows.map(r => r.name))].join(' / ') }
function earliest<T extends { to_date: string }>(rows: T[]): T { return [...rows].sort((a,b) => a.to_date.localeCompare(b.to_date))[0] }
function totalPremium(rows: { premium: string }[]) { return rows.reduce((sum,r) => sum + (Number(r.premium.replace(/[,₹\s]/g,'')) || 0), 0) }
function PolicyDetails({ rows }: { rows: { policy_no: string, product?: string, name: string, to_date: string, premium: string }[] }) {
  if (rows.length === 1) return <div className="row-sub">{rows[0].product || rows[0].policy_no}</div>
  return <details className="policy-detail"><summary>{rows.length} policies · one contact</summary>{rows.map(p => <div key={p.policy_no}>{p.name} · {p.product || p.policy_no} · {day(p.to_date)} · {rupees(p.premium)}</div>)}</details>
}
const LANGS: Record<string, string> = { kn: 'Kannada', te: 'Telugu', hi: 'Hindi', en: 'English' }
const OUTCOME: Record<string, string> = {
  will_pay: 'Will pay', already_paid: 'Says paid', send_notice: 'Wants the notice', callback_requested: 'Call back later',
  no_answer: 'No answer', busy: 'Busy', switched_off: 'Switched off', dropped: 'Call dropped',
  question_for_advisor: 'Question for Dad', wants_human: 'Wants Dad', not_renewing: 'Not renewing', complaint: 'Complaint',
  needs_human: 'Needs Dad', wrong_number: 'Wrong number', do_not_call: 'Do not call', not_policyholder: 'Family member',
  result_unknown: 'Unclear',
}
const REASON: Record<string, string> = {
  portal_old: 'Not checked on the portal recently',
  portal_missing: 'Missing from the last check for this expiry date. Payment is unconfirmed. Check the portal again.',
  renewed: 'Already renewed', do_not_call: 'Do not call', wrong_number: 'Wrong number', own_number: 'Our own number',
  invalid_mobile: 'No valid mobile', no_consent: 'Not agreed to calls yet', attempts: '3 tries used', dad_says_paid: 'Dad says paid',
  claims_paid: 'Said they paid', open_promise: 'Promised to pay', past_due: 'Due date passed', too_early: 'Not due yet',
  contact_today: 'Already attempted today or awaiting result', advisor_pending: 'Advisor follow-up pending',
  retry_scheduled: 'Retry already booked (see Upcoming tries)', shared_mobile: 'One number, different names',
}
// Left out, grouped: what each reason means and what (if anything) to do — the ones you can act on first
const REASON_HELP: [string, string][] = [
  ['no_consent', 'Only mark customers who have agreed to receive these calls. It is remembered for every later renewal.'],
  ['shared_mobile', 'This mobile is on policies of different people (an office or agent number?). Call together only if they are one family.'],
  ['wrong_number', 'A call reached the wrong person. Correct the mobile on the portal, then mark it fixed.'],
  ['invalid_mobile', 'The portal has no usable 10-digit mobile for this customer.'],
  ['do_not_call', 'The customer asked not to be called.'],
  ['attempts', 'Called 3 times this renewal without a result — a personal call from Dad works best now.'],
  ['retry_scheduled', 'Another try is already booked — see Upcoming tries.'],
  ['open_promise', 'Promised to pay on a call — see Payments due.'],
  ['claims_paid', 'Said on a call that they paid — waiting for the portal to show it.'],
  ['dad_says_paid', 'Dad marked them as paid.'],
  ['renewed', 'Already renewed — no call needed.'],
  ['own_number', 'Your or Dad\'s own number — never called.'],
]
const BATCH_STATE: Record<string, [string, string]> = {
  awaiting_dad: ['Waiting for Dad', 'badge-amber'], approved: ['Approved — queued', 'badge-blue'],
  calling: ['Calling', 'badge-blue'], done: ['Done', 'badge-green'], cancelled: ['Cancelled', 'badge-grey'],
  expired: ['Link expired', 'badge-red'], stale: ['Stale: scrape again', 'badge-red'],
}
const OPEN_BATCH = ['awaiting_dad', 'approved', 'calling']
const TODO_KIND: Record<string, string> = { send_notice: 'Send notice', verify_number: 'Check number', review_result: 'Review' }

const rupees = (v: string | number) => {
  const n = Number(String(v).replace(/[,₹\s]/g, ''))
  return Number.isFinite(n) && String(v) !== '' ? `₹${Math.round(n).toLocaleString('en-IN')}` : String(v || '')
}
const day = (ymd: string | null) => ymd ? new Date(`${ymd}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) : '—'
const when = (iso: string | null) => iso ? new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' }) : '—'
const todayYmd = () => new Intl.DateTimeFormat('en-CA', {timeZone:'Asia/Kolkata', year:'numeric', month:'2-digit',day:'2-digit'}).format(new Date()) // IST
const daysLeft = (ymd: string) => Math.round((new Date(`${ymd}T00:00:00`).getTime() - new Date(`${todayYmd()}T00:00:00`).getTime()) / 86400000)
const ago = (ms: number) => { const s = Math.max(0, Math.round(ms / 1000)); return s < 10 ? 'just now' : s < 60 ? `${s} s ago` : `${Math.round(s / 60)} min ago` }
const testOutcome = (d: string) => d === 'test_waiting' ? 'ringing / waiting for result' : d === 'test_done' ? 'done' : OUTCOME[d] ?? d
const outcome = (o: Outcome) => (o?.disposition ? `${OUTCOME[o.disposition] ?? o.disposition} (${day(o.at.slice(0, 10))})` : '')

function Section({ id, icon, title, sub, children, right }: { id?: string, icon: React.ReactNode, title: string, sub?: string, children: React.ReactNode, right?: React.ReactNode }) {
  return (
    <section id={id} className="glass-card settings-section">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <h3 style={{ margin: 0 }}>{icon} {title}</h3>
        {right}
      </div>
      {sub ? <p className="sub">{sub}</p> : <div style={{ height: '0.75rem' }} />}
      {children}
    </section>
  )
}

const Empty = ({ text }: { text: string }) => <p className="desc" style={{ margin: '0.5rem 0 0' }}>{text}</p>

const portalDay = (iso: string) => new Date(iso).toLocaleDateString('en-GB', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short',
})
function seenText(row: Excluded) {
  if (!row.portal_seen_at || row.portal_age_days == null) return 'No verified portal date'
  const age = row.portal_age_days
  return `Last seen on the portal ${portalDay(row.portal_seen_at)} (${age === 0 ? 'today' : age === 1 ? 'yesterday' : age + ' days ago'})`
}

export default function CallsPage({ onScrape, onVoiceSettings }: { onVoiceSettings: () => void, onScrape: () => void }) {
  const { status, refreshKey, connected } = useBackend()
  const refreshId = useRef(0)
  const candidateId = useRef(0)
  const firstList = useRef(true)
  const [savingContact, setSavingContact] = useState(false)
  const [syncFailed, setSyncFailed] = useState(false)
  const [readFailed, setReadFailed] = useState(false)
  const [listFailed, setListFailed] = useState(false)
  const [notSetUp, setNotSetUp] = useState('')
  const [loading, setLoading] = useState(true)
  const [syncing, setSyncing] = useState(false)          // portal data going up in the background; lists stay usable
  const [updatedAt, setUpdatedAt] = useState(0)
  const [, setTick] = useState(0)                         // re-render "updated N s ago"
  const [message, setMessage] = useState<{ ok: boolean, text: string } | null>(null)
  const [range, setRange] = useState<[string, string] | null>(null)
  const [cands, setCands] = useState<Candidate[]>([])
  const [excluded, setExcluded] = useState<Excluded[]>([])
  const [ticked, setTicked] = useState<Set<string>>(new Set())
  const [showExcluded, setShowExcluded] = useState<boolean | null>(null)   // null: open it when nobody can be called
  const [batch, setBatch] = useState<{ batch: Batch | null, policies: BatchPolicy[] }>({ batch: null, policies: [] })
  const [ov, setOv] = useState<Overview | null>(null)
  const [upcoming, setUpcoming] = useState<Upcoming[]>([])
  const [busy, setBusy] = useState(false)
  const [screen, setScreen] = useState(false)
  const [openCall, setOpenCall] = useState<string | null>(null)
  const [transcripts, setTranscripts] = useState<Record<string, string>>({})
  const [editingBalance, setEditingBalance] = useState(false)
  const [balanceInput, setBalanceInput] = useState('')
  const [savingBalance, setSavingBalance] = useState(false)
  const [planSearch, setPlanSearch] = useState('')
  const [historyFilter, setHistoryFilter] = useState('all')
  const offline = !connected || readFailed || listFailed
  const workerReady = ov?.contact_workflow_version === 1
  const actionsBlocked = offline || !workerReady

  const say = (ok: boolean, text: string) => setMessage({ ok, text })

  const saveManualBalance = async () => {
    if (offline || !balanceInput.trim()) return
    const val = Number(balanceInput)
    if (!Number.isFinite(val) || val < 0) { say(false, 'Enter a valid non-negative rupee amount.'); return }
    setSavingBalance(true)
    const r = await voice('/settings', 'PUT', { sarvamBalanceInr: val, sarvamBalanceAt: new Date().toISOString() })
    setSavingBalance(false)
    if (!r.ok) { say(false, r.error || 'Could not update Sarvam balance.'); return }
    setEditingBalance(false)
    setBalanceInput('')
    await refresh()
    say(true, 'Manual Sarvam balance updated.')
  }

  const refresh = useCallback(async () => {
    const id = ++refreshId.current
    const [b, o, u] = await Promise.all([
      voice<{ batch: Batch | null, policies: BatchPolicy[] }>('/batch'),
      voice<Overview>('/overview'),
      voice<{ upcoming: Upcoming[] }>('/upcoming'),
    ])
    if (id !== refreshId.current) return o
    setReadFailed(!b.ok || !o.ok || !u.ok)
    if (b.ok) setBatch(b.data)
    if (o.ok) setOv(o.data)
    if (u.ok) setUpcoming(u.data.upcoming || [])
    if (b.ok && o.ok && u.ok) setUpdatedAt(Date.now())
    return o
  }, [])

  const loadCandidates = useCallback(async () => {
    const id = ++candidateId.current
    const c = await voice<{ candidates: Candidate[], excluded: Excluded[], reminder_range?: [string, string] }>('/candidates')
    if (id !== candidateId.current) return c
    setListFailed(!c.ok)
    if (!c.ok) return c
    setRange(c.data.reminder_range ?? null)
    setCands(c.data.candidates || [])
    setExcluded(c.data.excluded || [])
    // Keep opt-outs. A newly eligible policy must be selected deliberately.
    const initial = firstList.current
    firstList.current = false
    const groups = contactGroups(c.data.candidates || [])
    setTicked(prev => new Set(groups.filter(g => initial || g.every(x => prev.has(x.policy_no))).flatMap(g => g.map(x => x.policy_no))))
    return c
  }, [])

  const reloadAll = useCallback(() => Promise.all([loadCandidates(), refresh()]), [loadCandidates, refresh])

  // Send the latest portal data up. Quick when nothing changed (the laptop skips the upload); the lists reload after.
  const syncNow = useCallback(async (force = false) => {
    setSyncing(true)
    const s = await voice<{ unchanged?: boolean }>(force ? '/sync?force=1' : '/sync', 'POST')
    setSyncFailed(!s.ok)
    if (!s.ok) {
      setSyncing(false)
      if (s.status === 503) setNotSetUp(s.error)
      else say(false, `Couldn't send the latest policies: ${s.error}`)
      return
    }
    if (force || !s.data?.unchanged) await reloadAll()
    setSyncing(false)
  }, [reloadAll])

  // On open: show what the cloud helper has straight away, then bring it up to date in the background
  const openPage = useCallback(async () => {
    setLoading(true)
    const [c] = await reloadAll()
    if (!c.ok && c.status === 503) {
      setNotSetUp(c.error)
      setLoading(false)
      return
    }
    setNotSetUp('')
    setLoading(false)
    syncNow()
  }, [reloadAll, syncNow])

  const opened = useRef(false)
  useEffect(() => {
    if (!opened.current) { opened.current = true; void openPage() }
  }, [openPage])

  // Live updates: every 10 s while a batch is open or calling, else every 30 s; paused while the window is hidden,
  // and caught up the moment it comes back.
  const active = OPEN_BATCH.includes(batch.batch?.state ?? '')
  useEffect(() => {
    if (notSetUp || loading || !connected || busy || syncing || savingContact) return
    const every = active ? 10000 : 30000
    const t = setInterval(() => { if (!document.hidden) reloadAll() }, every)
    return () => clearInterval(t)
  }, [notSetUp, loading, connected, busy, syncing, savingContact, active, reloadAll])
  const lastRefresh = useRef(refreshKey)
  useEffect(() => {
    if (lastRefresh.current === refreshKey || notSetUp || loading || busy || syncing || savingContact || !connected || document.hidden) return
    lastRefresh.current = refreshKey
    void reloadAll()
  }, [refreshKey, notSetUp, loading, busy, syncing, savingContact, connected, reloadAll])
  useEffect(() => {
    const t = setInterval(() => setTick(n => n + 1), 5000)
    return () => clearInterval(t)
  }, [])

  const linked = status?.connections?.operator_whatsapp?.state === 'linked'

  const patchContact = async (mobile: string, body: Record<string, unknown>, who = '') => {
    if (savingContact || actionsBlocked) return
    setSavingContact(true)
    setShowExcluded(v => v ?? true)   // you are working in the list: keep it open
    const r = await voice(`/contacts/${encodeURIComponent(mobile)}`, 'PATCH', body)
    if (!r.ok) { setSavingContact(false); say(false, r.status === 404 ? 'The voice service does not have this customer yet — press Refresh, then try again.' : r.error); return }
    const c = await loadCandidates()
    setSavingContact(false)
    if (!who || !c.ok) return
    // Say where the customer went, so a row never just disappears
    const data = c.data as { candidates?: Candidate[], excluded?: Excluded[] }
    const still = data.excluded?.find(x => x.mobile === mobile)
    say(true, data.candidates?.some(x => x.mobile === mobile)
      ? `Saved — ${who} is now in Plan calls. Tick the policy to include it. Nothing is called until you send the list and Dad approves.`
      : `Saved — ${who} is still left out: ${still ? REASON[still.reason] ?? still.reason : 'not due in the next 10 days'}.`)
  }

  const agreeAll = async (rows: Excluded[]) => {
    const mobiles = [...new Set(rows.map(x => x.mobile))]
    if (!window.confirm(`Mark all ${mobiles.length} as agreed to calls?\n\nConfirm only if every customer agreed to receive calls. Review eligible policies in Plan calls.`)) return
    if (savingContact || actionsBlocked) return
    setSavingContact(true)
    setShowExcluded(v => v ?? true)
    setBusy(true)
    let failed = 0
    for (const m of mobiles) {
      const r = await voice(`/contacts/${encodeURIComponent(m)}`, 'PATCH', { call_consent: 'yes' })
      if (!r.ok) failed += 1
    }
    await loadCandidates()
    setSavingContact(false)
    setBusy(false)
    say(!failed, failed ? `${failed} could not be saved — press Refresh, then try again.` : `Saved — ${mobiles.length} marked as agreed. They are now in Plan calls.`)
  }

  const dadRoute = !status ? 'Checking WhatsApp destination' : status.safe_test_mode
    ? 'Approval and FYI messages go to your WhatsApp test number.'
    : 'Approval and FYI messages go to Dad’s WhatsApp.'
  const [requestingLink, setRequestingLink] = useState(false)
  const sendDad = async () => {
    if (requestingLink || actionsBlocked) return
    setRequestingLink(true)
    setMessage(null)
    const r = await voice<{ status: string }>('/send-dad-link', 'POST')
    setRequestingLink(false)
    if (!r.ok) say(false, r.error || 'Could not start WhatsApp. Check the run log.')
  }

  const createBatch = async (skipDad: boolean) => {
    const policy_nos = cands.filter(c => ticked.has(c.policy_no)).map(c => c.policy_no)
    if (!policy_nos.length) { say(false, 'Tick at least one customer.'); return }
    const n = policy_nos.length
    const phones = contactGroups(cands.filter(c => ticked.has(c.policy_no))).length
    const who = `${n} ${n === 1 ? 'policy' : 'policies'} across ${phones} phone number${phones === 1 ? '' : 's'}`
    if (active || !ov || !status || actionsBlocked) return
    if (ov.test_mode) {
      if (!status?.test_number) { say(false, 'Test mode is on but no test number is set — add it in Settings → Test number first.'); return }
      if (!window.confirm(`TEST MODE: the calls for these ${who} will ring YOUR test number (${status.test_number}), one at a time, in calling hours (10 am – 7 pm).\n\nNo customer is called. Test calls do not count toward retries.\n\n${dadRoute}`)) return
    } else if (skipDad && !window.confirm(`Start live calls for ${who} during calling hours without Dad’s approval? ${dadRoute}\n\nContinue?`)) return
    if (!ov.test_mode && !skipDad && !window.confirm(`Request approval for live calls covering ${who}? ${dadRoute}`)) return
    setBusy(true)
    const r = await voice<{ rejected: { policy_no: string, reason: string }[] }>('/batches', 'POST', { policy_nos, skip_dad: skipDad })
    if (!r.ok) {
      say(false, r.error === 'stale_data' ? 'Scrape first. Only policies seen unpaid today or yesterday can be called.' : r.error)
    } else {
      const rejected = r.data.rejected?.length ? ` ${r.data.rejected.length} left out (${r.data.rejected.map(x => REASON[x.reason] ?? x.reason).join(', ')}).` : ''
      say(true, (skipDad ? 'Approved — calls start in calling hours. Sending Dad the FYI…' : 'Batch created — sending Dad the link…') + rejected)
      await sendDad()
    }
    await reloadAll()
    setBusy(false)
  }

  const act = async (path: string, method = 'POST', body?: unknown) => {
    if (offline) { say(false, 'Connection unavailable. Refresh before taking action. Cloud calls may continue.'); return { ok: false } }
    if (!workerReady && path !== '/batch/cancel') { say(false, 'Update the Voice Worker before taking this action.'); return { ok: false } }
    const r = await voice(path, method, body)
    if (!r.ok) say(false, r.error)
    await reloadAll()
    return r
  }

  const stopBatch = async (b: Batch, n: number) => {
    const text = b.state === 'awaiting_dad'
      ? 'Cancel this list? Dad\'s link stops working and nobody on it is called.'
      : `Stop this batch? Nobody on it is called from now on (${n} customer${n === 1 ? '' : 's'}). A call already ringing finishes.`
    if (!window.confirm(text)) return
    const r = await act('/batch/cancel', 'POST', { id: b.id })
    if (r.ok) { say(true, 'Stopped — nobody on that list will be called. They are back in Plan calls if they are still due.'); await loadCandidates() }
  }

  const removeOne = async (b: Batch, p: BatchPolicy, last: boolean) => {
    if (!window.confirm(last
      ? `Remove ${p.name}? They are the last one, so the whole batch is cancelled.`
      : `Remove ${p.name} from this batch? They will not be called.`)) return
    const r = await act('/batch/remove', 'POST', { id: b.id, policy_no: p.policy_no })
    if (r.ok) { say(true, `Removed — ${p.name} will not be called from this batch.`); await loadCandidates() }
  }

  const toggleCall = async (id: string) => {
    if (openCall === id) { setOpenCall(null); return }
    setOpenCall(id)
    if (!(id in transcripts)) {
      const r = await voice<{ transcript: string | null }>(`/calls/${encodeURIComponent(id)}`)
      setTranscripts(t => ({ ...t, [id]: r.ok ? (r.data.transcript || 'No transcript (kept 90 days after the due date).') : r.error }))
    }
  }

  const payments = useMemo(() => ov?.payments_due ?? [], [ov])
  const today = todayYmd()
  const grouped = contactGroups(cands)
  const visibleGroups = grouped.filter(g => g.some(c => [c.name,c.display_name,c.policy_no,c.product,c.mobile].join(' ').toLowerCase().includes(planSearch.toLowerCase())))
  const selectedGroups = grouped.filter(g => g.every(c => ticked.has(c.policy_no)))
  const groupedBatch = workerReady ? contactGroups(batch.policies) : batch.policies.map(p => [p])
  const groupedRetries = workerReady ? contactGroups(upcoming) : upcoming.map(p => [p])
  const history = (ov?.recent_calls ?? []).filter(c => historyFilter === 'all' || (historyFilter === 'review' && c.needs_review) || (historyFilter === 'missed' && ['no_answer','busy','switched_off','dropped'].includes(c.disposition ?? '')) || (historyFilter === 'answered' && c.connected === 1) || (historyFilter === 'test' && c.test))


  if (loading) return <div className="glass-card" style={{ padding: '1.5rem' }}><span className="spinner" /> Loading calls…</div>

  if (notSetUp) {
    return (
      <div className="glass-card settings-section">
        <h3><PhoneCall size={18} /> {notSetUp}</h3>
        <p className="sub">{notSetUp === 'Voice calling is not set up'
          ? 'Add the voice service address and token in Settings → Voice calling, then come back here.'
          : 'Check the internet connection and the voice service address and token in Settings → Voice calling, then try again.'}
          {' '}The rest of the app works as before.</p>
        <button className="outline-btn btn-sm" onClick={onVoiceSettings}>Voice settings</button> <button className="outline-btn btn-sm" onClick={openPage}><RefreshCw size={14} /> Try again</button>
      </div>
    )
  }

  const dates = cands.map(c => c.portal_seen_at).filter(Boolean).sort()
  const oldest = dates.length === cands.length ? dates[0] : null
  const b = batch.batch
  const bState = b ? BATCH_STATE[b.state] ?? [b.state, 'badge-grey'] : null
  const prog = b?.progress
  const pct = prog && prog.total > 0 ? Math.min(100, Math.round(((prog.completed + prog.skipped + prog.failed) / prog.total) * 100)) : 0
  const timeOnly = (iso: string) => new Date(iso).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' })

  const sendingLink = requestingLink || (status?.running && status.phase === 'dadlink')
  const linkEvent = status?.last_event?.phase === 'dadlink' && status.last_event.batch_id === b?.id ? status.last_event : null
  const currentBatch = (
      <Section id="current-batch" icon={<ListChecks size={18} color="#096a49" />} title="Current batch"
        right={<div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          {bState && <span className={`badge ${bState[1]}`}>{b?.state === 'calling' && prog?.calling === 0 && prog.pending > 0 ? 'Waiting for next call' : bState[0]}</span>}
        </div>}>
        {b ? (
          <>
            <div className="meta">
              Created {when(b.created_at)}{b.state !== 'stale' && b.dad_approval === 'skipped_by_operator' && ' · approved by you'}
              {b.state === 'awaiting_dad' && b.expires_at && ` · link valid until ${when(b.expires_at)}`}
            </div>
            {prog && (
              <div style={{ margin: '0.65rem 0 0.9rem', padding: '0.75rem 0.9rem', borderRadius: 10, background: 'rgba(0, 94, 86, 0.05)' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                  <div style={{ flex: 1, height: 8, borderRadius: 99, background: 'rgba(0,0,0,0.08)', overflow: 'hidden' }}>
                    <div style={{ width: `${pct}%`, height: '100%', background: '#096a49', transition: 'width 0.3s ease' }} />
                  </div>
                  <b style={{ fontSize: '0.85rem' }}>{pct}%</b>
                </div>
                <div style={{ fontSize: '0.85rem', display: 'flex', flexWrap: 'wrap', gap: '0.5rem 1rem' }}>
                  <span><b>{prog.total}</b> {workerReady ? 'contacts' : 'policies'}</span>
                  <span><b>{prog.completed}</b> completed</span>
                  <span><b>{prog.calling}</b> calling</span>
                  <span><b>{prog.pending}</b> pending</span>
                  {prog.skipped > 0 && <span><b>{prog.skipped}</b> skipped</span>}
                  {prog.failed > 0 && <span style={{ color: '#ad3340' }}><b>{prog.failed}</b> failed</span>}
                </div>
                {(b.estimated_next_call_at || b.estimated_completion_start || b.eta_reason) && (
                  <div className="desc" style={{ marginTop: 6, fontSize: '0.82rem' }}>
                    {b.estimated_next_call_at && <>Next call: <b>~{when(b.estimated_next_call_at)}</b></>}
                    {b.estimated_completion_start && b.estimated_completion_end && (
                      <> · Est. next round: <b>{timeOnly(b.estimated_completion_start)} – {timeOnly(b.estimated_completion_end)} IST</b></>
                    )}
                    {!b.estimated_next_call_at && b.eta_reason && <>{b.eta_reason}</>}
                  </div>
                )}
              </div>
            )}
            {sendingLink ? <div role="status" className="banner banner-warn">Sending on WhatsApp… waiting for confirmation.</div>
              : linkEvent && <div role="status" className={linkEvent.type === 'dadlink_done' ? 'banner banner-ok' : 'banner banner-err'}>
                {linkEvent.message} {linkEvent.type !== 'dadlink_done' && 'Check the chat before resending.'}
              </div>}
            {b.state === 'awaiting_dad' && b.approval_url && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
                <button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => navigator.clipboard?.writeText(b.approval_url ?? '').then(() => say(true, 'Link copied.')).catch(() => say(false, 'Clipboard blocked. Copy the link manually.')) ?? say(false, 'Clipboard unavailable.')}>
                  <Copy size={14} /> Copy link</button>
                <button className="outline-btn btn-sm" onClick={sendDad} disabled={actionsBlocked || requestingLink || busy || !!status?.running}><Send size={14} /> Send again on WhatsApp</button>
                <button className="outline-btn btn-sm" disabled={actionsBlocked || !ov || !status || busy || syncing || syncFailed} onClick={async () => { if (!window.confirm(`Approve ${ov?.test_mode ? 'test' : 'LIVE customer'} calls without Dad’s review? ${dadRoute}`)) return; const r = await act('/batch/skip-dad', 'POST', { id: b.id }); if (r.ok) await sendDad() }}>
                  Approve without Dad</button>
                <button className="outline-btn btn-sm btn-stop" disabled={offline} onClick={() => stopBatch(b, groupedBatch.length)}>Cancel this list</button>
              </div>
            )}
            {['approved', 'calling'].includes(b.state) && (
              <button className="outline-btn btn-sm btn-stop" disabled={offline} style={{ marginBottom: 10 }} onClick={() => stopBatch(b, groupedBatch.length)}>Stop all calls in this batch</button>
            )}
            {batch.policies.some(p => p.earliest_call_at) && (
              <p className="desc">Earliest call times are in IST. The queue is checked every 5 minutes. Calls may start later.</p>
            )}
            <div className="call-table"><table>
              <thead><tr><th>Contact / policies</th><th>Next due</th><th>Attempts</th><th>Result / next step</th>{OPEN_BATCH.includes(b.state) && <th className="col-act" />}</tr></thead>
              <tbody>
                {groupedBatch.map(g => { const p = g.find(x => x.batch_status === "calling") ?? g.find(x => x.batch_status === "pending") ?? g.find(x => x.last_outcome) ?? earliest(g); return (
                  <tr key={p.policy_no}>
                    <td><b>{groupName(g)}</b><PolicyDetails rows={g} /></td>
                    <td>{day(earliest(g).to_date)}</td>
                    <td>{Math.max(...g.map(x => x.cycle_attempts))}/3{!p.earliest_call_at && !p.call_hold && p.next_try_at && OPEN_BATCH.includes(b.state) && !p.renewed && p.dad_excluded === null && !p.portal_skipped && !p.test_outcome && <span className="desc"> · next {when(p.next_try_at)}</span>}</td>
                    <td>{p.renewed ? <span className="badge badge-green">Renewed</span>
                      : p.portal_skipped ? <span className="badge badge-amber">Skipped: portal data old</span>
                      : p.dad_excluded !== null ? <span className="badge badge-grey">Dad: skip{p.dad_excluded ? ` (${p.dad_excluded})` : ''}</span>
                      : p.test_outcome ? <span className="badge badge-amber">Test call: {testOutcome(p.test_outcome)}</span>
                      : outcome(p.last_outcome) || <span className="desc">{p.batch_status === "calling" ? "Awaiting result" : p.cycle_attempts ? "Attempt recorded — result unavailable" : "Not called yet"}</span>}
                      {!!p.needs_review && <div className="row-sub">Needs review</div>}
                      {p.earliest_call_at && <div style={{ color: '#096a49', marginTop: 4, fontWeight: 600 }}>Earliest call · {when(p.earliest_call_at)}</div>}
                      {p.call_hold && <div className="desc">{p.call_hold}</div>}</td>
                    {OPEN_BATCH.includes(b.state) && (
                      <td className="col-act">{!p.renewed && p.dad_excluded === null && !p.test_outcome && (
                        <button className="outline-btn btn-sm" title="Take this customer out: they will not be called"
                          disabled={actionsBlocked} onClick={() => removeOne(b, p, groupedBatch.length === 1)}>Remove contact</button>)}</td>
                    )}
                  </tr>
                )})}
              </tbody>
            </table></div>
          </>
        ) : <Empty text="No batch yet." />}
      </Section>
  )
  return (
    <motion.div className="stack calls-page" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }} style={{ gap: '1.25rem' }}>
      <RunIssues mode="dadlink" />
      {offline && <div role="alert" className="banner banner-err"><AlertCircle size={16} /> Connection unavailable. Showing last loaded data. Cloud calls may continue; refresh before taking action.</div>}
      {!offline && ov && !workerReady && <div role="alert" className="banner banner-warn"><AlertCircle size={16} /> Voice Worker update required. You can review calls and stop an existing batch, but new call planning and contact actions are disabled until the Worker is updated. Existing scheduled calls may continue.</div>}
      {/* 1. Status strip */}
      {ov?.test_mode && (status?.test_number ? (
        <div className="banner banner-warn"><FlaskConical size={16} /> Test calls ring only {status.test_number}. Turning off call test mode stops test batches.</div>
      ) : (
        <div className="banner banner-err"><FlaskConical size={16} /> Call test mode is on but no test number is set — no call can be placed. Add it in Settings → Test number.</div>
      ))}
      <details className="call-help"><summary>How calling works</summary>
      <ol className="glass-card calls-steps" aria-label="How calling works">
        <li><b>1. Mark who may be called</b><span>“Agreed to calls” in Left out — once per customer</span></li>
        <li><b>2. Send the list to Dad</b><span>He gets a WhatsApp link from your number</span></li>
        <li><b>3. Dad approves</b><span>Unticks anyone, taps Approve (link lasts 24 h)</span></li>
        <li><b>4. Calls go out</b><span>10 am – 7 pm IST. Evening summary at 6:30 pm.</span></li>
      </ol></details>
      <div className="route-summary">
        <b className={ov?.test_mode ? 'mode-test' : 'mode-live'}>{!ov ? 'Calls · checking' : ov.test_mode ? 'Calls · test number' : 'Calls · live customers'}</b>
        <span>{dadRoute}</span>
      </div>
      {(listFailed || readFailed || syncFailed || !connected) && <div className="banner banner-warn" role="alert">
        Call data may be out of date. Refresh successfully before approving a batch.
      </div>}
      {(ov?.sarvam_exhausted_at || (ov?.sarvam_balance_inr != null && ov.sarvam_balance_inr <= (ov.sarvam_low_balance_inr ?? 200))) && (
        <div className="banner banner-err" role="alert">
          <AlertCircle size={16} />
          <span>
            {ov.sarvam_exhausted_at
              ? 'Sarvam credits exhausted (402). Top up in Sarvam Billing, then enter the new balance below to resume calling.'
              : `Low Sarvam balance warning: ~${rupees(ov.sarvam_balance_inr ?? 0)} estimated remaining (manual entry minus calls).`}
            {' '}
            <a href="https://dashboard.sarvam.ai/settings/billing" target="_blank" rel="noreferrer" style={{ color: 'inherit', textDecoration: 'underline' }}>Open Sarvam Billing</a>
          </span>
        </div>
      )}
      {ov?.missing_voice_config && ov.missing_voice_config.length > 0 && (
        <div className="banner banner-warn">
          <AlertCircle size={16} /> Missing Sarvam settings on Worker: {ov.missing_voice_config.join(', ')}.{' '}
          <button className="link-btn" onClick={onVoiceSettings}>Open Voice settings</button>
        </div>
      )}
      <div className="kpis">
        {([['plan', 'Eligible contacts', grouped.length, PhoneCall, '#005e56'], ['payments', 'Payments due', payments.length, Wallet, '#925006'],
          ['callback', 'Call back for Dad', ov?.call_back.length ?? 0, PhoneIncoming, '#ad3340'],
          ['todos', 'To-dos', ov?.todos.length ?? 0, ListChecks, '#096a49']] as const).map(([id, label, n, Icon, color]) => (
          <button key={id} className="glass-card kpi" onClick={() => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' })}>
            <span className="label"><Icon size={14} color={color} /> {label}</span>
            <span className="value" style={{ color: n ? undefined : 'var(--text-muted)' }}>{n}</span>
          </button>
        ))}
      </div>
      <div className="glass-card strip" style={{ alignItems: 'flex-start', flexDirection: 'column', gap: 8 }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem 1.25rem', width: '100%', alignItems: 'center' }}>
          <span><Clock size={14} /> Last scrape: <b>{ov?.last_scrape_at ? when(ov.last_scrape_at) : 'No verified scrape'}</b></span>
          <span>
            <Wallet size={14} /> Monthly budget: <b>{rupees(ov?.month_spend_inr ?? 0)}</b> confirmed
            {(ov?.in_flight_spend_inr ?? 0) > 0 && <> + ~{rupees(ov?.in_flight_spend_inr ?? 0)} active</>}
            {' '}of <b>{rupees(ov?.budget_inr ?? 0)}</b>
            {(ov?.pending_calls_est_inr ?? 0) > 0 && <span className="desc"> · est. pending {rupees(ov?.pending_calls_est_inr ?? 0)}</span>}
          </span>
          <span>
            <PhoneCall size={14} /> Agent: <b>{ov?.customer_agent_version ? `Customer v${ov.customer_agent_version}` : 'Not set'}</b>
          </span>
          <span><Smartphone size={14} /> Your WhatsApp: {linked
            ? <span className="badge badge-green">linked</span>
            : <button className="outline-btn btn-sm" onClick={() => setScreen(true)}>Link my WhatsApp</button>}</span>
          <span style={{ flex: 1 }} />
          <span className="desc live-note" aria-live="polite">{syncing ? <><span className="spinner spinner-sm" /> Sending latest portal data…</>
            : offline ? 'Last loaded data · offline' : updatedAt ? `Updated ${ago(Date.now() - updatedAt)} · live${active ? ' (every 10 s)' : ''}` : ''}</span>
          <button className="outline-btn btn-sm" disabled={syncing || busy} onClick={() => { void reloadAll(); void syncNow(true) }}>
            <RefreshCw size={14} className={syncing ? 'spin' : undefined} /> Refresh</button>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem 1rem', alignItems: 'center', fontSize: '0.84rem', width: '100%', borderTop: '1px solid rgba(0,0,0,0.06)', paddingTop: 6 }}>
          <span>
            <b>Sarvam credits</b> (no live balance API — manual entry):{' '}
            {ov?.sarvam_balance_inr != null
              ? <><b>~{rupees(ov.sarvam_balance_inr)}</b> est. remaining{ov.sarvam_balance_at && <span className="desc"> (from {rupees(ov.sarvam_balance_entered_inr ?? 0)} entered {when(ov.sarvam_balance_at)})</span>}</>
              : <span className="desc">Not recorded</span>}
          </span>
          {!editingBalance ? (
            <>
              <button className="outline-btn btn-sm" disabled={offline} onClick={() => { setBalanceInput(String(ov?.sarvam_balance_inr ?? '')); setEditingBalance(true) }}>
                Update balance
              </button>
              <a className="desc" href="https://dashboard.sarvam.ai/settings/billing" target="_blank" rel="noreferrer" style={{ textDecoration: 'underline' }}>
                Sarvam Billing ↗
              </a>
              <span className="desc">· Usage estimates (~₹{ov?.cost_per_minute_inr ?? 4}/min) exclude monthly number rental.</span>
            </>
          ) : (
            <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
              <input className="input-field" type="number" min={0} placeholder="₹ balance" value={balanceInput}
                onChange={e => setBalanceInput(e.target.value)} style={{ width: 110, padding: '0.2rem 0.45rem' }} />
              <button className="premium-btn btn-sm" disabled={offline || savingBalance} onClick={saveManualBalance}>Save</button>
              <button className="outline-btn btn-sm" onClick={() => setEditingBalance(false)}>Cancel</button>
            </span>
          )}
        </div>
      </div>
      {message && (
        <div className={`banner ${message.ok ? 'banner-ok' : 'banner-err'}`}>
          {message.ok ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />} {message.text}
        </div>
      )}

      <nav className="task-links" aria-label="Call workflow">
        {Object.entries({'current-batch':'Current batch', callback:'Advisor follow-up', todos:'Review tasks', plan:'Plan calls', retries:'Retries', history:'Recent calls'}).map(([id, label]) =>
          <button key={id} onClick={() => document.getElementById(id)?.scrollIntoView()}>{label}</button>)}
        <button onClick={onVoiceSettings}>Voice settings</button>
      </nav>
      {active && currentBatch}

      {/* 4. Payments due */}
      <Section id="payments" icon={<Wallet size={18} color="#925006" />} title={`Payments due (${payments.length})`}
        sub={payments.length ? "Payment promises — overdue first." : undefined}>
        {payments.length ? (
          <div className="call-table"><table>
            <thead><tr><th>Customer</th><th>Premium</th><th>Will pay</th><th>Due date</th><th>From</th><th>What they said</th></tr></thead>
            <tbody>
              {payments.map(p => (
                <tr key={p.policy_no}>
                  <td><b>{p.name}</b></td>
                  <td>{rupees(p.premium)}</td>
                  <td className="nowrap" style={{ color: p.overdue ? '#ad3340' : p.promised_date === today ? '#925006' : undefined }}>
                    {p.promised_date ? day(p.promised_date) : 'No date'}{p.overdue && ' (overdue)'}
                    {p.after_expiry ? <span className="badge badge-red" style={{ marginLeft: 6 }}>after expiry</span> : null}
                  </td>
                  <td>{day(p.to_date)}</td>
                  <td>{p.source === 'dad' ? 'Dad' : 'Call'}</td>
                  <td className="desc">{p.said}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        ) : <Empty text="No open promises." />}
      </Section>

      {/* 5. Call back (for Dad) */}
      <Section id="callback" icon={<PhoneIncoming size={18} color="#ad3340" />} title={`Call back — for Dad (${ov?.call_back.length ?? 0})`}
        sub={ov?.call_back.length ? "Call the customer to clarify. Mark Done after the conversation." : undefined}>
        {ov?.call_back.length ? (
          <div className="call-table"><table><tbody>
            {ov.call_back.map(t => (
              <tr key={t.id}>
                <td>{t.detail}</td>
                <td className="col-time">{when(t.created_at)}</td>
                <td className="col-act"><button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => act(`/todos/${encodeURIComponent(t.id)}/done`)}>Done</button></td>
              </tr>
            ))}
          </tbody></table></div>
        ) : <Empty text="Nobody is waiting for Dad." />}
      </Section>

      {/* 6. To-dos and upcoming tries */}
      <Section id="todos" icon={<ListChecks size={18} color="#096a49" />} title={`To-dos (${ov?.todos.length ?? 0})`}>
        {ov?.todos.length ? (
          <div className="call-table"><table><tbody>
            {ov.todos.map(t => (
              <tr key={t.id}>
                <td><div className="task-label"><span className="badge badge-grey">{TODO_KIND[t.kind] ?? t.kind}</span></div>{t.detail}</td>
                <td className="col-time">{when(t.created_at)}</td>
                <td className="col-act"><button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => act(`/todos/${encodeURIComponent(t.id)}/done`)}>Done</button></td>
              </tr>
            ))}
          </tbody></table></div>
        ) : <Empty text="Nothing to do." />}
      </Section>

      {/* Plan calls */}
      <Section id="plan" icon={<PhoneCall size={18} color="#005e56" />} title={`Plan calls · ${grouped.length} contacts / ${cands.length} policies`}
        sub={oldest ? `Everyone listed was seen unpaid on the portal on or after ${portalDay(oldest)} (IST). Untick anyone to leave out.`
          : 'Only policies seen unpaid today or yesterday in the latest check for their expiry date qualify.'}>
        {range && <p className="sub">WhatsApp reminder range: {day(range[0])} – {day(range[1])}</p>}
        {cands.length > 0 && <div className="calls-plan-tools"><input className="input-field" placeholder="Search customer, plan or policy" aria-label="Search call contacts" value={planSearch} onChange={e => setPlanSearch(e.target.value)} /><span className="desc">One call per mobile · all eligible policies together</span></div>}
        {cands.length ? (
          <div className="call-table"><table>
            <thead><tr>
              <th style={{ width: 36 }}><input type="checkbox" aria-label="Select all call candidates" checked={ticked.size === cands.length}
                onChange={e => setTicked(e.target.checked ? new Set(cands.map(c => c.policy_no)) : new Set())} /></th>
              <th>Contact / policies</th><th>Next due</th><th>Total premium</th><th>WhatsApp</th><th>Language</th><th>Consent</th><th>Last outcome</th>
            </tr></thead>
            <tbody>
              {visibleGroups.map(g => {
                const c = earliest(g)
                const left = daysLeft(c.to_date)
                return (
                  <tr key={c.policy_no}>
                    <td><input type="checkbox" aria-label={`Call ${c.name}`} checked={g.every(x => ticked.has(x.policy_no))} onChange={e => setTicked(prev => {
                      const next = new Set(prev); for (const row of g) { if (e.target.checked) next.add(row.policy_no); else next.delete(row.policy_no); } return next
                    })} /></td>
                    <td><b>{groupName(g)}</b><PolicyDetails rows={g} /></td>
                    <td className="nowrap">{day(c.to_date)} <span className="desc">({left === 0 ? 'today' : `${left} day${left === 1 ? '' : 's'}`})</span></td>
                    <td>{rupees(totalPremium(g))}</td>
                    <td><span className={`badge ${c.whatsapp_reminder === 'Sent' ? 'badge-green' : c.whatsapp_reminder === 'Failed' ? 'badge-red' : 'badge-grey'}`}>
                      {g.every(x => x.whatsapp_reminder === c.whatsapp_reminder) ? c.whatsapp_reminder ?? 'Unknown' : 'Mixed'}
                    </span></td>
                    <td>
                      <select aria-label={`Language for ${c.name}`} className="input-field" style={{ padding: '0.25rem 0.4rem' }} disabled={actionsBlocked || savingContact} value={c.preferred_language ?? ''}
                        onChange={e => patchContact(c.mobile, { preferred_language: e.target.value || null })}>
                        <option value="">Auto (Kannada first)</option>
                        {Object.entries(LANGS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                      </select>
                    </td>
                    <td>
                      <label className="switch">
                        <input type="checkbox" aria-label={`Call consent for ${c.name}`} disabled={actionsBlocked || savingContact} checked={c.call_consent === 'yes'}
                          onChange={e => patchContact(c.mobile, { call_consent: e.target.checked ? 'yes' : 'unknown' })} />
                        <span className="track" />
                      </label>
                    </td>
                    <td>{outcome(c.last_outcome)}{c.claimed_paid_but_pending && <span className="badge badge-amber" style={{ marginLeft: 6 }}>said paid — not renewed yet</span>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table></div>
        ) : <Empty text={(() => {
          const waiting = excluded.filter(x => x.reason === 'no_consent').length
          return waiting
            ? `Nobody can be called yet — ${waiting} customer${waiting === 1 ? ' is' : 's are'} due soon but not marked “Agreed to calls”. Mark them in Left out below.`
            : 'Nobody due in the next 10 days can be called. Customers appear here 10 days before their due date.'
        })()} />}
        {excluded.length > 0 && (() => {
          const open = showExcluded ?? cands.length === 0
          const order = REASON_HELP.map(([r]) => r)
          const groups = [...new Set(excluded.map(x => x.reason))]
            .sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99))
          return (
            <div className="excluded">
              <button className="link-btn" onClick={() => setShowExcluded(!open)}>
                {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Left out ({excluded.length}) — due in the next 10 days but not ready to call
              </button>
              {open && groups.map(reason => {
                const rows = excluded.filter(x => x.reason === reason)
                const help = REASON_HELP.find(([r]) => r === reason)?.[1]
                return (
                  <div key={reason} className="reason-group">
                    <div className="reason-head">
                      <div><b>{REASON[reason] ?? reason} ({rows.length})</b>{help && <div className="desc">{help}</div>}</div>
                      {reason === 'no_consent' && rows.length > 1 && (
                        <button className="outline-btn btn-sm" disabled={busy || actionsBlocked} onClick={() => agreeAll(rows)}>Mark all {rows.length} as agreed</button>
                      )}
                    </div>
                    <div className="call-table"><table>
                      <tbody>
                        {rows.map(x => {
                          const left = x.to_date ? daysLeft(x.to_date) : null
                          return (
                            <tr key={x.policy_no}>
                              <td>{x.name}<div className="row-sub">{x.policy_no}</div></td>
                              <td className="nowrap">{x.to_date ? <>Due {day(x.to_date)} <span className="desc">({left === 0 ? 'today' : `in ${left} day${left === 1 ? '' : 's'}`})</span></> : null}</td>
                              <td className="nowrap">{x.premium ? rupees(x.premium) : ''}</td>
                              <td className="col-act">
                                {x.reason.startsWith('portal_') && <><div className="row-sub">{seenText(x)}</div>
                                  <button className="outline-btn btn-sm" onClick={onScrape}>Scrape first</button></>}
                                {x.reason === 'no_consent' && <button className="outline-btn btn-sm" disabled={busy || actionsBlocked} onClick={() => patchContact(x.mobile, { call_consent: 'yes' }, x.name)}>Agreed to calls</button>}
                                {x.reason === 'do_not_call' && <button className="outline-btn btn-sm" disabled={busy || actionsBlocked} onClick={() => patchContact(x.mobile, { do_not_call: false }, x.name)}>Allow calls again</button>}
                                {x.reason === 'wrong_number' && <button className="outline-btn btn-sm" disabled={busy || actionsBlocked} onClick={() => patchContact(x.mobile, { wrong_number: false }, x.name)}>Number is fixed</button>}
                                {x.reason === 'shared_mobile' && <button className="outline-btn btn-sm" disabled={busy || actionsBlocked} title="Only if everyone on this number is one family who can hear each other's renewal details"
                                  onClick={() => patchContact(x.mobile, { family_ok: true }, x.name)}>Same family — call together</button>}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table></div>
                  </div>
                )
              })}
            </div>
          )
        })()}
        {active && <p className="sub">A batch is open. Finish or stop it before creating another.</p>}
        <div className="actions">
          <span className="desc">{selectedGroups.length} contacts selected · {ticked.size} policies</span>
          <button className="premium-btn" disabled={actionsBlocked || active || !ov || !status || !oldest || syncing || busy || savingContact || syncFailed || !ticked.size} onClick={() => createBatch(false)}>
            <Send size={16} /> {status?.safe_test_mode ? 'Test approval link' : 'Send to Dad'} ({selectedGroups.length})
          </button>
          <button className="outline-btn" disabled={actionsBlocked || active || !ov || !status || !oldest || syncing || busy || savingContact || syncFailed || !ticked.size} onClick={() => createBatch(true)}>
            Approve without Dad
          </button>
        </div>
      </Section>

      {!active && currentBatch}

      <Section id="retries" icon={<Clock size={18} color="#005e56" />} title={`Upcoming tries (${groupedRetries.length} ${workerReady ? "contacts" : "policies"})`}
        sub="Automatic retries for customers who didn't pick up. Cancel to stop calling someone this cycle.">
        {upcoming.length ? (
          <div className="call-table"><table>
            <thead><tr><th>Customer</th><th>Try</th><th>When</th><th className="col-act" /></tr></thead>
            <tbody>
            {groupedRetries.map(g => { const u = g[0]; return (
              <tr key={u.policy_no}>
                <td>{groupName(g)}{g.length > 1 && <div className="row-sub">{g.length} policies</div>}</td>
                <td>{u.try_no} of 3</td>
                <td className="nowrap">{when(u.next_try_at)} <span className="desc">· {u.slot}</span></td>
                <td className="col-act">
                  <button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => act(`/policies/${encodeURIComponent(u.policy_no)}/cancel-retry`)}>Cancel contact</button>
                </td>
              </tr>
            )})}
          </tbody></table></div>
        ) : <Empty text="No retries scheduled." />}
      </Section>

      {/* 7. Recent calls */}
      <Section id="history" icon={<History size={18} color="#54697b" />} title="Recent calls" right={<select className="input-field" aria-label="Filter call history" value={historyFilter} onChange={e => setHistoryFilter(e.target.value)}><option value="all">All calls</option><option value="answered">Answered</option><option value="missed">Missed</option><option value="review">Needs review</option><option value="test">Test calls</option></select>}>
        {history.length ? (
          <div className="call-table"><table>
            <thead><tr><th /><th>Who</th><th>When</th><th>Language</th><th>Outcome</th><th>Summary</th></tr></thead>
            <tbody>
              {history.flatMap(c => {
                const rows = [
                  <tr key={c.id}>
                    <td><button className="link-btn" aria-label={`Transcript for ${c.name || "call"}`} aria-expanded={openCall === c.id} onClick={() => toggleCall(c.id)}>{openCall === c.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</button></td>
                    <td>{c.kind === 'customer' ? c.name || 'Customer' : 'Dad (evening summary)'}
                      {c.test ? <span className="badge badge-amber" style={{ marginLeft: 6 }} title="Rang your test number, not the customer">Test</span>
                        : c.try_no && c.kind === 'customer' ? <span className="desc"> · try {c.try_no}</span> : null}</td>
                    <td className="nowrap">{when(c.placed_at)}{c.duration_sec != null && <div className="row-sub">{c.duration_sec}s</div>}</td>
                    <td>{c.language ? LANGS[c.language] ?? c.language : ''}</td>
                    <td>{c.disposition ? OUTCOME[c.disposition] ?? c.disposition : c.connected === null ? <span className="desc">waiting…</span> : c.connected ? 'Answered' : 'Not answered'}
                      {c.needs_review ? <span className="badge badge-amber" style={{ marginLeft: 6 }}>needs review</span> : null}</td>
                    <td className="desc">{c.summary || (c.needs_review ? "Open transcript to review" : "—")}</td>
                  </tr>,
                ]
                if (openCall === c.id) {
                  rows.push(<tr key={`${c.id}-t`}><td /><td colSpan={5}>
                    <pre className="transcript">{transcripts[c.id] ?? 'Loading…'}</pre>
                  </td></tr>)
                }
                return rows
              })}
            </tbody>
          </table></div>
        ) : <Empty text="No calls match this filter." />}
      </Section>

      {screen && <RemoteScreen name="operator_whatsapp" onClose={() => setScreen(false)}
        closeBrowserOnExit={!status?.running} interactive={!status?.running} />}
    </motion.div>
  )
}
