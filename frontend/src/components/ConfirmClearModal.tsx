import { useState } from 'react'
import { AlertTriangle, Download, X } from 'lucide-react'
import { downloadCsv } from '../utils/api'

interface ConfirmClearModalProps {
  total: number          // customers currently in renewals.csv
  unsent: number         // of those, scraped but not sent yet
  lastRun: string        // "Renewal" | "Reminder" | "Grace" | "Renewals"
  nextRun: string        // label of the button that was pressed
  onContinue: () => void // start the run
  onCancel: () => void
}

/**
 * Shown before a run that would clear renewals.csv while it still holds
 * customers, so the last run's CSV can be downloaded first.
 */
export default function ConfirmClearModal({ total, unsent, lastRun, nextRun, onContinue, onCancel }: ConfirmClearModalProps) {
  const [downloading, setDownloading] = useState(false)
  const [error, setError] = useState('')

  const downloadThenContinue = async () => {
    setDownloading(true)
    setError('')
    try {
      await downloadCsv()   // finishes before the run starts, so nothing is cleared first
      onContinue()
    } catch (e: any) {
      setError(e.message || 'Download failed — nothing was cleared.')
      setDownloading(false)
    }
  }

  const lastLabel = lastRun === 'Renewals' ? 'last' : `last ${lastRun}`

  return (
    <div className="clear-overlay" role="dialog" aria-label="Replace current list" style={{
      position: 'fixed', inset: 0, zIndex: 1000,
      background: 'rgba(0,0,0,0.75)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      padding: '1.5rem',
    }}>
      <div style={{
        background: '#ffffff', border: '1px solid #dfe6ec', borderRadius: '12px',
        width: '100%', maxWidth: '620px', overflow: 'hidden',
      }}>
        <div style={{
          padding: '1.25rem 1.5rem', borderBottom: '1px solid #dfe6ec', background: '#f4f7fa',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        }}>
          <h2 style={{ fontSize: '1.1rem', fontWeight: 700, color: '#152d3b', display: 'flex', alignItems: 'center', gap: '8px', margin: 0 }}>
            <AlertTriangle size={18} color="#995505" /> Download the CSV first?
          </h2>
          <button aria-label="Close" onClick={onCancel} disabled={downloading}
            style={{ background: 'none', border: 'none', color: '#54697b', cursor: 'pointer', padding: '4px' }}>
            <X size={20} />
          </button>
        </div>

        <div style={{ padding: '1.5rem', color: '#54697b', fontSize: '0.95rem', lineHeight: 1.6 }}>
          The renewals CSV still has <strong style={{ color: '#152d3b' }}>{total} customer{total !== 1 && 's'}</strong> from
          your {lastLabel} run{unsent > 0 && (
            <> — <strong style={{ color: '#995505' }}>{unsent} not sent yet</strong></>
          )}. Starting <strong style={{ color: '#152d3b' }}>{nextRun}</strong> will clear them.
          {error && (
            <div style={{ color: '#da373c', marginTop: '1rem', display: 'flex', alignItems: 'center', gap: '6px', fontSize: '0.9rem' }}>
              <AlertTriangle size={15} /> {error}
            </div>
          )}
        </div>

        <div style={{
          padding: '1rem 1.5rem', borderTop: '1px solid #dfe6ec', background: '#f4f7fa',
          display: 'flex', justifyContent: 'flex-end', gap: '0.75rem', flexWrap: 'wrap',
        }}>
          <button className="outline-btn" onClick={onCancel} disabled={downloading}>Cancel</button>
          <button className="outline-btn" onClick={onContinue} disabled={downloading}>Continue without downloading</button>
          <button className="premium-btn success" onClick={downloadThenContinue} disabled={downloading}
            style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <Download size={16} /> {downloading ? 'Downloading…' : 'Download & continue'}
          </button>
        </div>
      </div>
    </div>
  )
}
