import { useLiveRead } from '../utils/useLiveRead'
import { useState } from 'react'
import { useBackend } from '../utils/backendState'
import { RefreshCw, Lock, Eye, EyeOff, KeyRound } from 'lucide-react'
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
  const [visible, setVisible] = useState(false)
  const [shownCode, setShownCode] = useState('')
  const generate = async () => {
    const d = await apiFetch('/api/sync/new-code').then(r => r.json()).catch(() => null)
    if (d?.code) { setPass(d.code); setPass2(d.code); setVisible(true) }
  }
  const showCode = async () => {
    if (shownCode) { setShownCode(''); return }
    const d = await apiFetch('/api/sync/code').then(r => r.json()).catch(() => null)
    setShownCode(d?.code || '(set before codes could be shown — Turn off and set a new code)')
  }
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState({ type: '', text: '' })

  const show = (x: SyncInfo) => {
    setInfo(x)
    // sync off (first time, or just turned off): fill in the most likely Drive folder
    if (!x.on) setFolder(f => f || (x.suggested.find(s => s.exists) || x.suggested[0])?.path || '')
  }
  const { status, refresh } = useBackend()
  const { failed } = useLiveRead(status?.sync && !busy ? '/api/sync' : '', show)
  if (!info) return failed ? <button className="outline-btn" onClick={refresh}>Retry loading Drive settings</button> : null

  const call = async (path: string, body?: object) => {
    setBusy(true); setMsg({ type: '', text: '' })
    try {
      const res = await apiFetch(path, { method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}) })
      const d = await res.json()
      if (!res.ok) { setMsg({ type: 'error', text: d.detail || 'That did not work' }); return }
      show(d)
      if (d.status?.ok === false) setMsg({ type: 'error', text: d.status.error || 'Drive sync failed' })
      if (path.endsWith('/setup')) { setPass(''); setPass2(''); setMsg({ type: 'ok', text: 'Sync is on.' }) }
    } catch { setMsg({ type: 'error', text: 'Could not reach the app.' }) }
    finally { setBusy(false) }
  }
  const same = (a: string, b: string) => a.replace(/[\s-]/g, '').toUpperCase() === b.replace(/[\s-]/g, '').toUpperCase()
  const canTurnOn = folder.trim() && pass.trim().length >= 10 && same(pass, pass2)

  return (
    <section className="glass-card settings-section">
      <h3><RefreshCw size={18} color="#005e56" /> Sync between computers</h3>
      <p className="sub">
        Keeps <b>one customer register</b> on every computer (dad's laptop, your Mac): customers, family members and
        birthdays, send history and birthday wishes. Wait for both computers to sync before switching devices. It goes through a shared
        Google Drive folder, <b>encrypted with your passphrase</b>: Google only ever sees scrambled files.
      </p>

      {failed && <div className="banner banner-warn" role="alert">Drive status may be out of date. <button className="outline-btn btn-sm" onClick={refresh}>Retry</button></div>}
      {info.on ? (
        <div style={{ display: 'grid', gap: 8, fontSize: '0.9rem' }}>
          <div>Status: {info.status.ok === false
            ? <span style={{ color: '#ad3340' }}>{info.status.error}</span>
            : <b style={{ color: '#096a49' }}>On{info.last ? ` — last synced ${describeScrapedAt(info.last).label}` : ''}</b>}</div>
          <div className="desc" style={{ fontSize: '0.82rem', wordBreak: 'break-all' }}>Folder: {info.folder}</div>
          <div>This computer: <b>{info.name}</b></div>
          <div>Other computers: {info.computers.length
            ? info.computers.map(c => <span key={c.name} className="badge badge-grey" style={{ marginRight: 6 }}>
                {c.name}{c.at ? ` · ${describeScrapedAt(c.at).label}` : ''}</span>)
            : <span className="desc">none yet — turn sync on there with the same folder and this computer's sync code (Show sync code)</span>}</div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 4 }}>
            <button className="premium-btn btn-sm" onClick={() => call('/api/sync/now')} disabled={busy}
              style={{ display: 'flex', alignItems: 'center', gap: 6 }}><RefreshCw size={15} /> Sync now</button>
            <button className="outline-btn btn-sm" disabled={busy}
              onClick={() => window.confirm('Turn sync off on this computer? Its register stays here; it just stops sharing.') && call('/api/sync/off')}>
              Turn off
            </button>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <button className="outline-btn btn-sm" onClick={showCode} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <KeyRound size={14} /> {shownCode ? 'Hide sync code' : 'Show sync code'}</button>
            {shownCode && <code style={{ fontSize: '1.1rem', letterSpacing: 2, userSelect: 'all' }}>{shownCode}</code>}
            {shownCode && <span className="desc" style={{ fontSize: '0.8rem' }}>Type this on the other computer.</span>}
          </div>
          <div className="desc" style={{ fontSize: '0.8rem' }}>Syncs every 5 minutes, after every run, and right before every send.
            <b> Google Drive must be running on every computer</b> (its icon in the menu bar / taskbar) — otherwise changes stay on this computer.</div>
        </div>
      ) : (
        <div style={{ display: 'grid', gap: 10 }}>
          <ol className="desc" style={{ fontSize: '0.85rem', margin: 0, paddingLeft: '1.2rem', lineHeight: 1.6 }}>
            <li>Install <b>Google Drive for desktop</b> on this computer and sign in with <b>dad's Google account</b> (use the same account on every computer).</li>
            <li>Pick the folder below (it's made for you inside "My Drive").</li>
            <li><b>First computer:</b> press <b>Generate a sync code</b>. <b>Other computers:</b> type the code shown on the first
              one (Settings → Sync → Show sync code). It never leaves your computers.</li>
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
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <button className="outline-btn btn-sm" onClick={generate}><KeyRound size={14} /> Generate a sync code</button>
            <button className="link-btn" onClick={() => setVisible(v => !v)}>
              {visible ? <EyeOff size={14} /> : <Eye size={14} />} {visible ? 'Hide' : 'Show'} what's typed</button>
          </div>
          <div className="form-grid">
            {/* plain text boxes with autofill off — a browser password manager must never fill these */}
            <label><div className="field-label">Sync code (or a passphrase of at least 10 characters)</div>
              <input className="input-field" type="text" autoComplete="off" spellCheck={false} data-lpignore="true" data-1p-ignore
                name="sr-sync-code" value={pass} onChange={e => setPass(e.target.value)}
                style={visible ? { letterSpacing: 1 } : { WebkitTextSecurity: 'disc', letterSpacing: 1 } as React.CSSProperties} /></label>
            <label><div className="field-label">Type it again</div>
              <input className="input-field" type="text" autoComplete="off" spellCheck={false} data-lpignore="true" data-1p-ignore
                name="sr-sync-code-2" value={pass2} onChange={e => setPass2(e.target.value)}
                style={visible ? { letterSpacing: 1 } : { WebkitTextSecurity: 'disc', letterSpacing: 1 } as React.CSSProperties} /></label>
          </div>
          <label><div className="field-label">Name for this computer (optional)</div>
            <input className="input-field" value={name} onChange={e => setName(e.target.value)} placeholder="e.g. Dad's laptop" /></label>
          {pass2 && !same(pass, pass2) && <div style={{ color: '#ad3340', fontSize: '0.85rem' }}>The two boxes don't match.</div>}
          <div><button className="premium-btn btn-sm" disabled={busy || !canTurnOn}
            onClick={() => call('/api/sync/setup', { folder, passphrase: pass, name })}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Lock size={15} /> Turn on sync</button></div>
        </div>
      )}
      {msg.text && <div style={{ marginTop: 8, fontSize: '0.88rem', color: msg.type === 'error' ? '#ad3340' : '#096a49' }}>{msg.text}</div>}
    </section>
  )
}
