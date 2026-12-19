import { useState, useEffect } from 'react'
import { CheckCircle, XCircle, AlertCircle, Clock } from 'lucide-react'
import { apiFetch } from '../utils/api'
import { useBackend } from '../utils/backendState'

// One row of renewals.csv — send_status / sent_at are written by phase 2.
interface LogRow {
  name: string
  mobile: string
  policy_no: string
  pdf_path: string
  send_status: string
  sent_at: string
}

// "Sent" → SENT, "Failed: …" → FAILED, nothing yet → PENDING,
// anything else (Not on WhatsApp, No mobile, PDF missing, Excluded…) → SKIPPED
const statusKind = (s: string) =>
  !s ? 'PENDING' : s === 'Sent' ? 'SENT' : s.startsWith('Failed') ? 'FAILED' : 'SKIPPED'

export default function SendLog() {
  const csvVersion = useBackend().status?.csv.version
  const [rows, setRows] = useState<LogRow[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const fetchLog = async () => {
    setError('')
    try {
      const res = await apiFetch('/api/csv')
      const data = await res.json()
      setRows(data.rows || [])
    } catch (e: any) {
      setError(e.message || 'Failed to load log.')
    } finally {
      setLoading(false)
    }
  }

  // Re-read whenever renewals.csv changes (each send updates it)
  useEffect(() => { fetchLog() }, [csvVersion])

  const getStatusIcon = (status: string) => {
    switch (statusKind(status)) {
      case 'SENT':    return <CheckCircle size={15} color="#14774f" />
      case 'SKIPPED': return <AlertCircle size={15} color="#995505" />
      case 'FAILED':  return <XCircle size={15} color="#da373c" />
      default:        return <Clock size={15} color="#54697b" />
    }
  }

  const getStatusColor = (status: string) => {
    switch (statusKind(status)) {
      case 'SENT':    return '#14774f'
      case 'SKIPPED': return '#995505'
      case 'FAILED':  return '#da373c'
      default:        return '#54697b'
    }
  }

  const sentCount    = rows.filter(r => statusKind(r.send_status) === 'SENT').length
  const skippedCount = rows.filter(r => statusKind(r.send_status) === 'SKIPPED').length
  const failedCount  = rows.filter(r => statusKind(r.send_status) === 'FAILED').length

  return (
    <div>
      {/* Summary pills */}
      {rows.length > 0 && (
        <div style={{ display: 'flex', gap: '1rem', marginBottom: '1rem', flexWrap: 'wrap' }}>
          {[
            { label: 'Total', value: rows.length, color: '#152d3b', bg: '#f4f7fa' },
            { label: 'Sent', value: sentCount, color: '#14774f', bg: 'rgba(35,165,89,0.12)' },
            { label: 'Skipped', value: skippedCount, color: '#995505', bg: 'rgba(245,158,11,0.12)' },
            { label: 'Failed', value: failedCount, color: '#da373c', bg: 'rgba(218,55,60,0.12)' },
          ].map(s => (
            <div key={s.label} style={{
              background: s.bg, border: `1px solid ${s.color}33`,
              borderRadius: '8px', padding: '0.5rem 1rem',
              display: 'flex', alignItems: 'center', gap: '8px'
            }}>
              <span style={{ color: s.color, fontWeight: 700, fontSize: '1.1rem' }}>{s.value}</span>
              <span style={{ color: '#54697b', fontSize: '0.82rem' }}>{s.label}</span>
            </div>
          ))}
        </div>
      )}

      {/* Table */}
      {loading ? (
        <div style={{ padding: '2rem', textAlign: 'center', color: '#54697b' }}>Loading log…</div>
      ) : error ? (
        <div style={{ padding: '2rem', textAlign: 'center', color: '#da373c' }}>{error}</div>
      ) : rows.length === 0 ? (
        <div style={{ padding: '2rem', textAlign: 'center', color: '#6b7280', border: '1px solid #dfe6ec', borderRadius: '8px' }}>
          No customers in renewals.csv yet.
        </div>
      ) : (
        <div className="glass-card" style={{ overflowX: 'auto', borderRadius: '10px' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr style={{ background: '#f4f7fa' }}>
                {['Customer Name', 'Phone', 'Policy No', 'Document', 'Status', 'Time'].map(h => (
                  <th key={h} style={{ padding: '0.75rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.8rem', borderBottom: '1px solid #dfe6ec' }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, i) => (
                <tr key={i} style={{ background: i % 2 === 0 ? '#ffffff' : '#f7f9fc' }}>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#152d3b', fontWeight: 500 }}>
                    {row.name}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#54697b', fontFamily: 'monospace', fontSize: '0.83rem' }}>
                    {row.mobile}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#54697b', fontFamily: 'monospace', fontSize: '0.83rem' }}>
                    {row.policy_no}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#54697b', fontSize: '0.82rem', maxWidth: '160px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {row.pdf_path ? row.pdf_path.split('/').pop() : '—'}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #f7f9fc' }}>
                    <span style={{
                      display: 'inline-flex', alignItems: 'center', gap: '5px',
                      color: getStatusColor(row.send_status), fontWeight: 700, fontSize: '0.82rem'
                    }}>
                      {getStatusIcon(row.send_status)} {row.send_status || 'Not sent'}
                    </span>
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#6b7280', fontSize: '0.78rem', whiteSpace: 'nowrap' }}>
                    {row.sent_at || '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
