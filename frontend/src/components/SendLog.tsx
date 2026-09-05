import { useState, useEffect } from 'react'
import { FileText, RefreshCw, CheckCircle, XCircle, AlertCircle, Clock } from 'lucide-react'

interface LogRow {
  'Customer Name': string
  'Phone Number': string
  'Policy No': string
  'Renewal Document': string
  'Status': string
  'Reason': string
  'Timestamp': string
}

interface SendLogProps {
  onClose?: () => void
}

export default function SendLog({ onClose: _onClose }: SendLogProps) {
  const [rows, setRows] = useState<LogRow[]>([])
  const [filename, setFilename] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const fetchLog = async () => {
    setLoading(true)
    setError('')
    try {
      const res = await fetch('http://localhost:8000/api/latest-log')
      const data = await res.json()
      if (data.error) throw new Error(data.error)
      setRows(data.rows || [])
      setFilename(data.filename || null)
    } catch (e: any) {
      setError(e.message || 'Failed to load log.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { fetchLog() }, [])

  const getStatusIcon = (status: string) => {
    switch (status?.toUpperCase()) {
      case 'SENT':    return <CheckCircle size={15} color="#23a559" />
      case 'SKIPPED': return <AlertCircle size={15} color="#f59e0b" />
      case 'FAILED':  return <XCircle size={15} color="#da373c" />
      default:        return <Clock size={15} color="#b5bac1" />
    }
  }

  const getStatusColor = (status: string) => {
    switch (status?.toUpperCase()) {
      case 'SENT':    return '#23a559'
      case 'SKIPPED': return '#f59e0b'
      case 'FAILED':  return '#da373c'
      default:        return '#b5bac1'
    }
  }

  const sentCount    = rows.filter(r => r.Status?.toUpperCase() === 'SENT').length
  const skippedCount = rows.filter(r => r.Status?.toUpperCase() === 'SKIPPED').length
  const failedCount  = rows.filter(r => r.Status?.toUpperCase() === 'FAILED').length

  return (
    <div style={{ marginTop: '2rem' }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '1rem' }}>
        <div>
          <h3 style={{ color: '#b5bac1', fontSize: '0.85rem', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: '4px' }}>
            SEND LOG
          </h3>
          {filename && (
            <div style={{ color: '#6b7280', fontSize: '0.78rem', display: 'flex', alignItems: 'center', gap: '5px' }}>
              <FileText size={12} /> {filename}
            </div>
          )}
        </div>
        <button
          className="outline-btn"
          onClick={fetchLog}
          style={{ fontSize: '0.82rem', padding: '0.35rem 0.9rem', display: 'flex', alignItems: 'center', gap: '6px' }}
        >
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      {/* Summary pills */}
      {rows.length > 0 && (
        <div style={{ display: 'flex', gap: '1rem', marginBottom: '1rem', flexWrap: 'wrap' }}>
          {[
            { label: 'Total', value: rows.length, color: '#f2f3f5', bg: '#2b2d31' },
            { label: 'Sent', value: sentCount, color: '#23a559', bg: 'rgba(35,165,89,0.12)' },
            { label: 'Skipped', value: skippedCount, color: '#f59e0b', bg: 'rgba(245,158,11,0.12)' },
            { label: 'Failed', value: failedCount, color: '#da373c', bg: 'rgba(218,55,60,0.12)' },
          ].map(s => (
            <div key={s.label} style={{
              background: s.bg, border: `1px solid ${s.color}33`,
              borderRadius: '8px', padding: '0.5rem 1rem',
              display: 'flex', alignItems: 'center', gap: '8px'
            }}>
              <span style={{ color: s.color, fontWeight: 700, fontSize: '1.1rem' }}>{s.value}</span>
              <span style={{ color: '#b5bac1', fontSize: '0.82rem' }}>{s.label}</span>
            </div>
          ))}
        </div>
      )}

      {/* Table */}
      {loading ? (
        <div style={{ padding: '2rem', textAlign: 'center', color: '#b5bac1' }}>Loading log…</div>
      ) : error ? (
        <div style={{ padding: '2rem', textAlign: 'center', color: '#da373c' }}>{error}</div>
      ) : rows.length === 0 ? (
        <div style={{ padding: '2rem', textAlign: 'center', color: '#6b7280', border: '1px solid #3f4147', borderRadius: '8px' }}>
          No send log found yet. Run a WhatsApp send to generate one.
        </div>
      ) : (
        <div className="glass-card" style={{ overflowX: 'auto', borderRadius: '10px' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead>
              <tr style={{ background: '#2b2d31' }}>
                {['Customer Name', 'Phone', 'Policy No', 'Document', 'Status', 'Reason', 'Time'].map(h => (
                  <th key={h} style={{ padding: '0.75rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.8rem', borderBottom: '1px solid #3f4147' }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, i) => (
                <tr key={i} style={{ background: i % 2 === 0 ? '#1e1f22' : '#232428' }}>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #2e3035', color: '#f2f3f5', fontWeight: 500 }}>
                    {row['Customer Name']}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', fontFamily: 'monospace', fontSize: '0.83rem' }}>
                    {row['Phone Number']}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', fontFamily: 'monospace', fontSize: '0.83rem' }}>
                    {row['Policy No']}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', fontSize: '0.82rem', maxWidth: '160px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {row['Renewal Document']}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #2e3035' }}>
                    <span style={{
                      display: 'inline-flex', alignItems: 'center', gap: '5px',
                      color: getStatusColor(row.Status), fontWeight: 700, fontSize: '0.82rem'
                    }}>
                      {getStatusIcon(row.Status)} {row.Status}
                    </span>
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #2e3035', color: '#6b7280', fontSize: '0.82rem' }}>
                    {row.Reason || '—'}
                  </td>
                  <td style={{ padding: '0.7rem 1rem', borderBottom: '1px solid #2e3035', color: '#6b7280', fontSize: '0.78rem', whiteSpace: 'nowrap' }}>
                    {row.Timestamp}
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
