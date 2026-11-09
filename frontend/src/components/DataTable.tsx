import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import { RefreshCw, FolderOpen, FileSpreadsheet, Printer } from 'lucide-react'
import { apiFetch, downloadCsv, downloadPrintBundle } from '../utils/api'
import { useBackend } from '../utils/backendState'

export default function DataTable() {
  const [rows, setRows] = useState<any[]>([])
  const csvVersion = useBackend().status?.csv.version

  const fetchCSV = async () => {
    try {
      const res = await apiFetch('/api/csv')
      const data = await res.json()
      setRows(data.rows)
    } catch (e) {}
  }

  // Live: re-read whenever renewals.csv changes (fills in during a scrape)
  useEffect(() => {
    fetchCSV()
  }, [csvVersion])

  const handleOpenDownloads = async () => {
    await apiFetch('/api/open-downloads', { method: 'POST' })
  }
  const handleExportCSV = async () => {
    try {
      await downloadCsv()
    } catch (e) {
      console.error('Export failed:', e)
    }
  }
  const handlePrintBundle = async () => {
    try {
      await downloadPrintBundle()
    } catch (e) {
      console.error('Print bundle failed:', e)
    }
  }

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.5rem' }}>
        <div style={{ color: 'var(--text-muted)' }}>
          {rows.length} customer{rows.length !== 1 && 's'} in renewals.csv
        </div>
        <div style={{ display: 'flex', gap: '1rem' }}>
          <button className="outline-btn" onClick={handleOpenDownloads} style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '0.4rem 0.8rem', fontSize: '0.85rem' }}>
            <FolderOpen size={16} /> Open PDFs
          </button>
          <button className="outline-btn" onClick={handlePrintBundle} style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '0.4rem 0.8rem', fontSize: '0.85rem' }}>
            <Printer size={16} /> Print Bundle
          </button>
          <button className="outline-btn" onClick={handleExportCSV} style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '0.4rem 0.8rem', fontSize: '0.85rem' }}>
            <FileSpreadsheet size={16} /> Open CSV
          </button>
          <button className="premium-btn" onClick={fetchCSV} style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '0.4rem 1rem', fontSize: '0.85rem' }}>
            <RefreshCw size={16} /> Refresh
          </button>
        </div>
      </div>

      <div className="glass-card" style={{ overflowX: 'auto', borderRadius: '12px', border: '1px solid var(--card-border)' }}>
        <table>
          <thead>
            <tr>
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
            {rows.map((row, i) => (
              <tr key={i}>
                <td>{row.name}</td>
                <td>{row.policy_no}</td>
                <td>{row.expiry_date}</td>
                <td>{row.mobile}</td>
                <td>{row.premium}</td>
                <td>
                  <span style={{ 
                    background: row.notice_sent?.toLowerCase() === 'yes' ? 'rgba(16, 185, 129, 0.1)' : 'rgba(255,255,255,0.05)', 
                    color: row.notice_sent?.toLowerCase() === 'yes' ? '#10b981' : 'var(--text-muted)',
                    padding: '4px 8px', borderRadius: '4px', fontSize: '0.8rem', fontWeight: 600, textTransform: 'uppercase'
                  }}>
                    {row.notice_sent || '—'}
                  </span>
                </td>
                <td>
                  <span style={{ 
                    background: row.reminder_sent?.toLowerCase() === 'yes' ? 'rgba(16, 185, 129, 0.1)' : 'rgba(255,255,255,0.05)', 
                    color: row.reminder_sent?.toLowerCase() === 'yes' ? '#10b981' : 'var(--text-muted)',
                    padding: '4px 8px', borderRadius: '4px', fontSize: '0.8rem', fontWeight: 600, textTransform: 'uppercase'
                  }}>
                    {row.reminder_sent || '—'}
                  </span>
                </td>
                <td style={{ fontSize: '0.85rem', color: 'var(--text-muted)' }}>{row.send_status || '—'}</td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={8} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: '3rem 1rem' }}>
                  No data found. Run Step 1 first.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </motion.div>
  )
}
