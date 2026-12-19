import { useLiveRead } from '../utils/useLiveRead'
import { useState } from 'react'
import { motion } from 'framer-motion'
import { FileDown, FileSpreadsheet, Search, Printer, Users, X, Eye } from 'lucide-react'
import { downloadCsv, downloadPdfs, downloadPrintBundle, generatePortfolio, openRenewalPdf, setPolicyAddonToggle, type PortfolioFormat } from '../utils/api'
import { useBackend } from '../utils/backendState'
import { describeScrapedAt } from '../utils/format'
import PortfolioModal from './PortfolioModal'

interface Row {
  [key: string]: any
  has_pdf?: boolean
}

/** One clear WhatsApp status per customer, from what phase 2 wrote in the CSV. */
function sendState(r: Row): { text: string, cls: string, title?: string } {
  const st = (r.send_status || '').trim()
  if (st === 'Sent') return { text: `Sent${r.sent_at ? ' · ' + String(r.sent_at).split(' ')[1] : ''}`, cls: 'badge-green', title: r.sent_at }
  if (st.startsWith('Failed')) return { text: 'Failed', cls: 'badge-red', title: st }
  if (st) return { text: st.split(':')[0].replace(' in review', ''), cls: 'badge-amber', title: st }
  if ((r.notice_sent || r.reminder_sent || '').toLowerCase() === 'no') return { text: 'Waiting', cls: 'badge-grey' }
  return { text: '—', cls: '' }
}

export default function DataTable() {
  const [rows, setRows] = useState<Row[]>([])
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [savingPno, setSavingPno] = useState('')
  const [showModal, setShowModal] = useState(false)
  const { status, refresh } = useBackend()
  const csv = status?.csv
  const { failed } = useLiveRead(savingPno ? '' : '/api/csv', (d: { rows: Row[] }) => {
    const next = d.rows || []
    setRows(next)
    const ids = new Set(next.map(r => r.policy_no))
    setSelected(prev => new Set([...prev].filter(id => ids.has(id))))
  }, 0, csv?.version)

  const download = (fn: () => Promise<void>) => async () => {
    setError('')
    try { await fn() } catch (e: any) { setError(e.message || 'Download failed') }
  }

  const handleOpenPdf = async (policyNo: string) => {
    setError('')
    try { await openRenewalPdf(policyNo) } catch (e: any) { setError(e.message || 'Could not open renewal notice PDF') }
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

  const q = query.trim().toLowerCase()
  const shown = q ? rows.filter(r => [r.name, r.policy_no, r.mobile].some(v => String(v || '').toLowerCase().includes(q))) : rows
  const grace = rows.some(r => r.grace_expiry)
  const hasDob = rows.some(r => r.dob)

  const toggleRow = (policyNo: string) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(policyNo)) next.delete(policyNo)
      else next.add(policyNo)
      return next
    })
  }

  const toggleAll = () => {
    if (shown.every(r => selected.has(r.policy_no))) {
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

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap', marginBottom: '1.25rem' }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: '1.05rem' }}>
            {rows.length} {rows.length === 1 ? 'policy' : 'policies'}
            {csv?.run_label && rows.length > 0 && <span className="badge badge-grey" style={{ marginLeft: 10 }}>{csv.run_label} list</span>}
          </div>
          {csv?.scraped_at && rows.length > 0 && (
            <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem', marginTop: 3 }}>
              Scraped {describeScrapedAt(csv.scraped_at).label} · {csv.sent} sent · {csv.pending} waiting · updates live
            </div>
          )}
        </div>
        <div style={{ display: 'flex', gap: '0.6rem', alignItems: 'center', flex: '1 1 520px', justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <div className="search-box">
            <Search size={16} />
            <input className="input-field" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search name, policy or mobile" />
          </div>
          <button className="outline-btn btn-sm" onClick={download(() => downloadPdfs())} disabled={!rows.length}><FileDown size={16} /> PDFs (zip)</button>
          <button className="outline-btn btn-sm" onClick={download(() => downloadPrintBundle())} disabled={!rows.length}><Printer size={16} /> Print Bundle</button>
          <button className="outline-btn btn-sm" onClick={download(() => downloadCsv())} disabled={!rows.length}><FileSpreadsheet size={16} /> Download CSV</button>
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
              <th style={{ width: 48 }}>#</th>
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
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => {
              const s = sendState(r)
              const isSelected = selected.has(r.policy_no)
              return (
                <tr
                  key={r.policy_no || i}
                  onClick={() => toggleRow(r.policy_no)}
                  style={{
                    cursor: 'pointer',
                    background: isSelected ? 'rgba(0, 123, 112, 0.12)' : undefined,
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
                  <td className="nowrap">{s.cls ? <span className={`badge ${s.cls}`} title={s.title}>{s.text}</span> : '—'}</td>
                </tr>
              )
            })}
            {shown.length === 0 && (
              <tr>
                <td colSpan={12} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: '3rem 1rem' }}>
                  {rows.length ? `No customer matches “${query}”.` : 'No customers yet — start a run from the Dashboard.'}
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
