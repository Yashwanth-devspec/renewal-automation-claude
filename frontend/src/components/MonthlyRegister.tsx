import { useLiveRead } from '../utils/useLiveRead'
import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import { FileDown, FileSpreadsheet, Search, Printer, Users, X, Calendar, Eye, Check, XCircle } from 'lucide-react'
import {
  downloadCsv, downloadPdfs, downloadPrintBundle,
  generatePortfolio, openRenewalPdf, setPolicyManualStatus, setPolicyAddonToggle,
  type PortfolioFormat, type ManualStatus,
} from '../utils/api'
import { useBackend } from '../utils/backendState'
import PortfolioModal from './PortfolioModal'

interface Row {
  [key: string]: any
  has_pdf?: boolean
  manual_status?: ManualStatus
  renewed_by?: string
}

export interface MonthSummary {
  month: string
  label: string
  total: number
  notices_sent: number
  reminders_sent: number
}

type StatusFilter = 'all' | 'renewed' | 'not_renewed' | 'pending'

function effectiveState(r: Row): 'renewed' | 'not_renewed' | 'pending' {
  if (r.renewed_by || r.manual_status === 'renewed') return 'renewed'
  if (r.manual_status === 'not_renewed') return 'not_renewed'
  return 'pending'
}

function whatsappLabel(r: Row): { text: string, cls: string, title?: string } {
  const st = (r.send_status || '').trim()
  if (st.startsWith('Notice + Reminder')) return { text: 'Notice + Reminder', cls: 'badge-green', title: st }
  if (st.startsWith('Notice sent')) return { text: 'Notice sent', cls: 'badge-green', title: st }
  if (st.startsWith('Reminder sent')) return { text: 'Reminder sent', cls: 'badge-green', title: st }
  if (st === 'Sent') return { text: 'Sent', cls: 'badge-green', title: r.sent_at }
  if (st.startsWith('Failed')) return { text: 'Failed', cls: 'badge-red', title: st }
  return { text: 'Pending', cls: 'badge-grey' }
}

interface MonthlyRegisterProps {
  requestedMonth?: string
  navSeq?: number
}

export default function MonthlyRegister({ requestedMonth = '', navSeq = 0 }: MonthlyRegisterProps) {
  const { refresh } = useBackend()
  const [months, setMonths] = useState<MonthSummary[]>([])
  const [selectedMonth, setSelectedMonth] = useState(requestedMonth)
  const [monthLabel, setMonthLabel] = useState('')
  const [rows, setRows] = useState<Row[]>([])
  const [savingPno, setSavingPno] = useState('')
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<StatusFilter>('all')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [showModal, setShowModal] = useState(false)

  useEffect(() => {
    if (navSeq > 0 && requestedMonth) {
      setSelectedMonth(requestedMonth)
      setSelected(new Set())
    }
  }, [navSeq, requestedMonth])

  const qs = selectedMonth ? `?month=${encodeURIComponent(selectedMonth)}` : ''
  const { loading, failed } = useLiveRead(savingPno ? '' : `/api/renewals/monthly${qs}`,
    (d: { months: MonthSummary[], month: string, label: string, rows: Row[] }) => {
      setMonths(d.months || [])
      setMonthLabel(d.label || '')
      if (!selectedMonth && d.month) setSelectedMonth(d.month)
      const next = d.rows || []
      setRows(next)
      const ids = new Set(next.map(r => r.policy_no))
      setSelected(prev => new Set([...prev].filter(id => ids.has(id))))
    })

  const counts = {
    all: rows.length,
    renewed: rows.filter(r => effectiveState(r) === 'renewed').length,
    not_renewed: rows.filter(r => effectiveState(r) === 'not_renewed').length,
    pending: rows.filter(r => effectiveState(r) === 'pending').length,
  }

  const q = query.trim().toLowerCase()
  const shown = rows.filter(r => {
    if (filter !== 'all' && effectiveState(r) !== filter) return false
    if (!q) return true
    return [r.name, r.policy_no, r.mobile, r.product_type].some(v => String(v || '').toLowerCase().includes(q))
  })

  const activeMonthMeta = months.find(m => m.month === selectedMonth)
  const monthParam = selectedMonth || undefined

  const download = (fn: () => Promise<void>) => async () => {
    setError('')
    try { await fn() } catch (e: any) { setError(e.message || 'Download failed') }
  }

  const handleOpenPdf = async (policyNo: string) => {
    setError('')
    try { await openRenewalPdf(policyNo) } catch (e: any) { setError(e.message || 'Could not open PDF') }
  }

  const markManualStatus = async (r: Row, target: 'renewed' | 'not_renewed') => {
    if (r.renewed_by) return   // auto-linked via Premium Report
    const next: ManualStatus = r.manual_status === target ? 'pending' : target
    setError('')
    setSavingPno(r.policy_no)
    setRows(prev => prev.map(row => row.policy_no === r.policy_no ? { ...row, manual_status: next } : row))
    try {
      await setPolicyManualStatus(r.policy_no, next)
    } catch (e: any) {
      setRows(prev => prev.map(row => row.policy_no === r.policy_no ? { ...row, manual_status: r.manual_status } : row))
      setError(e.message || 'Could not save status')
    } finally {
      setSavingPno('')
    }
  }

  const toggleAddon = async (r: Row) => {
    const nextExclude = !r.exclude_addon
    setError('')
    setSavingPno(r.policy_no)
    const optimisticPrem = nextExclude ? (r.base_premium || r.premium) : (r.total_premium || r.premium)
    setRows(prev => prev.map(row => row.policy_no === r.policy_no
      ? { ...row, exclude_addon: nextExclude, premium: optimisticPrem }
      : row))
    try {
      const res = await setPolicyAddonToggle(r.policy_no, nextExclude)
      setRows(prev => prev.map(row => row.policy_no === r.policy_no
        ? { ...row, ...res }
        : row))
    } catch (e: any) {
      setRows(prev => prev.map(row => row.policy_no === r.policy_no ? r : row))
      setError(e.message || 'Could not update add-on option')
    } finally {
      setSavingPno('')
    }
  }

  const toggleRow = (policyNo: string) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(policyNo)) next.delete(policyNo)
      else next.add(policyNo)
      return next
    })
  }

  const toggleAll = () => {
    if (shown.length > 0 && shown.every(r => selected.has(r.policy_no))) {
      setSelected(new Set())
    } else {
      setSelected(new Set(shown.map(r => r.policy_no)))
    }
  }

  const handleGenerate = async (title: string, format: PortfolioFormat) => {
    await generatePortfolio(Array.from(selected), title, format)
  }

  const allSelected = shown.length > 0 && shown.every(r => selected.has(r.policy_no))
  const someSelected = shown.some(r => selected.has(r.policy_no))
  const indeterminate = someSelected && !allSelected
  const grace = rows.some(r => r.grace_expiry)
  const hasDob = rows.some(r => r.dob)

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      {/* Top Toolbar: Month Selector + Search & Export Actions */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap', marginBottom: '1rem' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
            <Calendar size={18} color="#007b70" />
            <select
              className="input-field"
              value={selectedMonth}
              onChange={e => { setSelectedMonth(e.target.value); setRows([]); setMonthLabel(''); setSelected(new Set()); setFilter('all') }}
              style={{ minWidth: '230px', padding: '0.45rem 0.8rem', fontSize: '0.92rem', fontWeight: 600 }}
              title="Select any expiry month — stays saved even after Reminder or Grace scrapes"
            >
              {months.length === 0 && <option value="">No saved months yet</option>}
              {months.map(m => (
                <option key={m.month} value={m.month}>
                  {m.label} ({m.total} {m.total === 1 ? 'policy' : 'policies'})
                </option>
              ))}
            </select>
          </div>
          <span className="badge badge-blue">Saved register</span>
        </div>

        <div style={{ display: 'flex', gap: '0.6rem', alignItems: 'center', flex: '1 1 460px', justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <div className="search-box">
            <Search size={16} />
            <input className="input-field" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search name, policy or mobile" />
          </div>
          <button className="outline-btn btn-sm" onClick={download(() => downloadPdfs(monthParam))} disabled={!rows.length}><FileDown size={16} /> PDFs (zip)</button>
          <button className="outline-btn btn-sm" onClick={download(() => downloadPrintBundle(monthParam))} disabled={!rows.length}><Printer size={16} /> Print Bundle</button>
          <button className="outline-btn btn-sm" onClick={download(() => downloadCsv(monthParam))} disabled={!rows.length}><FileSpreadsheet size={16} /> Download CSV</button>
        </div>
      </div>

      {/* Month Summary + Status Filter Chips */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap', marginBottom: '1rem' }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: '1.05rem' }}>
            {monthLabel || 'Monthly Register'} · {rows.length} {rows.length === 1 ? 'policy' : 'policies'}
          </div>
          <div style={{ color: 'var(--text-muted)', fontSize: '0.84rem', marginTop: 3 }}>
            {loading && !rows.length
              ? 'Loading saved month…'
              : activeMonthMeta
                ? `${activeMonthMeta.notices_sent} notices sent · ${activeMonthMeta.reminders_sent} reminders sent · stays saved even when you run Reminders or Grace`
                : 'Policies scraped from the portal appear here automatically grouped by expiry month.'}
          </div>
        </div>

        <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
          {([
            ['all', `All (${counts.all})`, ''],
            ['renewed', `Renewed (${counts.renewed})`, '#14774f'],
            ['not_renewed', `Not Renewed (${counts.not_renewed})`, '#da373c'],
            ['pending', `Pending (${counts.pending})`, '#54697b'],
          ] as const).map(([key, label, dot]) => {
            const active = filter === key
            return (
              <button
                key={key}
                onClick={() => setFilter(key)}
                className="outline-btn btn-sm"
                style={{
                  padding: '0.32rem 0.72rem',
                  fontSize: '0.8rem',
                  fontWeight: active ? 700 : 500,
                  borderColor: active ? (dot || '#007b70') : undefined,
                  background: active ? (dot ? `${dot}22` : 'rgba(99,102,241,0.16)') : undefined,
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                {dot && <span style={{ width: 8, height: 8, borderRadius: '50%', background: dot }} />}
                {label}
              </button>
            )
          })}
        </div>
      </div>

      {failed && <div className="banner banner-warn" role="alert">List may be out of date. <button className="outline-btn btn-sm" onClick={refresh}>Retry</button></div>}
      {error && (
        <div className="banner banner-warn" style={{ marginBottom: '1rem' }}>
          <div className="grow"><div className="title" style={{ color: '#925006' }}>{error}</div></div>
          <button className="outline-btn btn-sm" onClick={() => setError('')}>OK</button>
        </div>
      )}

      {/* Floating Selection Action Bar — visible when >= 2 rows selected */}
      {selected.size >= 2 && (
        <motion.div
          initial={{ opacity: 0, y: -8 }}
          animate={{ opacity: 1, y: 0 }}
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0.75rem 1.25rem',
            borderRadius: '10px',
            marginBottom: '1rem',
            background: 'linear-gradient(135deg, rgba(0, 123, 112, 0.18) 0%, rgba(0, 123, 112, 0.08) 100%)',
            border: '1px solid rgba(0, 123, 112, 0.45)',
            boxShadow: '0 4px 16px rgba(0, 0, 0, 0.25)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
            <span style={{ background: '#007b70', color: '#fff', padding: '3px 8px', borderRadius: '999px', fontSize: '0.8rem', fontWeight: 700 }}>
              {selected.size}
            </span>
            <span style={{ fontSize: '0.9rem', color: '#152d3b' }}>
              <strong>Policies selected</strong> for VIP statement or Excel breakdown
            </span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
            <button
              onClick={() => setSelected(new Set())}
              style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', fontSize: '0.82rem', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 4 }}
            >
              <X size={14} /> Clear selection
            </button>
            <button
              className="premium-btn"
              onClick={() => setShowModal(true)}
              style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '0.55rem 1.15rem', fontSize: '0.88rem', fontWeight: 600 }}
            >
              <Users size={16} /> Generate VIP Family Portfolio
            </button>
          </div>
        </motion.div>
      )}

      <div className="glass-card" style={{ overflowX: 'auto', borderRadius: '12px' }}>
        <table className="compact-table">
          <thead>
            <tr>
              <th style={{ width: 40, textAlign: 'center' }}>
                <input
                  type="checkbox"
                  checked={allSelected}
                  ref={el => { if (el) el.indeterminate = indeterminate }}
                  onChange={toggleAll}
                  style={{ cursor: 'pointer', accentColor: '#007b70', width: 16, height: 16 }}
                  title="Select all"
                />
              </th>
              <th style={{ width: 44 }}>#</th>
              <th>Name</th>
              <th>Policy No.</th>
              <th>Expiry</th>
              {grace && <th>Grace until</th>}
              <th>Mobile</th>
              <th>Premium</th>
              <th>Product</th>
              {hasDob && <th>DOB</th>}
              <th>Renewal Notice</th>
              <th>WhatsApp</th>
              <th>Renewal Outcome</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => {
              const wa = whatsappLabel(r)
              const eff = effectiveState(r)
              const isSelected = selected.has(r.policy_no)
              const rowBg = isSelected
                ? 'rgba(0, 123, 112, 0.14)'
                : eff === 'renewed'
                  ? 'rgba(35, 165, 89, 0.08)'
                  : eff === 'not_renewed'
                    ? 'rgba(218, 55, 60, 0.09)'
                    : undefined
              return (
                <tr
                  key={r.policy_no || i}
                  onClick={() => toggleRow(r.policy_no)}
                  style={{
                    cursor: 'pointer',
                    background: rowBg,
                    transition: 'background 0.15s ease',
                  }}
                >
                  <td style={{ textAlign: 'center' }} onClick={e => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      checked={isSelected}
                      onChange={() => toggleRow(r.policy_no)}
                      style={{ cursor: 'pointer', accentColor: '#007b70', width: 16, height: 16 }}
                    />
                  </td>
                  <td style={{ color: '#6b7280' }}>{i + 1}</td>
                  <td className="nowrap" style={{ fontWeight: 500 }}>{r.name}</td>
                  <td className="nowrap" style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.82rem', color: '#005e56' }}>
                    {String(r.policy_no || '').replace(/_split\d*$/i, '')}
                    {/_split\d*$/i.test(String(r.policy_no || '')) && (
                      <span style={{ marginLeft: '6px', padding: '1px 6px', borderRadius: '4px', fontSize: '0.68rem', fontWeight: 600, background: 'rgba(129, 140, 248, 0.16)', color: '#005e56', border: '1px solid rgba(129, 140, 248, 0.35)' }}>
                        Split
                      </span>
                    )}
                  </td>
                  <td className="nowrap">{r.expiry_date}</td>
                  {grace && <td className="nowrap">{r.grace_expiry || '—'}</td>}
                  <td className="nowrap">{r.mobile || <span style={{ color: '#995505' }}>missing</span>}</td>
                  <td className="nowrap" onClick={r.addon_premium ? e => e.stopPropagation() : undefined}>
                    <div style={{ fontWeight: r.exclude_addon ? 700 : 500, color: r.exclude_addon ? '#925006' : undefined }}>
                      {r.premium ? `₹${r.premium}` : '—'}
                    </div>
                    {r.addon_premium && (
                      <label
                        title={r.exclude_addon
                          ? `Add-on (₹${r.addon_premium}) excluded — tick to include (₹${r.total_premium})`
                          : `Includes ₹${r.addon_premium} Add-on — untick if customer skips add-on (₹${r.base_premium})`}
                        style={{
                          display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 2,
                          fontSize: '0.72rem', color: r.exclude_addon ? '#925006' : 'var(--text-muted)',
                          cursor: 'pointer', userSelect: 'none',
                        }}
                      >
                        <input
                          type="checkbox"
                          checked={!r.exclude_addon}
                          disabled={savingPno === r.policy_no}
                          onChange={() => toggleAddon(r)}
                          style={{ cursor: 'pointer', accentColor: '#14774f', width: 13, height: 13 }}
                        />
                        {r.exclude_addon ? `No add-on (was ₹${r.total_premium})` : `Add-on ₹${r.addon_premium}`}
                      </label>
                    )}
                  </td>
                  <td style={{ fontSize: '0.82rem', color: 'var(--text-muted)' }}>{r.product_type}</td>
                  {hasDob && <td className="nowrap">{r.dob || '—'}</td>}
                  <td className="nowrap" onClick={e => e.stopPropagation()}>
                    {r.has_pdf ? (
                      <button
                        className="outline-btn btn-sm"
                        style={{ padding: '0.25rem 0.6rem', fontSize: '0.78rem', display: 'inline-flex', alignItems: 'center', gap: 5 }}
                        onClick={() => handleOpenPdf(r.policy_no)}
                        title={`View renewal notice PDF for ${r.name}`}
                      >
                        <Eye size={13} /> View PDF
                      </button>
                    ) : (
                      <span style={{ color: 'var(--text-muted)' }}>—</span>
                    )}
                  </td>
                  <td className="nowrap"><span className={`badge ${wa.cls}`} title={wa.title}>{wa.text}</span></td>
                  <td className="nowrap" onClick={e => e.stopPropagation()}>
                    {r.renewed_by ? (
                      <span className="badge badge-green" title={`Auto-detected from report: renewed as ${r.renewed_by}`}>
                        Renewed (Auto)
                      </span>
                    ) : (
                      <div style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                        <button
                          type="button"
                          disabled={savingPno === r.policy_no}
                          onClick={() => markManualStatus(r, 'renewed')}
                          title={eff === 'renewed' ? 'Click again to clear' : 'Mark Green: Policy Renewed'}
                          style={{
                            display: 'inline-flex', alignItems: 'center', gap: 4,
                            padding: '0.24rem 0.55rem', borderRadius: 6, fontSize: '0.75rem', fontWeight: 600, cursor: 'pointer',
                            border: eff === 'renewed' ? '1px solid #14774f' : '1px solid rgba(35,165,89,0.35)',
                            background: eff === 'renewed' ? '#14774f' : 'rgba(35,165,89,0.1)',
                            color: eff === 'renewed' ? '#fff' : '#096a49',
                          }}
                        >
                          <Check size={12} /> Renewed
                        </button>
                        <button
                          type="button"
                          disabled={savingPno === r.policy_no}
                          onClick={() => markManualStatus(r, 'not_renewed')}
                          title={eff === 'not_renewed' ? 'Click again to clear' : 'Mark Red: Not Renewed / Not Interested'}
                          style={{
                            display: 'inline-flex', alignItems: 'center', gap: 4,
                            padding: '0.24rem 0.55rem', borderRadius: 6, fontSize: '0.75rem', fontWeight: 600, cursor: 'pointer',
                            border: eff === 'not_renewed' ? '1px solid #da373c' : '1px solid rgba(218,55,60,0.35)',
                            background: eff === 'not_renewed' ? '#da373c' : 'rgba(218,55,60,0.1)',
                            color: eff === 'not_renewed' ? '#fff' : '#ad3340',
                          }}
                        >
                          <XCircle size={12} /> Not Renewed
                        </button>
                      </div>
                    )}
                  </td>
                </tr>
              )
            })}
            {shown.length === 0 && (
              <tr>
                <td colSpan={13} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: '3rem 1rem' }}>
                  {rows.length
                    ? 'No matching policies for this search or status filter.'
                    : 'No renewals saved for this month yet — start a Renewal notices run from Dashboard.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {showModal && (
        <PortfolioModal
          selectedCount={selected.size}
          onConfirm={handleGenerate}
          onClose={() => setShowModal(false)}
        />
      )}
    </motion.div>
  )
}
