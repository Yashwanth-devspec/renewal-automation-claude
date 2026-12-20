import { useState, useEffect } from 'react'
import { CheckSquare, Square, Send, X, Users, AlertTriangle } from 'lucide-react'
import { useBackend } from '../utils/backendState'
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
  const { status, connected } = useBackend()
  const [revision, setRevision] = useState('')
  const [customers, setCustomers] = useState<Customer[]>([])
  const [mode, setMode] = useState<Mode>('notice')
  const [scrapedAt, setScrapedAt] = useState('')
  const [excluded, setExcluded] = useState<Set<string>>(new Set())
  const [loading, setLoading] = useState(true)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    apiFetch('/api/renewals/pending')
      .then(r => {
        if (!r.ok) throw new Error()
        return r.json()
      })
      .then(d => {
        const list: Customer[] = d.customers || []
        setRevision(d.revision || '')
        if (!d.revision) setError('Restart the updated backend and reopen review before sending.')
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

  const toggleRow = (policyNo: string) => {
    if (confirming) return
    setExcluded(prev => {
      const next = new Set(prev)
      if (next.has(policyNo)) next.delete(policyNo)
      else next.add(policyNo)
      return next
    })
  }

  const selectAll = () => setExcluded(new Set())
  const deselectAll = () => setExcluded(new Set(customers.map(c => c.policy_no)))

  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const visible = customers.filter(c => [c.name, c.policy_no, c.mobile].some(v => String(v ?? '').toLowerCase().includes(needle)))
  const selectedCount = customers.filter(c => !excluded.has(c.policy_no)).length
  const blocked = !status || !!needle || confirming || !revision || !connected || status?.running || status?.checking || !selectedCount

  const handleConfirm = async () => {
    if (blocked) return
    setConfirming(true)
    setError('')
    try {
      // Step 1: Update send_whatsapp flags in CSV
      const confirmRes = await apiFetch('/api/renewals/confirm-send', {
        method: 'PATCH',
        body: JSON.stringify({ revision, excluded: Array.from(excluded) })
      })
      const confirmData = await confirmRes.json()
      // Never start sending if the ticks couldn't be saved — unticked customers would get messages
      if (!confirmRes.ok || confirmData.error || !confirmData.revision || confirmData.confirmed !== selectedCount) {
        throw new Error(confirmData.error || 'Could not save your selection — nothing was sent.')
      }

      // Step 2: Start Phase 2 — use the actual mode, not hardcoded 'notice'
      const phase2Res = await apiFetch('/api/run-phase2', {
        method: 'POST',
        body: JSON.stringify({ revision: confirmData.revision, mode, from_date: fromDate, to_date: toDate })
      })
      const phase2Data = await phase2Res.json()
      if (!phase2Res.ok || phase2Data.status !== 'started') throw new Error(phase2Data.message || 'Could not start sending.')

      onSendStarted()
    } catch (e: any) {
      setError(e.message || 'Something went wrong.')
      setConfirming(false)
    }
  }

  return (
    <div className="review-overlay" role="dialog" aria-label="Review recipients" style={{
      position: 'fixed', inset: 0, zIndex: 1000,
      background: 'rgba(0,0,0,0.75)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      padding: '1.5rem',
    }}>
      <div style={{
        background: '#ffffff', border: '1px solid #dfe6ec', borderRadius: '12px',
        width: '100%', maxWidth: '900px', maxHeight: '90vh',
        display: 'flex', flexDirection: 'column', overflow: 'hidden',
      }}>

        {/* Header */}
        <div style={{
          padding: '1.5rem 2rem', borderBottom: '1px solid #dfe6ec',
          display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between',
          background: '#f4f7fa',
        }}>
          <div>
            <h2 style={{ fontSize: '1.25rem', fontWeight: 700, color: '#152d3b', marginBottom: '4px' }}>
              {mode === 'reminder' ? '⏰' : '✅'} Review &amp; Confirm Before Sending
            </h2>
            <p style={{ color: '#54697b', fontSize: '0.9rem' }}>
              {mode === 'reminder'
                ? 'Reminders — text-only messages (no PDF).'
                : 'Renewal notices — message + PDF.'}{' '}
              Untick anyone you want to leave out, then confirm.
            </p>
            {scrapedAt && (() => {
              const { label, daysAgo } = describeScrapedAt(scrapedAt)
              return (
                <p style={{ color: daysAgo >= 2 ? '#995505' : '#6b7280', fontSize: '0.82rem', marginTop: '4px' }}>
                  Scraped {label}
                  {daysAgo >= 2 && ` — ${daysAgo} days ago. Customers who paid since may still be on this list; re-scrape for a fresh one.`}
                </p>
              )
            })()}
          </div>
          <button
            onClick={onClose} disabled={confirming} aria-label="Close review"
            style={{ background: 'none', border: 'none', color: '#54697b', cursor: 'pointer', padding: '4px' }}
          >
            <X size={22} />
          </button>
        </div>

        {/* Toolbar */}
        <div style={{ flexWrap: 'wrap', gap: 8,
          padding: '0.75rem 2rem', borderBottom: '1px solid #dfe6ec',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          background: '#f4f7fa',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '1.5rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#14774f', fontWeight: 600 }}>
              <Users size={16} />
              <span>{selectedCount} of {customers.length} selected</span>
            </div>
            {excluded.size > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#995505', fontSize: '0.85rem' }}>
                <AlertTriangle size={14} />
                <span>{excluded.size} will be excluded</span>
              </div>
            )}
          </div>
          <input className="input-field review-search" type="search" aria-label="Find WhatsApp recipient"
            placeholder="Name, policy or mobile" disabled={confirming} value={query} onChange={e => setQuery(e.target.value)} />
          {needle ? <button className="outline-btn btn-sm" onClick={() => setQuery('')}>Show all ({customers.length})</button> :
          <div style={{ display: 'flex', gap: '0.75rem' }}>
            <button className="outline-btn" style={{ fontSize: '0.82rem', padding: '0.35rem 0.9rem' }} disabled={confirming} onClick={selectAll}>
              <CheckSquare size={14} /> Select All
            </button>
            <button className="outline-btn" style={{ fontSize: '0.82rem', padding: '0.35rem 0.9rem' }} disabled={confirming} onClick={deselectAll}>
              <Square size={14} /> Deselect All
            </button>
          </div>}
        </div>

        {/* Table */}
        <div style={{ flex: 1, overflowY: 'auto' }}>
          {loading ? (
            <div style={{ padding: '3rem', textAlign: 'center', color: '#54697b' }}>Loading customers…</div>
          ) : customers.length === 0 ? (
            <div style={{ padding: '3rem', textAlign: 'center', color: '#54697b' }}>No customers found.</div>
          ) : !visible.length ? <p style={{padding: 20}}>No matching recipients.</p> : (
            <table style={{ width: '100%', borderCollapse: 'collapse' }}>
              <thead>
                <tr style={{ background: '#f4f7fa', position: 'sticky', top: 0, zIndex: 1 }}>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #dfe6ec', width: '48px' }}>☑</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #dfe6ec' }}>Customer / policy</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #dfe6ec' }}>Mobile</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #dfe6ec' }}>Expiry</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #dfe6ec' }}>Premium</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #dfe6ec' }}>Note</th>
                  <th style={{ padding: '0.8rem 1rem', textAlign: 'left', color: '#54697b', fontWeight: 600, fontSize: '0.82rem', borderBottom: '1px solid #dfe6ec' }}>Product</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((c, i) => {
                  const isExcluded = excluded.has(c.policy_no)
                  return (
                    <tr
                      key={c.policy_no || i}
                      onClick={() => toggleRow(c.policy_no)}
                      style={{
                        cursor: 'pointer',
                        background: isExcluded ? '#fff2f2' : (i % 2 === 0 ? '#ffffff' : '#f7f9fc'),
                        opacity: isExcluded ? 0.85 : 1,
                        transition: 'background 0.15s, opacity 0.15s',
                      }}
                    >
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #f7f9fc' }}>
                        <input type="checkbox" aria-label={`Include ${c.name}`} checked={!isExcluded}
                          disabled={confirming} onClick={e => e.stopPropagation()} onChange={() => toggleRow(c.policy_no)} />
                      </td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#152d3b', fontWeight: 500 }}>{c.name}<div className="row-sub">{c.policy_no}</div></td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#54697b' }}>{c.mobile}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#54697b' }}>{c.expiry_date}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#995505', fontWeight: 600 }}>{c.premium}</td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #f7f9fc', fontSize: '0.82rem' }}>
                        {c.note ? (
                          <span style={{
                            color: !isExcluded && c.note.toLowerCase().includes('already sent') ? '#14774f' : '#995505',
                            fontWeight: !isExcluded && c.note.toLowerCase().includes('already sent') ? 600 : 400
                          }}>
                            {c.note} {!isExcluded && c.note.toLowerCase().includes('already sent') && '— will resend'}
                          </span>
                        ) : ''}
                      </td>
                      <td style={{ padding: '0.75rem 1rem', borderBottom: '1px solid #f7f9fc', color: '#54697b', fontSize: '0.85rem' }}>{c.product_type}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>

        {/* Footer */}
        <div style={{
          padding: '1.25rem 2rem', borderTop: '1px solid #dfe6ec',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          background: '#f4f7fa',
        }}>
          <div>
            {status && <strong className={status.safe_test_mode ? 'mode-test' : 'mode-live'}>
              {status.safe_test_mode ? 'Test · WhatsApp to your test number only' : 'Live · WhatsApp to selected customers'}
            </strong>}
            {needle && <div role="status">Show all recipients before sending.</div>}
            {!connected && <div role="alert">Reconnect before sending.</div>}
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
              disabled={blocked}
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
