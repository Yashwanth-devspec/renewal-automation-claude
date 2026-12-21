import RunIssues from './RunIssues'
import RemoteScreen from './RemoteScreen'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Calendar,
  CheckCircle2,
  Clock,
  Download,
  Eye,
  FileCheck2,
  FileWarning,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  X,
} from 'lucide-react'
import {
  apiFetch,
  fetchScheduleRows,
  generatePortfolio,
  openSchedulePdf,
  previewScheduleSend,
  sendScheduleMessages,
  startScheduleFetch,
  type PortfolioFormat,
  type RenewedScheduleRow,
  type SchedulePreviewResponse,
} from '../utils/api'
import PortfolioModal from './PortfolioModal'
import { useBackend, type ScreenName } from '../utils/backendState'

type StatusFilter = 'all' | 'ready' | 'sent' | 'missing'

const FILTER_OPTIONS = [
  { value: 'today', label: 'Today', days: 0 },
  { value: 'last3Days', label: 'Last 3 days', days: 3 },
  { value: 'last7Days', label: 'Last 7 days', days: 7 },
  { value: 'last15Days', label: 'Last 15 days', days: 15 },
  { value: 'last30Days', label: 'Last 30 days', days: 30 },
  { value: 'custom', label: 'Custom Date', days: -1 },
]

function formatInr(raw: string): string {
  const digits = String(raw || '').replace(/[₹,]/g, '').trim()
  if (!/^\d+(?:\.\d{1,2})?$/.test(digits)) return ''
  return Number(digits).toLocaleString('en-IN')
}

function parseDmyOrIso(raw: string): Date | null {
  const s = String(raw || '').trim()
  if (!s) return null
  const dmy = s.match(/^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$/)
  if (dmy) {
    const dt = new Date(Number(dmy[3]), Number(dmy[2]) - 1, Number(dmy[1]))
    return Number.isNaN(dt.getTime()) ? null : dt
  }
  const iso = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/)
  if (iso) {
    const dt = new Date(Number(iso[1]), Number(iso[2]) - 1, Number(iso[3]))
    return Number.isNaN(dt.getTime()) ? null : dt
  }
  return null
}

function matchesDateWindow(
  row: RenewedScheduleRow,
  filterRange: string,
  fromDate: string,
  toDate: string,
): boolean {
  const dt = parseDmyOrIso(row.renewed_date || '')
  if (!dt) return false
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const opt = FILTER_OPTIONS.find(o => o.value === filterRange)
  if (opt && opt.days >= 0) {
    const cutoff = new Date(today)
    cutoff.setDate(cutoff.getDate() - opt.days)
    return dt >= cutoff && dt <= today
  }
  if (filterRange === 'custom' && fromDate && toDate) {
    const s = parseDmyOrIso(fromDate)
    const e = parseDmyOrIso(toDate)
    if (s && e) return dt >= s && dt <= e
  }
  return true
}

export default function RenewedSchedules() {
  const { status, logs, refreshKey, connected } = useBackend()
  const [rows, setRows] = useState<RenewedScheduleRow[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [notice, setNotice] = useState('')
  const [filterRange, setFilterRange] = useState('last15Days')
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [showAllSaved, setShowAllSaved] = useState(false)
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [reviewOpen, setReviewOpen] = useState(false)
  const [includeAlreadySent, setIncludeAlreadySent] = useState(false)
  const [sendPreview, setSendPreview] = useState<SchedulePreviewResponse | null>(null)
  const [portfolioOpen, setPortfolioOpen] = useState(false)
  const [showLogs, setShowLogs] = useState(false)
  const [busyFallback, setBusyFallback] = useState('')
  const [screenOpen, setScreenOpen] = useState<ScreenName | null>(null)

  const request = useRef(0)
  const reload = useCallback(async (silent = false) => {
    const id = ++request.current
    if (!silent) {
      setLoading(true)
      setErr('')
    }
    try {
      const data = await fetchScheduleRows()
      if (id !== request.current) return
      setRows(data)
      const ids = new Set(data.map(r => r.policy_no))
      setSelected(prev => new Set([...prev].filter(p => ids.has(p))))
      setErr('')
    } catch (e: unknown) {
      if (id === request.current) setErr(e instanceof Error ? e.message : 'Failed to load renewed schedules')
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!reviewOpen) reload(true)
  }, [reload, refreshKey, reviewOpen])

  const isRunningSchedules = !!status?.running && (status?.mode as string) === 'schedules'

  const lastEventMode = status?.last_event?.mode
  const lastEventAt = status?.last_event?.at
  useEffect(() => {
    if (!status?.running && (lastEventMode as string) === 'schedules' && lastEventAt) {
      setNotice('')
      reload(true)
    }
  }, [status?.running, lastEventMode, lastEventAt, reload])

  // Live poll every 4s while fetching schedules, plus final refresh on completion
  useEffect(() => {
    if (!isRunningSchedules) return
    const id = setInterval(() => reload(true), 4000)
    return () => clearInterval(id)
  }, [isRunningSchedules, reload])

  const activeFilterLabel = FILTER_OPTIONS.find(o => o.value === filterRange)?.label || 'Selected Period'

  const windowRows = useMemo(() => {
    if (showAllSaved) return rows
    return rows.filter(r => matchesDateWindow(r, filterRange, fromDate, toDate))
  }, [rows, showAllSaved, filterRange, fromDate, toDate])

  const counts = useMemo(() => {
    let ready = 0
    let sent = 0
    let missing = 0
    for (const r of windowRows) {
      if (r.schedule_sent_at) sent += 1
      else if (r.has_schedule_pdf) ready += 1
      else missing += 1
    }
    return { all: windowRows.length, ready, sent, missing }
  }, [windowRows])

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase()
    return windowRows.filter(r => {
      if (statusFilter === 'ready' && (!r.has_schedule_pdf || !!r.schedule_sent_at)) return false
      if (statusFilter === 'sent' && !r.schedule_sent_at) return false
      if (statusFilter === 'missing' && r.has_schedule_pdf) return false
      if (!q) return true
      return [r.name, r.policy_no, r.current_policy_no, r.mobile, r.product_type]
        .some(v => String(v || '').toLowerCase().includes(q))
    })
  }, [windowRows, search, statusFilter])

  const toggleRow = (pno: string) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(pno)) next.delete(pno)
      else next.add(pno)
      return next
    })
  }

  const toggleAllVisible = () => {
    if (shown.length > 0 && shown.every(r => selected.has(r.policy_no))) {
      setSelected(new Set())
    } else {
      setSelected(new Set(shown.map(r => r.policy_no)))
    }
  }

  const handleFetch = async () => {
    setErr('')
    setNotice('')
    setShowAllSaved(false)
    try {
      const res = await startScheduleFetch({
        filter_range: filterRange,
        from_date: filterRange === 'custom' ? fromDate : '',
        to_date: filterRange === 'custom' ? toDate : '',
      })
      if (res.status === 'error') setErr(res.message || 'Could not start fetch')
      else setNotice(`Fetching ATOM Pro → Renewed (${activeFilterLabel}) & downloading Policy Schedules…`)
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Fetch failed')
    }
  }

  const handleFallbackOne = async (row: RenewedScheduleRow) => {
    if (!row.mobile) {
      setErr(`No mobile number saved for ${row.name} — add mobile in Customers first.`)
      return
    }
    setErr('')
    setNotice('')
    setBusyFallback(row.policy_no)
    try {
      const res = await startScheduleFetch({ fallback_policies: [row as unknown as Record<string, unknown>] })
      if (res.status === 'error') setErr(res.message || 'Could not start fallback lookup')
      else setNotice(`Searching Certificate of Insurance by mobile ${row.mobile} for ${row.name}…`)
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Fallback lookup failed')
    } finally {
      setBusyFallback('')
    }
  }

  const handleOpenPdf = async (pno: string) => {
    setErr('')
    try {
      await openSchedulePdf(pno)
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Could not open Policy Schedule PDF')
    }
  }

  const selectedAllRows = useMemo(
    () => windowRows.filter(r => selected.has(r.policy_no)),
    [windowRows, selected],
  )
  const selectedReadyRows = useMemo(
    () => windowRows.filter(r => selected.has(r.policy_no) && r.has_schedule_pdf),
    [windowRows, selected],
  )

  const handleGenerateRenewedPortfolio = async (title: string, format: PortfolioFormat) => {
    await generatePortfolio(
      selectedAllRows.map(r => r.policy_no),
      title,
      format,
      'renewed',
    )
    setNotice(`Generated Renewed VIP Portfolio (${format.toUpperCase()}) for ${selectedAllRows.length} renewed policy(s).`)
  }

  const selectedAlreadySent = useMemo(
    () => selectedReadyRows.filter(r => !!r.schedule_sent_at),
    [selectedReadyRows],
  )
  const selectedFreshRows = useMemo(
    () => selectedReadyRows.filter(r => !r.schedule_sent_at),
    [selectedReadyRows],
  )
  const effectiveSendCount = includeAlreadySent ? selectedReadyRows.length : selectedFreshRows.length

  const previewId = useRef(0)
  const [previewError, setPreviewError] = useState('')
  const loadSendPreview = async (forceResend: boolean) => {
    const id = ++previewId.current
    setSendPreview(null)
    setPreviewError('')
    try {
      const p = await previewScheduleSend(selectedReadyRows.map(r => r.policy_no), forceResend)
      if (id === previewId.current) setSendPreview(p)
    } catch {
      if (id === previewId.current) setPreviewError('Could not verify recipients. Close and reopen this review.')
    }
  }

  const handleOpenReview = async () => {
    if (selectedReadyRows.length === 0) return
    setIncludeAlreadySent(false)
    setSendPreview(null)
    setReviewOpen(true)
    await loadSendPreview(false)
  }

  const handleToggleResend = async (checked: boolean) => {
    setIncludeAlreadySent(checked)
    await loadSendPreview(checked)
  }

  const canSend = connected && !status?.running && effectiveSendCount > 0 && sendPreview?.policy_count === effectiveSendCount
  const handleConfirmSend = async () => {
    if (!canSend) return
    setErr('')
    setReviewOpen(false)
    try {
      await sendScheduleMessages(selectedReadyRows.map(r => r.policy_no), includeAlreadySent)
      setNotice(`Sending complete Policy Schedule PDF for ${effectiveSendCount} policy(s) on WhatsApp…`)
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Failed to start sending')
    }
  }

  const handleStop = async () => {
    try {
      const res = await apiFetch('/api/stop', { method: 'POST' })
      if (!res.ok) throw new Error()
      setNotice('Stopping cleanly after current card…')
    } catch { setErr('Could not stop the run. Check the connection and retry.') }
  }

  const cleanLogs = logs.filter(l => l.text && !l.text.includes('======'))
  const latestLogLine = cleanLogs[cleanLogs.length - 1]?.text || 'Connecting to ATOM Pro…'
  const recentLogs = cleanLogs.slice(-12)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
      {isRunningSchedules && status?.attention && (
        <div className="banner banner-warn" role="status">
          <ShieldCheck size={20} />
          <div className="grow">
            <div className="title">{status.attention.reason}</div>
            <div className="detail">The run is paused for you and will continue automatically.</div>
          </div>
          <button className="btn-warn btn-sm" onClick={() => setScreenOpen(status.attention!.screen)}>Open {status.attention.screen === 'portal' ? 'portal' : 'WhatsApp'} screen</button>
        </div>
      )}
      {screenOpen && <RemoteScreen name={screenOpen} closeBrowserOnExit={false}
        interactive={status?.attention?.screen === screenOpen}
        onClose={() => setScreenOpen(null)} />}
      <RunIssues mode="schedules" onRetry={issue => {
        if (issue.retry) {
          setFilterRange('custom')
          setFromDate(issue.retry.from_date)
          setToDate(issue.retry.to_date)
          setShowAllSaved(false)
        }
      }} />
      {/* Hero / Fetch Control Panel */}
      <div
        className="glass-card"
        style={{
          padding: '1.35rem 1.5rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '1rem',
          borderTop: '3px solid var(--success)',
        }}
      >
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '1rem' }}>
          <div style={{ maxWidth: 580 }}>
            <h3 style={{ fontSize: '1.15rem', fontWeight: 700, display: 'flex', alignItems: 'center', gap: 10 }}>
              <FileCheck2 size={21} color="#14774f" />
              Post-Payment Renewed Policy Schedules
            </h3>
            <p style={{ fontSize: '0.86rem', color: 'var(--text-muted)', marginTop: 6, lineHeight: 1.5 }}>
              Syncs paid customers from ATOM Pro → <strong>Renewed</strong> tab for the selected date range, downloads their complete multi-page <strong>Policy Schedule PDF</strong>, and lets you review before sending on WhatsApp. Policies on the same mobile number are grouped automatically.
            </p>
          </div>

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '0.6rem',
              flexWrap: 'wrap',
              background: '#ffffff',
              padding: '0.5rem',
              borderRadius: 8,
              border: '1px solid var(--card-border)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, paddingLeft: 6, color: 'var(--text-muted)' }}>
              <Calendar size={15} />
            </div>
            <select
              className="input-field"
              value={filterRange}
              onChange={e => setFilterRange(e.target.value)}
              style={{ width: 'auto', minWidth: 145, padding: '0.5rem 0.75rem', fontSize: '0.88rem' }}
            >
              {FILTER_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            {filterRange === 'custom' && (
              <>
                <input
                  type="date"
                  className="input-field"
                  value={fromDate}
                  onChange={e => setFromDate(e.target.value)}
                  style={{ width: 'auto', padding: '0.45rem 0.65rem', fontSize: '0.84rem' }}
                />
                <input
                  type="date"
                  className="input-field"
                  value={toDate}
                  onChange={e => setToDate(e.target.value)}
                  style={{ width: 'auto', padding: '0.45rem 0.65rem', fontSize: '0.84rem' }}
                />
              </>
            )}
            {isRunningSchedules ? (
              <button
                className="premium-btn danger"
                onClick={handleStop}
                style={{ padding: '0.55rem 1.1rem', display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: '0.88rem' }}
              >
                <Square size={14} /> Stop
              </button>
            ) : (
              <button
                className="premium-btn success"
                disabled={!connected || !status || status.running || status.checking || !!status.update?.installing || (filterRange === 'custom' && (!fromDate || !toDate || fromDate > toDate))}
                onClick={handleFetch}
                style={{ padding: '0.55rem 1.15rem', display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: '0.88rem' }}
              >
                <Download size={15} /> Fetch {activeFilterLabel}
              </button>
            )}
            <button
              className="outline-btn"
              onClick={() => reload(false)}
              title="Refresh saved schedules"
              style={{ padding: '0.55rem 0.75rem' }}
            >
              <RefreshCw size={15} className={loading ? 'spinner' : undefined} style={loading ? { border: 'none', width: 15, height: 15 } : undefined} />
            </button>
          </div>
        </div>

        {(err || notice) && (
          <div style={{
            padding: '0.7rem 0.95rem',
            borderRadius: 6,
            fontSize: '0.86rem',
            background: err ? 'rgba(218, 55, 60, 0.14)' : 'rgba(35, 165, 89, 0.14)',
            border: `1px solid ${err ? 'rgba(218, 55, 60, 0.4)' : 'rgba(35, 165, 89, 0.4)'}`,
            color: err ? '#ad3340' : '#096a49',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '0.75rem',
          }}>
            <span>{err || notice}</span>
            <button
              type="button"
              onClick={() => { setErr(''); setNotice('') }}
              style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', opacity: 0.8 }}
            >
              <X size={15} />
            </button>
          </div>
        )}

        {isRunningSchedules && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.55rem' }}>
            <div style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.75rem',
              padding: '0.6rem 0.9rem', borderRadius: 6,
              background: 'rgba(0, 123, 112, 0.12)', border: '1px solid rgba(0, 123, 112, 0.35)',
              fontSize: '0.84rem', color: '#005e56',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                <div className="spinner" style={{ width: 15, height: 15 }} />
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {latestLogLine}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setShowLogs(v => !v)}
                style={{ background: 'none', border: 'none', color: '#005e56', cursor: 'pointer', fontSize: '0.78rem', fontWeight: 600, flexShrink: 0 }}
              >
                {showLogs ? 'Hide logs' : 'Show logs'}
              </button>
            </div>
            {showLogs && recentLogs.length > 0 && (
              <div className="console-container">
                <div className="console-body" style={{ height: 145, fontSize: '0.78rem' }}>
                  {recentLogs.map((l, i) => <div key={i}>{l.text}</div>)}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* KPI Summary Cards */}
      <div className="stat-grid">
        <div className="glass-card stat-card">
          <div className="stat-header"><FileCheck2 size={15} color="#005e56" /> {showAllSaved ? 'All Saved' : activeFilterLabel}</div>
          <div className="stat-value" style={{ fontSize: '1.8rem' }}>{counts.all}</div>
          <div className="stat-sub">{rows.length} total saved across all dates</div>
        </div>
        <div className="glass-card stat-card">
          <div className="stat-header"><Clock size={15} color="#60a5fa" /> Ready to Send</div>
          <div className="stat-value" style={{ fontSize: '1.8rem', color: '#2356ae' }}>{counts.ready}</div>
          <div className="stat-sub">Schedule PDF downloaded</div>
        </div>
        <div className="glass-card stat-card">
          <div className="stat-header"><CheckCircle2 size={15} color="#096a49" /> Schedule Sent</div>
          <div className="stat-value" style={{ fontSize: '1.8rem', color: '#096a49' }}>{counts.sent}</div>
          <div className="stat-sub">Sent via WhatsApp</div>
        </div>
        <div className="glass-card stat-card">
          <div className="stat-header"><FileWarning size={15} color="#925006" /> Missing PDF</div>
          <div className="stat-value" style={{ fontSize: '1.8rem', color: '#925006' }}>{counts.missing}</div>
          <div className="stat-sub">Use Find via Mobile fallback</div>
        </div>
      </div>

      {/* Filters + Table Card */}
      <div className="glass-card" style={{ padding: '1.25rem 1.5rem', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '0.85rem' }}>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'center' }}>
            {([
              ['all', `All (${counts.all})`],
              ['ready', `Ready to Send (${counts.ready})`],
              ['sent', `Sent (${counts.sent})`],
              ['missing', `Missing PDF (${counts.missing})`],
            ] as [StatusFilter, string][]).map(([key, label]) => (
              <button
                key={key}
                className={statusFilter === key ? 'premium-btn' : 'outline-btn'}
                onClick={() => setStatusFilter(key)}
                style={{ padding: '0.45rem 0.85rem', fontSize: '0.82rem' }}
              >
                {label}
              </button>
            ))}

            <button
              className="outline-btn"
              onClick={() => setShowAllSaved(v => !v)}
              style={{
                padding: '0.45rem 0.85rem',
                fontSize: '0.8rem',
                borderColor: showAllSaved ? 'var(--accent-color)' : 'var(--card-border)',
                color: showAllSaved ? '#005e56' : 'var(--text-muted)',
              }}
              title="Toggle between the selected date window and all previously saved renewed policies"
            >
              {showAllSaved ? `Showing All History (${rows.length})` : `Filter: ${activeFilterLabel} • Show All (${rows.length})`}
            </button>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
            <div style={{ position: 'relative' }}>
              <Search size={15} style={{ position: 'absolute', left: 10, top: 11, color: 'var(--text-muted)' }} />
              <input
                className="input-field"
                placeholder="Search name, policy, mobile…"
                value={search}
                onChange={e => setSearch(e.target.value)}
                style={{ padding: '0.5rem 0.8rem 0.5rem 2.1rem', minWidth: 230, fontSize: '0.86rem' }}
              />
            </div>
            <button
              className="outline-btn"
              disabled={selectedAllRows.length === 0}
              onClick={() => setPortfolioOpen(true)}
              style={{
                padding: '0.5rem 0.9rem',
                fontSize: '0.84rem',
                borderColor: selectedAllRows.length ? 'rgba(35, 165, 89, 0.55)' : undefined,
                color: selectedAllRows.length ? '#096a49' : undefined,
              }}
            >
              <Sparkles size={15} /> VIP Portfolio ({selectedAllRows.length})
            </button>
            <button
              className="premium-btn success"
              disabled={selectedReadyRows.length === 0 || !!status?.running}
              onClick={handleOpenReview}
              style={{ padding: '0.5rem 1rem', fontSize: '0.84rem', display: 'inline-flex', alignItems: 'center', gap: 7 }}
            >
              <Send size={15} /> Send Schedule ({selectedReadyRows.length})
            </button>
          </div>
        </div>

        {/* Table */}
        <div style={{ overflowX: 'auto', border: '1px solid var(--card-border)', borderRadius: 8 }}>
          <table>
            <thead>
              <tr>
                <th style={{ width: 42 }}>
                  <input
                    type="checkbox"
                    checked={shown.length > 0 && shown.every(r => selected.has(r.policy_no))}
                    onChange={toggleAllVisible}
                  />
                </th>
                <th>Customer &amp; Plan</th>
                <th>Policy Numbers</th>
                <th>Renewed Date</th>
                <th>Mobile</th>
                <th>Total Coverage</th>
                <th>Premium Paid</th>
                <th>Policy Schedule</th>
                <th>WhatsApp</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={9} style={{ textAlign: 'center', padding: '2.25rem', color: 'var(--text-muted)' }}>
                    Loading renewed policies…
                  </td>
                </tr>
              ) : shown.length === 0 ? (
                <tr>
                  <td colSpan={9} style={{ textAlign: 'center', padding: '2.5rem', color: 'var(--text-muted)' }}>
                    {rows.length > 0 && !showAllSaved ? (
                      <>
                        No renewed policies in <strong>{activeFilterLabel}</strong>. Click <strong>Fetch {activeFilterLabel}</strong> above or click <strong>Show All ({rows.length})</strong> to view older months.
                      </>
                    ) : (
                      <>
                        No renewed policies found yet. Click <strong>Fetch {activeFilterLabel}</strong> above to pull paid policies from ATOM Pro.
                      </>
                    )}
                  </td>
                </tr>
              ) : shown.map(r => {
                const checked = selected.has(r.policy_no)
                const sumNum = Number(formatInr(r.sum_insured).replace(/,/g, '') || 0)
                const bonNum = Number(formatInr(r.cumulative_bonus).replace(/,/g, '') || 0)
                const totalNum = sumNum ? sumNum + bonNum : 0
                const newPno = r.current_policy_no.replace(/_split\d*$/i, '')
                const oldPno = r.policy_no.replace(/_split\d*$/i, '')
                return (
                  <tr
                    key={r.policy_no}
                    onClick={() => toggleRow(r.policy_no)}
                    style={{
                      cursor: 'pointer',
                      background: checked ? 'rgba(0, 123, 112, 0.08)' : undefined,
                    }}
                  >
                    <td onClick={e => e.stopPropagation()}>
                      <input type="checkbox" checked={checked} onChange={() => toggleRow(r.policy_no)} />
                    </td>
                    <td>
                      <div style={{ fontWeight: 600, color: 'var(--text-main)' }}>{r.name || '—'}</div>
                      <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginTop: 2 }}>{r.product_type || 'Star Health'}</div>
                    </td>
                    <td>
                      <div style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.82rem', color: '#096a49', fontWeight: 600 }}>
                        {newPno}
                      </div>
                      {oldPno && oldPno !== newPno && (
                        <div style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.74rem', color: 'var(--text-muted)', marginTop: 2 }}>
                          Prev: {oldPno}
                        </div>
                      )}
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>{r.renewed_date || r.expiry_date || '—'}</td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      {r.mobile ? (
                        <span className="badge badge-grey" style={{ whiteSpace: 'nowrap', fontFamily: 'JetBrains Mono, Menlo, monospace' }}>{r.mobile}</span>
                      ) : (
                        <span className="badge badge-red">Missing</span>
                      )}
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      {totalNum > 0 ? (
                        <div>
                          <div style={{ fontWeight: 600 }}>₹{totalNum.toLocaleString('en-IN')}</div>
                          {bonNum > 0 && (
                            <div style={{ fontSize: '0.74rem', color: '#096a49', marginTop: 2 }}>
                              ₹{formatInr(r.sum_insured)} + ₹{r.cumulative_bonus} Bonus
                            </div>
                          )}
                        </div>
                      ) : '—'}
                    </td>
                    <td style={{ whiteSpace: 'nowrap', fontWeight: 600 }}>
                      {r.premium ? `₹${r.premium}` : '—'}
                    </td>
                    <td onClick={e => e.stopPropagation()}>
                      {r.has_schedule_pdf ? (
                        <button
                          className="outline-btn"
                          onClick={() => handleOpenPdf(r.policy_no)}
                          style={{ padding: '0.38rem 0.7rem', fontSize: '0.8rem' }}
                        >
                          <Eye size={14} /> View PDF
                        </button>
                      ) : (
                        <button
                          className="outline-btn"
                          disabled={!!status?.running || busyFallback === r.policy_no}
                          onClick={() => handleFallbackOne(r)}
                          style={{ padding: '0.38rem 0.7rem', fontSize: '0.8rem' }}
                        >
                          <Download size={14} /> {busyFallback === r.policy_no ? 'Searching…' : 'Find via Mobile'}
                        </button>
                      )}
                    </td>
                    <td>
                      {r.schedule_sent_at ? (
                        <span className="badge badge-green">Sent {r.schedule_sent_at}</span>
                      ) : r.has_schedule_pdf ? (
                        <span className="badge badge-blue">PDF Ready</span>
                      ) : (
                        <span className="badge badge-amber">No Schedule PDF</span>
                      )}
                      {r.schedule_warnings && r.schedule_warnings.length > 0 && (
                        <div
                          className="badge badge-amber"
                          title={r.schedule_warnings.join(' · ')}
                          style={{ marginTop: 4, display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: '0.72rem' }}
                        >
                          <FileWarning size={12} /> Check PDF: {r.schedule_warnings[0].replace('Could not read ', '').replace(' from schedule PDF', '')}
                        </div>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>

      {portfolioOpen && (
        <PortfolioModal
          selectedCount={selectedAllRows.length}
          mode="renewed"
          onConfirm={handleGenerateRenewedPortfolio}
          onClose={() => setPortfolioOpen(false)}
        />
      )}

      {/* Review & Confirm Send Modal */}
      {reviewOpen && (
        <div style={{
          position: 'fixed', inset: 0, zIndex: 90,
          background: 'rgba(0,0,0,0.65)',
          display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '1rem',
        }}>
          <div className="glass-card" style={{ maxWidth: 620, width: '100%', padding: '1.5rem', maxHeight: '85vh', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <h3 style={{ fontSize: '1.15rem', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 8 }}>
                <ShieldCheck size={20} color="#14774f" />
                Review Policy Schedule Send ({effectiveSendCount})
              </h3>
              <button className="outline-btn" onClick={() => setReviewOpen(false)} style={{ padding: '0.35rem 0.55rem' }}><X size={16} /></button>
            </div>

            {status?.safe_test_mode && (
              <div style={{ padding: '0.65rem 0.85rem', borderRadius: 6, background: 'rgba(245, 158, 11, 0.14)', border: '1px solid rgba(245, 158, 11, 0.4)', fontSize: '0.84rem', color: '#925006' }}>
                <strong>TEST MODE ACTIVE:</strong> All messages &amp; Policy Schedule PDFs will go to {status.test_number} (not real customers, and won&apos;t mark sent).
              </div>
            )}

            {selectedAlreadySent.length > 0 && (
              <div style={{
                padding: '0.75rem 0.9rem',
                borderRadius: 6,
                background: 'rgba(245, 158, 11, 0.12)',
                border: '1px solid rgba(245, 158, 11, 0.4)',
                fontSize: '0.82rem',
                color: '#925006',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}>
                <div>
                  <strong>Duplicate protection:</strong> {selectedAlreadySent.length} selected policy(s) were already sent on WhatsApp:
                </div>
                <div style={{ maxHeight: 96, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 2, color: '#764807' }}>
                  {selectedAlreadySent.map(r => (
                    <div key={r.policy_no}>
                      • <strong>{r.name}</strong> ({r.current_policy_no.replace(/_split\d*$/i, '')}) — sent on <strong>{r.schedule_sent_at}</strong>
                    </div>
                  ))}
                </div>
                <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4, cursor: 'pointer', fontWeight: 600, color: '#925006' }}>
                  <input
                    type="checkbox"
                    checked={includeAlreadySent}
                    onChange={e => handleToggleResend(e.target.checked)}
                  />
                  {selectedFreshRows.length === 0
                    ? 'I understand — send these already-sent schedules again anyway'
                    : `Also send again to these ${selectedAlreadySent.length} already-sent policy(s) (otherwise skipped safely)`}
                </label>
              </div>
            )}

            <div style={{ fontSize: '0.86rem', color: 'var(--text-muted)', lineHeight: 1.5 }}>
              {effectiveSendCount === 0 ? (
                <>All selected policies were already sent. Tick the box above if you want to resend them.</>
              ) : sendPreview && sendPreview.group_count < sendPreview.policy_count ? (
                <>
                  <strong>{sendPreview.policy_count} policies</strong> will go to{' '}
                  <strong>{sendPreview.group_count} WhatsApp conversation(s)</strong> — policies sharing the same mobile number are combined into one message + sequential Policy Schedule PDFs so customers aren&apos;t spammed.
                </>
              ) : (
                <>
                  Each customer receives their <strong>complete Policy Schedule PDF</strong> along with this confirmation message:
                </>
              )}
            </div>

            {effectiveSendCount > 0 && sendPreview && sendPreview.groups.some(g => g.count > 1) && (
              <div style={{
                padding: '0.65rem 0.85rem',
                borderRadius: 6,
                background: 'rgba(0, 123, 112, 0.1)',
                border: '1px solid rgba(0, 123, 112, 0.3)',
                fontSize: '0.8rem',
                color: '#005e56',
                display: 'flex',
                flexDirection: 'column',
                gap: 4,
              }}>
                <strong style={{ color: '#005e56' }}>Combined Family / Multi-Policy Chats:</strong>
                {sendPreview.groups.filter(g => g.count > 1).map((g, i) => (
                  <div key={i}>
                    • <strong>{g.mobile}</strong>: {g.count} schedules together ({Array.from(new Set(g.names)).join(', ')})
                  </div>
                ))}
              </div>
            )}

            {effectiveSendCount > 0 && (
              <pre style={{
                background: '#ffffff',
                border: '1px solid var(--card-border)',
                borderRadius: 6,
                padding: '0.9rem',
                whiteSpace: 'pre-wrap',
                fontSize: '0.84rem',
                color: '#152d3b',
                fontFamily: 'inherit',
                maxHeight: 280,
                overflowY: 'auto',
              }}>
                {sendPreview?.preview_message || (includeAlreadySent ? selectedReadyRows[0] : selectedFreshRows[0])?.preview_message}
              </pre>
            )}

            {previewError && <div role="alert">{previewError}</div>}
            {!connected && <div role="alert">Reconnect before sending.</div>}
            {sendPreview && sendPreview.policy_count !== effectiveSendCount &&
              <div role="alert">The recipient count changed. Close and review the updated list.</div>}
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.6rem', flexWrap: 'wrap' }}>
              <button className="outline-btn" onClick={() => setReviewOpen(false)}>Cancel</button>
              <button
                className="premium-btn success"
                disabled={!canSend}
                onClick={handleConfirmSend}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}
              >
                <Send size={15} /> Confirm &amp; Send ({effectiveSendCount})
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
