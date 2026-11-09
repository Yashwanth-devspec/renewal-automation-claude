import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import { FileDown, FileSpreadsheet, Search, Printer } from 'lucide-react'
import { apiFetch, downloadCsv, downloadPdfs, downloadPrintBundle } from '../utils/api'
import { useBackend } from '../utils/backendState'
import { describeScrapedAt } from '../utils/format'

type Row = Record<string, string>

/** One clear WhatsApp status per customer, from what phase 2 wrote in the CSV. */
function sendState(r: Row): { text: string, cls: string, title?: string } {
  const st = (r.send_status || '').trim()
  if (st === 'Sent') return { text: `Sent${r.sent_at ? ' · ' + r.sent_at.split(' ')[1] : ''}`, cls: 'badge-green', title: r.sent_at }
  if (st.startsWith('Failed')) return { text: 'Failed', cls: 'badge-red', title: st }
  if (st) return { text: st.split(':')[0].replace(' in review', ''), cls: 'badge-amber', title: st }   // Not on WhatsApp, No mobile, PDF missing, Excluded…
  if ((r.notice_sent || r.reminder_sent || '').toLowerCase() === 'no') return { text: 'Waiting', cls: 'badge-grey' }
  return { text: '—', cls: '' }
}

export default function DataTable() {
  const [rows, setRows] = useState<Row[]>([])
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const status = useBackend().status
  const csv = status?.csv

  // Live: re-read whenever renewals.csv changes (fills in during a scrape)
  useEffect(() => {
    apiFetch('/api/csv').then(r => r.json()).then(d => setRows(d.rows || [])).catch(() => {})
  }, [csv?.version])

  // Files live on the server — these download them to this computer's Downloads folder
  const download = (fn: () => Promise<void>) => async () => {
    setError('')
    try { await fn() } catch (e: any) { setError(e.message || 'Download failed') }
  }

  const q = query.trim().toLowerCase()
  const shown = q ? rows.filter(r => [r.name, r.policy_no, r.mobile].some(v => (v || '').toLowerCase().includes(q))) : rows
  const grace = rows.some(r => r.grace_expiry)
  const hasDob = rows.some(r => r.dob)

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap', marginBottom: '1.25rem' }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: '1.05rem' }}>
            {rows.length} customer{rows.length !== 1 && 's'}
            {csv?.run_label && rows.length > 0 && <span className="badge badge-grey" style={{ marginLeft: 10 }}>{csv.run_label} list</span>}
          </div>
          {csv?.scraped_at && rows.length > 0 && (
            <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem', marginTop: 3 }}>
              Scraped {describeScrapedAt(csv.scraped_at).label} · {csv.sent} sent · {csv.pending} waiting · updates live
            </div>
          )}
        </div>
        <div style={{ display: 'flex', gap: '0.6rem', alignItems: 'center', flex: '1 1 520px', justifyContent: 'flex-end' }}>
          <div className="search-box">
            <Search size={16} />
            <input className="input-field" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search name, policy or mobile" />
          </div>
          <button className="outline-btn btn-sm" onClick={download(downloadPdfs)} disabled={!rows.length}><FileDown size={16} /> PDFs (zip)</button>
          <button className="outline-btn btn-sm" onClick={download(downloadPrintBundle)} disabled={!rows.length}><Printer size={16} /> Print Bundle</button>
          <button className="outline-btn btn-sm" onClick={download(downloadCsv)} disabled={!rows.length}><FileSpreadsheet size={16} /> Download CSV</button>
        </div>
      </div>

      {error && (
        <div className="banner banner-warn" style={{ marginBottom: '1rem' }}>
          <div className="grow"><div className="title" style={{ color: '#fbbf24' }}>{error}</div></div>
          <button className="outline-btn btn-sm" onClick={() => setError('')}>OK</button>
        </div>
      )}

      <div className="glass-card" style={{ overflowX: 'auto', borderRadius: '12px' }}>
        <table className="compact-table">
          <thead>
            <tr>
              <th style={{ width: 48 }}>#</th>
              <th>Name</th>
              <th>Policy No.</th>
              <th>Expiry</th>
              {grace && <th>Grace until</th>}
              <th>Mobile</th>
              <th>Premium</th>
              <th>Product</th>
              {hasDob && <th>DOB</th>}
              <th>WhatsApp</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => {
              const s = sendState(r)
              return (
                <tr key={r.policy_no || i}>
                  <td style={{ color: '#6b7280' }}>{i + 1}</td>
                  <td className="nowrap" style={{ fontWeight: 500 }}>{r.name}</td>
                  <td className="nowrap" style={{ fontFamily: 'JetBrains Mono, Menlo, monospace', fontSize: '0.82rem', color: 'var(--text-muted)' }}>{r.policy_no}</td>
                  <td className="nowrap">{r.expiry_date}</td>
                  {grace && <td className="nowrap">{r.grace_expiry || '—'}</td>}
                  <td className="nowrap">{r.mobile || <span style={{ color: '#f59e0b' }}>missing</span>}</td>
                  <td className="nowrap">{r.premium ? `₹${r.premium}` : '—'}</td>
                  <td style={{ fontSize: '0.82rem', color: 'var(--text-muted)' }}>{r.product_type}</td>
                  {hasDob && <td className="nowrap">{r.dob || '—'}</td>}
                  <td className="nowrap">{s.cls ? <span className={`badge ${s.cls}`} title={s.title}>{s.text}</span> : '—'}</td>
                </tr>
              )
            })}
            {shown.length === 0 && (
              <tr>
                <td colSpan={10} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: '3rem 1rem' }}>
                  {rows.length ? `No customer matches “${query}”.` : 'No customers yet — start a run from the Dashboard.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </motion.div>
  )
}
