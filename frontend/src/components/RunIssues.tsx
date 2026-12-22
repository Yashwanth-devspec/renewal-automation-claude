import { useState } from 'react'
import { AlertTriangle, Copy, RefreshCw } from 'lucide-react'
import { apiFetch } from '../utils/api'
import { useBackend, type RunIssue } from '../utils/backendState'

export default function RunIssues({ mode, onRetry }: { mode?: string, onRetry?: (issue: RunIssue) => void }) {
  const { status, connected, refresh } = useBackend()
  const [busy, setBusy] = useState('')
  const [feedback, setFeedback] = useState<{ id: string, text: string } | null>(null)
  const [copyFallback, setCopyFallback] = useState('')
  const issues = (status?.run_issues ?? []).filter(issue => !mode || issue.mode === mode)
  if (!issues.length || status?.running) return null

  const act = async (issue: RunIssue, action: 'retry' | 'dismiss') => {
    setBusy(issue.id)
    setFeedback(null)
    try {
      const response = await apiFetch(`/api/run-issues/${encodeURIComponent(issue.id)}/${action}`, { method: 'POST' })
      const data = await response.json()
      if (!response.ok || data.status === 'error') throw new Error(data.detail || data.message || 'Could not complete action')
      if (action === 'retry') onRetry?.(issue)
      refresh()
    } catch (error) {
      setFeedback({ id: issue.id, text: error instanceof Error ? error.message : 'Could not complete action' })
    } finally {
      setBusy('')
    }
  }

  const copy = async (issue: RunIssue) => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(issue, null, 2))
      setCopyFallback('')
      setFeedback({ id: issue.id, text: 'Diagnostics copied — paste them into your support chat.' })
    } catch {
      setCopyFallback(issue.id)
    }
  }

  return <div style={{ display: 'grid', gap: '0.75rem' }}>
    {issues.map(issue => {
      const result = issue.result
      const evidence = issue.portal_evidence?.at(-1)
      const blocked = !connected || !status || status.checking || !!status.update?.installing || !!busy
      return <section key={issue.id} className={`banner ${issue.outcome === 'partial' ? 'banner-warn' : 'banner-err'}`} style={{ alignItems: 'flex-start', flexWrap: 'wrap' }} aria-label={issue.operation + ' issue'}>
        <AlertTriangle size={20} style={{ flexShrink: 0, marginTop: 3 }} />
        <div className="grow" style={{ minWidth: 240 }}>
          <div className="title">{issue.operation} — {issue.outcome === 'partial' ? 'Incomplete' : 'Failed'}</div>
          <div className="detail">{issue.title}. {issue.action}</div>
          {result.kind === 'schedule_fetch' && <div className="detail" style={{ marginTop: 6 }}>
            {result.ready ?? 0} of {result.inspected ?? 0} inspected PDFs ready · {result.missing ?? 0} missing.
            {result.scan_complete === false && ' Portal list not fully verified.'}
          </div>}
          {(result.kind === 'schedule_send' || result.kind === 'renewal_send') && <div className="detail" style={{ marginTop: 6 }}>
            {result.test_mode ? 'Test run: ' : ''}{result.sent ?? 0} recorded sent · {result.not_sent ?? 0} not sent
            {!!result.already_sent && ` · ${result.already_sent} already sent`}
            {!!result.unconfirmed && ` · ${result.unconfirmed} unconfirmed`}.
            {' Review the results before any resend.'}
          </div>}
          <div className="detail" style={{ marginTop: 6 }}>{new Date(issue.at).toLocaleString('en-IN')} · {issue.version}{issue.retry && ` · ${issue.retry.from_date} to ${issue.retry.to_date}`}</div>
          {evidence && <div className="detail" style={{ marginTop: 6 }}>
            {evidence.requested && `Requested: ${evidence.requested} · `}
            {evidence.applied_period && `Portal applied: ${evidence.applied_period} · `}
            {evidence.option_count !== undefined && `Date controls: ${evidence.option_count} · `}
            {evidence.apply_count !== undefined && `Apply controls: ${evidence.apply_count}`}
          </div>}
          {feedback?.id === issue.id && <div className="detail" role="status">{feedback.text}</div>}
          {copyFallback === issue.id && <div style={{ marginTop: 8 }}>
            <label className="detail">Select and copy this privacy-safe report:</label>
            <textarea className="input-field" readOnly rows={5} value={JSON.stringify(issue, null, 2)} onFocus={e => e.currentTarget.select()} aria-label="Diagnostic report" />
          </div>}
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {issue.phase === 'scrape' && issue.mode === 'schedules' && issue.retry && <button className="premium-btn btn-sm" disabled={blocked} onClick={() => act(issue, 'retry')}><RefreshCw size={14} /> Retry fetch</button>}
          <button className="outline-btn btn-sm" onClick={() => copy(issue)}><Copy size={14} /> Copy diagnostics</button>
          <button className="outline-btn btn-sm" disabled={blocked} onClick={() => act(issue, 'dismiss')}>Dismiss</button>
        </div>
      </section>
    })}
  </div>
}
