import { useState } from 'react'
import { Download, KeyRound, RefreshCw } from 'lucide-react'
import { apiFetch } from '../utils/api'
import { useBackend } from '../utils/backendState'
import { describeScrapedAt } from '../utils/format'

/** Settings → Updates (desktop install only): the read-only key, current/latest version, check now. */
export default function UpdatesCard() {
  const { status } = useBackend()
  const u = status?.update
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState({ type: '', text: '' })
  if (!u) return null   // the server version updates differently

  const call = async (path: string, body?: object) => {
    setBusy(true); setMsg({ type: '', text: '' })
    try {
      const res = await apiFetch(path, { method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}) })
      const d = await res.json()
      if (!res.ok) { setMsg({ type: 'error', text: d.detail || 'That did not work' }); return }
      if (path.endsWith('/key')) { setKey(''); setMsg({ type: 'success', text: 'Key saved — updates are on.' }) }
      else setMsg({ type: d.error ? 'error' : 'success', text: d.error || (d.source_copy ? 'This is a source copy. Install the desktop release once to enable one-click updates.' : d.available ? `Version ${d.latest} is available — use Update now on the Dashboard.` : 'No newer published version found.') })
    } catch { setMsg({ type: 'error', text: 'Could not reach the app.' }) }
    finally { setBusy(false) }
  }

  return (
    <section className="glass-card settings-section">
      <h3><Download size={18} color="#005e56" /> Updates</h3>
      <p className="sub">
        This computer checks for a new version when the app starts and twice a day. When one is ready, the Dashboard shows
        <b> Update now</b> — one click installs it and reopens the app. Your customers, logins and settings are kept.
      </p>
      <div style={{ display: 'grid', gap: 6, fontSize: '0.9rem', margin: '0.5rem 0 1rem' }}>
        <div>Installed version: <b>{u.current}</b></div>
        {u.source_copy && <div className="desc">This is a source checkout. Install the packaged Star Renewals app once and open it from the desktop icon to enable automatic updates.</div>}
        {u.latest && <div>Latest version: <b>{u.latest}</b> {!u.error && !u.source_copy && (u.available ? <span className="badge badge-amber">update available</span> : <span className="badge badge-green">no newer release</span>)}</div>}
        {u.checked_at && <div className="desc" style={{ fontSize: '0.82rem' }}>Last checked {describeScrapedAt(u.checked_at).label}</div>}
        {u.error && <div style={{ color: '#ad3340' }}>{u.error}</div>}
      </div>

      {!u.configured && (
        <p className="sub" style={{ marginBottom: 8 }}>
          To turn updates on, paste the <b>update key</b> you were given (it starts with <code>github_pat_</code>). It's
          read-only, kept only on this computer, and never shown again.
        </p>
      )}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <input className="input-field" type="password" autoComplete="off" placeholder={u.configured ? 'Replace the update key' : 'Paste the update key'}
          value={key} onChange={e => setKey(e.target.value)} style={{ flex: 1, minWidth: 240 }} />
        <button className="premium-btn btn-sm" onClick={() => call('/api/update/key', { key })} disabled={busy || key.trim().length < 20}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}><KeyRound size={15} /> Save key</button>
        {u.configured && (
          <button className="outline-btn btn-sm" onClick={() => call('/api/update/check')} disabled={busy || u.installing}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}><RefreshCw size={15} /> Check now</button>
        )}
      </div>
      {msg.text && <div style={{ marginTop: 8, fontSize: '0.88rem', color: msg.type === 'error' ? '#ad3340' : '#096a49' }}>{msg.text}</div>}
    </section>
  )
}
