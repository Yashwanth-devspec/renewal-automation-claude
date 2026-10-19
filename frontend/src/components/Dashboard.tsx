import { useState, useEffect, useRef } from 'react'
import BirthdaysCard from './BirthdaysCard'
import type { CustomerFilter } from './CustomersPage'
import { motion } from 'framer-motion'
import {
  Send, Bell, AlertTriangle, Download, StopCircle, Users, CheckCircle2, Clock,
  CalendarRange, FileDown, XCircle, Monitor, MessageCircle, ShieldCheck, Settings, RefreshCw,
} from 'lucide-react'
import ReviewModal from './ReviewModal'
import SendLog from './SendLog'
import ConfirmClearModal from './ConfirmClearModal'
import RemoteScreen from './RemoteScreen'
import { apiFetch, downloadCsv, downloadPdfs, downloadSnapshot } from '../utils/api'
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
  ok: '#23a559',
  err: '#da373c',
  warn: '#f59e0b',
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

export default function Dashboard({ onOpenSettings, onOpenCustomers }: {
  onOpenSettings: () => void, onOpenCustomers?: (f: CustomerFilter) => void
}) {
  const { status, logs, clearLogs, connected } = useBackend()
  const [fromDate, setFromDate] = useState(todayLocal())
  const [toDate, setToDate] = useState(todayLocal())
  const [starting, setStarting] = useState<Mode | null>(null)  // clicked, waiting for the backend to confirm
  const [confirmRun, setConfirmRun] = useState<Mode | null>(null)
  const [reviewOpen, setReviewOpen] = useState(false)
  const [tab, setTab] = useState<'log' | 'results'>('log')
  const [now, setNow] = useState(Date.now())
  const [actionError, setActionError] = useState('')
  const [screenOpen, setScreenOpen] = useState<ScreenName | null>(null)   // remote screen window
  const runDates = useRef({ from: fromDate, to: toDate })
  const consoleRef = useRef<HTMLDivElement>(null)

  const running = !!status?.running
  const csv = status?.csv
  const busy = running || starting !== null || reviewOpen || !!status?.checking

  // The backend confirmed the run → drop the local "starting" state
  useEffect(() => { if (running) setStarting(null) }, [running])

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
      if (data.status !== 'started') throw new Error(data.message || data.detail || 'Could not start the run.')
    } catch (e: any) {
      setStarting(null)
      setActionError(e.message || 'Could not reach the backend.')
    }
  }

  const handleStop = async () => {
    try { await apiFetch('/api/stop', { method: 'POST' }) } catch { /* the status stream shows the outcome */ }
  }

  const download = () => { downloadCsv().catch(e => setActionError(e.message)) }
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
  const runUses = (name: ScreenName) => running && ((name === 'portal' && status?.phase === 'scrape') || (name === 'whatsapp' && status?.phase === 'send'))

  const [updating, setUpdating] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const syncNow = async () => {
    setSyncing(true)
    try { await apiFetch('/api/sync/now', { method: 'POST' }) } catch { /* the banner stays */ }
    finally { setSyncing(false) }
  }
  // The customer book's outlook for the 'Coming up' tiles
  const [book, setBook] = useState<{ due_7_days?: number, due_30_days?: number, lapsed_30_days?: number, renewed_30_days?: number, policies?: number }>({})
  const bookEvent = status?.last_event?.id
  const syncedAt = status?.sync?.last
  useEffect(() => {
    apiFetch('/api/customers/summary').then(r => r.ok ? r.json() : {}).then(setBook).catch(() => {})
  }, [bookEvent, syncedAt])
  // While the new version installs, this tab waits for it and then reloads itself into it,
  // so the old page never sits there saying "installing"
  const fromVersion = status?.update?.current
  useEffect(() => {
    if (!updating && !status?.update?.installing) return
    const timer = setInterval(async () => {
      try {
        const res = await apiFetch('/api/update', { cache: 'no-store' })
        const d = res.ok ? await res.json() : null
        if (d?.current && fromVersion && d.current !== fromVersion) window.location.reload()
      } catch { /* the app is restarting */ }
    }, 3000)
    return () => clearInterval(timer)
  }, [updating, status?.update?.installing, fromVersion])
  const updateNow = async () => {
    if (!window.confirm('Install the new version now?\n\nThe app closes, a window shows the progress, and the dashboard opens again by itself '
      + 'in a few minutes. Your customers, logins and settings are kept.')) return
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
    if (up?.available && !status.attention) {
      out.push(
        <div key="update" className="banner banner-run">
          <Download size={20} color="#a5b0ff" />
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
          {a.screen === 'portal' ? <ShieldCheck size={20} color="#fbbf24" /> : <MessageCircle size={20} color="#fbbf24" />}
          <div className="grow">
            <div className="title" style={{ color: '#fbbf24' }}>Needs you: {a.reason}</div>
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
          <XCircle size={20} color="#ff8a8d" />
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
      const sending = status.phase === 'send'
      const pct = sending && p.total ? Math.round(((p.done - 1) / p.total) * 100) : 0
      out.push(
        <div key="run" className="banner banner-run">
          <div className="spinner" />
          <div className="grow">
            <div className="title">
              {sending ? 'Sending on WhatsApp' : 'Scraping the Star Health portal'} · {MODE_NAMES[status.mode || 'notice']}
            </div>
            <div className="detail">
              {sending
                ? (p.total ? `Customer ${p.done} of ${p.total}` : 'Opening WhatsApp Web…')
                : (p.done ? `${p.done} customer${p.done !== 1 ? 's' : ''} found so far` : 'Opening the portal…')}
              {' · '}{elapsed(status.started_at, now)}
              {status.stopping && ' · stopping after the current customer…'}
            </div>
            {sending && !status.stopping && (
              <div className="detail" style={{ color: '#fcd34d' }}>
                Please don't use the keyboard or mouse until sending finishes — it pastes each message.
              </div>
            )}
            <div className="progress-track">
              <div className={`progress-bar ${sending && p.total ? '' : 'indeterminate'}`}
                style={sending && p.total ? { width: `${Math.max(pct, 3)}%` } : undefined} />
            </div>
          </div>
          <button className="outline-btn btn-sm" onClick={() => setScreenOpen(sending ? 'whatsapp' : 'portal')}>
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
          <RefreshCw size={20} color="#fcd34d" />
          <div className="grow">
            <div className="title" style={{ color: '#fcd34d' }}>Not synced with the other computer{sy?.last ? ` since ${describeScrapedAt(sy.last).label}` : ''}</div>
            <div className="detail">{sy?.error || 'Is Google Drive running on this computer?'} — until it syncs, anything the other computer
              scraped or sent isn't known here.</div>
          </div>
          <button className="outline-btn btn-sm" onClick={syncNow} disabled={syncing}>{syncing ? 'Syncing…' : 'Sync now'}</button>
        </div>
      )
    }

    const ev = status.last_event
    if (ev && (ev.type === 'failed' || ev.type === 'stopped')) {
      out.push(
        <div key="bad" className={`banner ${ev.type === 'failed' ? 'banner-err' : 'banner-warn'}`}>
          {ev.type === 'failed' ? <XCircle size={20} color="#ff8a8d" /> : <StopCircle size={20} color="#fcd34d" />}
          <div className="grow">
            <div className="title">{ev.type === 'failed' ? 'Last run failed' : 'Last run was stopped'}</div>
            <div className="detail">{ev.message}</div>
          </div>
          <button className="outline-btn btn-sm" onClick={() => setTab('log')}>See log</button>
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
          <Monitor size={20} color="#a5b0ff" style={{ marginTop: 2 }} />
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
          <CheckCircle2 size={20} color="#5ed48c" />
          <div className="grow">
            <div className="title">{ev.message}</div>
            <div className="detail">{describeScrapedAt(ev.at).label}</div>
          </div>
          <button className="outline-btn btn-sm" onClick={() => setTab('results')}>View results</button>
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
          <AlertTriangle size={20} color="#fbbf24" />
          <div className="grow">
            <div className="title" style={{ color: '#fbbf24' }}>
              {pendingCount} customer{pendingCount !== 1 && 's'} waiting — {what} not sent yet
            </div>
            {label && (
              <div className="detail" style={daysAgo >= 2 ? { color: '#f59e0b' } : undefined}>
                Scraped {label}{daysAgo >= 2 && ` · ${daysAgo} days ago — re-scrape if customers may have paid since`}
              </div>
            )}
          </div>
          <button className="btn-warn btn-sm" onClick={() => setReviewOpen(true)}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Send size={15} /> Review &amp; send
          </button>
        </div>
      )
    } else if (ev && (ev.type === 'grace_done' || ev.type === 'scrape_done')) {
      out.push(
        <div key="ok" className="banner banner-ok">
          <CheckCircle2 size={20} color="#5ed48c" />
          <div className="grow">
            <div className="title">{ev.message}</div>
            <div className="detail">{describeScrapedAt(ev.at).label}</div>
          </div>
          {(csv?.total ?? 0) > 0 && (
            <button className="outline-btn btn-sm" onClick={download}><Download size={15} /> Download CSV</button>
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
            <XCircle size={20} color="#ff8a8d" />
            <div className="grow">
              <div className="title">Not connected to the backend</div>
              <div className="detail">Start the Python server (port 8000) — this page reconnects by itself.</div>
            </div>
          </div>
        )}
        {actionError && (
          <div className="banner banner-err">
            <XCircle size={20} color="#ff8a8d" />
            <div className="grow"><div className="title">{actionError}</div></div>
            <button className="outline-btn btn-sm" onClick={() => setActionError('')}>Dismiss</button>
          </div>
        )}

        <TodayBar status={status} connectedAll={connectedAll} running={running} unlinking={unlinking}
          onOpenScreen={n => setScreenOpen(n)} canOpen={n => !(running && !runUses(n))} onUnlink={unlinkWhatsApp}
          onOpenSettings={onOpenSettings} health={<HealthLine health={status?.health} checking={!!status?.checking} onCheck={checkNow} disabled={busy} />} />

        {renderNow()}

        <BirthdaysCard />

        {(book.policies ?? 0) > 0 && (
          <section>
            <div className="section-head"><span className="section-title">Coming up — from your customer book</span></div>
            <div className="stat-grid">
              {([
                { label: 'Due this week', value: book.due_7_days, sub: 'policies, not renewed yet', color: '#fcd34d', icon: <Clock size={16} />, f: 'week' },
                { label: 'Due in 30 days', value: book.due_30_days, sub: 'policies, not renewed yet', color: '#a5b0ff', icon: <CalendarRange size={16} />, f: 'month' },
                { label: 'Lapsed', value: book.lapsed_30_days, sub: 'policies past due, no renewal seen', color: '#ff8a8d', icon: <AlertTriangle size={16} />, f: 'lapsed' },
                { label: 'Renewed', value: book.renewed_30_days, sub: 'policies, last 30 days', color: '#5ed48c', icon: <CheckCircle2 size={16} />, f: 'all' },
              ] as const).map(t => (
                <button key={t.label} className="glass-card stat-card compact" onClick={() => onOpenCustomers?.(t.f)}
                  style={{ textAlign: 'left', cursor: 'pointer', font: 'inherit', color: 'inherit' }} title="Open in Customers">
                  <div className="stat-header">{t.icon} {t.label}</div>
                  <div className="stat-value" style={{ color: t.color }}>{t.value ?? 0}</div>
                  <div className="stat-sub">{t.sub}</div>
                </button>
              ))}
            </div>
          </section>
        )}

        {/* Start a run */}
        <section>
          <div className="section-head">
            <span className="section-title">Start a run</span>
          </div>
          <div className="glass-card" style={{ padding: '1rem 1.25rem', marginBottom: '1rem', display: 'flex', alignItems: 'flex-end', gap: '1rem', flexWrap: 'wrap' }}>
            <CalendarRange size={20} color="#b5bac1" style={{ marginBottom: 12 }} />
            <label style={{ flex: '1 1 170px' }}>
              <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)', marginBottom: 6 }}>Expiry from</div>
              <input type="date" className="input-field" value={fromDate} onChange={e => setFromDate(e.target.value)} />
            </label>
            <label style={{ flex: '1 1 170px' }}>
              <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)', marginBottom: 6 }}>Expiry to</div>
              <input type="date" className="input-field" value={toDate} onChange={e => setToDate(e.target.value)} />
            </label>
            <div style={{ flex: '2 1 220px', color: '#8b929c', fontSize: '0.82rem', paddingBottom: 12 }}>
              Used by Renewal notices and Reminders. Grace scrapes the whole Grace tab.
            </div>
          </div>

          <div className="action-grid">
            <div className="glass-card action-card accent-blue">
              <span className="badge badge-blue" style={{ alignSelf: 'flex-start' }}>Monthly</span>
              <h4>Renewal notices</h4>
              <p className="desc">Scrapes customers expiring in the date range and downloads each renewal notice. You review, then WhatsApp sends message + PDF.</p>
              <div className="meta">Date range · message + PDF · review first</div>
              <button className="outline-btn" disabled={busy} onClick={() => handleRun('notice')}>
                <Send size={17} /> {starting === 'notice' ? 'Starting…' : 'Send Renewal Notices'}
              </button>
            </div>

            <div className="glass-card action-card accent-green">
              <span className="badge badge-green" style={{ alignSelf: 'flex-start' }}>~5 days before expiry</span>
              <h4>Reminders</h4>
              <p className="desc">Re-checks the portal — customers who paid drop off the list — and sends a short text reminder to the rest.</p>
              <div className="meta">Date range · text only · review first</div>
              <button className="outline-btn" disabled={busy} onClick={() => handleRun('reminder')}>
                <Bell size={17} /> {starting === 'reminder' ? 'Starting…' : 'Send Reminders'}
              </button>
            </div>

            <div className="glass-card action-card accent-orange">
              <span className="badge badge-orange" style={{ alignSelf: 'flex-start' }}>Scrape only</span>
              <h4>Grace period</h4>
              <p className="desc">Scrapes every policy on the portal's Grace tab with its grace expiry date. Nothing is sent — download the CSV.</p>
              <div className="meta">Whole Grace tab · no WhatsApp</div>
              <button className="outline-btn" disabled={busy} onClick={() => handleRun('grace')}
                style={busy ? undefined : { borderColor: '#f97316', color: '#fdba74' }}>
                <AlertTriangle size={17} /> {starting === 'grace' ? 'Starting…' : 'Scrape Grace Period'}
              </button>
            </div>
          </div>
        </section>

        {/* Numbers for the list currently in renewals.csv */}
        <section>
          <div className="section-head">
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
              <span className="section-title">Current list</span>
              {csv?.run_label && csv.total > 0 && (
                <span className="badge badge-grey">{csv.run_label} run{scraped && ` · scraped ${scraped}`}</span>
              )}
            </div>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button className="outline-btn btn-sm" onClick={pdfs} disabled={!csv?.total}><FileDown size={15} /> PDFs (zip)</button>
              <button className="outline-btn btn-sm" onClick={download} disabled={!csv?.total}>
                <Download size={15} /> Download CSV
              </button>
            </div>
          </div>
          <div className="stat-grid">
            {[
              { label: 'Customers', value: csv?.total ?? 0, color: '#f2f3f5', icon: <Users size={16} />, sub: 'in the current list' },
              { label: 'Notices sent', value: csv?.notices ?? 0, color: '#a5b0ff', icon: <Send size={16} />, sub: 'message + PDF' },
              { label: 'Reminders sent', value: csv?.reminders ?? 0, color: '#5ed48c', icon: <Bell size={16} />, sub: 'text reminder' },
              {
                label: 'Not sent yet', value: csv?.pending ?? 0, color: '#fcd34d', icon: <Clock size={16} />,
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
              { name: 'portal' as ScreenName, title: 'Star Health portal', icon: <ShieldCheck size={18} color="#a5b0ff" />,
                text: 'Log in with your user ID, OTP and security answer. The portal keeps you logged in for about a week — after that a run asks again (“Needs you”).' },
              { name: 'whatsapp' as ScreenName, title: 'WhatsApp', icon: <MessageCircle size={18} color="#5ed48c" />,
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
          <div className="tabs">
            <button className={`tab ${tab === 'log' ? 'active' : ''}`} onClick={() => setTab('log')}>Live log</button>
            <button className={`tab ${tab === 'results' ? 'active' : ''}`} onClick={() => setTab('results')}>
              Send results{csv && csv.sent + csv.not_sent > 0 ? ` (${csv.sent + csv.not_sent})` : ''}
            </button>
          </div>

          {tab === 'log' ? (
            <div className="console-container">
              <div className="console-header">
                <div style={{ color: '#f2f3f5', fontSize: '0.9rem', fontWeight: 500 }}>{'>'}_ Output</div>
                <button style={{ background: 'transparent', border: 'none', color: '#b5bac1', cursor: 'pointer', fontSize: '0.85rem' }}
                  onClick={clearLogs}>Clear</button>
              </div>
              <div className="console-body" ref={consoleRef}>
                {logs.length === 0 && <div style={{ color: '#4f545c' }}>Ready. Start a run above — its progress appears here.</div>}
                {logs.map(l => (
                  <div key={l.id} style={{ color: LOG_COLORS[l.tag] || '#8b949e', marginBottom: 2 }}>{l.text}</div>
                ))}
              </div>
            </div>
          ) : (
            <SendLog />
          )}
        </section>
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

const greeting = () => {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'
}

/** One glance at the top: the day, and whether everything a run needs is ready —
 *  portal, WhatsApp, sync with the other computer, version. Each item opens what fixes it. */
function TodayBar({ status, connectedAll, running, unlinking, onOpenScreen, canOpen, onUnlink, onOpenSettings, health }: {
  status: Status | null, connectedAll: boolean, running: boolean, unlinking: boolean,
  onOpenScreen: (n: ScreenName) => void, canOpen: (n: ScreenName) => boolean, onUnlink: () => void,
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
    <section className="glass-card" style={{ padding: '0.8rem 1.1rem', display: 'flex', alignItems: 'center', gap: '0.9rem', flexWrap: 'wrap' }}>
      <div style={{ marginRight: 'auto' }}>
        <div style={{ fontWeight: 600, fontSize: '1.05rem' }}>{greeting()}</div>
        <div className="desc" style={{ fontSize: '0.82rem' }}>
          {new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' })}
        </div>
      </div>
      {(['portal', 'whatsapp'] as ScreenName[]).map(n => (
        <span key={n} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {n === 'portal' ? <ShieldCheck size={16} color="#a5b0ff" /> : <MessageCircle size={16} color="#5ed48c" />}
          <span style={{ fontWeight: 500, fontSize: '0.9rem' }}>{n === 'portal' ? 'Portal' : 'WhatsApp'}</span>
          <ConnectionBadge state={status.connections?.[n]?.state} checkedAt={status.connections?.[n]?.checked_at}
            expires={status.connections?.[n]?.expires} />
          {connectedAll && (
            <button className="outline-btn btn-sm" onClick={() => onOpenScreen(n)} disabled={!canOpen(n)} title={`Open the ${n} screen`}>
              <Monitor size={14} />
            </button>
          )}
          {connectedAll && n === 'whatsapp' && (
            <button className="outline-btn btn-sm" onClick={onUnlink} disabled={running || unlinking || status.checking}
              title="Log this computer out of WhatsApp">{unlinking ? 'Unlinking…' : 'Unlink'}</button>
          )}
        </span>
      ))}
      {syncChip}
      {up && <span className={`badge ${up.available ? 'badge-amber' : 'badge-grey'}`}
        title={up.available ? `Version ${up.latest} is ready — use Update now` : 'Installed version'}>
        {up.available ? 'Update available' : up.current}</span>}
      {connectedAll && <span>{health}</span>}
    </section>
  )
}

