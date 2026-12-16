import { useCallback, useEffect, useMemo, useState } from 'react'
import { Download, Eye, FileCheck2, RefreshCw, Search, Send, ShieldCheck, Sparkles, Square, X } from 'lucide-react'
import {
  apiFetch,
  fetchScheduleRows,
  generatePortfolio,
  openSchedulePdf,
  sendScheduleMessages,
  startScheduleFetch,
  type PortfolioFormat,
  type RenewedScheduleRow,
} from '../utils/api'
import PortfolioModal from './PortfolioModal'
import { useBackend } from '../utils/backendState'

type StatusFilter = 'all' | 'ready' | 'sent' | 'missing'

const FILTER_OPTIONS = [
  { value: 'today', label: 'Today' },
  { value: 'last3Days', label: 'Last 3 days' },
  { value: 'last7Days', label: 'Last 7 days' },
  { value: 'last15Days', label: 'Last 15 days' },
  { value: 'last30Days', label: 'Last 30 days' },
  { value: 'custom', label: 'Custom Date' },
]

function formatInr(raw: string): string {
  const digits = String(raw || '').replace(/[^\d]/g, '')
  if (!digits) return ''
  return Number(digits).toLocaleString('en-IN')
}

export default function RenewedSchedules() {
  const { status, logs } = useBackend()
  const [rows, setRows] = useState<RenewedScheduleRow[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [notice, setNotice] = useState('')
  const [filterRange, setFilterRange] = useState('last7Days')
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [reviewOpen, setReviewOpen] = useState(false)
  const [portfolioOpen, setPortfolioOpen] = useState(false)
  const [showLogs, setShowLogs] = useState(false)
  const [busyFallback, setBusyFallback] = useState('')

  const reload = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true)
      setErr('')
    }
    try {
      const data = await fetchScheduleRows()
      setRows(data)
      setErr('')
    } catch (e: unknown) {
      if (!silent) setErr(e instanceof Error ? e.message : 'Failed to load renewed schedules')
    } finally {
      if (!silent) setLoading(false)
    }
  }, [])

  useEffect(() => {
    reload(false)
  }, [reload])

  const isRunningSchedules = !!status?.running && (status?.mode as string) === 'schedules'

  // Live poll every 4s while fetching schedules, plus final refresh on completion
  useEffect(() => {
    if (!isRunningSchedules) return
    const id = setInterval(() => reload(true), 4000)
    return () => clearInterval(id)
  }, [isRunningSchedules, reload])

  useEffect(() => {
    const t = status?.last_event?.type
    if (!status?.running && (t === 'schedules_done' || t === 'schedules_send_done')) {
      reload(false)
    }
  }, [status?.running, status?.last_event?.id, status?.last_event?.type, reload])

  const counts = useMemo(() => {
    let ready = 0
    let sent = 0
    let missing = 0
    for (const r of rows) {
      if (r.schedule_sent_at) sent += 1
      else if (r.has_schedule_pdf) ready += 1
      else missing += 1
    }
    return { all: rows.length, ready, sent, missing }
  }, [rows])

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase()
    return rows.filter(r => {
      if (statusFilter === 'ready' && (!r.has_schedule_pdf || !!r.schedule_sent_at)) return false
      if (statusFilter === 'sent' && !r.schedule_sent_at) return false
      if (statusFilter === 'missing' && r.has_schedule_pdf) return false
      if (!q) return true
      return [r.name, r.policy_no, r.current_policy_no, r.mobile, r.product_type]
        .some(v => String(v || '').toLowerCase().includes(q))
    })
  }, [rows, search, statusFilter])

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
    try {
      const res = await startScheduleFetch({
        filter_range: filterRange,
        from_date: filterRange === 'custom' ? fromDate : '',
        to_date: filterRange === 'custom' ? toDate : '',
      })
      if (res.status === 'error') setErr(res.message || 'Could not start fetch')
      else setNotice('Fetching Renewed policies & downloading Policy Schedules from ATOM Pro…')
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
    () => rows.filter(r => selected.has(r.policy_no)),
    [rows, selected],
  )
  const selectedReadyRows = useMemo(
    () => rows.filter(r => selected.has(r.policy_no) && r.has_schedule_pdf),
    [rows, selected],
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

  const handleConfirmSend = async () => {
    if (selectedReadyRows.length === 0) return
    setErr('')
    setReviewOpen(false)
    try {
      await sendScheduleMessages(selectedReadyRows.map(r => r.policy_no))
      setNotice(`Sending complete Policy Schedule PDF to ${selectedReadyRows.length} customer(s) on WhatsApp…`)
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Failed to start sending')
    }
  }

  const handleStop = async () => {
    try {
      await apiFetch('/api/stop', { method: 'POST' })
      setNotice('Stopping after current card…')
    } catch { /* ignore */ }
  }

  const cleanLogs = logs.filter(l => l.text && !l.text.includes('======'))
  const latestLogLine = cleanLogs[cleanLogs.length - 1]?.text || 'Working…'
  const recentLogs = cleanLogs.slice(-8)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
      {/* Action Header Card */}
      <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '1rem' }}>
          <div>
            <h3 style={{ fontSize: '1.1rem', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 8 }}>
              <FileCheck2 size={20} color="#34d399" />
              Post-Payment Renewed Policy Schedules
            </h3>
            <p style={{ fontSize: '0.84rem', color: 'var(--text-muted)', marginTop: 4 }}>
              Pulls paid customers from ATOM Pro → <strong>Renewed</strong> tab, downloads their complete multi-page <strong>Policy Schedule</strong> PDF via View Details (or Certificate of Insurance fallback), and sends it on WhatsApp.
            </p>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
            <select
              className="input-field"
              value={filterRange}
              onChange={e => setFilterRange(e.target.value)}
              style={{ width: 'auto', minWidth: 150 }}
            >
              {FILTER_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            {filterRange === 'custom' && (
              <>
                <input type="date" className="input-field" value={fromDate} onChange={e => setFromDate(e.target.value)} style={{ width: 'auto' }} />
                <input type="date" className="input-field" value={toDate} onChange={e => setToDate(e.target.value)} style={{ width: 'auto' }} />
              </>
            )}
            {isRunningSchedules ? (
              <button className="outline-btn" onClick={handleStop} style={{ borderColor: 'rgba(239, 68, 68, 0.45)', color: '#fca5a5' }}>
                <Square size={14} /> Stop
              </button>
            ) : (
              <button className="btn" disabled={!!status?.running} onClick={handleFetch}>
                <Download size={16} /> Fetch Renewed &amp; Schedules
              </button>
            )}
            <button className="outline-btn" onClick={() => reload(false)} title="Refresh list">
              <RefreshCw size={15} />
            </button>
          </div>
        </div>

        {(err || notice) && (
          <div style={{
            padding: '0.65rem 0.9rem',
            borderRadius: 8,
            fontSize: '0.84rem',
            background: err ? 'rgba(239, 68, 68, 0.12)' : 'rgba(16, 185, 129, 0.12)',
            border: `1px solid ${err ? 'rgba(239, 68, 68, 0.35)' : 'rgba(16, 185, 129, 0.35)'}`,
            color: err ? '#fca5a5' : '#6ee7b7',
          }}>
            {err || notice}
          </div>
        )}

        {isRunningSchedules && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
            <div style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '0.75rem',
              padding: '0.55rem 0.85rem', borderRadius: 8,
              background: 'rgba(59, 130, 246, 0.1)', border: '1px solid rgba(59, 130, 246, 0.25)',
              fontSize: '0.8rem', color: '#bfdbfe',
            }}>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {latestLogLine}
              </span>
              <button
                type="button"
                onClick={() => setShowLogs(v => !v)}
                style={{ background: 'none', border: 'none', color: '#93c5fd', cursor: 'pointer', fontSize: '0.75rem', fontWeight: 600, flexShrink: 0 }}
              >
                {showLogs ? 'Hide logs' : 'Show logs'}
              </button>
            </div>
            {showLogs && recentLogs.length > 0 && (
              <div style={{
                background: '#0f1218',
                border: '1px solid var(--border-color)',
                borderRadius: 8,
                padding: '0.75rem',
                fontFamily: 'monospace',
                fontSize: '0.76rem',
                color: '#cbd5e1',
                maxHeight: 140,
                overflowY: 'auto',
              }}>
                {recentLogs.map((l, i) => <div key={i}>{l.text}</div>)}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Filters + Send Bar */}
      <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '0.75rem' }}>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
            {([
              ['all', `All Renewed (${counts.all})`],
              ['ready', `Ready to Send (${counts.ready})`],
              ['sent', `Schedule Sent (${counts.sent})`],
              ['missing', `Missing PDF (${counts.missing})`],
            ] as [StatusFilter, string][]).map(([key, label]) => (
              <button
                key={key}
                className={statusFilter === key ? 'btn btn-sm' : 'outline-btn btn-sm'}
                onClick={() => setStatusFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '0.6rem', flexWrap: 'wrap' }}>
            <div style={{ position: 'relative' }}>
              <Search size={15} style={{ position: 'absolute', left: 10, top: 10, color: 'var(--text-muted)' }} />
              <input
                className="input-field"
                placeholder="Search name, policy, mobile…"
                value={search}
                onChange={e => setSearch(e.target.value)}
                style={{ paddingLeft: 32, minWidth: 230 }}
              />
            </div>
            <button
              className="outline-btn btn-sm"
              disabled={selectedAllRows.length === 0}
              onClick={() => setPortfolioOpen(true)}
              style={{ borderColor: 'rgba(16, 185, 129, 0.45)', color: selectedAllRows.length ? '#6ee7b7' : undefined }}
            >
              <Sparkles size={15} /> VIP Portfolio ({selectedAllRows.length})
            </button>
            <button
              className="btn btn-sm"
              disabled={selectedReadyRows.length === 0 || !!status?.running}
              onClick={() => setReviewOpen(true)}
            >
              <Send size={15} /> Send Policy Schedule ({selectedReadyRows.length})
            </button>
          </div>
        </div>

        {/* Table */}
        <div style={{ overflowX: 'auto' }}>
          <table className="data-table">
            <thead>
              <tr>
                <th style={{ width: 36 }}>
                  <input
                    type="checkbox"
                    checked={shown.length > 0 && shown.every(r => selected.has(r.policy_no))}
                    onChange={toggleAllVisible}
                  />
                </th>
                <th>Customer</th>
                <th>New Policy No.</th>
                <th>Prev. Policy No.</th>
                <th>Renewed Date</th>
                <th>Mobile</th>
                <th>Coverage</th>
                <th>Policy Schedule</th>
                <th>WhatsApp Status</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr><td colSpan={9} style={{ textAlign: 'center', padding: '2rem', color: 'var(--text-muted)' }}>Loading renewed policies…</td></tr>
              ) : shown.length === 0 ? (
                <tr>
                  <td colSpan={9} style={{ textAlign: 'center', padding: '2.5rem', color: 'var(--text-muted)' }}>
                    No renewed policies found yet. Click <strong>Fetch Renewed & Schedules</strong> above to pull paid policies from ATOM Pro.
                  </td>
                </tr>
              ) : shown.map(r => {
                const checked = selected.has(r.policy_no)
                return (
                  <tr key={r.policy_no} onClick={() => toggleRow(r.policy_no)} style={{ cursor: 'pointer' }}>
                    <td onClick={e => e.stopPropagation()}>
                      <input type="checkbox" checked={checked} onChange={() => toggleRow(r.policy_no)} />
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{r.name || '—'}</div>
                      <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>{r.product_type}</div>
                    </td>
                    <td className="nowrap" style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.82rem', color: '#6ee7b7' }}>
                      {r.current_policy_no.replace(/_split\d*$/i, '')}
                    </td>
                    <td className="nowrap" style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                      {r.policy_no.replace(/_split\d*$/i, '')}
                    </td>
                    <td className="nowrap">{r.renewed_date || r.expiry_date || '—'}</td>
                    <td className="nowrap">{r.mobile || <span style={{ color: '#fca5a5' }}>Missing</span>}</td>
                    <td className="nowrap">
                      {r.sum_insured ? `₹${formatInr(r.sum_insured)}` : '—'}
                      {r.cumulative_bonus && (
                        <div style={{ fontSize: '0.72rem', color: '#34d399', fontWeight: 600 }}>
                          + ₹{r.cumulative_bonus} Bonus
                        </div>
                      )}
                    </td>
                    <td onClick={e => e.stopPropagation()}>
                      {r.has_schedule_pdf ? (
                        <button className="outline-btn btn-sm" onClick={() => handleOpenPdf(r.policy_no)}>
                          <Eye size={14} /> View Schedule
                        </button>
                      ) : (
                        <button
                          className="outline-btn btn-sm"
                          disabled={!!status?.running || busyFallback === r.policy_no}
                          onClick={() => handleFallbackOne(r)}
                        >
                          <Download size={14} /> {busyFallback === r.policy_no ? 'Searching…' : 'Find via Mobile'}
                        </button>
                      )}
                    </td>
                    <td>
                      {r.schedule_sent_at ? (
                        <span className="badge badge-green">Sent {r.schedule_sent_at}</span>
                      ) : r.has_schedule_pdf ? (
                        <span className="badge badge-blue">Ready</span>
                      ) : (
                        <span className="badge badge-amber">No Schedule PDF</span>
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
          <div className="card" style={{ maxWidth: 620, width: '100%', maxHeight: '85vh', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <h3 style={{ fontSize: '1.15rem', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 8 }}>
                <ShieldCheck size={20} color="#34d399" />
                Review Policy Schedule Send ({selectedReadyRows.length})
              </h3>
              <button className="outline-btn btn-sm" onClick={() => setReviewOpen(false)}><X size={16} /></button>
            </div>

            {status?.safe_test_mode && (
              <div style={{ padding: '0.65rem 0.85rem', borderRadius: 8, background: 'rgba(245, 158, 11, 0.14)', border: '1px solid rgba(245, 158, 11, 0.4)', fontSize: '0.84rem', color: '#fcd34d' }}>
                <strong>TEST MODE ACTIVE:</strong> All messages & Policy Schedule PDFs will go to {status.test_number} (not real customers, and won't mark sent).
              </div>
            )}

            <div style={{ fontSize: '0.84rem', color: 'var(--text-muted)' }}>
              Each customer receives their <strong>complete Policy Schedule PDF</strong> along with this short confirmation message:
            </div>

            <pre style={{
              background: '#0f1218',
              border: '1px solid var(--border-color)',
              borderRadius: 8,
              padding: '0.85rem',
              whiteSpace: 'pre-wrap',
              fontSize: '0.82rem',
              color: '#e2e8f0',
              fontFamily: 'inherit',
            }}>
              {selectedReadyRows[0]?.preview_message}
            </pre>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.6rem' }}>
              <button className="outline-btn" onClick={() => setReviewOpen(false)}>Cancel</button>
              <button className="btn" onClick={handleConfirmSend}>
                <Send size={15} /> Confirm & Send ({selectedReadyRows.length})
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
