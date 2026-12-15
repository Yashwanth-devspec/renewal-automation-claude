import { useState } from 'react'
import { X, FileText } from 'lucide-react'
import type { PortfolioFormat } from '../utils/api'

interface PortfolioModalProps {
  selectedCount: number
  onConfirm: (title: string, format: PortfolioFormat) => Promise<void>
  onClose: () => void
  mode?: 'due' | 'renewed'
}

export default function PortfolioModal({ selectedCount, onConfirm, onClose, mode = 'due' }: PortfolioModalProps) {
  const [title, setTitle] = useState('')
  const [format, setFormat] = useState<PortfolioFormat>('pdf')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const handleGenerate = async () => {
    if (!title.trim()) return
    setLoading(true)
    setError('')
    try {
      await onConfirm(title.trim(), format)
      onClose()
    } catch (e: any) {
      setError(e.message || 'Failed to generate portfolio')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div
      style={{
        position: 'fixed', inset: 0, zIndex: 1000,
        background: 'rgba(0,0,0,0.6)', backdropFilter: 'blur(4px)',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        padding: '1rem',
      }}
      onClick={(e) => { if (e.target === e.currentTarget) onClose() }}
    >
      <div
        className="glass-card"
        style={{
          background: 'var(--card-bg)',
          border: '1px solid var(--card-border)',
          borderRadius: '16px',
          padding: '2rem',
          maxWidth: '480px',
          width: '100%',
          boxShadow: '0 25px 50px -12px rgba(0,0,0,0.5)',
        }}
      >
        {/* Header */}
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: '1.5rem' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
            <div style={{
              width: '40px', height: '40px', borderRadius: '10px',
              background: 'rgba(99,102,241,0.15)', border: '1px solid rgba(99,102,241,0.3)',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              color: '#818cf8',
            }}>
              <FileText size={20} />
            </div>
            <div>
              <div style={{ fontWeight: 700, fontSize: '1rem', color: 'var(--text-primary)' }}>
                {mode === 'renewed' ? 'Create Renewed VIP Portfolio ✓' : 'Create Client Portfolio'}
              </div>
              <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginTop: '2px' }}>
                {selectedCount} {selectedCount === 1 ? 'policy' : 'policies'} selected{mode === 'renewed' ? ' · Active benefits & bonus highlighted' : ''}
              </div>
            </div>
          </div>
          <button
            onClick={onClose}
            style={{ color: 'var(--text-muted)', background: 'none', border: 'none', cursor: 'pointer', padding: '4px' }}
          >
            <X size={18} />
          </button>
        </div>

        {/* Description */}
        <p style={{ fontSize: '0.83rem', color: 'var(--text-muted)', marginBottom: '1.1rem', lineHeight: 1.55 }}>
          Choose a format for your client: a <strong>Single-Scroll PDF</strong> for executive readability on WhatsApp, or an <strong>Excel Breakdown</strong> when families or companies want a filterable table with totals.
        </p>

        {/* Format Picker */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: '0.5rem', marginBottom: '1.25rem' }}>
          {([
            ['pdf', 'VIP Portfolio PDF (.pdf) — Single continuous scroll', 'Zero page breaks · clickable WhatsApp & Call links · native preview'],
            ['xlsx', 'Family / Group Excel Breakdown (.xlsx)', 'Formatted sheet + Member Summary tab with live =SUM totals'],
            ['html', 'Interactive Web Statement (.html)', 'Interactive tabs in browser or Chrome print'],
          ] as const).map(([key, heading, sub]) => (
            <button
              key={key}
              type="button"
              onClick={() => setFormat(key)}
              style={{
                textAlign: 'left',
                padding: '0.6rem 0.85rem',
                borderRadius: '10px',
                cursor: 'pointer',
                border: format === key ? '1.5px solid #6366f1' : '1px solid var(--card-border)',
                background: format === key ? 'rgba(99,102,241,0.14)' : 'rgba(255,255,255,0.03)',
                color: 'var(--text-primary)',
              }}
            >
              <div style={{ fontSize: '0.82rem', fontWeight: 700 }}>{heading}</div>
              <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', marginTop: 2 }}>{sub}</div>
            </button>
          ))}
        </div>

        {/* Title Input */}
        <div style={{ marginBottom: '1.5rem' }}>
          <label style={{ display: 'block', fontSize: '0.8rem', fontWeight: 600, color: 'var(--text-primary)', marginBottom: '0.5rem' }}>
            Statement Title
          </label>
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && title.trim()) handleGenerate() }}
            placeholder="e.g. P. Venkata Rao & Family, Krishna Industries..."
            autoFocus
            style={{
              width: '100%',
              padding: '0.65rem 0.9rem',
              borderRadius: '8px',
              border: '1px solid var(--card-border)',
              background: 'rgba(255,255,255,0.05)',
              color: 'var(--text-primary)',
              fontSize: '0.9rem',
              outline: 'none',
              boxSizing: 'border-box',
            }}
            onFocus={(e) => { e.target.style.borderColor = '#6366f1' }}
            onBlur={(e) => { e.target.style.borderColor = 'var(--card-border)' }}
          />
          <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)', marginTop: '0.4rem' }}>
            This name will appear at the top of the statement shown to your client.
          </div>
        </div>

        {/* Error */}
        {error && (
          <div style={{ padding: '0.5rem 0.75rem', borderRadius: '8px', background: 'rgba(239,68,68,0.1)', border: '1px solid rgba(239,68,68,0.3)', color: '#f87171', fontSize: '0.8rem', marginBottom: '1rem' }}>
            {error}
          </div>
        )}

        {/* Actions */}
        <div style={{ display: 'flex', gap: '0.75rem', justifyContent: 'flex-end' }}>
          <button
            onClick={onClose}
            className="outline-btn"
            style={{ padding: '0.55rem 1.1rem', fontSize: '0.85rem' }}
          >
            Cancel
          </button>
          <button
            onClick={handleGenerate}
            disabled={!title.trim() || loading}
            className="premium-btn"
            style={{
              padding: '0.55rem 1.4rem', fontSize: '0.85rem',
              opacity: (!title.trim() || loading) ? 0.5 : 1,
              cursor: (!title.trim() || loading) ? 'not-allowed' : 'pointer',
              display: 'flex', alignItems: 'center', gap: '8px',
            }}
          >
            {loading ? 'Generating...' : 'Generate Statement'}
          </button>
        </div>
      </div>
    </div>
  )
}
