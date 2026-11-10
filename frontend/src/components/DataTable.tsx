import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import { RefreshCw, FolderOpen, FileSpreadsheet, Printer, Users, Search, X } from 'lucide-react'
import { apiFetch, downloadCsv, downloadPrintBundle, generatePortfolio } from '../utils/api'
import { useBackend } from '../utils/backendState'
import PortfolioModal from './PortfolioModal'

export default function DataTable() {
  const [rows, setRows] = useState<any[]>([])
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [showModal, setShowModal] = useState(false)
  const csvVersion = useBackend().status?.csv.version

  const fetchCSV = async () => {
    try {
      const res = await apiFetch('/api/csv')
      const data = await res.json()
      setRows(data.rows || [])
    } catch (e) {}
  }

  useEffect(() => {
    fetchCSV()
  }, [csvVersion])

  const handleOpenDownloads = async () => {
    await apiFetch('/api/open-downloads', { method: 'POST' })
  }
  const handleExportCSV = async () => {
    try { await downloadCsv() } catch (e) { console.error('Export failed:', e) }
  }
  const handlePrintBundle = async () => {
    try { await downloadPrintBundle() } catch (e) { console.error('Print bundle failed:', e) }
  }

  const toggleRow = (policyNo: string) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(policyNo)) next.delete(policyNo)
      else next.add(policyNo)
      return next
    })
  }

  const q = query.trim().toLowerCase()
  const shown = q ? rows.filter(r => [r.name, r.policy_no, r.mobile].some(v => (v || '').toLowerCase().includes(q))) : rows

  const toggleAll = () => {
    if (shown.every(r => selected.has(r.policy_no))) {
      setSelected(new Set())
    } else {
      setSelected(new Set(shown.map(r => r.policy_no)))
    }
  }

  const handleGenerate = async (title: string) => {
    await generatePortfolio(Array.from(selected), title)
  }

  const allSelected = shown.length > 0 && shown.every(r => selected.has(r.policy_no))
  const someSelected = shown.some(r => selected.has(r.policy_no))
  const indeterminate = someSelected && !allSelected

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      {/* Header bar */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap', marginBottom: '1.25rem' }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: '1.1rem', color: '#f2f3f5' }}>
            {rows.length} Customer{rows.length !== 1 ? 's' : ''} in Renewals List
          </div>
          <div style={{ color: 'var(--text-muted)', fontSize: '0.82rem', marginTop: 3 }}>
            Select multiple policies below to generate a unified VIP Family Health Portfolio.
          </div>
        </div>

        <div style={{ display: 'flex', gap: '0.6rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <div className="search-box">
            <Search size={15} />
            <input
              className="input-field"
              value={query}
              onChange={e => setQuery(e.target.value)}
              placeholder="Search name, policy or mobile"
              style={{ padding: '0.55rem 0.85rem 0.55rem 2.2rem', fontSize: '0.85rem' }}
            />
          </div>

          <button className="outline-btn btn-sm" onClick={handleOpenDownloads}>
            <FolderOpen size={15} /> PDFs folder
          </button>
          <button className="outline-btn btn-sm" onClick={handlePrintBundle} disabled={!rows.length}>
            <Printer size={15} /> Print Bundle
          </button>
          <button className="outline-btn btn-sm" onClick={handleExportCSV} disabled={!rows.length}>
            <FileSpreadsheet size={15} /> Download CSV
          </button>
          <button className="outline-btn btn-sm" onClick={fetchCSV}>
            <RefreshCw size={15} /> Refresh
          </button>
        </div>
      </div>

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
            background: 'linear-gradient(135deg, rgba(88, 101, 242, 0.18) 0%, rgba(88, 101, 242, 0.08) 100%)',
            border: '1px solid rgba(88, 101, 242, 0.45)',
            boxShadow: '0 4px 16px rgba(0, 0, 0, 0.25)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
            <span
              style={{
                background: '#5865f2',
                color: '#fff',
                padding: '3px 8px',
                borderRadius: '999px',
                fontSize: '0.8rem',
                fontWeight: 700,
              }}
            >
              {selected.size}
            </span>
            <span style={{ fontSize: '0.9rem', color: '#f2f3f5' }}>
              <strong>Policies selected</strong> for family/group portfolio
            </span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
            <button
              onClick={() => setSelected(new Set())}
              style={{
                background: 'transparent',
                border: 'none',
                color: 'var(--text-muted)',
                fontSize: '0.82rem',
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                gap: 4,
              }}
            >
              <X size={14} /> Clear selection
            </button>

            <button
              className="premium-btn"
              onClick={() => setShowModal(true)}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                padding: '0.55rem 1.15rem',
                fontSize: '0.88rem',
                fontWeight: 600,
              }}
            >
              <Users size={16} /> Generate VIP Family Portfolio
            </button>
          </div>
        </motion.div>
      )}

      {/* Table container */}
      <div className="glass-card" style={{ overflowX: 'auto', borderRadius: '10px', border: '1px solid var(--card-border)' }}>
        <table className="compact-table">
          <thead>
            <tr>
              <th style={{ width: '40px', textAlign: 'center' }}>
                <input
                  type="checkbox"
                  checked={allSelected}
                  ref={el => { if (el) el.indeterminate = indeterminate }}
                  onChange={toggleAll}
                  style={{ cursor: 'pointer', accentColor: '#5865f2', width: 16, height: 16 }}
                  title="Select all policies"
                />
              </th>
              <th>#</th>
              <th>Name</th>
              <th>Policy No.</th>
              <th>Expiry Date</th>
              <th>Mobile</th>
              <th>Premium</th>
              <th>Notice</th>
              <th>Reminder</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((row, i) => {
              const isSelected = selected.has(row.policy_no)
              return (
                <tr
                  key={row.policy_no || i}
                  onClick={() => toggleRow(row.policy_no)}
                  style={{
                    cursor: 'pointer',
                    background: isSelected ? 'rgba(88, 101, 242, 0.12)' : undefined,
                    transition: 'background 0.15s ease',
                  }}
                >
                  <td style={{ textAlign: 'center' }} onClick={e => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      checked={isSelected}
                      onChange={() => toggleRow(row.policy_no)}
                      style={{ cursor: 'pointer', accentColor: '#5865f2', width: 16, height: 16 }}
                    />
                  </td>
                  <td style={{ color: '#6b7280', fontSize: '0.8rem' }}>{i + 1}</td>
                  <td className="nowrap" style={{ fontWeight: 500, color: '#f2f3f5' }}>{row.name}</td>
                  <td className="nowrap" style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.82rem', color: '#c9cdfb' }}>
                    {row.policy_no}
                  </td>
                  <td className="nowrap">{row.expiry_date}</td>
                  <td className="nowrap" style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.82rem' }}>
                    {row.mobile}
                  </td>
                  <td className="nowrap" style={{ fontWeight: 600 }}>
                    {row.premium ? `₹${Number(String(row.premium).replace(/[^0-9.]/g, '')).toLocaleString('en-IN')}` : '—'}
                  </td>
                  <td>
                    <span className={`badge ${row.notice_sent?.toLowerCase() === 'yes' ? 'badge-green' : 'badge-grey'}`}>
                      {row.notice_sent || '—'}
                    </span>
                  </td>
                  <td>
                    <span className={`badge ${row.reminder_sent?.toLowerCase() === 'yes' ? 'badge-green' : 'badge-grey'}`}>
                      {row.reminder_sent || '—'}
                    </span>
                  </td>
                  <td className="nowrap" style={{ fontSize: '0.82rem', color: 'var(--text-muted)' }}>
                    {row.send_status || '—'}
                  </td>
                </tr>
              )
            })}
            {shown.length === 0 && (
              <tr>
                <td colSpan={10} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: '3rem 1rem' }}>
                  {query ? 'No policies match your search.' : 'No data in renewals.csv. Start a run on the Dashboard.'}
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
