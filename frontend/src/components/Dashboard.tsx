import RunIssues from './RunIssues'
import { useLiveRead } from '../utils/useLiveRead'
import { useState, useEffect, useRef } from 'react'
import BirthdaysCard from './BirthdaysCard'
import type { CustomerFilter } from './CustomersPage'
import { motion } from 'framer-motion'
import {
  Send, Bell, AlertTriangle, Download, StopCircle, Users, CheckCircle2, Clock,
  FileDown, FolderOpen, XCircle, Monitor, MessageCircle, ShieldCheck, Settings, RefreshCw, Printer, Calendar, ArrowUpRight, ArrowRight, ChevronLeft, ChevronRight,
} from 'lucide-react'
import ReviewModal from './ReviewModal'
import SendLog from './SendLog'
import ConfirmClearModal from './ConfirmClearModal'
import RemoteScreen from './RemoteScreen'
import { apiFetch, downloadCsv, downloadPdfs, downloadSnapshot, downloadPrintBundle } from '../utils/api'
import { useBackend, type Mode, type LastEvent, type ScreenName, type ConnectionState, type Health, type Status } from '../utils/backendState'
import { describeScrapedAt } from '../utils/format'

// Today as YYYY-MM-DD in the browser's local time (toISOString() would give the UTC date).
const todayLocal = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const RUN_LABELS: Record<Mode, string> = {
  notice: 'Send Renewal Notices',
  reminder: 'Send Reminders',
  grace: 'Scrape Grace Period',
  book: 'Update customer book',
}
const MODE_NAMES: Record<Mode, string> = {
  notice: 'Renewal notices',
  reminder: 'Reminders',
  grace: 'Grace period',
  book: 'Customer book',
}
const LOG_COLORS: Record<string, string> = {
  ok: '#78e5b7',
  err: '#ff949b',
  warn: '#ffcd72',
}

const elapsed = (iso: string | null, now: number) => {
  if (!iso) return ''
  const s = Math.max(0, Math.floor((now - new Date(iso).getTime()) / 1000))
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`
}

// Remember which finished run was already reacted to, so a refresh doesn't
// pop the review screen up again (storage can be unavailable — that's fine).
const eventKey = (ev: LastEvent) => `${ev.at}|${ev.id}`
const seenEvent = () => { try { return localStorage.getItem('lastSeenEvent') || '' } catch { return '' } }
const markSeen = (k: string) => { try { localStorage.setItem('lastSeenEvent', k) } catch { /* ignore */ } }

export default function Dashboard({ onOpenSettings, onOpenCustomers, onOpenMonth }: {
  onOpenSettings: () => void, onOpenCustomers?: (f: CustomerFilter) => void, onOpenMonth?: (month: string) => void
}) {
  const { status, logs, clearLogs, connected, refresh } = useBackend()
  const [today, setToday] = useState(todayLocal)
  const [months, setMonths] = useState<{ month: string, label: string, total: number, notices_sent: number }[]>([])
  const [fromDate, setFromDate] = useState(todayLocal())
  const [toDate, setToDate] = useState(todayLocal())
  useEffect(() => {
    const checkDate = () => {
      const day = todayLocal()
      if (today !== day) {
        if (fromDate === today && toDate === today) { setFromDate(day); setToDate(day) }
        setToday(day)
      }
    }
    const timer = setInterval(checkDate, 60000)
    document.addEventListener('visibilitychange', checkDate)
    return () => { clearInterval(timer); document.removeEventListener('visibilitychange', checkDate) }
  }, [today, fromDate, toDate])
  const [starting, setStarting] = useState<Mode | null>(null)  // clicked, waiting for the backend to confirm
  const [confirmRun, setConfirmRun] = useState<Mode | null>(null)
  const [reviewOpen, setReviewOpen] = useState(false)
  const [tab, setTab] = useState<'log' | 'results'>('log')
  const [now, setNow] = useState(Date.now())
  const [actionError, setActionError] = useState('')
  const [screenOpen, setScreenOpen] = useState<ScreenName | null>(null)   // remote screen window
  const runDates = useRef({ from: fromDate, to: toDate })
  const activity = useRef<HTMLDivElement>(null)
  const showActivity = (next: 'log' | 'results') => {
    setTab(next)
    activity.current?.scrollIntoView({ block: 'center' })
  }
  const consoleRef = useRef<HTMLDivElement>(null)

  const running = !!status?.running
  const csv = status?.csv
  const [syncing, setSyncing] = useState(false)
  const busy = syncing || !connected || !status || running || starting !== null || reviewOpen || !!status?.checking

  // The backend confirmed the run → drop the local "starting" state
  useEffect(() => { if (running || status?.last_event?.at) setStarting(null) }, [running, status?.last_event?.at])

  // Tick the elapsed timer while something runs
  useEffect(() => {
    if (!running) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [running])

  // React once to each finished run: open the review screen / show the results
  const lastEvent = status?.last_event
  useEffect(() => {
    if (!lastEvent) return
    const key = eventKey(lastEvent)
    if (key === seenEvent()) return
    markSeen(key)
    if (lastEvent.type === 'scrape_done' && (lastEvent.count ?? 0) > 0) setReviewOpen(true)
    if (lastEvent.phase === 'send') setTab('results')
  }, [lastEvent])

  // Keep the console pinned to the newest line — scrolls the console only, never the page
  useEffect(() => {
    const el = consoleRef.current
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80) el.scrollTop = el.scrollHeight
  }, [logs, tab])

  const monthRead = useLiveRead('/api/renewals/months', (d: { months: typeof months }) => setMonths(d.months || []))

  const handleRun = (mode: Mode) => {
    setActionError('')
    if (mode !== 'grace' && fromDate > toDate) {   // YYYY-MM-DD strings compare like dates
      setActionError("'Expiry from' is after 'Expiry to' — swap the dates and try again.")
      return
    }
    // Every run starts by clearing renewals.csv — offer to download it first
    if ((csv?.total ?? 0) > 0) setConfirmRun(mode)
    else startRun(mode)
  }

  const startRun = async (mode: Mode) => {
    setConfirmRun(null)
    if (busy) { setActionError('Check the connection and current run before starting.'); return }
    setStarting(mode)
    setTab('log')
    runDates.current = { from: fromDate, to: toDate }
    try {
      const res = await apiFetch('/api/run', {
        method: 'POST',
        // Grace ignores the dates — it scrapes the whole Grace tab
        body: JSON.stringify({ mode, from_date: fromDate, to_date: toDate }),
      })
      const data = await res.json()
      if (!res.ok || data.status !== 'started') throw new Error(data.message || data.detail || 'Could not start the run.')
    } catch (e: any) {
      setStarting(null)
      setActionError(e.message || 'Could not reach the backend.')
    }
  }

  const handleStop = async () => {
    await postAction('/api/stop', 'Could not stop the run.')
  }

  const postAction = async (path: string, fallback: string) => {
    setActionError('')
    try {
      const res = await apiFetch(path, { method: 'POST' })
      const d = await res.json()
      if (!res.ok || d.status === 'error' || d.status?.ok === false || d.error)
        throw new Error(d.detail || d.status?.error || d.error || d.message || fallback)
      return true
    } catch (e) {
      setActionError(e instanceof Error ? e.message : fallback)
      return false
    }
  }

  const download = () => { downloadCsv().catch(e => setActionError(e.message)) }
  const bundle = () => { downloadPrintBundle().catch(e => setActionError(e.message)) }
  const pdfs = () => { downloadPdfs().catch(e => setActionError(e.message)) }
  const checkNow = async () => {
    setActionError('')
    try {
      const d = await (await apiFetch('/api/health/check', { method: 'POST' })).json()
      if (d.status !== 'started') setActionError(d.message || 'Could not start the check.')
    } catch { setActionError('Could not reach the server.') }
  }
  const [unlinking, setUnlinking] = useState(false)
  const unlinkWhatsApp = async () => {
    if (!window.confirm('Unlink WhatsApp from this automation?\n\nIt logs this computer out of WhatsApp and forgets the session. '
      + 'Nothing is deleted from the phone or your customer data. To send again, use Link WhatsApp and scan the QR.')) return
    setActionError(''); setUnlinking(true)
    try {
      const res = await apiFetch('/api/screen/whatsapp/unlink', { method: 'POST' })
      const d = await res.json()
      if (!res.ok) setActionError(d.detail || 'Could not unlink WhatsApp.')
      else window.alert(d.message)
    } catch { setActionError('Could not reach the server.') }
    finally { setUnlinking(false) }
  }
  // The browser a running phase is using must stay open when the remote screen closes
  const runUses = (name: ScreenName) => running && ((name === 'portal' && status?.phase === 'scrape') || (name === 'whatsapp' && status?.phase === 'send') || (name === 'operator_whatsapp' && status?.phase === 'dadlink'))

  const [updating, setUpdating] = useState(false)
  const [runMode, setRunMode] = useState<'notice' | 'reminder' | 'grace'>('notice')
  // How many policies in the customer book fall in the chosen dates
  const [dueCount, setDueCount] = useState<number | null>(null)
  const duePath = fromDate && toDate && fromDate <= toDate && runMode !== 'grace'
    ? `/api/customers/due?start=${fromDate}&end=${toDate}` : ''
  useEffect(() => setDueCount(null), [duePath])
  const dueRead = useLiveRead(duePath, (d: { count: number | null }) => setDueCount(d.count), 250)
  const openPdfs = () => postAction('/api/open/pdfs', 'Could not open the PDF folder.')
  const syncNow = async () => {
    setSyncing(true)
    if (await postAction('/api/sync/now', 'Drive sync failed.')) refresh()
    setSyncing(false)
  }
  const [book, setBook] = useState<{ due_7_days?: number, due_30_days?: number, lapsed_30_days?: number, renewed_30_days?: number, policies?: number }>({})
  const summaryRead = useLiveRead('/api/customers/summary', setBook)
  const stale = [monthRead, dueRead, summaryRead].some(r => r.failed)
  const refreshing = [monthRead, dueRead, summaryRead].some(r => r.loading)
  // While the new version installs, this tab waits for it and then reloads itself into it,
  // so the old page never sits there saying "installing"
  const fromVersion = useRef('')
  const observedVersion = status?.update?.current
  useEffect(() => {
    if (!updating && !status?.update?.installing) fromVersion.current = observedVersion || ''
    else if (!fromVersion.current) fromVersion.current = observedVersion || ''
    else if (observedVersion && observedVersion !== fromVersion.current) window.location.reload()
  }, [updating, status?.update?.installing, observedVersion])
  useEffect(() => {
    if (!updating && !status?.update?.installing) return
    const timer = setInterval(async () => {
      try {
        const res = await apiFetch('/api/update', { cache: 'no-store' })
        const d = res.ok ? await res.json() : null
        if (d?.current && fromVersion.current && d.current !== fromVersion.current) window.location.reload()
      } catch { /* the app is restarting */ }
    }, 3000)
    return () => clearInterval(timer)
  }, [updating, status?.update?.installing])
  const updateNow = async () => {
    if (!window.confirm('Install the new version now?\n\nThe app closes, a window shows the progress, and the dashboard opens again by itself '
      + 'in a few minutes. Your customers, logins and settings are kept.')) return
    fromVersion.current = status?.update?.current || ''
    setActionError(''); setUpdating(true)
    try {
      const res = await apiFetch('/api/update/install', { method: 'POST' })
      const d = await res.json()
      if (!res.ok) { setActionError(d.detail || 'The update could not start.'); setUpdating(false) }
    } catch { setActionError('Could not reach the app.'); setUpdating(false) }
  }

  // ── What's happening now / what to do next ───────────────────
  const renderNow = () => {
    if (!status) return null
    const out = []

    // Desktop install: a newer version is published
    const up = status.update
    if ((up?.available || up?.installing || updating) && up && !status.attention) {
      out.push(
        <div key="update" className="banner banner-run">
          <Download size={20} color="#005e56" />
          <div className="grow">
            <div className="title">{updating || up.installing ? 'Installing the new version — the dashboard reopens by itself in a few minutes'
                                                               : `A new version is available (${up.latest})`}</div>
            {!(updating || up.installing) && <div className="detail">{running ? 'You can update after this run finishes.' : 'One click — your customers, logins and settings are kept.'}</div>}
          </div>
          {!(updating || up.installing) && (
            <button className="premium-btn btn-sm" onClick={updateNow} disabled={running || !!status.checking}>Update now</button>
          )}
        </div>
      )
    }

    // A step only a person can do: portal login (OTP) or WhatsApp QR
    if (status.attention) {
      const a = status.attention
      out.push(
        <div key="attention" className="banner banner-warn">
          {a.screen === 'portal' ? <ShieldCheck size={20} color="#925006" /> : <MessageCircle size={20} color="#925006" />}
          <div className="grow">
            <div className="title" style={{ color: '#925006' }}>Needs you: {a.reason}</div>
            <div className="detail">The run is waiting — it continues by itself once this is done.</div>
          </div>
          <button className="btn-warn btn-sm" onClick={() => setScreenOpen(a.screen)} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Monitor size={15} /> Open {a.screen === 'portal' ? 'portal login' : 'WhatsApp'} screen
          </button>
        </div>
      )
    }

    if (status.checking) {
      out.push(
        <div key="checking" className="banner banner-run">
          <div className="spinner" />
          <div className="grow">
            <div className="title">Checking that the portal and WhatsApp still work…</div>
            <div className="detail">Takes about a minute. Nothing is sent. Runs can start when it's done.</div>
          </div>
        </div>
      )
    }

    const health = status.health
    if (!running && !status.checking && health?.overall === 'broken') {
      const bad = Object.entries(health.parts || {}).filter(([, r]) => r?.status === 'broken')
      out.push(
        <div key="health" className="banner banner-err">
          <XCircle size={20} color="#ad3340" />
          <div className="grow">
            <div className="title">The check on {describeScrapedAt(health.at || '').label} found a problem — a website may have changed</div>
            {bad.map(([n, r]) => (
              <div key={n} className="detail">{n === 'portal' ? 'Star Health portal' : 'WhatsApp'}: {r!.message}</div>
            ))}
            <div className="detail">Runs may fail until this is fixed. Download the snapshot and send it to whoever maintains the automation.</div>
          </div>
          {!!health.snapshots?.length && (
            <button className="outline-btn btn-sm" onClick={() => downloadSnapshot(health.snapshots![0]).catch(e => setActionError(e.message))}>
              <Download size={15} /> Snapshot
            </button>
          )}
          <button className="outline-btn btn-sm" onClick={checkNow}>Check again</button>
        </div>
      )
    }

    if (running) {
      const p = status.progress
      const dadLink = status.phase === 'dadlink'
      const sending = status.phase === 'send' || dadLink
      const pct = sending && p.total ? Math.round(((p.done - 1) / p.total) * 100) : 0
      out.push(
        <div key="run" className="banner banner-run">
          <div className="spinner" />
          <div className="grow">
            <div className="title">
              {sending ? 'Sending on WhatsApp' : 'Scraping the Star Health portal'} · {dadLink ? 'Call list' : (status.mode as string) === 'schedules' ? 'Renewed schedules' : MODE_NAMES[status.mode || 'notice']}
            </div>
            <div className="detail">
              {sending
                ? (p.total ? `Customer ${p.done} of ${p.total}` : 'Opening WhatsApp Web…')
                : (p.done ? `${p.done} customer${p.done !== 1 ? 's' : ''} found so far` : 'Opening the portal…')}
              {' · '}{elapsed(status.started_at, now)}
              {status.stopping && ' · stopping after the current customer…'}
            </div>
            {sending && !status.stopping && (
              <div className="detail" style={{ color: '#925006' }}>
                Please don't use the keyboard or mouse until sending finishes — it pastes each message.
              </div>
            )}
            <div className="progress-track">
              <div className={`progress-bar ${sending && p.total ? '' : 'indeterminate'}`}
                style={sending && p.total ? { width: `${Math.max(pct, 3)}%` } : undefined} />
            </div>
          </div>
          <button className="outline-btn btn-sm" onClick={() => setScreenOpen(dadLink ? 'operator_whatsapp' : sending ? 'whatsapp' : 'portal')}>
            <Monitor size={15} /> Watch {sending ? 'WhatsApp' : 'portal'}
          </button>
          <button className="btn-stop btn-sm" onClick={handleStop} disabled={status.stopping}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <StopCircle size={16} /> {status.stopping ? 'Stopping…' : 'Stop'}
          </button>
        </div>
      )
      return out
    }

    // Sync between computers isn't working (or hasn't for a while): the other computer's sends may be unknown
    const sy = status.sync
    const syncStale = sy?.on && (sy.ok === false || !sy.last || Date.now() - new Date(sy.last).getTime() > 30 * 60 * 1000)
    if (syncStale) {
      out.push(
        <div key="sync" className="banner banner-warn">
          <RefreshCw size={20} color="#925006" />
          <div className="grow">
            <div className="title" style={{ color: '#925006' }}>Not synced with the other computer{sy?.last ? ` since ${describeScrapedAt(sy.last).label}` : ''}</div>
            <div className="detail">{sy?.error || 'Is Google Drive running on this computer?'} — until it syncs, anything the other computer
              scraped or sent isn't known here.</div>
          </div>
          <button className="outline-btn btn-sm" onClick={syncNow} disabled={busy}>{syncing ? 'Syncing…' : 'Sync now'}</button>
        </div>
      )
    }

    const ev = status.last_event
    if (ev && (ev.type === 'stopped' || ((ev.type === 'failed' || ev.type === 'partial') && status.run_issues === undefined))) {
      out.push(
        <div key="bad" className={`banner ${ev.type === 'failed' ? 'banner-err' : 'banner-warn'}`}>
          {ev.type === 'failed' ? <XCircle size={20} color="#ad3340" /> : <StopCircle size={20} color="#925006" />}
          <div className="grow">
            <div className="title">{ev.type === 'failed' ? 'Last run failed' : ev.type === 'partial' ? 'Last run incomplete' : 'Last run was stopped'}</div>
            <div className="detail">{ev.message}</div>
          </div>
          <button className="outline-btn btn-sm" onClick={() => showActivity('log')}>See log</button>
        </div>
      )
    }

    // First-time setup: a checklist of what's still missing before a run can work
    const conn = status.connections
    const steps = [
      { done: status.details_ready, title: 'Your details', hint: 'name, phone and a test number',
        action: 'Open Settings', icon: <Settings size={15} />, go: () => onOpenSettings() },
      { done: conn?.whatsapp?.state === 'linked', title: 'Link WhatsApp', hint: 'scan the QR with your phone',
        action: 'Link WhatsApp', icon: <MessageCircle size={15} />, go: () => setScreenOpen('whatsapp') },
      { done: conn?.portal?.state === 'logged_in', title: 'Log in to Star Health', hint: 'user ID, OTP, security answer',
        action: 'Log in to portal', icon: <ShieldCheck size={15} />, go: () => setScreenOpen('portal') },
    ]
    if (!status.attention && steps.some(st => !st.done)) {
      const next = steps.find(st => !st.done)!
      out.push(
        <div key="setup" className="banner banner-run" style={{ alignItems: 'flex-start' }}>
          <Monitor size={20} color="#005e56" style={{ marginTop: 2 }} />
          <div className="grow">
            <div className="title">
              {status.health?.at ? 'Before your next run' : 'Set up your account'} — {steps.filter(st => st.done).length} of 3 done
            </div>
            <div className="detail" style={{ marginBottom: '0.6rem' }}>Each step is done once and remembered. Already done one? Open it once and it's confirmed.</div>
            <div style={{ display: 'flex', gap: '0.6rem', flexWrap: 'wrap' }}>
              {steps.map((st, i) => (
                <button key={st.title} onClick={st.go}
                  className={st === next ? 'premium-btn btn-sm' : 'outline-btn btn-sm'}
                  style={{ display: 'flex', alignItems: 'center', gap: 8, textAlign: 'left', opacity: st.done ? 0.75 : 1 }}>
                  <span style={{ fontWeight: 700 }}>{st.done ? '✓' : `${i + 1}.`}</span>
                  <span>{st.title}<span style={{ display: 'block', fontSize: '0.75rem', opacity: 0.8 }}>{st.done ? 'done' : st.hint}</span></span>
                  {!st.done && st.icon}
                </button>
              ))}
            </div>
          </div>
        </div>
      )
    }

    const pendingCount = csv?.pending ?? 0
    if (ev?.type === 'send_done') {
      // Result of the send first; anyone still unsent can be reviewed from here
      out.push(
        <div key="sent" className="banner banner-ok">
          <CheckCircle2 size={20} color="#096a49" />
          <div className="grow">
            <div className="title">{ev.message}</div>
            <div className="detail">{describeScrapedAt(ev.at).label}</div>
          </div>
          <button className="outline-btn btn-sm" onClick={() => showActivity('results')}>View results</button>
          {pendingCount > 0 && (
            <button className="btn-warn btn-sm" onClick={() => setReviewOpen(true)}
              style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Send size={15} /> Review {pendingCount} not sent
            </button>
          )}
        </div>
      )
    } else if (csv && pendingCount > 0) {
      const what = csv.pending_mode === 'reminder' ? 'reminders' : 'renewal notices'
      const { label, daysAgo } = describeScrapedAt(csv.pending_scraped_at)
      out.push(
        <div key="pending" className="banner banner-warn">
          <AlertTriangle size={20} color="#925006" />
          <div className="grow">
            <div className="title" style={{ color: '#925006' }}>
              {pendingCount} customer{pendingCount !== 1 && 's'} waiting — {what} not sent yet
            </div>
            {label && (
              <div className="detail" style={daysAgo >= 2 ? { color: '#995505' } : undefined}>
                Scraped {label}{daysAgo >= 2 && ` · ${daysAgo} days ago — re-scrape if customers may have paid since`}
              </div>
            )}
          </div>
          <button className="btn-warn btn-sm" onClick={() => setReviewOpen(true)}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Send size={15} /> Review list
          </button>
        </div>
      )
    } else if (ev && (ev.type === 'grace_done' || ev.type === 'scrape_done')) {
      out.push(
        <div key="ok" className="banner banner-ok">
          <CheckCircle2 size={20} color="#096a49" />
          <div className="grow">
            <div className="title">{ev.message}</div>
            <div className="detail">{describeScrapedAt(ev.at).label}</div>
          </div>
          {(csv?.total ?? 0) > 0 && (
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button className="outline-btn btn-sm" onClick={bundle}><Printer size={15} /> Print Bundle</button>
              <button className="outline-btn btn-sm" onClick={download}><Download size={15} /> Download CSV</button>
            </div>
          )}
        </div>
      )
    }
    return out
  }

  const scraped = csv ? describeScrapedAt(csv.scraped_at).label : ''
  const connectedAll = status?.connections?.portal?.state === 'logged_in' && status?.connections?.whatsapp?.state === 'linked'

  return (
    <>
      {confirmRun && csv && (
        <ConfirmClearModal
          total={csv.total}
          unsent={csv.pending}
          lastRun={csv.run_label || 'Renewals'}
          nextRun={RUN_LABELS[confirmRun]}
          onContinue={() => startRun(confirmRun)}
          onCancel={() => setConfirmRun(null)}
        />
      )}

      {screenOpen && (
        <RemoteScreen
          name={screenOpen}
          closeBrowserOnExit={!runUses(screenOpen)}
          // Watch-only while a run drives this browser — unless the run is waiting for you here
          interactive={!runUses(screenOpen) || status?.attention?.screen === screenOpen}
          onClose={() => setScreenOpen(null)}
        />
      )}

      {reviewOpen && (
        <ReviewModal
          fromDate={runDates.current.from}
          toDate={runDates.current.to}
          onClose={() => setReviewOpen(false)}
          onSendStarted={() => { setReviewOpen(false); setTab('log') }}
        />
      )}

      <motion.div className="stack" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>

        {!connected && (
          <div className="banner banner-err">
            <XCircle size={20} color="#ad3340" />
            <div className="grow">
              <div className="title">Not connected to the backend</div>
              <div className="detail">Restart StarRenewals on this computer. This page will reconnect automatically.</div>
            </div>
          </div>
        )}
        {actionError && (
          <div className="banner banner-err">
            <XCircle size={20} color="#ad3340" />
            <div className="grow"><div className="title">{actionError}</div></div>
            <button className="outline-btn btn-sm" onClick={() => setActionError('')}>Dismiss</button>
          </div>
        )}

        {stale && <div className="banner banner-warn" role="alert">
          Some figures could not be refreshed. Check the connection before using these counts.
          <button className="outline-btn btn-sm" onClick={refresh}>Retry</button>
        </div>}
        {renderNow()}
        <RunIssues />
        <nav className="task-links" aria-label="Renewal workflow">
          <button onClick={() => document.getElementById('prepare')?.scrollIntoView()}>Fetch from portal</button>
          <button onClick={() => document.getElementById('current-list')?.scrollIntoView()}>Current list &amp; PDFs</button>
          <button onClick={() => showActivity('results')}>WhatsApp results</button>
          <button onClick={() => showActivity('log')}>Run log</button>
        </nav>

        <section className="metrics" aria-label="Customer book">
          {([
            ['Total policies', book.policies, 'all', Users],
            ['Due in 7 days', book.due_7_days, 'week', Clock],
            ['Due in 30 days', book.due_30_days, 'month', Calendar],
            ['Lapsed (30 days)', book.lapsed_30_days, 'lapsed', AlertTriangle],
          ] as const).map(([label, count, filter, Icon]) => (
            <button key={filter} className={`glass-card metric ${filter}`} onClick={() => onOpenCustomers?.(filter)}>
              <span className="tile"><Icon size={21} /></span>
              <span>{label}<strong>{count?.toLocaleString('en-IN') ?? '—'}</strong></span>
              <ArrowUpRight size={16} />
            </button>
          ))}
        </section>

        <div className="work-grid">
          <section id="prepare" className="glass-card prepare">
            <h2>Prepare renewals</h2>
            <div className="run-choices" role="group" aria-label="Renewal task">
              {([
                ['notice', <Send size={18} key="i" />, 'Notices', 'Message + PDF'],
                ['reminder', <Bell size={18} key="i" />, 'Reminders', 'Short text'],
                ['grace', <AlertTriangle size={18} key="i" />, 'Grace list', 'Download only'],
              ] as const).map(([mode, icon, title, sub]) => (
                <button key={mode} aria-pressed={runMode === mode}
                  className={`run-choice run-choice-${mode} ${runMode === mode ? 'on' : ''}`} onClick={() => setRunMode(mode)}>
                  {icon}<span><b>{title}</b><small>{sub}</small></span>
                </button>
              ))}
            </div>

            {runMode !== 'grace' ? (
              <div className="run-dates">
                <label><span>Expiry from</span>
                  <input type="date" className="input-field date-big" value={fromDate} onChange={e => setFromDate(e.target.value)} /></label>
                <span className="run-dates-arrow">→</span>
                <label><span>Expiry to</span>
                  <input type="date" className="input-field date-big" value={toDate} min={fromDate} onChange={e => setToDate(e.target.value)} /></label>
                <div className="run-presets">
                  {([['Next 7 days', 0, 6], ['Rest of month', 0, -1], ['Next month', -2, -3]] as const).map(([label, a, b]) => {
                    const [f, t] = presetRange(a, b)
                    return (
                      <button key={label} className={`chip ${fromDate === f && toDate === t ? 'on' : ''}`}
                        onClick={() => { setFromDate(f); setToDate(t) }}>{label}</button>
                    )
                  })}
                </div>
                {dueCount !== null && <span className="chip chip-info" title="Policies in your customer book expiring in these dates">
                  {dueCount} in your book</span>}
              </div>
            ) : (
              <div className="run-note">Reads every policy on the portal's Grace tab with its grace end date — then download the list. No WhatsApp.</div>
            )}

            <button className="premium-btn prepare-action" disabled={busy || (runMode !== 'grace' && (!fromDate || !toDate || toDate < fromDate))}
              onClick={() => handleRun(runMode)}>
              {starting === runMode ? 'Starting…' : runMode === 'grace' ? 'Fetch grace list'
                : `Fetch ${runMode === 'notice' ? 'notices' : 'reminders'} · ${shortRange(fromDate, toDate)}`}
              <ArrowRight size={18} />
            </button>
            {runMode !== 'grace' && fromDate > toDate && <div role="alert" className="run-hint">Choose an end date on or after the start date.</div>}
            {runMode !== 'grace' && <div className="run-hint"><ShieldCheck size={15} /> Fetching does not send messages. Review the list before sending on WhatsApp.</div>}
          </section>
          <MonthlyChart months={months} onOpen={onOpenMonth} renewed={book.renewed_30_days} />
        </div>

        <div className="dashboard-tools">
        <TodayBar status={status}
          onOpenScreen={n => setScreenOpen(n)} canOpen={n => !(running && !runUses(n))}
          onOpenSettings={onOpenSettings} health={<HealthLine health={status?.health} checking={!!status?.checking} onCheck={checkNow} disabled={busy} />} />

          <button className="outline-btn btn-sm" disabled={refreshing} onClick={refresh}>
            <RefreshCw size={14} className={refreshing ? 'spin' : ''} /> {refreshing ? 'Refreshing…' : 'Refresh'}
          </button>
          {status?.sync?.on && status.sync.last && status.sync.ok !== false &&
            Date.now() - Date.parse(status.sync.last) <= 1800000 &&
            <button className="outline-btn btn-sm" onClick={syncNow} disabled={busy}>{syncing ? 'Syncing…' : 'Sync now'}</button>}
        </div>


        {/* Numbers for the list currently in renewals.csv */}
        <section id="current-list" className="glass-card current-list">
          <div className="section-head">
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
              <span className="section-title">Current list</span>
              {csv?.run_label && csv.total > 0 && (
                <span className="badge badge-grey">{csv.run_label} run{scraped && ` · scraped ${scraped}`}</span>
              )}
            </div>
            <div className="exports">
              {status?.update && (
                <button className="outline-btn btn-sm" onClick={openPdfs} title="Opens this computer's renewal PDFs (one folder per month)">
                  <FolderOpen size={18} /> PDF folder
                </button>
              )}
              <button className="outline-btn btn-sm" onClick={pdfs} disabled={!csv?.total}><FileDown size={15} /> PDFs (zip)</button>
              <button className="outline-btn btn-sm" onClick={bundle} disabled={!csv?.total}><Printer size={15} /> Print Bundle</button>
              <button className="outline-btn btn-sm" onClick={download} disabled={!csv?.total}>
                <Download size={15} /> Download CSV
              </button>
            </div>
          </div>
          <div className="stat-grid">
            {[
              { label: 'Customers', value: csv?.total ?? 0, color: '#152d3b', icon: <Users size={16} />, sub: 'in the current list' },
              { label: 'Notices sent', value: csv?.notices ?? 0, color: '#005e56', icon: <Send size={16} />, sub: 'message + PDF' },
              { label: 'Reminders sent', value: csv?.reminders ?? 0, color: '#096a49', icon: <Bell size={16} />, sub: 'text reminder' },
              {
                label: 'Not sent yet', value: csv?.pending ?? 0, color: '#925006', icon: <Clock size={16} />,
                sub: csv?.not_sent ? `${csv.not_sent} skipped or failed` : 'waiting for review',
              },
            ].map(s => (
              <div key={s.label} className="glass-card stat-card compact">
                <div className="stat-header">{s.icon} {s.label}</div>
                <div className="stat-value" style={{ color: s.color }}>{s.value}</div>
                <div className="stat-sub">{s.sub}</div>
              </div>
            ))}
          </div>
        </section>

        {/* Connections while setting up (once both are connected they live in the bar at the top) */}
        {connectedAll ? null : (
        <section>
          <div className="section-head">
            <span className="section-title">Connections</span>
            <HealthLine health={status?.health} checking={!!status?.checking} onCheck={checkNow} disabled={busy} />
          </div>
          <div className="action-grid">
            {([
              { name: 'portal' as ScreenName, title: 'Star Health portal', icon: <ShieldCheck size={18} color="#005e56" />,
                text: 'Log in with your user ID, OTP and security answer. The portal keeps you logged in for about a week — after that a run asks again (“Needs you”).' },
              { name: 'whatsapp' as ScreenName, title: 'WhatsApp', icon: <MessageCircle size={18} color="#096a49" />,
                text: 'Link once by scanning the QR code with your phone (Linked devices). Messages are sent from your own WhatsApp number.' },
            ]).map(c => (
              <div key={c.name} className="glass-card action-card">
                <h4 style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>{c.icon} {c.title}
                  <span style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                    {status?.screens?.[c.name] && <span className="badge badge-blue"><span className="dot pulse" /> open</span>}
                    <ConnectionBadge state={status?.connections?.[c.name]?.state} checkedAt={status?.connections?.[c.name]?.checked_at} expires={status?.connections?.[c.name]?.expires} />
                  </span>
                </h4>
                <p className="desc">{c.text}</p>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button className="outline-btn" onClick={() => setScreenOpen(c.name)}
                    disabled={running && !runUses(c.name)}>
                    <Monitor size={17} /> Open {c.name === 'portal' ? 'portal' : 'WhatsApp'} screen
                  </button>
                  {c.name === 'whatsapp' && status?.connections?.whatsapp?.state === 'linked' && (
                    <button className="outline-btn" onClick={unlinkWhatsApp} disabled={running || unlinking || !!status?.checking}>
                      {unlinking ? 'Unlinking…' : 'Unlink WhatsApp'}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>
        )}

        {/* Activity */}
        <section>
          <div className="tabs" ref={activity}>
            <button className={`tab ${tab === 'log' ? 'active' : ''}`} onClick={() => setTab('log')}>Live log</button>
            <button className={`tab ${tab === 'results' ? 'active' : ''}`} onClick={() => setTab('results')}>
              Send results{csv && csv.sent + csv.not_sent > 0 ? ` (${csv.sent + csv.not_sent})` : ''}
            </button>
            {connectedAll && (
              <button className="link-btn" style={{ marginLeft: 'auto' }} onClick={unlinkWhatsApp}
                disabled={running || unlinking || !!status?.checking} title="Log this computer out of WhatsApp">
                {unlinking ? 'Unlinking…' : 'Unlink WhatsApp'}
              </button>
            )}
          </div>

          {tab === 'log' ? (
            <div className="console-container">
              <div className="console-header">
                <div style={{ color: '#152d3b', fontSize: '0.9rem', fontWeight: 500 }}>{'>'}_ Output</div>
                <button style={{ background: 'transparent', border: 'none', color: '#54697b', cursor: 'pointer', fontSize: '0.85rem' }}
                  onClick={clearLogs}>Clear</button>
              </div>
              <div className="console-body" ref={consoleRef}>
                {logs.length === 0 && <div style={{ color: '#b6c9d8' }}>Ready. Fetch a list above — its progress appears here.</div>}
                {logs.map(l => (
                  <div key={l.id} style={{ color: LOG_COLORS[l.tag] || '#c6d7e1', marginBottom: 2 }}>{l.text}</div>
                ))}
              </div>
            </div>
          ) : (
            <SendLog />
          )}
        </section>
        <BirthdaysCard />
      </motion.div>
    </>
  )
}

const CONNECTION_LABELS: Record<ConnectionState, [string, string]> = {
  linked: ['✓ Linked', 'badge-green'],
  logged_in: ['✓ Logged in', 'badge-green'],
  unlinked: ['Not linked yet', 'badge-amber'],
  logged_out: ['Not logged in', 'badge-amber'],
  not_setup: ['Not set up yet', 'badge-amber'],
  unknown: ['Not checked yet', 'badge-grey'],
}

function ConnectionBadge({ state = 'unknown', checkedAt, expires }: { state?: ConnectionState, checkedAt?: string, expires?: string }) {
  const [text, cls] = CONNECTION_LABELS[state] || CONNECTION_LABELS.unknown
  const when = checkedAt ? describeScrapedAt(checkedAt).label : ''
  // The portal's login lasts ~7 days — show until when, so a lapse isn't a surprise
  const until = state === 'logged_in' && expires
    ? new Date(expires).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) : ''
  return (
    <span className={`badge ${cls}`} title={when ? `Last checked ${when}` : undefined}>
      {text}{until && ` · until ${until}`}
    </span>
  )
}

/** "Daily check ✓ 8:00 am · Check now" — when the automation was last verified against the live sites. */
function HealthLine({ health, checking, onCheck, disabled }: { health?: Health, checking: boolean, onCheck: () => void, disabled: boolean }) {
  const when = health?.at ? describeScrapedAt(health.at).label : ''
  const [text, cls] = checking ? ['Checking…', 'badge-blue']
    : !health?.overall ? ['Not checked yet', 'badge-grey']
    : health.overall === 'ok' ? [`Daily check ✓ ${when}`, 'badge-green']
    : health.overall === 'attention' ? [`Check ${when}: a login needs renewing`, 'badge-amber']
    : [`Check ${when}: problem`, 'badge-red']
  return (
    <span style={{ display: 'flex', alignItems: 'center', gap: 8 }} title="Every morning the server checks that the portal and WhatsApp still work (nothing is sent)">
      <span className={`badge ${cls}`}>{text}</span>
      <button className="outline-btn btn-sm" onClick={onCheck} disabled={disabled || checking}>Check now</button>
    </span>
  )
}

/** One glance at the top: the day, and whether everything a run needs is ready —
 *  portal, WhatsApp, sync with the other computer, version. Each item opens what fixes it. */
function TodayBar({ status, onOpenScreen, canOpen, onOpenSettings, health }: {
  status: Status | null,
  onOpenScreen: (n: ScreenName) => void, canOpen: (n: ScreenName) => boolean,
  onOpenSettings: () => void, health: React.ReactNode,
}) {
  if (!status) return null
  const sy = status.sync
  const syncChip = !sy ? null : !sy.on
    ? <button className="badge badge-grey" onClick={onOpenSettings} style={{ cursor: 'pointer', border: 'none' }}
        title="Keep one customer register on every computer — set up in Settings">Sync off</button>
    : <span className={`badge ${sy.ok === false ? 'badge-amber' : 'badge-green'}`}
        title={sy.error || (sy.computers?.length ? `With ${sy.computers.join(', ')}` : 'No other computer has joined yet')}>
        <RefreshCw size={12} style={{ marginRight: 4, verticalAlign: '-1px' }} />
        {sy.ok === false ? 'Sync problem' : sy.last ? `Synced ${describeScrapedAt(sy.last).label}` : 'Sync on'}
        {sy.ok !== false && sy.computers?.length ? ` · ${sy.computers.join(', ')}` : ''}
      </span>
  const up = status.update
  return (
    <section className="connection-line" aria-label="Connections">
      {(['portal', 'whatsapp'] as ScreenName[]).map(n => (
        <span key={n} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {n === 'portal' ? <ShieldCheck size={16} color="#005e56" /> : <MessageCircle size={16} color="#096a49" />}
          <span style={{ fontWeight: 500, fontSize: '0.9rem' }}>{n === 'portal' ? 'Portal' : 'WhatsApp'}</span>
          <ConnectionBadge state={status.connections?.[n]?.state} checkedAt={status.connections?.[n]?.checked_at}
            expires={status.connections?.[n]?.expires} />
          <button className="link-btn" aria-label={`Open ${n} screen`} onClick={() => onOpenScreen(n)} disabled={!canOpen(n)} title={`Open the ${n} screen`}>
            <Monitor size={14} />
          </button>
        </span>
      ))}
      {syncChip}
      {up && <span className={`badge ${up.available ? 'badge-amber' : 'badge-grey'}`}
        title={up.available ? `Version ${up.latest} is ready — use Update now` : 'Installed version'}>
        {up.available ? 'Update available' : up.current}</span>}
      {status.connections?.portal?.state === 'logged_in' && status.connections?.whatsapp?.state === 'linked' && <span>{health}</span>}
    </section>
  )
}

/** [from, to] for a preset: offsets in days from today; -1 = end of this month,
 *  -2/-3 = first/last day of next month. */
function presetRange(a: number, b: number): [string, string] {
  const d = new Date()
  const ymd = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`
  const day = (n: number) => { const x = new Date(d); x.setDate(x.getDate() + n); return x }
  const pick = (n: number) => n >= 0 ? day(n)
    : n === -1 ? new Date(d.getFullYear(), d.getMonth() + 1, 0)
    : n === -2 ? new Date(d.getFullYear(), d.getMonth() + 1, 1)
    : new Date(d.getFullYear(), d.getMonth() + 2, 0)
  return [ymd(pick(a)), ymd(pick(b))]
}

/** '1 – 30 Nov' / '28 Oct – 3 Nov' / '19 Oct' */
function shortRange(from: string, to: string): string {
  if (!from || !to) return ''
  const f = new Date(from + 'T00:00:00'), t = new Date(to + 'T00:00:00')
  const dm = (d: Date) => d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })
  if (from === to) return dm(f)
  return f.getMonth() === t.getMonth() && f.getFullYear() === t.getFullYear() ? `${f.getDate()} – ${dm(t)}` : `${dm(f)} – ${dm(t)}`
}

function MonthlyChart({ months, onOpen, renewed }: {
  months: { month: string, label: string, total: number }[]
  onOpen?: (month: string) => void
  renewed?: number
}) {
  const [offset, setOffset] = useState(0)
  const start = Math.min(offset, Math.max(0, months.length - 1))
  const visible = [...months].sort((a, b) => b.month.localeCompare(a.month)).slice(start, start + 6).reverse()
  const max = Math.max(4, ...visible.map(m => m.total))
  const unit = 10 ** Math.floor(Math.log10(max / 4))
  const step = Math.ceil(max / 4 / unit) * unit
  return (
    <section className="glass-card history">
      <div className="chart-heading">
        <h2>Monthly renewals</h2>
        {months.length > 6 && <>
          <button aria-label="Earlier months" disabled={start + 6 >= months.length} onClick={() => setOffset(start + 6)}><ChevronLeft size={18} /></button>
          <button aria-label="Later months" disabled={!start} onClick={() => setOffset(Math.max(0, start - 6))}><ChevronRight size={18} /></button>
        </>}
      </div>
      <p>Saved policies by expiry month</p>
      {visible.length ? <div className="plot">
        {[0, 1, 2, 3, 4].map(n => <div aria-hidden key={n} className="gridline" style={{ bottom: n * 25 + '%' }}><span>{n * step}</span></div>)}
        {visible.map(m => (
          <button key={m.month} title={`Open ${m.label} · ${m.total} policies`} onClick={() => onOpen?.(m.month)}>
            <span className="bar" style={{ height: m.total / (4 * step) * 100 + '%' }}><b>{m.total}</b></span>
            <span className="month-label">{m.label.slice(0, 3)}<small>{m.month.slice(0, 4)}</small></span>
          </button>
        ))}
      </div> : <div className="empty-chart"><Calendar />Saved months will appear after your first fetch.</div>}
      {renewed !== undefined && <footer><CheckCircle2 size={16} /> {renewed} renewed in the last 30 days</footer>}
    </section>
  )
}
