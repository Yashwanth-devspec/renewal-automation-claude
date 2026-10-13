import { useEffect, useState } from 'react'
import { AlertTriangle, DatabaseBackup, Download, Lock } from 'lucide-react'
import { apiFetch, downloadBackup } from '../utils/api'
import { describeScrapedAt } from '../utils/format'

interface BackupFile { name: string, size: number, at: string }
interface Overview {
  enabled: boolean
  time: string
  remote: string
  last_ok: string
  stale: boolean
  last: { ok?: boolean, at?: string, message?: string, size?: number, upload_error?: string }   // the latest attempt
  files: BackupFile[]
}

const mb = (bytes: number) => bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`

/** Admin: nightly encrypted backups of every advisor's data — status, back up now, download. */
export default function BackupsCard() {
  const [o, setO] = useState<Overview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')

  const load = () => apiFetch('/api/admin/backups').then(r => r.json()).then(setO).catch(() => {})
  useEffect(() => { load() }, [])

  const backUpNow = async () => {
    setBusy(true); setError(''); setNote('')
    try {
      const d = await (await apiFetch('/api/admin/backups/run', { method: 'POST' })).json()
      if (d.status === 'ok') setNote(d.message); else setError(d.message || 'The backup failed')
      setO(d)
    } catch {
      setError('Could not reach the server.')
    } finally {
      setBusy(false)
    }
  }

  if (!o) return null
  const failed = o.last.ok === false
  return (
    <section>
      <div className="section-head"><span className="section-title">Backups</span></div>
      <div className="glass-card" style={{ padding: '1.25rem', display: 'grid', gap: '0.9rem' }}>
        {!o.enabled ? (
          <div className="banner banner-err">
            <AlertTriangle size={18} color="#ff8a8d" />
            <div className="grow">
              <div className="title">Backups are off — customer data exists only on this server</div>
              <div className="detail">Set BACKUP_AGE_RECIPIENT in the server's .env (DEPLOY.md → Backups), then restart.</div>
            </div>
          </div>
        ) : (failed || o.stale) && (
          <div className="banner banner-err">
            <AlertTriangle size={18} color="#ff8a8d" />
            <div className="grow">
              <div className="title">{o.last_ok ? `No backup since ${describeScrapedAt(o.last_ok).label}` : 'No backup yet'}</div>
              {failed && <div className="detail">{o.last.message}</div>}
            </div>
          </div>
        )}

        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
          <DatabaseBackup size={18} color="#b5bac1" />
          <span style={{ fontSize: '0.9rem' }}>
            {o.enabled ? <>Every night at {o.time}, encrypted
              {o.remote ? <> · copied to <code>{o.remote}</code></> : ' · kept on this server only'}</> : 'Not set up'}
          </span>
          {o.last_ok && !o.stale && !failed && (
            <span className="badge badge-green">Last backup ✓ {describeScrapedAt(o.last_ok).label}{o.last.size ? ` · ${mb(o.last.size)}` : ''}</span>
          )}
          {o.last.upload_error && <span className="badge badge-amber">Copy to {o.remote} failed</span>}
          <button className="outline-btn btn-sm" onClick={backUpNow} disabled={busy || !o.enabled} style={{ marginLeft: 'auto' }}>
            {busy ? 'Backing up…' : 'Back up now'}
          </button>
        </div>

        {error && <div style={{ color: '#ff8a8d', fontSize: '0.85rem' }}>{error}</div>}
        {note && <div style={{ color: '#86efac', fontSize: '0.85rem' }}>{note}</div>}

        {o.files.length > 0 && (
          <div style={{ display: 'grid', gap: 6 }}>
            {o.files.map(f => (
              <div key={f.name} style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', fontSize: '0.85rem' }}>
                <Lock size={14} color="#8b929c" />
                <span className="grow">{describeScrapedAt(f.at).label}</span>
                <span style={{ color: 'var(--text-muted)' }}>{mb(f.size)}</span>
                <button className="outline-btn btn-sm" onClick={() => downloadBackup(f.name).catch(e => setError(e.message))}
                  style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Download size={14} /> Download</button>
              </div>
            ))}
          </div>
        )}
        <div style={{ color: '#8b929c', fontSize: '0.8rem' }}>
          Backups can only be opened with the private backup key, which is never kept on this server.
          Logged-in WhatsApp / portal sessions aren't included — after a restore, link them again.
        </div>
      </div>
    </section>
  )
}
