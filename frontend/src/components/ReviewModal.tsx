import { useState, useEffect } from 'react'
import { CheckSquare, Square, Send, X, Users, AlertTriangle } from 'lucide-react'

interface Customer {
  name: string
  policy_no: string
  mobile: string
  expiry_date: string
  premium: string
  product_type: string
  notice_sent: string
  send_whatsapp: string
}

interface ReviewModalProps {
  fromDate: string
  toDate: string
  mode: 'notice' | 'reminder'   // P1 FIX: pass actual mode, not hardcoded
  onClose: () => void
  onSendStarted: () => void
  initialCustomers?: Customer[]
}

export default function ReviewModal({ fromDate, toDate, mode, onClose, onSendStarted, initialCustomers }: ReviewModalProps) {
  const [customers, setCustomers] = useState<Customer[]>(initialCustomers || [])
  const [excluded, setExcluded] = useState<Set<string>>(new Set())
  const [loading, setLoading] = useState(!initialCustomers || initialCustomers.length === 0)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (initialCustomers !== undefined) {
      setCustomers(initialCustomers)
      setLoading(false)
      return
    }
    fetch('http://localhost:8000/api/csv')
      .then(r => r.json())
      .then(d => {
        setCustomers(d.rows || [])
        setLoading(false)
      })
      .catch(() => {
        setError('Failed to load customer data.')
        setLoading(false)
      })
  }, [initialCustomers])

  const toggleRow = (policyNo: string) => {
    setExcluded(prev => {
      const next = new Set(prev)
      if (next.has(policyNo)) next.delete(policyNo)
      else next.add(policyNo)
      return next
    })
  }

  const selectAll = () => setExcluded(new Set())
  const deselectAll = () => setExcluded(new Set(customers.map(c => c.policy_no)))

  const selectedCount = customers.length - excluded.size

  const handleConfirm = async () => {
    setConfirming(true)
    setError('')
    try {
      // Step 1: Update send_whatsapp flags in CSV
      const confirmRes = await fetch('http://localhost:8000/api/renewals/confirm-send', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ excluded: Array.from(excluded) })
      })
      const confirmData = await confirmRes.json()
      if (confirmData.error) throw new Error(confirmData.error)

      // Step 2: Start Phase 2 — use the actual mode, not hardcoded 'notice'
      const phase2Res = await fetch('http://localhost:8000/api/run-phase2', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: mode, from_date: fromDate, to_date: toDate })
      })
      const phase2Data = await phase2Res.json()
      if (phase2Data.status === 'error') throw new Error(phase2Data.message)

      onSendStarted()
    } catch (e: any) {
      setError(e.message || 'Something went wrong.')
      setConfirming(false)
    }
  }

  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 1000,
      background: 'rgba(0,0,0,0.75)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      padding: '1.5rem',
    }}>
      <div style={{
        background: '#1e1f22', border: '1px solid #3f4147', borderRadius: '12px',
        width: '100%', maxWidth: '900px', maxHeight: '90vh',
        display: 'flex', flexDirection: 'column', overflow: 'hidden',
      }}>

        {/* Header */}
        <div style={{
          padding: '1.5rem 2rem', borderBottom: '1px solid #3f4147',
          display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between',
          background: '#2b2d31',
        }}>
          <div>
            <h2 style={{ fontSize: '1.25rem', fontWeight: 700, color: '#f2f3f5', marginBottom: '4px' }}>
              {mode === 'reminder' ? '⏰' : '✅'} Review &amp; Confirm Before Sending
            </h2>
            <p style={{ color: '#b5bac1', fontSize: '0.9rem' }}>
              {mode === 'reminder'
                ? 'Reminder mode — text-only messages will be sent (no PDF attached).'
                : 'Scraping complete. Uncheck any customers you want to exclude, then confirm.'}
            </p>
          </div>
          <button
            onClick={onClose}
            style={{ background: 'none', border: 'none', color: '#b5bac1', cursor: 'pointer', padding: '4px' }}
          >
            <X size={22} />
          </button>
        </div>

        {/* Toolbar */}
        <div style={{
          padding: '0.75rem 2rem', borderBottom: '1px solid #3f4147',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          background: '#25272b',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '1.5rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#23a559', fontWeight: 600 }}>
              <Users size={16} />
              <span>{selectedCount} of {customers.length} selected</span>
            </div>
            {excluded.size > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#f59e0b', fontSize: '0.85rem' }}>
                <AlertTriangle size={14} />
                <span>{excluded.size} will be excluded</span>
              </div>
            )}
          </div>
          <div style={{ display: 'flex', gap: '0.75rem' }}>
            <button className="outline-btn" style={{ fontSize: '0.82rem', padding: '0.35rem 0.9rem' }} onClick={selectAll}>
              <CheckSquare size={14} /> Select All
            </button>
            <button className="outline-btn" style={{ fontSize: '0.82rem', padding: '0.35rem 0.9rem' }} onClick={deselectAll}>
              <Square size={14} /> Deselect All
            </button>
          </div>
        </div>

        {/* Table */}
        <div style={{ flex: 1, overflowY: 'auto' }}>
          {loading ? (
            <div style={{ padding: '3rem', textAlign: 'center', color: '#b5bac1' }}>Loading customers…</div>
          ) : customers.length === 0 ? (
            <div style={{ padding: '3rem', textAlign: 'center', color: '#b5bac1' }}>No customers found.</div>
          ) : (
            <table style={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead>
                <tr style={{ background: '#2b2d31', position: 'sticky', top: 0, zIndex: 1 }}>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147', width: '48px' }}>☑</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147' }}>Name</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147' }}>Policy No</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147' }}>Mobile</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147' }}>Expiry</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147' }}>Premium</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147' }}>Product</th>
                </tr>
              </thead>
              <tbody>
                {customers.map((c, i) => {
                  const isExcluded = excluded.has(c.policy_no)
                  return (
                    <tr
                      key={c.policy_no || i}
                      onClick={() => toggleRow(c.policy_no)}
                      style={{
                        cursor: 'pointer',
                        background: isExcluded ? '#2a1a1a' : (i % 2 === 0 ? '#1e1f22' : '#232428'),
                        opacity: isExcluded ? 0.55 : 1,
                        transition: 'background 0.15s, opacity 0.15s',
                      }}
                    >
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035' }}>
                        {isExcluded
                          ? <Square size={18} color="#6b7280" />
                          : <CheckSquare size={18} color="#23a559" />}
                      </td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#f2f3f5', fontWeight: 500 }}>{c.name}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', fontFamily: 'monospace', fontSize: '0.85rem' }}>{c.policy_no}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1' }}>{c.mobile}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1' }}>{c.expiry_date}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#f59e0b', fontWeight: 600 }}>{c.premium}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', fontSize: '0.85rem' }}>{c.product_type}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>

        {/* Footer */}
        <div style={{
          padding: '1.25rem 2rem', borderTop: '1px solid #3f4147',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          background: '#2b2d31',
        }}>
          <div>
            {error && (
              <div style={{ color: '#da373c', fontSize: '0.9rem', display: 'flex', alignItems: 'center', gap: '6px' }}>
                <AlertTriangle size={16} /> {error}
              </div>
            )}
          </div>
          <div style={{ display: 'flex', gap: '1rem' }}>
            <button className="outline-btn" onClick={onClose} disabled={confirming}>
              Cancel — send later
            </button>
            <button
              className="premium-btn success"
              onClick={handleConfirm}
              disabled={confirming || selectedCount === 0}
              style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: '240px', justifyContent: 'center' }}
            >
              {confirming ? (
                <>Starting WhatsApp Sending…</>
              ) : (
                <><Send size={16} /> Confirm &amp; Send {mode === 'reminder' ? 'Reminders' : 'Notices'} ({selectedCount})</>
              )}
            </button>
          </div>
        </div>

      </div>
    </div>
  )
}
