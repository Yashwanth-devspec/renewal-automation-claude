import { useState } from 'react'
import { Star, LogIn, AlertCircle, Eye, EyeOff } from 'lucide-react'
import { apiFetch } from '../utils/api'

interface LoginProps {
  onLogin: () => void
}

export default function Login({ onLogin }: LoginProps) {
  const [loginId, setLoginId]   = useState('')
  const [password, setPassword] = useState('')
  const [showPw, setShowPw]     = useState(false)
  const [loading, setLoading]   = useState(false)
  const [error, setError]       = useState('')

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!loginId.trim() || !password) {
      setError('Please enter your login ID and password.')
      return
    }
    setLoading(true)
    setError('')
    try {
      const res  = await apiFetch('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username: loginId.trim(), password }),
      })
      const data = await res.json()
      if (!res.ok) {
        setError(data.detail || 'Wrong login ID or password')
        return
      }
      onLogin()   // the server set a login cookie (stays valid for 30 days)
    } catch {
      setError('Cannot reach the server. Check your internet connection.')
    } finally {
      setLoading(false)
    }
  }

  return (
    // width: 100% — #root is a flex row, so without it this page hugs the left edge
    <div className="login-page">
      <div style={{ width: '100%', maxWidth: '400px' }}>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', marginBottom: '2rem', gap: '12px' }}>
          <div style={{
            background: 'linear-gradient(135deg, #f59e0b22, #f59e0b44)', border: '1px solid #f59e0b44',
            borderRadius: '16px', padding: '14px', display: 'flex',
          }}>
            <Star color="#f59e0b" size={36} fill="#f59e0b" />
          </div>
          <div style={{ textAlign: 'center' }}>
            <h1 style={{ fontSize: '1.5rem', fontWeight: 700, color: '#152d3b' }}>Star Health</h1>
            <p style={{ color: '#54697b', fontSize: '0.9rem', marginTop: 4 }}>Renewal Automation</p>
          </div>
        </div>

        <div className="glass-card" style={{ padding: '2rem', borderRadius: 12 }}>
          <h2 style={{ fontSize: '1.15rem', fontWeight: 600, color: '#152d3b', marginBottom: '0.35rem' }}>Sign in</h2>
          <p style={{ color: 'var(--text-muted)', fontSize: '0.85rem', marginBottom: '1.5rem' }}>
            Use the login ID and password you were given.
          </p>

          <form onSubmit={handleSubmit}>
            <label className="field-label" htmlFor="login-name">Login ID</label>
            <input id="login-name" type="text" className="input-field" value={loginId}
              onChange={e => setLoginId(e.target.value)} placeholder="e.g. shiva"
              autoComplete="username" autoCapitalize="none" spellCheck={false} autoFocus disabled={loading}
              style={{ marginBottom: '1.1rem' }} />

            <label className="field-label" htmlFor="login-password">Password</label>
            <div style={{ position: 'relative', marginBottom: '1.5rem' }}>
              <input id="login-password" type={showPw ? 'text' : 'password'} className="input-field" value={password}
                onChange={e => setPassword(e.target.value)} autoComplete="current-password" disabled={loading}
                style={{ paddingRight: '2.75rem' }} />
              <button type="button" onClick={() => setShowPw(v => !v)} aria-label={showPw ? 'Hide password' : 'Show password'}
                style={{ position: 'absolute', right: 8, top: '50%', transform: 'translateY(-50%)', background: 'none',
                         border: 'none', color: '#54697b', cursor: 'pointer', padding: 6, display: 'flex' }}>
                {showPw ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            </div>

            {error && (
              <div className="banner banner-err" style={{ padding: '0.7rem 0.9rem', marginBottom: '1.25rem', gap: 8 }}>
                <AlertCircle size={16} color="#ad3340" style={{ flexShrink: 0 }} />
                <span style={{ fontSize: '0.875rem', color: '#ad3340' }}>{error}</span>
              </div>
            )}

            <button id="login-submit" type="submit" disabled={loading} className="premium-btn"
              style={{ width: '100%', padding: '0.8rem', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8, fontWeight: 600 }}>
              {loading ? <><div className="spinner" style={{ width: 16, height: 16, borderTopColor: '#fff' }} /> Signing in…</>
                       : <><LogIn size={17} /> Sign in</>}
            </button>
          </form>
        </div>

        <p style={{ textAlign: 'center', color: '#6b7280', fontSize: '0.8rem', marginTop: '1.25rem' }}>
          You stay signed in on this computer for 30 days.
        </p>
      </div>
    </div>
  )
}
