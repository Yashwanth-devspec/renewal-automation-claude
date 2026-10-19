import { useEffect, useState } from 'react'
import { RefreshCw, Lock } from 'lucide-react'
import { apiFetch } from '../utils/api'
import { describeScrapedAt } from '../utils/format'

interface SyncInfo {
  on: boolean, folder: string, name: string, last: string,
  status: { ok?: boolean, error?: string, at?: string },
  computers: { name: string, at: string }[],
  suggested: { path: string, exists: boolean }[]
}

/** Settings → Sync between computers (desktop install): one customer register on every computer. */
export default function SyncCard() {
  const [info, setInfo] = useState<SyncInfo | null>(null)
  const [folder, setFolder] = useState('')
  const [pass, setPass] = useState('')
  const [pass2, setPass2] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState({ type: '', text: '' })

  const show = (x: SyncInfo) => {
    setInfo(x)
    // sync off (first time, or just turned off): fill in the most likely Drive folder
    if (!x.on) setFolder(f => f || (x.suggested.find(s => s.exists) || x.suggested[0])?.path || '')
  }
  const load = (d?: SyncInfo) => {
    if (d) { show(d); return }
    apiFetch('/api/sync').then(r => r.ok ? r.json() : null).then(x => { if (x) show(x) })
      .catch(() => { /* not the desktop install */ })
  }
  useEffect(() => { load() }, [])
  if (!info) return null

  const call = async (path: string, body?: object) => {
    setBusy(true); setMsg({ type: '', text: '' })
    try {
      const res = await apiFetch(path, { method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}) })
      const d = await res.json()
      if (!res.ok) { setMsg({ type: 'error', text: d.detail || 'That did not work' }); return }
      load(d)
      if (path.endsWith('/setup')) { setPass(''); setPass2(''); setMsg({ type: 'ok', text: 'Sync is on.' }) }
    } catch { setMsg({ type: 'error', text: 'Could not reach the app.' }) }
    finally { setBusy(false) }
  }
  const canTurnOn = folder.trim() && pass.length >= 10 && pass === pass2

  return (
    <section className="glass-card settings-section">
      <h3><RefreshCw size={18} color="#a5b0ff" /> Sync between computers</h3>
      <p className="sub">
        Keeps <b>one customer register</b> on every computer (dad's laptop, your Mac): customers, family members and
        birthdays, what was already sent and who was already wished — never a duplicate. It goes through a shared
        Google Drive folder, <b>encrypted with your passphrase</b>: Google only ever sees scrambled files.
      </p>

      {info.on ? (
        <div style={{ display: 'grid', gap: 8, fontSize: '0.9rem' }}>
          <div>Status: {info.status.ok === false
            ? <span style={{ color: '#ff8a8d' }}>{info.status.error}</span>
            : <b style={{ color: '#86efac' }}>On{info.last ? ` — last synced ${describeScrapedAt(info.last).label}` : ''}</b>}</div>
          <div className="desc" style={{ fontSize: '0.82rem', wordBreak: 'break-all' }}>Folder: {info.folder}</div>
          <div>This computer: <b>{info.name}</b></div>
          <div>Other computers: {info.computers.length
            ? info.computers.map(c => <span key={c.name} className="badge badge-grey" style={{ marginRight: 6 }}>
                {c.name}{c.at ? ` · ${describeScrapedAt(c.at).label}` : ''}</span>)
            : <span className="desc">none yet — turn sync on there with the same folder and passphrase</span>}</div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 4 }}>
            <button className="premium-btn btn-sm" onClick={() => call('/api/sync/now')} disabled={busy}
              style={{ display: 'flex', alignItems: 'center', gap: 6 }}><RefreshCw size={15} /> Sync now</button>
            <button className="outline-btn btn-sm" disabled={busy}
              onClick={() => window.confirm('Turn sync off on this computer? Its register stays here; it just stops sharing.') && call('/api/sync/off')}>
              Turn off
            </button>
          </div>
          <div className="desc" style={{ fontSize: '0.8rem' }}>Syncs every 5 minutes, after every run, and right before every send.</div>
        </div>
      ) : (
        <div style={{ display: 'grid', gap: 10 }}>
          <ol className="desc" style={{ fontSize: '0.85rem', margin: 0, paddingLeft: '1.2rem', lineHeight: 1.6 }}>
            <li>Install <b>Google Drive for desktop</b> on this computer and sign in with <b>dad's Google account</b> (use the same account on every computer).</li>
            <li>Pick the folder below (it's made for you inside "My Drive").</li>
            <li>Type a passphrase — <b>the same one on every computer</b>. Write it down somewhere safe; it's never sent anywhere.</li>
          </ol>
          <label>
            <div className="field-label">Google Drive folder</div>
            {info.suggested.length > 0 && (
              <select className="input-field" value={folder} onChange={e => setFolder(e.target.value)} style={{ marginBottom: 6 }}>
                {info.suggested.map(s => <option key={s.path} value={s.path}>{s.path}{s.exists ? '  (already there)' : ''}</option>)}
              </select>
            )}
            <input className="input-field" value={folder} onChange={e => setFolder(e.target.value)}
              placeholder={info.suggested.length ? '' : 'Google Drive not found — install it, then reopen Settings'} />
          </label>
          <div className="form-grid">
            <label><div className="field-label">Passphrase (at least 10 characters)</div>
              <input className="input-field" type="password" autoComplete="new-password" value={pass} onChange={e => setPass(e.target.value)} /></label>
            <label><div className="field-label">Type it again</div>
              <input className="input-field" type="password" autoComplete="new-password" value={pass2} onChange={e => setPass2(e.target.value)} /></label>
          </div>
          <label><div className="field-label">Name for this computer (optional)</div>
            <input className="input-field" value={name} onChange={e => setName(e.target.value)} placeholder="e.g. Dad's laptop" /></label>
          {pass2 && pass !== pass2 && <div style={{ color: '#ff8a8d', fontSize: '0.85rem' }}>The two passphrases don't match.</div>}
          <div><button className="premium-btn btn-sm" disabled={busy || !canTurnOn}
            onClick={() => call('/api/sync/setup', { folder, passphrase: pass, name })}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Lock size={15} /> Turn on sync</button></div>
        </div>
      )}
      {msg.text && <div style={{ marginTop: 8, fontSize: '0.88rem', color: msg.type === 'error' ? '#ff8a8d' : '#86efac' }}>{msg.text}</div>}
    </section>
  )
}
