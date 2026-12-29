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
import NotConnected from './NotConnected'
import TodaysCheck, { type CheckItem } from './TodaysCheck'
import { AUTO_TRIES, contactGroups, day, daysLeft, dueText, groupName, maxTries, rupees, seenText, todayYmd, totalPremium, when, type PlanInfo } from '../utils/calls'

// ── what the cloud helper sends (see cloud/src/api.ts) ──
type Outcome = { disposition: string | null, at: string } | null
type Candidate = PlanInfo & {
  cycle_attempts: number
  portal_seen_at: string
  product?: string
  whatsapp_reminder?: string
  policy_no: string, mobile: string, name: string, display_name: string, premium: string, to_date: string,
  preferred_language: string | null, call_consent: string, last_outcome: Outcome, claimed_paid_but_pending: boolean,
}
type Excluded = PlanInfo & { product?: string, portal_seen_at?: string | null, portal_age_days?: number | null, policy_no: string, name: string, mobile: string, reason: string, to_date?: string, premium?: string }
type BatchPolicy = {
  remark?: string, max_tries?: number, mobile?: string, product?: string, batch_status?: string, needs_review?: number, portal_skipped?: boolean, policy_no: string, name: string, premium: string, to_date: string, renewed: number,
  earliest_call_at?: string, call_hold?: string, cycle_attempts: number, next_try_at: string | null, dad_excluded: string | null, last_outcome: Outcome,
  test_outcome?: string | null,
  call_placed_at?: string | null, call_elapsed_sec?: number | null, result_delayed?: boolean, provider_accepted?: boolean | null,
  payment_context?: string | null, greeting_disconnect?: boolean,
}
type BatchProgress = { total: number, policies_total?: number, completed: number, calling: number, pending: number, queued?: number, retries?: number, skipped: number, failed: number }
type Batch = {
  id: string, state: string, dad_approval: string, created_at: string, expires_at: string | null,
  approval_url: string | null, fyi_text: string | null,
  progress?: BatchProgress,
  estimated_next_call_at?: string | null,
  estimated_completion_start?: string | null,
  estimated_completion_end?: string | null,
  eta_reason?: string | null,
}
type BatchDetail = { batch: Batch, policies: BatchPolicy[] }
type Payment = {
  policy_no: string, name: string, mobile: string, product?: string | null, premium: string, to_date: string,
  promised_date: string | null, after_expiry: number, source: string, said: string, overdue: boolean,
  payment_context?: string | null, payment_route?: string, call_placed_at?: string | null,
}
type InsurerClaim = {
  policy_no: string, name: string, mobile: string, product?: string | null, premium: string, to_date: string,
  call_placed_at?: string | null, call_result_at?: string | null, call_summary?: string | null,
  reported_action: string, next_action: string,
}
type Todo = {
  id: string, kind: string, mobile: string | null, name: string, detail: string, created_at: string,
  policy_no?: string | null, product?: string | null, to_date?: string | null, premium?: string | null,
  call_placed_at?: string | null, summary?: string | null, priority?: 'overdue' | 'urgent' | 'high' | 'normal',
  followup_category?: string, payment_context?: string | null, greeting_disconnect?: boolean,
  reported_action?: string, next_action?: string,
}
type RecentCall = {
  remark?: string | null
  reminder_delivered?: boolean
  id: string, kind: string, name: string, placed_at: string, connected: number | null,
  duration_sec: number | null, result_at?: string | null, disposition: string | null, summary: string | null, language: string | null,
  placement_rejected?: boolean, provider_accepted?: boolean, can_confirm_not_dialled?: boolean, can_confirm_dialled?: boolean, needs_review: number, try_no: number | null, test?: boolean,
  batch_id?: string | null, policy_nos?: string,
  cost_paise?: number, cost_inr?: number, cost_status?: 'confirmed' | 'unconnected' | 'in_flight' | 'unknown_duration',
  payment_context?: string | null, greeting_disconnect?: boolean, elapsed_sec?: number | null, result_delayed?: boolean,
}
type CallAnalytics = {
  period: string, total_calls: number, connected_calls: number,
  avg_duration_sec: number | null, within_60s_pct: number | null, avg_cost_inr: number | null,
  test_calls_count: number, test_calls_spend_inr: number,
}
type ReachRow = { key: string, dialled: number, picked_up: number, talked: number, enough: boolean }
type Reach = { days: number, enough_calls: number, total: ReachRow, by_time: ReachRow[], by_try: ReachRow[] }
type Overview = {
  check?: CheckItem[] | null
  reach?: Reach
  manual_calls?: boolean
  contact_workflow_version?: number, worker_version?: number, unverified_calls?: RecentCall[], delayed_result_sec?: number,
  payments_due: Payment[], insurer_claims?: InsurerClaim[], call_back: Todo[], todos: Todo[], recent_calls: RecentCall[],
  month_spend_inr: number, in_flight_spend_inr?: number, pending_calls_est_inr?: number,
  budget_inr: number, cost_per_minute_inr?: number, reserve_per_call_inr?: number, rented_number_monthly_inr?: number,
  unknown_duration_calls?: number, unknown_duration_reserve_inr?: number, analytics?: CallAnalytics,
  sarvam_balance_inr?: number | null, sarvam_balance_entered_inr?: number | null,
  sarvam_balance_at?: string | null, sarvam_low_balance_inr?: number, sarvam_exhausted_at?: string | null,
  customer_agent_version?: number, dad_agent_version?: number,
  missing_voice_config?: string[], submission_pause?: string | null,
  test_mode: boolean, last_scrape_at: string | null,
}
/** The Worker version this app needs. Raise it together with WORKER_VERSION in cloud/src/api.ts. */
const REQUIRED_WORKER_VERSION = 4
const VERIFY_HELP = 'Find this call in Sarvam Monitor first. If the customer was rung, choose “It was dialled”: the attempt stays used. If Sarvam shows it ended without ringing, remove the contact from any open batch, then choose “Never dialled”. Neither button places a call.'
type CallsTab = 'unreached' | 'overview' | 'plan' | 'queue' | 'followups' | 'history'
type Upcoming = { mobile?: string, product?: string, policy_no: string, name: string, try_no: number, next_try_at: string, slot: string }

function earliest<T extends { to_date: string }>(rows: T[]): T { return [...rows].sort((a,b) => a.to_date.localeCompare(b.to_date))[0] }
function PolicyDetails({ rows }: { rows: { policy_no: string, product?: string, name: string, to_date: string, premium: string }[] }) {
  if (rows.length === 1) return <div className="row-sub">{rows[0].product || rows[0].policy_no}</div>
  return <details className="policy-detail"><summary>{rows.length} policies · one contact</summary>{rows.map(p => <div key={p.policy_no}>{p.name} · {p.product || p.policy_no} · {day(p.to_date)} · {rupees(p.premium)}</div>)}</details>
}
const LANGS: Record<string, string> = { kn: 'Kannada', te: 'Telugu', hi: 'Hindi', en: 'English' }
const OUTCOME: Record<string, string> = {
  will_pay: 'Will pay', already_paid: 'Already paid (reported)', send_notice: 'Wants the notice', callback_requested: 'Call back later',
  no_answer: 'No answer', busy: 'Busy', switched_off: 'Could not connect', dropped: 'Call dropped',
  question_for_advisor: 'Advisor follow-up', wants_human: 'Advisor follow-up', not_renewing: 'Not renewing', complaint: 'Complaint',
  needs_human: 'Advisor follow-up', wrong_number: 'Wrong number', do_not_call: 'Do not call', not_policyholder: 'Family member',
  result_unknown: 'Unclear',
}
const PRIORITY_BADGE: Record<string, [string, string]> = {
  overdue: ['Overdue', 'badge-red'],
  urgent: ['Due today · Urgent', 'badge-red'],
  high: ['Tomorrow · High', 'badge-amber'],
  normal: ['Normal', 'badge-grey'],
}
const REASON: Record<string, string> = {
  portal_old: 'Not checked on the portal recently',
  portal_missing: 'Missing from the last check for this expiry date. Payment is unconfirmed. Check the portal again.',
  renewed: 'Already renewed', do_not_call: 'Do not call', wrong_number: 'Wrong number', own_number: 'Our own number',
  invalid_mobile: 'No valid mobile', no_consent: 'Not agreed to calls yet', attempts: 'No automatic tries left', stopped: 'Calls stopped by you', answered: 'Already gave an answer', greeting_cuts: 'Calls keep ending in the greeting', dad_says_paid: 'Dad says paid',
  claims_paid: 'Said they paid', open_promise: 'Promised to pay', past_due: 'Due date passed', too_early: 'Not due yet',
  contact_today: 'Already attempted today or awaiting result', call_status_unknown: 'Previous call status unverified', advisor_pending: 'Advisor follow-up pending',
  retry_scheduled: 'Retry already booked (see Upcoming tries)', in_active_batch: 'Already in an active batch',
  shared_mobile: 'One number, different names',
}
// Left out, grouped: what each reason means and what (if anything) to do — the ones you can act on first
const REASON_HELP: [string, string][] = [
  ['no_consent', 'Only mark customers who have agreed to receive these calls. It is remembered for every later renewal.'],
  ['shared_mobile', 'This mobile is on policies of different people (an office or agent number?). Call together only if they are one family.'],
  ['wrong_number', 'A call reached the wrong person. Correct the mobile on the portal, then mark it fixed.'],
  ['invalid_mobile', 'The portal has no usable 10-digit mobile for this customer.'],
  ['do_not_call', 'The customer asked not to be called.'],
  ['call_status_unknown', 'No result came back for an earlier call. Settle it under Follow-ups → Calls to verify.'],
  ['in_active_batch', 'Already assigned to an open batch — finish or stop that batch before scheduling again.'],
  ['answered', 'They told the agent something clear on a call. Follow up on that answer instead of calling again.'],
  ['stopped', 'You cancelled further calls for this renewal. They start again with the next renewal.'],
  ['greeting_cuts', 'Two calls ended during the greeting. A personal call from Dad works best now.'],
  ['attempts', 'All tries for this renewal are used. A personal call from Dad works best now.'],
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

const FOLLOWUP_BADGE: Record<string, [string, string]> = {
  payment_verification: ['Payment verification', 'badge-amber'],
  payment_assistance: ['Payment assistance', 'badge-blue'],
  advisor_transfer_planned: ['Transfer planned', 'badge-blue'],
  advisor_callback: ['Advisor callback', 'badge-red'],
  greeting_disconnect: ['Greeting disconnect', 'badge-amber'],
  review_result: ['Needs review', 'badge-amber'],
  verify_number: ['Check number', 'badge-red'],
  send_notice: ['Send notice', 'badge-grey'],
  not_reached: ['Not reached', 'badge-amber'],
}
const elapsedLabel = (sec: number | null | undefined): string => {
  if (sec == null || sec < 0) return ''
  if (sec < 60) return `${sec}s elapsed`
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return m < 60 ? (s > 0 && m < 10 ? `${m}m ${s}s elapsed` : `${m}m elapsed`) : `${Math.floor(m / 60)}h ${m % 60}m elapsed`
}
const rupeesExact = (v: number) => `₹${v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
const ago = (ms: number) => { const s = Math.max(0, Math.round(ms / 1000)); return s < 10 ? 'just now' : s < 60 ? `${s} s ago` : `${Math.round(s / 60)} min ago` }
const testOutcome = (d: string) => d === 'test_waiting' ? 'awaiting result' : d === 'test_done' ? 'done' : OUTCOME[d] ?? d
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
export default function CallsPage({ onScrape, onVoiceSettings }: { onVoiceSettings: () => void, onScrape: () => void }) {
  const { status, refreshKey, connected } = useBackend()
  const refreshId = useRef(0)
  const candidateId = useRef(0)
  const firstList = useRef(true)
  const lastState = useRef(new Map<string, string>())     // group and tries of each policy at the last load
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
  const [newCands, setNewCands] = useState<Candidate[]>([])
  const [callAgain, setCallAgain] = useState<Candidate[]>([])   // tries 4 and 5: only when you pick them
  const [delivered, setDelivered] = useState(new Set<string>())
  const [spoke, setSpoke] = useState(new Set<string>())
  const [excluded, setExcluded] = useState<Excluded[]>([])
  const [ticked, setTicked] = useState<Set<string>>(new Set())
  const [showExcluded, setShowExcluded] = useState<boolean | null>(null)   // null: open it when nobody can be called
  const [tab, setTab] = useState<CallsTab>('overview')
  const [batches, setBatches] = useState<BatchDetail[]>([])
  const [expandedBatches, setExpandedBatches] = useState<Record<string, boolean>>({})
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
  const [historySearch, setHistorySearch] = useState('')
  const [historyFilter, setHistoryFilter] = useState('all')
  const [historyLang, setHistoryLang] = useState('all')
  const [historyBatch, setHistoryBatch] = useState('all')
  const [historyDate, setHistoryDate] = useState<'all' | 'today' | '7d'>('all')
  const [planDetailsOpen, setPlanDetailsOpen] = useState(false)
  const offline = !connected || readFailed || listFailed
  const workerReady = ov?.contact_workflow_version === 1
  const workerOutdated = workerReady && (ov?.worker_version ?? 1) < REQUIRED_WORKER_VERSION
  const actionsBlocked = offline || !workerReady
  const cands = useMemo(() => [...newCands, ...callAgain], [newCands, callAgain])   // everyone who can be called now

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
    const [bs, b, o, u] = await Promise.all([
      voice<{ batches: BatchDetail[] }>('/batches'),
      voice<{ batch: Batch | null, policies: BatchPolicy[] }>('/batch'),
      voice<Overview>('/overview'),
      voice<{ upcoming: Upcoming[] }>('/upcoming'),
    ])
    if (id !== refreshId.current) return o
    setReadFailed((!bs.ok && !b.ok) || !o.ok || !u.ok)
    if (bs.ok && Array.isArray(bs.data.batches)) {
      setBatches(bs.data.batches)
    } else if (b.ok) {
      setBatches(b.data.batch ? [{ batch: b.data.batch, policies: b.data.policies }] : [])
    }
    if (o.ok) setOv(o.data)
    if (u.ok) setUpcoming(u.data.upcoming || [])
    if ((bs.ok || b.ok) && o.ok && u.ok) setUpdatedAt(Date.now())
    return o
  }, [])

  const loadCandidates = useCallback(async () => {
    const id = ++candidateId.current
    const c = await voice<{ delivered?: string[], spoke?: string[], candidates: Candidate[], call_again?: Candidate[], excluded: Excluded[], reminder_range?: [string, string] }>('/candidates')
    if (id !== candidateId.current) return c
    setListFailed(!c.ok)
    if (!c.ok) return c
    setRange(c.data.reminder_range ?? null)
    setDelivered(new Set(c.data.delivered ?? []))
    setSpoke(new Set(c.data.spoke ?? []))
    const again = c.data.call_again ?? []
    const callable = [...(c.data.candidates || []), ...again]
    setNewCands(c.data.candidates || [])
    setCallAgain(again)
    // The Worker repeats these under "left out" for older dashboards; here they have their own place.
    setExcluded((c.data.excluded || []).filter(x => !again.some(y => y.policy_no === x.policy_no)))
    // On opening, only customers not called yet are ticked. After that a tick lasts only while the customer is as they
    // were when you ticked them: another missed call in between needs a new decision.
    const initial = firstList.current
    firstList.current = false
    const state = new Map(callable.map(x => [x.policy_no, `${x.group ?? 'to_call'} ${x.tries ?? 0}`]))
    const before = lastState.current
    lastState.current = state
    const keep = contactGroups(callable).filter(g => initial ? !g.some(x => x.group === 'not_connected')
      : g.every(x => before.get(x.policy_no) === state.get(x.policy_no)))
    setTicked(prev => new Set(keep.filter(g => initial || g.every(x => prev.has(x.policy_no))).flatMap(g => g.map(x => x.policy_no))))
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
  const openBatches = useMemo(() => batches.filter(x => OPEN_BATCH.includes(x.batch.state)), [batches])
  const awaitingDadBatch = useMemo(() => openBatches.find(x => x.batch.state === 'awaiting_dad') ?? null, [openBatches])
  const active = openBatches.length > 0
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
    const data = c.data as { candidates?: Candidate[], call_again?: Candidate[], excluded?: Excluded[] }
    const still = data.excluded?.find(x => x.mobile === mobile)
    say(true, [...(data.candidates ?? []), ...(data.call_again ?? [])].some(x => x.mobile === mobile)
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
  const sendDad = async (batchId?: string, keepMessage = false) => {
    if (requestingLink || actionsBlocked) return
    setRequestingLink(true)
    if (!keepMessage) setMessage(null)
    const r = await voice<{ status: string }>('/send-dad-link', 'POST', batchId ? { id: batchId } : undefined)
    setRequestingLink(false)
    if (!r.ok) say(false, r.error || 'Could not start WhatsApp. Check the run log.')
  }

  const createBatch = async (skipDad: boolean) => {
    const policy_nos = cands.filter(c => ticked.has(c.policy_no)).map(c => c.policy_no)
    if (!policy_nos.length) { say(false, 'Tick at least one customer.'); return }
    const n = policy_nos.length
    const phones = contactGroups(cands.filter(c => ticked.has(c.policy_no))).length
    const extras = contactGroups(callAgain.filter(c => ticked.has(c.policy_no))).length
    const extraNote = extras ? `\n\n${extras} of them ${extras === 1 ? 'has' : 'have'} already been called ${AUTO_TRIES} or more times. This is an extra try you chose.` : ''
    const who = `${n} ${n === 1 ? 'policy' : 'policies'} across ${phones} phone number${phones === 1 ? '' : 's'}`
    if ((!skipDad && awaitingDadBatch) || !ov || !status || actionsBlocked) return
    if (ov.test_mode) {
      if (!status?.test_number) { say(false, 'Test mode is on but no test number is set — add it in Settings → Test number first.'); return }
      if (!window.confirm(`TEST MODE: the calls for these ${who} will ring YOUR test number (${status.test_number}), one at a time, in calling hours (10 am – 7 pm).\n\nNo customer is called. Test calls do not count toward retries.${extraNote}\n\n${dadRoute}`)) return
    } else if (skipDad && !window.confirm(`Start live calls for ${who} during calling hours without Dad’s approval?${extraNote}\n\n${dadRoute}\n\nContinue?`)) return
    if (!ov.test_mode && !skipDad && !window.confirm(`Request approval for live calls covering ${who}?${extraNote}\n\n${dadRoute}`)) return
    setBusy(true)
    const r = await voice<{ id?: string, rejected: { policy_no: string, reason: string }[] }>('/batches', 'POST', { policy_nos, skip_dad: skipDad, ...(extras ? { extra: true } : {}) })
    if (!r.ok) {
      say(false, r.error === 'stale_data' ? 'Scrape first. Only policies seen unpaid today or yesterday can be called.' : r.error)
    } else {
      const rejected = r.data.rejected?.length ? ` ${r.data.rejected.length} left out (${r.data.rejected.map(x => REASON[x.reason] ?? x.reason).join(', ')}).` : ''
      say(true, (skipDad ? 'Approved — calls start in calling hours. Sending Dad the FYI…' : 'Batch created — sending Dad the link…') + rejected)
      await sendDad(r.data.id, true)   // keep saying who was left out, and why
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
  const insurerClaims = useMemo(() => ov?.insurer_claims ?? [], [ov])
  const urgentCallbacks = useMemo(() => (ov?.call_back ?? []).filter(c => c.priority === 'overdue' || c.priority === 'urgent' || c.priority === 'high'), [ov])
  const today = todayYmd()
  const grouped = contactGroups(cands)
  const found = (c: { name: string, display_name?: string, policy_no: string, product?: string, mobile: string }) =>
    [c.name,c.display_name,c.policy_no,c.product,c.mobile].join(' ').toLowerCase().includes(planSearch.toLowerCase())
  const isNotConnected = (g: Candidate[]) => g.some(c => c.group === 'not_connected')
  const toCall = grouped.filter(g => !isNotConnected(g))
  const toCallNos = toCall.flatMap(g => g.map(c => c.policy_no))
  const visibleGroups = toCall.filter(g => g.some(found))
  const callAgainReady = grouped.filter(g => isNotConnected(g) && g.some(found))
  const callAgainLater = excluded.filter(x => x.group === 'not_connected' && found(x))
  const notNow = excluded.filter(x => x.group !== 'not_connected')
  const tick = (rows: { policy_no: string }[], on: boolean) => setTicked(prev => {
    const next = new Set(prev)
    for (const row of rows) { if (on) next.add(row.policy_no); else next.delete(row.policy_no) }
    return next
  })
  const selectedGroups = grouped.filter(g => g.every(c => ticked.has(c.policy_no)))
  const typicalPerCallInr = ov?.cost_per_minute_inr ?? 0
  const reservePerCallInr = ov?.reserve_per_call_inr ?? typicalPerCallInr
  const estSelectedCostInr = selectedGroups.length * typicalPerCallInr
  const estReservedSelectionInr = selectedGroups.length * reservePerCallInr
  const estRemainingBalanceInr = ov?.sarvam_balance_inr != null ? Math.max(0, ov.sarvam_balance_inr - estSelectedCostInr) : null
  const budgetRemainingInr = ov ? Math.max(0, (ov.budget_inr ?? 0) - (ov.month_spend_inr ?? 0) - (ov.in_flight_spend_inr ?? 0) - (ov.unknown_duration_reserve_inr ?? 0)) : null
  const dates = cands.map(c => c.portal_seen_at).filter(Boolean).sort()
  const oldest = dates.length === cands.length ? dates[0] : null
  const planRestrictions = [
    offline && 'Offline — refresh before approving.',
    !offline && !workerReady && 'Voice Worker update required.',
    !oldest && 'Fresh portal scrape required.',
    syncing && 'Syncing latest portal data.',
    syncFailed && 'Last sync failed — refresh first.',
    awaitingDadBatch && 'A batch is already awaiting Dad’s approval (Approve without Dad remains available).',
    ov?.sarvam_exhausted_at && 'Sarvam credits exhausted (402).',
    budgetRemainingInr != null && reservePerCallInr > 0 && estReservedSelectionInr > budgetRemainingInr && 'Selection reservation exceeds remaining monthly budget.',
  ].filter(Boolean) as string[]
  const displayBatches = openBatches.length > 0 ? openBatches : batches.slice(0, 1)
  const pendingReminder = contactGroups([...cands, ...excluded.filter(e =>
    ['attempts','retry_scheduled','call_status_unknown','contact_today','in_active_batch','advisor_pending'].includes(e.reason))]
    .filter(p => !delivered.has(p.policy_no) && !spoke.has(p.policy_no)))
    .sort((a,b) => (a[0].to_date ?? '').localeCompare(b[0].to_date ?? ''))
  const spokenTo = contactGroups([...cands, ...excluded].filter(p => spoke.has(p.policy_no)))
  const unverified = ov?.unverified_calls ?? []
  const settleCall = async (c: RecentCall, dialled: boolean) => {
    if (!window.confirm(dialled
      ? 'Have you checked in Sarvam Monitor that this call rang the customer? The attempt stays used. The contact can then go in a new batch if still eligible.'
      : 'Have you verified in Sarvam Monitor that this attempt was never dialled? A missing result alone is not proof. This releases the hold; plan and approve a new batch separately.')) return
    setBusy(true)
    try {
      const r = await act(`/calls/${encodeURIComponent(c.id)}/${dialled ? 'confirm-dialled' : 'confirm-not-dialled'}`, 'POST', { confirmed: true })
      if (r.ok) say(true, dialled
        ? 'Recorded as dialled, without a result. The contact can be planned again if still eligible.'
        : 'Verified as not dialled. Eligible contacts can be selected in a new batch. Only safely verifiable attempt counters were restored.')
    } finally { setBusy(false) }
  }
  const verifyButtons = (c: RecentCall) => <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
    {c.can_confirm_dialled && <button className="outline-btn btn-sm" disabled={actionsBlocked || busy} onClick={() => settleCall(c, true)}>It was dialled</button>}
    {c.can_confirm_not_dialled && <button className="outline-btn btn-sm" disabled={actionsBlocked || busy} onClick={() => settleCall(c, false)}>Never dialled</button>}
  </div>
  const manualButton = (rows: (Candidate | BatchPolicy)[], batch = '') => {
    const first = rows[0]
    if (!ov?.manual_calls || !first?.mobile) return null
    const details = rows.map(p => (p.product || 'Policy') + ' · ' + day(p.to_date) + ' · ' + rupees(Number(String(p.premium).replace(/[^0-9.]/g,'')))).join('\n')
    const language = 'preferred_language' in first ? LANGS[first.preferred_language ?? ''] ?? 'Auto' : 'Saved contact preference'
    const tries = Math.max(...rows.map(p => p.cycle_attempts))
    const limit = maxTries(rows)
    const extra = !batch && tries >= AUTO_TRIES
    const mode = ov.test_mode ? 'TEST • saved test number only' : 'LIVE • customer ending ' + first.mobile.slice(-4)
    const submit = async () => {
      if (!window.confirm([mode,groupName(rows),details,language+' · '+tries+' of '+limit+' tries used'+(extra ? '. This is an extra try you chose.' : ''),
        'Estimated one minute ₹'+typicalPerCallInr.toFixed(2),
        batch ? 'Call now in this approved batch. A scheduled missed-call retry will be brought forward.' : 'Call now with your approval, without sending Dad an approval request.',
        'Submit one AI call?'].join('\n'))) return
      setBusy(true)
      try {
        const r = await act('/call-now','POST',{confirmed:true,test:ov.test_mode,batch,mobile:first.mobile,policy_nos:rows.map(p=>p.policy_no),...(extra ? {extra:true} : {})})
        if (r.ok) { say(true,'Submitted to Sarvam. Check Call history for the result.'); setTab('history') }
      } finally { setBusy(false) }
    }
    return <button className="outline-btn btn-sm" disabled={actionsBlocked || busy || syncing || syncFailed || savingContact || listFailed || tries>=limit}
      onClick={submit}>{busy ? 'Please wait…' : ov.test_mode ? 'Test now' : 'Call now'}</button>
  }
  const groupedRetries = workerReady ? contactGroups(upcoming) : upcoming.map(p => [p])
  const historyBatches = useMemo(() => [...new Set((ov?.recent_calls ?? []).map(c => c.batch_id).filter((x): x is string => !!x))], [ov])
  const history = useMemo(() => {
    const q = historySearch.trim().toLowerCase()
    const cutoff7d = new Date(Date.now() - 7 * 86400000).toISOString().slice(0, 10)
    return (ov?.recent_calls ?? []).filter(c => {
      if (historyFilter === 'will_pay' && c.disposition !== 'will_pay') return false
      if (historyFilter === 'already_paid' && c.disposition !== 'already_paid') return false
      if (historyFilter === 'advisor' && !['question_for_advisor', 'wants_human', 'needs_human', 'complaint', 'not_renewing'].includes(c.disposition ?? '')) return false
      if (historyFilter === 'review' && !c.needs_review) return false
      if (historyFilter === 'missed' && !['no_answer', 'busy', 'switched_off', 'dropped'].includes(c.disposition ?? '')) return false
      if (historyFilter === 'answered' && c.connected !== 1) return false
      if (historyFilter === 'over_60s' && (c.duration_sec == null || c.duration_sec <= 60)) return false
      if (historyFilter === 'test' && !c.test) return false
      if (historyLang !== 'all' && c.language !== historyLang) return false
      if (historyBatch !== 'all' && c.batch_id !== historyBatch) return false
      if (historyDate === 'today' && !c.placed_at.startsWith(today)) return false
      if (historyDate === '7d' && c.placed_at.slice(0, 10) < cutoff7d) return false
      if (q && ![c.name, c.policy_nos ?? '', c.summary ?? '', c.disposition ?? ''].join(' ').toLowerCase().includes(q)) return false
      return true
    })
  }, [ov, historyFilter, historyLang, historyBatch, historyDate, historySearch, today])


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

  const timeOnly = (iso: string) => new Date(iso).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' })
  const sendingLink = requestingLink || (status?.running && status.phase === 'dadlink')
  const analytics = ov?.analytics

  const renderBatchCard = (bd: BatchDetail, idx: number, compact = false) => {
    const b = bd.batch
    const bState = BATCH_STATE[b.state] ?? [b.state, 'badge-grey']
    const prog = b.progress
    const pct = prog && prog.total > 0 ? Math.min(100, Math.round(((prog.completed + prog.skipped + prog.failed) / prog.total) * 100)) : 0
    const groupedBatch = workerReady ? contactGroups(bd.policies) : bd.policies.map(p => [p])
    const linkEvent = status?.last_event?.phase === 'dadlink' && status.last_event.batch_id === b.id ? status.last_event : null
    const isExpanded = expandedBatches[b.id] ?? (idx === 0)
    const heldCount = groupedBatch.filter(g => {
      const pending = g.filter(p => p.batch_status === 'pending')
      return pending.length > 0 && pending.every(p => p.call_hold && !p.next_try_at)
    }).length
    const queuedCount = Math.max(0, (prog?.queued ?? prog?.pending ?? 0) - heldCount)
    const retriesCount = prog?.retries ?? 0

    return (
      <div key={b.id} id={idx === 0 ? 'current-batch' : `batch-${b.id}`} className="batch-card">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <div>
            <b>Batch {b.id.slice(0, 8)}</b>{' '}
            <span className="desc">· Created {when(b.created_at)}{b.state !== 'stale' && b.dad_approval === 'skipped_by_operator' && ' · approved by you'}{b.state === 'awaiting_dad' && b.expires_at ? ` · link valid until ${when(b.expires_at)}` : ''}</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span className={`badge ${bState[1]}`}>{b.state === 'calling' && prog?.calling === 0 && (prog?.pending ?? 0) > 0 ? 'Waiting for next call' : bState[0]}</span>
            {compact && (
              <button className="outline-btn btn-sm" onClick={() => { setTab('queue'); setExpandedBatches(e => ({ ...e, [b.id]: true })) }}>View details</button>
            )}
            {OPEN_BATCH.includes(b.state) && (
              <button className="outline-btn btn-sm btn-stop" disabled={offline} onClick={() => stopBatch(b, groupedBatch.length)}>
                {b.state === 'awaiting_dad' ? 'Cancel this list' : 'Stop all calls in this batch'}
              </button>
            )}
          </div>
        </div>

        {prog && (
          <div style={{ margin: '0.65rem 0 0.75rem', padding: '0.7rem 0.9rem', borderRadius: 10, background: 'rgba(0, 94, 86, 0.05)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
              <div style={{ flex: 1, height: 8, borderRadius: 99, background: 'rgba(0,0,0,0.08)', overflow: 'hidden' }}>
                <div style={{ width: `${pct}%`, height: '100%', background: '#096a49', transition: 'width 0.3s ease' }} />
              </div>
              <b style={{ fontSize: '0.85rem' }}>{pct}%</b>
            </div>
            <div style={{ fontSize: '0.84rem', display: 'flex', flexWrap: 'wrap', gap: '0.4rem 1rem' }}>
              <span><b>{prog.total}</b> {workerReady ? 'contacts' : 'policies'}{prog.policies_total != null && workerReady ? ` (${prog.policies_total} policies)` : ''}</span>
              <span><b>{prog.completed}</b> completed</span>
              <span><b>{prog.calling}</b> awaiting confirmation or result</span>
              <span><b>{queuedCount}</b> queued</span>
              {heldCount > 0 && <span><b>{heldCount}</b> on hold</span>}
              {retriesCount > 0 && <span><b>{retriesCount}</b> retries</span>}
              {prog.skipped > 0 && <span><b>{prog.skipped}</b> skipped</span>}
              {prog.failed > 0 && <span style={{ color: '#ad3340' }}><b>{prog.failed}</b> unverified or not called</span>}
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

        {!compact && (
          <>
            {sendingLink ? <div role="status" className="banner banner-warn">Sending on WhatsApp… waiting for confirmation.</div>
              : linkEvent && <div role="status" className={linkEvent.type === 'dadlink_done' ? 'banner banner-ok' : 'banner banner-err'}>
                {linkEvent.message} {linkEvent.type !== 'dadlink_done' && 'Check the chat before resending.'}
              </div>}
            {b.state === 'awaiting_dad' && b.approval_url && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
                <button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => navigator.clipboard?.writeText(b.approval_url ?? '').then(() => say(true, 'Link copied.')).catch(() => say(false, 'Clipboard blocked. Copy the link manually.')) ?? say(false, 'Clipboard unavailable.')}>
                  <Copy size={14} /> Copy link</button>
                <button className="outline-btn btn-sm" onClick={() => sendDad(b.id)} disabled={actionsBlocked || requestingLink || busy || !!status?.running}><Send size={14} /> Send again on WhatsApp</button>
                <button className="outline-btn btn-sm" disabled={actionsBlocked || !ov || !status || busy || syncing || syncFailed} onClick={async () => { if (!window.confirm(`Approve ${ov?.test_mode ? 'test' : 'LIVE customer'} calls without Dad’s review? ${dadRoute}`)) return; const r = await act('/batch/skip-dad', 'POST', { id: b.id }); if (r.ok) await sendDad(b.id) }}>
                  Approve without Dad</button>
              </div>
            )}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              <button className="link-btn" onClick={() => setExpandedBatches(e => ({ ...e, [b.id]: !isExpanded }))}>
                {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {isExpanded ? 'Hide' : 'Show'} {groupedBatch.length} contact{groupedBatch.length === 1 ? '' : 's'}
              </button>
              {bd.policies.some(p => p.earliest_call_at) && (
                <span className="desc">Earliest call times are in IST. Queue runs every 5 min.</span>
              )}
            </div>
            {isExpanded && (
              <div className="call-table"><table>
                <thead><tr><th>Contact / policies</th><th>Next due</th><th>Cycle attempts</th><th>Result / next step</th>{OPEN_BATCH.includes(b.state) && <th className="col-act" />}</tr></thead>
                <tbody>
                  {groupedBatch.map(g => { const p = g.find(x => x.batch_status === 'calling') ?? g.find(x => x.batch_status === 'pending') ?? g.find(x => x.last_outcome) ?? earliest(g); return (
                    <tr key={p.policy_no}>
                      <td><b>{groupName(g)}</b><PolicyDetails rows={g} /></td>
                      <td>{day(earliest(g).to_date)}</td>
                      <td>{Math.max(...g.map(x => x.cycle_attempts))} of {maxTries(g)}{!p.earliest_call_at && !p.call_hold && p.next_try_at && OPEN_BATCH.includes(b.state) && !p.renewed && p.dad_excluded === null && !p.portal_skipped && !p.test_outcome && <span className="desc"> · next {when(p.next_try_at)}</span>}</td>
                      <td>{p.renewed ? <span className="badge badge-green">Renewed</span>
                        : p.portal_skipped ? <span className="badge badge-amber">Skipped: portal data old</span>
                        : p.dad_excluded !== null ? <span className="badge badge-grey">Dad: skip{p.dad_excluded ? ` (${p.dad_excluded})` : ''}</span>
                        : p.test_outcome ? <span className="badge badge-amber">Test call: {testOutcome(p.test_outcome)}</span>
                        : p.payment_context === 'advisor_transfer_reported' ? <span className="badge badge-amber">Payment verification</span>
                        : p.payment_context === 'payment_help_requested' ? <span className="badge badge-blue">Advisor follow-up</span>
                        : p.greeting_disconnect ? <span className="badge badge-amber">Needs review · Greeting disconnect</span>
                        : p.batch_status === 'failed' && p.last_outcome?.disposition === 'result_unknown' ? <span className="badge badge-amber">Result unverified · review in Sarvam</span>
                        : (p.last_outcome && p.remark) || outcome(p.last_outcome) || (p.batch_status === 'calling'
                          ? (() => {
                              const sec = p.call_elapsed_sec ?? (p.call_placed_at ? Math.max(0, Math.floor((Date.now() - Date.parse(p.call_placed_at)) / 1000)) : null)
                              const delayed = p.result_delayed || (sec != null && sec >= (ov?.delayed_result_sec ?? 600))
                              const label = delayed ? 'Result delayed' : p.provider_accepted === false ? 'Submission unconfirmed' : (sec != null && sec < 60 ? 'Call submitted' : 'Awaiting result')
                              return (
                                <>
                                  <span className={`badge ${delayed ? 'badge-amber' : 'badge-blue'}`}>{label}</span>
                                  {sec != null && <div className="row-sub">{elapsedLabel(sec)}</div>}
                                  {delayed && <div className="row-sub">Check Sarvam or press Refresh — do not redial blindly</div>}
                                </>
                              )
                            })()
                          : b.state === 'awaiting_dad'
                            ? <span className="badge badge-amber">Awaiting approval</span>
                            : p.next_try_at
                              ? <span className="badge badge-amber">Retry scheduled</span>
                              : p.batch_status === 'not_called'
                                ? <span className="badge badge-grey">Not called in this batch</span>
                                : p.batch_status === 'completed' || p.batch_status === 'done'
                                  ? <span className="badge badge-green">Completed</span>
                                  : <span className="badge badge-grey">{p.call_hold ? 'On hold' : 'Queued'}</span>)}
                        {p.remark && !p.last_outcome && p.batch_status === 'pending' && <div className="row-sub">Before: {p.remark}</div>}
                        {!!p.needs_review && !p.greeting_disconnect && <div className="row-sub">Needs review</div>}
                        {p.earliest_call_at && <div style={{ color: '#096a49', marginTop: 4, fontWeight: 600 }}>Earliest call · {when(p.earliest_call_at)}</div>}
                        {p.call_hold && <div className="desc">{p.call_hold}</div>}</td>
                      {OPEN_BATCH.includes(b.state) && (
                        <td className="col-act">{['calling','approved'].includes(b.state) && g.every(x=>x.batch_status==='pending' && !x.call_hold && !x.dad_excluded && !x.renewed && (!x.next_try_at || ['busy','no_answer'].includes(x.last_outcome?.disposition ?? ''))) && manualButton(g,b.id)}{!p.renewed && p.dad_excluded === null && !p.test_outcome && (
                          <button className="outline-btn btn-sm" title="Take this customer out: they will not be called"
                            disabled={actionsBlocked} onClick={() => removeOne(b, p, groupedBatch.length === 1)}>Remove contact</button>)}</td>
                      )}
                    </tr>
                  )})}
                </tbody>
              </table></div>
            )}
          </>
        )}
      </div>
    )
  }

  const followUpCount = (ov?.unverified_calls?.length ?? 0) + payments.length + insurerClaims.length + (ov?.call_back.length ?? 0) + (ov?.todos.length ?? 0)
  const tabs: { id: CallsTab, label: string, count?: number }[] = [
    { id: 'overview', label: 'Overview' },
    { id: 'plan', label: 'Plan calls', count: grouped.length },
    ...(ov?.manual_calls ? [{ id: 'unreached' as const, label: 'Not reached', count: pendingReminder.length }] : []),
    { id: 'queue', label: 'Call queue', count: openBatches.length },
    { id: 'followups', label: 'Follow-ups', count: followUpCount },
    { id: 'history', label: 'Call history', count: (ov?.recent_calls ?? []).length },
  ]

  return (
    <motion.div className="stack calls-page" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }} style={{ gap: '1.1rem' }}>
      <RunIssues mode="dadlink" />
      {offline && <div role="alert" className="banner banner-err"><AlertCircle size={16} /> Connection unavailable. Showing last loaded data. Cloud calls may continue; refresh before taking action.</div>}
      {!offline && ov && !workerReady && <div role="alert" className="banner banner-warn"><AlertCircle size={16} /> Voice Worker update required. You can review calls and stop an existing batch, but new call planning and contact actions are disabled until the Worker is updated. Existing scheduled calls may continue.</div>}
      {!offline && ov && workerOutdated && <div role="alert" className="banner banner-warn"><AlertCircle size={16} /> Voice Worker is older than this app. Calls continue, but recent calling fixes are not active and some buttons are missing. Ask your administrator to deploy the Worker.</div>}
      {ov?.test_mode && (status?.test_number ? (
        <div className="banner banner-warn"><FlaskConical size={16} /> Test calls ring only {status.test_number}. Turning off call test mode stops test batches.</div>
      ) : (
        <div className="banner banner-err"><FlaskConical size={16} /> Call test mode is on but no test number is set — no call can be placed. Add it in Settings → Test number.</div>
      ))}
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
      {ov?.submission_pause && (
        <div className="banner banner-warn"><AlertCircle size={16} /> Calls temporarily paused. {ov.submission_pause}. The queue will retry after a short wait; no customer attempts have been used by this rejection.</div>
      )}
      {ov?.missing_voice_config && ov.missing_voice_config.length > 0 && (
        <div className="banner banner-warn">
          <AlertCircle size={16} /> Missing Sarvam settings on Worker: {ov.missing_voice_config.join(', ')}.{' '}
          <button className="link-btn" onClick={onVoiceSettings}>Open Voice settings</button>
        </div>
      )}

      <div className="glass-card strip" style={{ alignItems: 'flex-start', flexDirection: 'column', gap: 8 }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem 1.25rem', width: '100%', alignItems: 'center' }}>
          <span><Clock size={14} /> Last scrape: <b>{ov?.last_scrape_at ? when(ov.last_scrape_at) : 'No verified scrape'}</b></span>
          <span>
            <Wallet size={14} /> Est. monthly usage: <b>{rupeesExact(ov?.month_spend_inr ?? 0)}</b> confirmed
            {(ov?.in_flight_spend_inr ?? 0) > 0 && <> + ~{rupeesExact(ov?.in_flight_spend_inr ?? 0)} pending</>}
            {(ov?.unknown_duration_reserve_inr ?? 0) > 0 && <> + ~{rupeesExact(ov?.unknown_duration_reserve_inr ?? 0)} unresolved reserve</>}
            {' '}of <b>{rupees(ov?.budget_inr ?? 0)}</b>
            {(ov?.pending_calls_est_inr ?? 0) > 0 && <span className="desc"> · est. queued {rupeesExact(ov?.pending_calls_est_inr ?? 0)}</span>}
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
            <b>Sarvam credits</b> (manual entry — no live API):{' '}
            {ov?.sarvam_balance_inr != null
              ? <><b>~{rupeesExact(ov.sarvam_balance_inr)}</b> est. remaining{ov.sarvam_balance_at && <span className="desc"> (from {rupees(ov.sarvam_balance_entered_inr ?? 0)} entered {when(ov.sarvam_balance_at)})</span>}</>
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
              <span className="desc">· Estimated costs (₹3.50/min agent + ₹0.40/min telephony; excludes ₹{ov?.rented_number_monthly_inr ?? 59}/mo rental & GST).</span>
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

      <nav className="calls-tabs" role="tablist" aria-label="Call workflow">
        {tabs.map(t => (
          <button key={t.id} role="tab" aria-selected={tab === t.id}
            className={`calls-tab ${tab === t.id ? 'active' : ''}`}
            onClick={() => setTab(t.id)}>
            {t.label}
            {t.count != null && <span className="tab-count">{t.count}</span>}
          </button>
        ))}
        <button className="calls-tab" onClick={onVoiceSettings}>Voice settings</button>
      </nav>

      {tab === 'overview' && (
        <div className="stack" style={{ gap: '1rem' }}>
          {!offline && ov?.check && <TodaysCheck items={ov.check}
            onOpen={t => t === 'scrape' ? onScrape() : t === 'settings' ? onVoiceSettings() : setTab(t)} />}
          {urgentCallbacks.length > 0 && (
            <Section id="urgent-followups" icon={<PhoneIncoming size={18} color="#ad3340" />}
              title={`Urgent advisor follow-ups (${urgentCallbacks.length})`}
              sub="Customers awaiting advisor assistance before automated reminders can resume."
              right={<button className="outline-btn btn-sm" onClick={() => setTab('followups')}>Open Follow-ups</button>}>
              <div className="call-table"><table>
                <thead><tr><th>Priority</th><th>Customer / policy</th><th>Due</th><th>Issue</th><th className="col-act" /></tr></thead>
                <tbody>
                  {urgentCallbacks.slice(0, 5).map(t => {
                    const pr = PRIORITY_BADGE[t.priority ?? 'normal'] ?? PRIORITY_BADGE.normal
                    return (
                      <tr key={t.id}>
                        <td><span className={`badge ${pr[1]}`}>{pr[0]}</span></td>
                        <td><b>{t.name}</b>{t.product && <div className="row-sub">{t.product}{t.policy_no ? ` · ${t.policy_no}` : ''}</div>}</td>
                        <td className="nowrap">{t.to_date ? day(t.to_date) : '—'}{t.premium ? <div className="row-sub">{rupees(t.premium)}</div> : null}</td>
                        <td className="desc">{t.detail}</td>
                        <td className="col-act"><button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => act(`/todos/${encodeURIComponent(t.id)}/done`)}>Done</button></td>
                      </tr>
                    )
                  })}
                </tbody>
              </table></div>
            </Section>
          )}

          <div className="kpis">
            {([
              ['plan', 'Eligible contacts', grouped.length, PhoneCall, '#005e56'],
              ['followups', 'Payments due', payments.length, Wallet, '#925006'],
              ['followups', 'Call back for Dad', ov?.call_back.length ?? 0, PhoneIncoming, '#ad3340'],
              ['followups', 'To-dos', ov?.todos.length ?? 0, ListChecks, '#096a49'],
            ] as const).map(([targetTab, label, n, Icon, color]) => (
              <button key={label} className="glass-card kpi" onClick={() => setTab(targetTab)}>
                <span className="label"><Icon size={14} color={color} /> {label}</span>
                <span className="value" style={{ color: n ? undefined : 'var(--text-muted)' }}>{n}</span>
              </button>
            ))}
          </div>

          {analytics && (
            <Section icon={<History size={18} color="#005e56" />} title={`Call performance (${analytics.period})`}
              sub="Customer calls only. Test calls are tracked separately for financial usage.">
              <div className="analytics-strip">
                <div className="analytics-metric">
                  <div className="m-label">Connected calls</div>
                  <div className="m-val">{analytics.connected_calls} / {analytics.total_calls}</div>
                </div>
                <div className="analytics-metric">
                  <div className="m-label">Avg connected duration</div>
                  <div className="m-val">{analytics.avg_duration_sec != null ? `${analytics.avg_duration_sec}s` : '—'}</div>
                </div>
                <div className="analytics-metric">
                  <div className="m-label">Finished within 60s</div>
                  <div className="m-val">{analytics.within_60s_pct != null ? `${analytics.within_60s_pct}%` : '—'}</div>
                </div>
                <div className="analytics-metric">
                  <div className="m-label">Avg est. connected cost</div>
                  <div className="m-val">{analytics.avg_cost_inr != null ? rupeesExact(analytics.avg_cost_inr) : '—'}</div>
                </div>
                <div className="analytics-metric">
                  <div className="m-label">Test calls (this month)</div>
                  <div className="m-val">{analytics.test_calls_count} · {rupeesExact(analytics.test_calls_spend_inr)}</div>
                </div>
              </div>
              {(ov?.unknown_duration_calls ?? 0) > 0 && (
                <p className="desc" style={{ marginTop: 8 }}>
                  {ov?.unknown_duration_calls} call{ov?.unknown_duration_calls === 1 ? '' : 's'} had missing duration from Sarvam and {ov?.unknown_duration_calls === 1 ? 'is' : 'are'} excluded from average cost until reconciled.{(ov?.unknown_duration_reserve_inr ?? 0) > 0 ? ` A conservative ${rupeesExact(ov?.unknown_duration_reserve_inr ?? 0)} is reserved against the budget and estimated balance, not charged as actual usage.` : ''}
                </p>
              )}
            </Section>
          )}

          {ov?.reach && ov.reach.total.dialled > 0 && (
            <Section id="reach" icon={<PhoneCall size={18} color="#005e56" />} title={`How often calls connect (last ${ov.reach.days} days)`}
              sub="Picked up means someone answered. Conversation means they stayed past the greeting. Test calls are not counted.">
              <div className="call-table"><table>
                <thead><tr><th>Calls</th><th>Dialled</th><th>Picked up</th><th>Conversation</th></tr></thead>
                <tbody>
                  {([['All calls', [ov.reach.total]], ['Time', ov.reach.by_time], ['Try', ov.reach.by_try]] as const).flatMap(([label, list]) => list.map(r => {
                    const share = (n: number) => r.enough ? <>{n} <span className="desc">({Math.round(100 * n / r.dialled)}%)</span></> : n
                    return <tr key={label + r.key}><td>{r.key === 'all' ? <b>{label}</b> : `${label} ${r.key}`}</td>
                      <td>{r.dialled}{!r.enough && <span className="desc"> · too few calls to judge</span>}</td><td>{share(r.picked_up)}</td><td>{share(r.talked)}</td></tr>
                  }))}
                </tbody>
              </table></div>
            </Section>
          )}

          <Section icon={<ListChecks size={18} color="#096a49" />}
            title={openBatches.length ? `Active batches (${openBatches.length})` : 'Active batches'}
            right={<div style={{ display: 'flex', gap: 8 }}>
              <button className="outline-btn btn-sm" onClick={() => setTab('plan')}>Plan new batch</button>
              {openBatches.length > 0 && <button className="outline-btn btn-sm" onClick={() => setTab('queue')}>Open queue</button>}
            </div>}>
            {displayBatches.length ? (
              <div>{displayBatches.map((bd, i) => renderBatchCard(bd, i, true))}</div>
            ) : <Empty text="No batch yet. Go to Plan calls to schedule one." />}
          </Section>
        </div>
      )}

      {tab === 'queue' && (
        <div className="stack" style={{ gap: '1rem' }}>
          <Section icon={<ListChecks size={18} color="#096a49" />}
            title={openBatches.length ? `Active batches (${openBatches.length})` : 'Recent batch'}
            sub="Multiple approved batches run through one centralized queue. Stopping one batch does not affect others.">
            {displayBatches.length ? (
              <div>{displayBatches.map((bd, i) => renderBatchCard(bd, i, false))}</div>
            ) : <Empty text="No batch yet." />}
          </Section>

          <Section id="retries" icon={<Clock size={18} color="#005e56" />} title={`Upcoming tries (${groupedRetries.length} ${workerReady ? 'contacts' : 'policies'})`}
            sub="Automatic retries for customers who didn't pick up. Cancel to stop calling someone this cycle.">
            {upcoming.length ? (
              <div className="call-table"><table>
                <thead><tr><th>Customer</th><th>Try</th><th>When</th><th className="col-act" /></tr></thead>
                <tbody>
                  {groupedRetries.map(g => { const u = g[0]; return (
                    <tr key={u.policy_no}>
                      <td>{groupName(g)}{g.length > 1 && <div className="row-sub">{g.length} policies</div>}</td>
                      <td>{u.try_no} of {AUTO_TRIES}</td>
                      <td className="nowrap">{when(u.next_try_at)} <span className="desc">· {u.slot}</span></td>
                      <td className="col-act">
                        <button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => act(`/policies/${encodeURIComponent(u.policy_no)}/cancel-retry`)}>Cancel contact</button>
                      </td>
                    </tr>
                  )})}
                </tbody>
              </table></div>
            ) : <Empty text="No retries scheduled." />}
          </Section>
        </div>
      )}

      {tab === 'unreached' && (
        <Section id="unreached" icon={<PhoneCall size={18}/>} title="Not reached"
          sub="Due contacts without confirmed reminder delivery. Older calls may lack delivery data. Review history before calling again.">
          <div className="desc">{delivered.size} policies with confirmed delivery · {spokenTo.length} contacts spoke to the agent · {pendingReminder.length} contacts to check</div>
          {pendingReminder.length ? <div className="call-table"><table><thead><tr><th>Contact</th><th>Due</th><th>Last outcome or hold</th><th>Next step</th></tr></thead>
          <tbody>{pendingReminder.map(g=>{
            const p=g[0]
            const ready=grouped.find(rows=>rows.some(x=>x.policy_no===p.policy_no))
            const reason='reason' in p ? p.reason : ''
            return <tr key={p.policy_no}><td>{groupName(g)}</td><td>{p.to_date && day(p.to_date)}</td>
              <td>{p.history?.remark || ('reason' in p ? REASON[reason] ?? reason.replaceAll('_',' ') : 'last_outcome' in p && outcome(p.last_outcome)) || 'No confirmed reminder'}</td>
              <td>{ready && ready.every(x=>!delivered.has(x.policy_no)) ? manualButton(ready) :
                reason==='attempts' ? 'Advisor review' : ['retry_scheduled','in_active_batch'].includes(reason) ?
                <button className="link-btn" onClick={()=>setTab('queue')}>Review queue</button> :
                <button className="link-btn" onClick={()=>setTab('history')}>Check history</button>}</td></tr>
          })}</tbody></table></div> : <Empty text="No outstanding reminders in this view."/>}
        </Section>
      )}
      {tab === 'unreached' && spokenTo.length > 0 && (
        <Section id="spoke" icon={<PhoneIncoming size={18}/>} title={`Spoke to the agent (${spokenTo.length})`}
          sub="These customers answered about their renewal, but full reminder delivery is not confirmed. Check the call before following up.">
          <div className="call-table"><table><thead><tr><th>Contact</th><th>Due</th><th>Status</th><th>Next step</th></tr></thead>
          <tbody>{spokenTo.map(g => <tr key={g[0].policy_no}><td>{groupName(g)}</td><td>{g[0].to_date && day(g[0].to_date)}</td>
            <td><span className="badge badge-blue">Spoke · delivery not confirmed</span></td>
            <td><button className="link-btn" onClick={() => setTab('history')}>Check history</button></td></tr>)}</tbody></table></div>
        </Section>
      )}
      {tab === 'plan' && (
        <Section id="plan" icon={<PhoneCall size={18} color="#005e56" />} title={`Plan calls · ${grouped.length} contacts / ${cands.length} policies`}
          sub={oldest ? `Everyone listed was seen unpaid on the portal on or after ${portalDay(oldest)} (IST). Tick who to call.`
            : 'Only policies seen unpaid today or yesterday in the latest check for their expiry date qualify.'}>
          {range && <p className="sub">WhatsApp reminder range: {day(range[0])} – {day(range[1])}</p>}
          <div className="plan-sticky-toolbar" role="region" aria-label="Call batch selection and approval">
            <div className="plan-sticky-row">
              <div className="plan-sticky-stats">
                <span><b>{selectedGroups.length}</b> contact{selectedGroups.length === 1 ? '' : 's'} · <b>{ticked.size}</b> polic{ticked.size === 1 ? 'y' : 'ies'}</span>
                <span>Est. cost: <b>{typicalPerCallInr > 0 ? `~${rupeesExact(estSelectedCostInr)}` : '—'}</b></span>
                {estRemainingBalanceInr != null && <span>Projected balance: <b>~{rupeesExact(estRemainingBalanceInr)}</b></span>}
                <span className={`badge ${ov?.test_mode ? 'badge-amber' : 'badge-green'}`}>{ov?.test_mode ? 'Test mode' : 'Live customers'}</span>
                <button type="button" className="link-btn" aria-expanded={planDetailsOpen} onClick={() => setPlanDetailsOpen(o => !o)}>
                  {planDetailsOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Details
                </button>
              </div>
              <div className="plan-sticky-btns">
                <button className="premium-btn btn-sm" disabled={actionsBlocked || !!awaitingDadBatch || !ov || !status || !oldest || syncing || busy || savingContact || syncFailed || !ticked.size} onClick={() => createBatch(false)}>
                  <Send size={14} /> {status?.safe_test_mode ? 'Test approval link' : 'Send to Dad'} ({selectedGroups.length})
                </button>
                <button className="outline-btn btn-sm" disabled={actionsBlocked || !ov || !status || !oldest || syncing || busy || savingContact || syncFailed || !ticked.size} onClick={() => createBatch(true)}>
                  Approve without Dad
                </button>
              </div>
            </div>
            {planDetailsOpen && (
              <div className="plan-sticky-details">
                <span>Current est. balance: <b>{ov?.sarvam_balance_inr != null ? `~${rupeesExact(ov.sarvam_balance_inr)}` : 'Not recorded'}</b></span>
                <span>Conservative reserve/call: <b>{reservePerCallInr > 0 ? rupeesExact(reservePerCallInr) : '—'}</b>{selectedGroups.length > 0 && reservePerCallInr > 0 ? ` (${rupeesExact(estReservedSelectionInr)} for selection)` : ''}</span>
                <span>Monthly budget remaining: <b>{budgetRemainingInr != null ? rupeesExact(budgetRemainingInr) : '—'}</b></span>
                {planRestrictions.length > 0 && <span style={{ color: '#925006' }}>Note: {planRestrictions.join(' ')}</span>}
              </div>
            )}
          </div>
          {cands.length > 0 && <div className="calls-plan-tools"><input className="input-field" placeholder="Search customer, plan or policy" aria-label="Search call contacts" value={planSearch} onChange={e => setPlanSearch(e.target.value)} /><span className="desc">One call per mobile · all eligible policies together</span></div>}
          <NotConnected ready={callAgainReady} blocked={callAgainLater} ticked={ticked} onTick={tick} callButton={manualButton}
            onScrape={onScrape} onQueue={() => setTab('queue')} onVerify={() => setTab('followups')} />
          {(callAgainReady.length > 0 || callAgainLater.length > 0) && <div className="reason-head plan-group">
            <div><b>To call ({toCall.length})</b><div className="desc">Not called yet for this renewal, or the date they promised has passed.</div></div></div>}
          {toCall.length ? (
            <div className="call-table"><table>
              <thead><tr>
                <th style={{ width: 36 }}><input type="checkbox" aria-label="Select all call candidates" checked={toCallNos.every(n => ticked.has(n))}
                  onChange={e => tick(toCall.flat(), e.target.checked)} /></th>
                <th>Contact / policies</th><th>Next due</th><th>Total premium</th><th>WhatsApp</th><th>Language</th><th>Consent</th><th>Last outcome</th>
              </tr></thead>
              <tbody>
                {visibleGroups.map(g => {
                  const c = earliest(g)
                  const left = daysLeft(c.to_date)
                  return (
                    <tr key={c.policy_no}>
                      <td><input type="checkbox" aria-label={`Call ${c.name}`} checked={g.every(x => ticked.has(x.policy_no))} onChange={e => tick(g, e.target.checked)} /></td>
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
                      <td>{g.every(x=>delivered.has(x.policy_no)) ? <span className="badge badge-green">Reminder delivered</span>
                        : c.promise_passed ? `Promised ${day(c.promise_passed)}, not renewed yet` : c.history?.remark || outcome(c.last_outcome)}<div>{manualButton(g)}</div>{c.claimed_paid_but_pending && <span className="badge badge-amber" style={{ marginLeft: 6 }}>said paid — not renewed yet</span>}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table></div>
          ) : <Empty text={(() => {
            const waiting = excluded.filter(x => x.reason === 'no_consent').length
            return callAgainReady.length ? 'No new customers to call.' : waiting
              ? `Nobody can be called yet — ${waiting} customer${waiting === 1 ? ' is' : 's are'} due soon but not marked “Agreed to calls”. Mark them under Not calling now below.`
              : 'Nobody due in the next 10 days can be called. Customers appear here 10 days before their due date.'
          })()} />}
          {notNow.length > 0 && (() => {
            const open = showExcluded ?? cands.length === 0
            const order = REASON_HELP.map(([r]) => r)
            const groups = [...new Set(notNow.map(x => x.reason))]
              .sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99))
            return (
              <div className="excluded">
                <button className="link-btn" onClick={() => setShowExcluded(!open)}>
                  {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Not calling now ({notNow.length}): due soon, with the reason for each
                </button>
                {open && groups.map(reason => {
                  const rows = notNow.filter(x => x.reason === reason)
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
                            return (
                              <tr key={x.policy_no}>
                                <td>{x.name}<div className="row-sub">{x.policy_no}</div>{x.history?.remark && <div className="row-sub">{x.history.remark}</div>}</td>
                                <td className="nowrap">{x.to_date ? <>Due {day(x.to_date)} <span className="desc">({dueText(x.to_date)})</span></> : null}</td>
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

        </Section>
      )}

      {tab === 'followups' && (
        <div className="stack" style={{ gap: '1rem' }}>
          {unverified.length > 0 && (
            <Section id="verify-calls" icon={<AlertCircle size={18} color="#925006" />} title={`Calls to verify (${unverified.length})`}
              sub="No result came back for these calls. The customers are not called again until you settle them.">
              <p className="desc">{VERIFY_HELP}</p>
              <div className="call-table"><table>
                <thead><tr><th>Customer / policy</th><th>Call time</th><th>What happened?</th></tr></thead>
                <tbody>
                  {unverified.map(c => (
                    <tr key={c.id}>
                      <td><b>{c.name || 'Customer'}</b>{c.policy_nos && <div className="row-sub">{c.policy_nos}</div>}</td>
                      <td className="nowrap">{when(c.placed_at)}</td>
                      <td>{verifyButtons(c)}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            </Section>
          )}
          <Section id="callback" icon={<PhoneIncoming size={18} color="#ad3340" />} title={`Advisor follow-ups (${ov?.call_back.length ?? 0})`}
            sub={ov?.call_back.length ? 'Payment verifications, payment assistance, and advisor callbacks prioritized by due date. Mark Done after resolving.' : undefined}>
            {ov?.call_back.length ? (
              <div className="call-table"><table>
                <thead><tr><th>Type & priority</th><th>Customer / policy</th><th>Due</th><th>Reported action & summary</th><th>Call time</th><th className="col-act" /></tr></thead>
                <tbody>
                  {ov.call_back.map(t => {
                    const pr = PRIORITY_BADGE[t.priority ?? 'normal'] ?? PRIORITY_BADGE.normal
                    const cat = FOLLOWUP_BADGE[t.followup_category ?? 'advisor_callback'] ?? FOLLOWUP_BADGE.advisor_callback
                    return (
                      <tr key={t.id}>
                        <td>
                          <span className={`badge ${cat[1]}`}>{cat[0]}</span>
                          <div style={{ marginTop: 4 }}><span className={`badge ${pr[1]}`}>{pr[0]}</span></div>
                        </td>
                        <td><b>{t.name}</b>{t.product && <div className="row-sub">{t.product}{t.policy_no ? ` · ${t.policy_no}` : ''}</div>}</td>
                        <td className="nowrap">{t.to_date ? day(t.to_date) : '—'}{t.premium ? <div className="row-sub">{rupees(t.premium)}</div> : null}</td>
                        <td>
                          {t.reported_action && <div><b>{t.reported_action}</b></div>}
                          <div>{t.detail}</div>
                          {t.summary && t.summary !== t.detail && <div className="row-sub">{t.summary}</div>}
                          {t.next_action && <div className="row-sub">Next: {t.next_action}</div>}
                        </td>
                        <td className="col-time">{when(t.call_placed_at ?? t.created_at)}</td>
                        <td className="col-act"><button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => act(`/todos/${encodeURIComponent(t.id)}/done`)}>Done</button></td>
                      </tr>
                    )
                  })}
                </tbody>
              </table></div>
            ) : <Empty text="Nobody is waiting for Dad." />}
          </Section>

          <Section id="payments" icon={<Wallet size={18} color="#925006" />} title={`Payment commitments (${payments.length})`}
            sub={payments.length ? 'Future payment commitments — overdue first. Policies remain unrenewed until portal-confirmed.' : undefined}>
            {payments.length ? (
              <div className="call-table"><table>
                <thead><tr><th>Customer / policy</th><th>Premium</th><th>Promised date</th><th>Due date</th><th>Route</th><th>What they said</th></tr></thead>
                <tbody>
                  {payments.map(p => (
                    <tr key={p.policy_no}>
                      <td><b>{p.name}</b>{p.product && <div className="row-sub">{p.product}</div>}</td>
                      <td>{rupees(p.premium)}</td>
                      <td className="nowrap" style={{ color: p.overdue ? '#ad3340' : p.promised_date === today ? '#925006' : undefined }}>
                        {p.promised_date ? day(p.promised_date) : 'No date'}{p.overdue && ' (overdue)'}
                        {p.after_expiry ? <span className="badge badge-red" style={{ marginLeft: 6 }}>after expiry</span> : null}
                      </td>
                      <td>{day(p.to_date)}</td>
                      <td>
                        {p.payment_route === 'advisor_transfer_planned'
                          ? <span className="badge badge-blue">Transfer planned</span>
                          : <span className="badge badge-grey">{p.source === 'dad' ? 'Dad' : 'Payment commitment'}</span>}
                      </td>
                      <td className="desc">{p.said}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            ) : <Empty text="No open promises." />}
          </Section>

          {insurerClaims.length > 0 && (
            <Section id="insurer-claims" icon={<CheckCircle2 size={18} color="#925006" />} title={`Reported direct insurer payments — unverified (${insurerClaims.length})`}
              sub="Customers reported paying Star Health directly. Not marked renewed until confirmed on the portal.">
              <div className="call-table"><table>
                <thead><tr><th>Customer / policy</th><th>Premium</th><th>Due date</th><th>Reported action</th><th>Call time</th></tr></thead>
                <tbody>
                  {insurerClaims.map(c => (
                    <tr key={c.policy_no}>
                      <td><b>{c.name}</b>{c.product && <div className="row-sub">{c.product} · {c.policy_no}</div>}</td>
                      <td>{rupees(c.premium)}</td>
                      <td>{day(c.to_date)}</td>
                      <td><span className="badge badge-amber">Insurer claim (unverified)</span>{c.call_summary && <div className="row-sub">{c.call_summary}</div>}<div className="row-sub">Next: {c.next_action}</div></td>
                      <td className="col-time">{when(c.call_placed_at ?? null)}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            </Section>
          )}

          <Section id="todos" icon={<ListChecks size={18} color="#096a49" />} title={`Review & notice tasks (${ov?.todos.length ?? 0})`}>
            {ov?.todos.length ? (
              <div className="call-table"><table><tbody>
                {ov.todos.map(t => {
                  const cat = FOLLOWUP_BADGE[t.followup_category ?? t.kind] ?? [TODO_KIND[t.kind] ?? t.kind, 'badge-grey']
                  return (
                    <tr key={t.id}>
                      <td>
                        <div className="task-label"><span className={`badge ${cat[1]}`}>{cat[0]}</span></div>
                        {t.name && <b>{t.name} </b>}{t.product && <span className="desc">({t.product}) </span>}
                        <div>{t.detail || 'Review call transcript'}</div>
                        {t.next_action && <div className="row-sub">Next: {t.next_action}</div>}
                      </td>
                      <td className="col-time">{when(t.created_at)}</td>
                      <td className="col-act"><button className="outline-btn btn-sm" disabled={actionsBlocked} onClick={() => act(`/todos/${encodeURIComponent(t.id)}/done`)}>Done</button></td>
                    </tr>
                  )
                })}
              </tbody></table></div>
            ) : <Empty text="Nothing to do." />}
          </Section>
        </div>
      )}

      {tab === 'history' && (
        <Section id="history" icon={<History size={18} color="#54697b" />} title={`Recent calls (${history.length})`}
          right={<div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
            <input className="input-field" style={{ width: 180, padding: '0.3rem 0.5rem' }} placeholder="Search customer or policy" aria-label="Search call history" value={historySearch} onChange={e => setHistorySearch(e.target.value)} />
            <select className="input-field" aria-label="Filter call history" value={historyFilter} onChange={e => setHistoryFilter(e.target.value)}>
              <option value="all">All outcomes</option>
              <option value="will_pay">Will pay</option>
              <option value="already_paid">Already paid</option>
              <option value="advisor">Advisor follow-up</option>
              <option value="missed">No answer / busy</option>
              <option value="review">Needs review</option>
              <option value="over_60s">Calls over 60s</option>
              <option value="answered">Answered</option>
              <option value="test">Test calls</option>
            </select>
            <select className="input-field" aria-label="Filter by language" value={historyLang} onChange={e => setHistoryLang(e.target.value)}>
              <option value="all">All languages</option>
              {Object.entries(LANGS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <select className="input-field" aria-label="Filter by date" value={historyDate} onChange={e => setHistoryDate(e.target.value as 'all' | 'today' | '7d')}>
              <option value="all">All dates</option>
              <option value="today">Today</option>
              <option value="7d">Last 7 days</option>
            </select>
            {historyBatches.length > 0 && (
              <select className="input-field" aria-label="Filter by batch" value={historyBatch} onChange={e => setHistoryBatch(e.target.value)}>
                <option value="all">All batches</option>
                {historyBatches.map(id => <option key={id} value={id}>Batch {id.slice(0, 8)}</option>)}
              </select>
            )}
          </div>}>
          {history.length ? (
            <div className="call-table"><table>
              <thead><tr><th /><th>Who</th><th>When & duration</th><th>Language</th><th>Outcome</th><th>Est. cost</th><th>Summary</th></tr></thead>
              <tbody>
                {history.flatMap(c => {
                  const rows = [
                    <tr key={c.id}>
                      <td><button className="link-btn" aria-label={`Transcript for ${c.name || 'call'}`} aria-expanded={openCall === c.id} onClick={() => toggleCall(c.id)}>{openCall === c.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</button></td>
                      <td><b>{c.kind === 'customer' ? c.name || 'Customer' : 'Dad (evening summary)'}</b>
                        {c.policy_nos && <div className="row-sub">{c.policy_nos}</div>}
                        {c.test ? <span className="badge badge-amber" style={{ marginLeft: 6 }} title="Rang your test number, not the customer">Test</span>
                          : c.try_no && c.kind === 'customer' ? <span className="desc"> · try {c.try_no}</span> : null}</td>
                      <td className="nowrap">{when(c.placed_at)}{c.duration_sec != null && <div className="row-sub">{c.duration_sec}s</div>}</td>
                      <td>{c.language ? LANGS[c.language] ?? c.language : ''}</td>
                      <td>{c.reminder_delivered && !c.test && <div><span className="badge badge-green">Reminder delivered</span></div>}{c.placement_rejected ? <span className="badge badge-amber">Call not placed</span> : c.disposition === 'result_unknown' && c.result_at === null ? <span className="badge badge-amber">Result unverified</span> : c.disposition ? c.remark ?? OUTCOME[c.disposition] ?? c.disposition : c.connected === null
                        ? (() => {
                            const sec = c.elapsed_sec ?? Math.max(0, Math.floor((Date.now() - Date.parse(c.placed_at)) / 1000))
                            const delayed = c.result_delayed || sec >= (ov?.delayed_result_sec ?? 600)
                            return <span className={`badge ${delayed ? 'badge-amber' : 'badge-blue'}`}>{delayed ? 'Result delayed' : c.provider_accepted === false ? 'Submission unconfirmed' : (sec < 60 ? 'Call submitted' : 'Awaiting result')}</span>
                          })()
                        : c.connected ? 'Answered' : 'No answer'}
                        {c.payment_context === 'advisor_transfer_reported' && <span className="badge badge-amber" style={{ marginLeft: 6 }}>Payment verification</span>}
                        {c.payment_context === 'payment_help_requested' && <span className="badge badge-blue" style={{ marginLeft: 6 }}>Payment assistance</span>}
                        {c.greeting_disconnect && !c.remark && <span className="badge badge-amber" style={{ marginLeft: 6 }}>Greeting disconnect</span>}
                        {c.needs_review ? <span className="badge badge-amber" style={{ marginLeft: 6 }}>needs review</span> : null}</td>
                      <td className="nowrap">
                        {c.cost_status === 'unknown_duration'
                          ? <span className="badge badge-amber">Unknown duration</span>
                          : c.cost_status === 'in_flight'
                            ? <span className="desc">~{rupeesExact(c.cost_inr ?? 7.8)} (reserved)</span>
                            : c.cost_inr != null
                              ? rupeesExact(c.cost_inr)
                              : '—'}
                      </td>
                      <td className="desc">{c.summary || (c.needs_review ? 'Open transcript to review' : '—')}</td>
                    </tr>,
                  ]
                  if (openCall === c.id) {
                    rows.push(<tr key={`${c.id}-t`}><td /><td colSpan={6}>
                      <pre className="transcript">{transcripts[c.id] ?? 'Loading…'}</pre>
                      {(c.can_confirm_dialled || c.can_confirm_not_dialled) && <div className="row-sub">
                        <p>{VERIFY_HELP}</p>
                        {verifyButtons(c)}
                      </div>}
                    </td></tr>)
                  }
                  return rows
                })}
              </tbody>
            </table></div>
          ) : <Empty text="No calls match this filter." />}
        </Section>
      )}

      {screen && <RemoteScreen name="operator_whatsapp" onClose={() => setScreen(false)}
        closeBrowserOnExit={!status?.running} interactive={!status?.running} />}
    </motion.div>
  )
}
