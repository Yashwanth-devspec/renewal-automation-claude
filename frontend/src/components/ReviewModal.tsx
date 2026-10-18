import { useState, useEffect } from 'react'
import { CheckSquare, Square, Send, X, Users, AlertTriangle } from 'lucide-react'
import { apiFetch } from '../utils/api'
import { describeScrapedAt } from '../utils/format'

interface Customer {
  name: string
  policy_no: string
  mobile: string
  expiry_date: string
  premium: string
  product_type: string
  note: string          // why it starts unticked / what happened last time
  preselected: boolean  // ticked by default?
}

type Mode = 'notice' | 'reminder'

interface ReviewModalProps {
  fromDate: string
  toDate: string
  onClose: () => void
  onSendStarted: () => void
}

/**
 * Review screen for unsent customers — opened right after a scrape and again
 * later from "Send Pending …". Both read /api/renewals/pending, which also
 * says whether this is a renewal-notice or reminder run.
 */
export default function ReviewModal({ fromDate, toDate, onClose, onSendStarted }: ReviewModalProps) {
  const [customers, setCustomers] = useState<Customer[]>([])
  const [mode, setMode] = useState<Mode>('notice')
  const [scrapedAt, setScrapedAt] = useState('')
  const [excluded, setExcluded] = useState<Set<string>>(new Set())
  const [loading, setLoading] = useState(true)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    apiFetch('/api/renewals/pending')
      .then(r => r.json())
      .then(d => {
        const list: Customer[] = d.customers || []
        setCustomers(list)
        setMode(d.mode === 'reminder' ? 'reminder' : 'notice')
        setScrapedAt(d.scraped_at || '')
        // Start with can't-send / excluded-earlier / not-on-WhatsApp rows unticked
        setExcluded(new Set(list.filter(c => !c.preselected).map(c => c.policy_no)))
        setLoading(false)
      })
      .catch(() => {
        setError('Failed to load customer data.')
        setLoading(false)
      })
  }, [])

  // Ticked policies on the same number go out together, as one message
  const numberKey = (m: string) => m.replace(/\D/g, '').slice(-10)
  const together = new Map<string, number>()
  customers.forEach(c => {
    const k = numberKey(c.mobile)
    if (k.length === 10 && !excluded.has(c.policy_no)) together.set(k, (together.get(k) || 0) + 1)
  })
  const groupedPolicies = [...together.values()].filter(n => n > 1).reduce((a, n) => a + n, 0)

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
      const confirmRes = await apiFetch('/api/renewals/confirm-send', {
        method: 'PATCH',
        body: JSON.stringify({ excluded: Array.from(excluded) })
      })
      const confirmData = await confirmRes.json()
      // Never start sending if the ticks couldn't be saved — unticked customers would get messages
      if (!confirmRes.ok || confirmData.error) {
        throw new Error(confirmData.error || 'Could not save your selection — nothing was sent.')
      }

      // Step 2: Start Phase 2 — use the actual mode, not hardcoded 'notice'
      const phase2Res = await apiFetch('/api/run-phase2', {
        method: 'POST',
        body: JSON.stringify({ mode: mode, from_date: fromDate, to_date: toDate })
      })
      const phase2Data = await phase2Res.json()
      if (!phase2Res.ok || phase2Data.status === 'error') throw new Error(phase2Data.message || 'Could not start sending.')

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
              Review &amp; Confirm Before Sending
            </h2>
            <p style={{ color: '#b5bac1', fontSize: '0.9rem' }}>
              {mode === 'reminder'
                ? 'Reminders — text-only messages (no PDF).'
                : 'Renewal notices — message + PDF.'}{' '}
              Untick anyone you want to leave out, then confirm.
            </p>
            {scrapedAt && (() => {
              const { label, daysAgo } = describeScrapedAt(scrapedAt)
              return (
                <p style={{ color: daysAgo >= 2 ? '#f59e0b' : '#6b7280', fontSize: '0.82rem', marginTop: '4px' }}>
                  Scraped {label}
                  {daysAgo >= 2 && ` — ${daysAgo} days ago. Customers who paid since may still be on this list; re-scrape for a fresh one.`}
                </p>
              )
            })()}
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
            {groupedPolicies > 0 && (
              <div style={{ color: '#a5b0ff', fontSize: '0.85rem' }}>
                📦 {groupedPolicies} policies share a number — each number gets one message with all its PDFs
              </div>
            )}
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
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#b5bac1', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #3f4147' }}>Note</th>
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
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', fontFamily: 'monospace', fontSize: '0.85rem', whiteSpace: 'nowrap' }}>{c.policy_no}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', whiteSpace: 'nowrap' }}>
                        {c.mobile}
                        {!isExcluded && (together.get(numberKey(c.mobile)) || 0) > 1 && (
                          <div style={{ color: '#a5b0ff', fontSize: '0.75rem' }}>📦 together ({together.get(numberKey(c.mobile))})</div>
                        )}
                      </td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', whiteSpace: 'nowrap' }}>{c.expiry_date}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#f59e0b', fontWeight: 600, whiteSpace: 'nowrap' }}>₹{c.premium}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#b5bac1', fontSize: '0.85rem' }}>{c.product_type}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #2e3035', color: '#f59e0b', fontSize: '0.82rem' }}>{c.note || ''}</td>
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
