import { useState, useEffect, useRef } from 'react'
import { motion } from 'framer-motion'
import {
  Send, Bell, AlertTriangle, Download, StopCircle, Users, CheckCircle2, Clock,
  FolderOpen, XCircle, Printer, ShieldCheck, MessageCircle,
} from 'lucide-react'
import ReviewModal from './ReviewModal'
import SendLog from './SendLog'
import ConfirmClearModal from './ConfirmClearModal'
import { apiFetch, downloadCsv, downloadPrintBundle } from '../utils/api'
import { useBackend, type Mode, type LastEvent } from '../utils/backendState'
import { describeScrapedAt } from '../utils/format'

// Today as YYYY-MM-DD in browser local time
const todayLocal = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const RUN_LABELS: Record<Mode, string> = {
  notice: 'Send Renewal Notices',
  reminder: 'Send Reminders',
  grace: 'Scrape Grace Period',
}
const MODE_NAMES: Record<Mode, string> = {
  notice: 'Renewal notices',
  reminder: 'Reminders',
  grace: 'Grace period',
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

const eventKey = (ev: LastEvent) => `${ev.at}|${ev.id}`
const seenEvent = () => { try { return localStorage.getItem('lastSeenEvent') || '' } catch { return '' } }
const markSeen = (k: string) => { try { localStorage.setItem('lastSeenEvent', k) } catch { /* ignore */ } }

const greeting = () => {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'
}

/** [from, to] presets: offsets in days from today; -1 = end of month, -2/-3 = first/last of next month */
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

/** Formats dates cleanly: '1 – 30 Nov' / '28 Oct – 3 Nov' / '19 Oct' */
function shortRange(from: string, to: string): string {
  if (!from || !to) return ''
  const f = new Date(from + 'T00:00:00'), t = new Date(to + 'T00:00:00')
  const dm = (d: Date) => d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })
  if (from === to) return dm(f)
  return f.getMonth() === t.getMonth() && f.getFullYear() === t.getFullYear()
    ? `${f.getDate()} – ${dm(t)}`
    : `${dm(f)} – ${dm(t)}`
}

export default function Dashboard() {
  const { status, logs, clearLogs, connected } = useBackend()
  const [fromDate, setFromDate] = useState(todayLocal())
  const [toDate, setToDate] = useState(todayLocal())
  const [runMode, setRunMode] = useState<Mode>('notice')
  const [starting, setStarting] = useState<Mode | null>(null)
  const [confirmRun, setConfirmRun] = useState<Mode | null>(null)
  const [reviewOpen, setReviewOpen] = useState(false)
  const [tab, setTab] = useState<'log' | 'results'>('log')
  const [now, setNow] = useState(Date.now())
  const [actionError, setActionError] = useState('')
  const runDates = useRef({ from: fromDate, to: toDate })
  const consoleRef = useRef<HTMLDivElement>(null)

  const running = !!status?.running
  const csv = status?.csv
  const busy = running || starting !== null || reviewOpen

  useEffect(() => { if (running) setStarting(null) }, [running])

  useEffect(() => {
    if (!running) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [running])

  const lastEvent = status?.last_event
  useEffect(() => {
    if (!lastEvent) return
    const key = eventKey(lastEvent)
    if (key === seenEvent()) return
    markSeen(key)
    if (lastEvent.type === 'scrape_done' && (lastEvent.count ?? 0) > 0) setReviewOpen(true)
    if (lastEvent.phase === 'send') setTab('results')
  }, [lastEvent])

  useEffect(() => {
    const el = consoleRef.current
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80) el.scrollTop = el.scrollHeight
  }, [logs, tab])

  const handleRun = (mode: Mode) => {
    setActionError('')
    if (mode !== 'grace' && fromDate > toDate) {
      setActionError("'Expiry from' is after 'Expiry to' — swap the dates and try again.")
      return
    }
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
    try { await apiFetch('/api/stop', { method: 'POST' }) } catch { /* handled */ }
  }

  const download = () => { downloadCsv().catch(e => setActionError(e.message)) }
  const downloadBundle = () => { downloadPrintBundle().catch(e => setActionError(e.message)) }
  const openPdfs = () => { apiFetch('/api/open-downloads', { method: 'POST' }).catch(() => {}) }

  const renderBanners = () => {
    if (!status) return null
    const out = []

    if (running) {
      const p = status.progress
      const sending = status.phase === 'send'
      const pct = sending && p.total ? Math.round(((p.done - 1) / p.total) * 100) : 0
      out.push(
        <div key="run" className="banner banner-run">
          <div className="dot pulse" style={{ width: 10, height: 10, background: '#5865f2' }} />
          <div className="grow">
            <div className="title">
              {sending ? 'Sending on WhatsApp' : 'Scraping the Star Health portal'} · {MODE_NAMES[status.mode || 'notice']}
            </div>
            <div className="detail">
              {sending
                ? (p.total ? `Customer ${p.done} of ${p.total}` : 'Opening WhatsApp Web…')
                : (p.done ? `${p.done} customer${p.done !== 1 ? 's' : ''} found so far` : 'Opening the portal…')}
              {' · '}{elapsed(status.started_at, now)}
              {status.stopping && ' · stopping after current customer…'}
            </div>
            {sending && !status.stopping && (
              <div className="detail" style={{ color: '#fcd34d', marginTop: 4 }}>
                Please avoid using keyboard/mouse while sending — WhatsApp messages are being delivered.
              </div>
            )}
            <div className="progress-track">
              <div className={`progress-bar ${sending && p.total ? '' : 'indeterminate'}`}
                style={sending && p.total ? { width: `${Math.max(pct, 4)}%` } : undefined} />
            </div>
          </div>
          <button className="btn-stop btn-sm" onClick={handleStop} disabled={status.stopping}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <StopCircle size={16} /> {status.stopping ? 'Stopping…' : 'Stop'}
          </button>
        </div>
      )
      return out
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

    const pendingCount = csv?.pending ?? 0
    if (ev?.type === 'send_done') {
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
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button className="outline-btn btn-sm" onClick={downloadBundle}><Printer size={15} /> Print Bundle</button>
              <button className="outline-btn btn-sm" onClick={download}><Download size={15} /> Download CSV</button>
            </div>
          )}
        </div>
      )
    }
    return out
  }

  const scraped = csv ? describeScrapedAt(csv.scraped_at).label : ''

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
              <div className="detail">Python server offline — this page reconnects automatically once started.</div>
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

        {/* Top Status & Greeting Bar */}
        <section className="glass-card" style={{ padding: '0.85rem 1.25rem', display: 'flex', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
          <div style={{ marginRight: 'auto' }}>
            <div style={{ fontWeight: 600, fontSize: '1.05rem', color: '#f2f3f5' }}>{greeting()}</div>
            <div style={{ fontSize: '0.82rem', color: 'var(--text-muted)' }}>
              {new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' })}
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '1.25rem', flexWrap: 'wrap' }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <ShieldCheck size={16} color="#a5b0ff" />
              <span style={{ fontWeight: 500, fontSize: '0.88rem' }}>Portal</span>
              <span className="badge badge-green">✓ Ready</span>
            </span>

            <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <MessageCircle size={16} color="#5ed48c" />
              <span style={{ fontWeight: 500, fontSize: '0.88rem' }}>WhatsApp</span>
              <span className="badge badge-green">✓ Linked</span>
            </span>

            <span className="badge badge-grey" style={{ fontSize: '0.75rem', letterSpacing: '0.02em' }}>
              v102-1938c7b
            </span>
          </div>
        </section>

        {renderBanners()}

        {/* Start a run — The Main Hero Section */}
        <section className="glass-card run-hero">
          <div className="run-hero-head">
            <span className="run-hero-title">Start a run</span>
            <button className="pdf-folder-btn" onClick={openPdfs} title="Opens downloads folder with renewal notices and PDFs">
              <FolderOpen size={18} /> Open PDFs folder
            </button>
          </div>

          <div className="run-choices" role="radiogroup" aria-label="What to do">
            {([
              ['notice', <Send size={22} key="i" />, 'Renewal notices', 'Message + PDF'],
              ['reminder', <Bell size={22} key="i" />, 'Reminders', 'Short text'],
              ['grace', <AlertTriangle size={22} key="i" />, 'Grace list', 'Nothing is sent'],
            ] as const).map(([mode, icon, title, sub]) => (
              <button
                key={mode}
                role="radio"
                aria-checked={runMode === mode}
                className={`run-choice run-choice-${mode} ${runMode === mode ? 'on' : ''}`}
                onClick={() => setRunMode(mode)}
              >
                {icon}
                <span>
                  <b>{title}</b>
                  <small>{sub}</small>
                </span>
              </button>
            ))}
          </div>

          {runMode !== 'grace' ? (
            <div className="run-dates">
              <label>
                <span>Expiring from</span>
                <input
                  type="date"
                  className="input-field date-big"
                  value={fromDate}
                  onChange={e => setFromDate(e.target.value)}
                />
              </label>
              <span className="run-dates-arrow">→</span>
              <label>
                <span>to</span>
                <input
                  type="date"
                  className="input-field date-big"
                  value={toDate}
                  min={fromDate}
                  onChange={e => setToDate(e.target.value)}
                />
              </label>

              <div className="run-presets">
                {([['Next 7 days', 0, 6], ['This month', 0, -1], ['Next month', -2, -3]] as const).map(([label, a, b]) => {
                  const [f, t] = presetRange(a, b)
                  return (
                    <button
                      key={label}
                      className={`chip ${fromDate === f && toDate === t ? 'on' : ''}`}
                      onClick={() => { setFromDate(f); setToDate(t) }}
                    >
                      {label}
                    </button>
                  )
                })}
              </div>

              {csv && csv.total > 0 && (
                <span className="chip chip-info" title="Current customers in list">
                  {csv.total} in current list
                </span>
              )}
            </div>
          ) : (
            <div className="run-note">
              Scrapes every policy currently on the portal's Grace tab with its grace end date — then download CSV. No WhatsApp messages sent.
            </div>
          )}

          <button
            className={`run-go run-go-${runMode}`}
            disabled={busy || (runMode !== 'grace' && (!fromDate || !toDate || toDate < fromDate))}
            onClick={() => handleRun(runMode)}
          >
            {runMode === 'notice' ? <Send size={20} /> : runMode === 'reminder' ? <Bell size={20} /> : <AlertTriangle size={20} />}
            {starting === runMode
              ? 'Starting…'
              : runMode === 'grace'
                ? 'Start grace list'
                : `Start ${runMode === 'notice' ? 'renewal notices' : 'reminders'} · ${shortRange(fromDate, toDate)}`}
          </button>
          {runMode !== 'grace' && <div className="run-hint">You review the customer list before anything is sent.</div>}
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
              <button className="outline-btn btn-sm" onClick={downloadBundle} disabled={!csv?.total}>
                <Printer size={15} /> Print Bundle
              </button>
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

        {/* Activity & Console */}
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
                <button
                  style={{ background: 'transparent', border: 'none', color: '#b5bac1', cursor: 'pointer', fontSize: '0.85rem' }}
                  onClick={clearLogs}
                >
                  Clear
                </button>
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
