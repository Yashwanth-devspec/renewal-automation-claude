import { useEffect, useState } from 'react'
import { LayoutDashboard, FileText, Settings, Star, LogOut } from 'lucide-react'
import Dashboard from './components/Dashboard'
import DataTable from './components/DataTable'
import SettingsPage from './components/Settings'
import { BackendProvider } from './utils/BackendProvider'
import { useBackend } from './utils/backendState'
import { apiFetch, LOGGED_OUT_EVENT } from './utils/api'
import Login from './pages/Login'

const TABS = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'notices', label: 'Renewals CSV', icon: FileText },
  { id: 'settings', label: 'Settings', icon: Settings },
]

function Shell({ onLogout }: { onLogout: () => void }) {
  const [activeTab, setActiveTab] = useState('dashboard')
  const { connected, status } = useBackend()

  // One-line run state for the sidebar, from the live backend status
  const runState = !connected
    ? { text: 'Backend offline', cls: 'badge-red', pulse: false }
    : status?.running
      ? { text: status.phase === 'send' ? 'Sending on WhatsApp…' : 'Scraping portal…', cls: 'badge-blue', pulse: true }
      : { text: 'Idle', cls: 'badge-green', pulse: false }

  return (
    <>
      {/* Sidebar */}
      <div className="sidebar" style={{ justifyContent: 'space-between' }}>
        <div>
          <div style={{ padding: '2rem 1.5rem', display: 'flex', alignItems: 'center', gap: '12px' }}>
            <Star color="#f59e0b" size={32} fill="#f59e0b" />
            <div>
              <div style={{ fontWeight: 600, fontSize: '1.25rem', color: '#f2f3f5' }}>Star Health</div>
              <div style={{ fontSize: '0.8rem', color: '#b5bac1' }}>Renewal Automation</div>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
            {TABS.map(({ id, label, icon: Icon }) => (
              <div key={id} className={`sidebar-nav-item ${activeTab === id ? 'active' : ''}`} onClick={() => setActiveTab(id)}>
                <Icon size={20} /> {label}
              </div>
            ))}
          </div>
        </div>

        <div style={{ margin: '1rem', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
          <span className={`badge ${runState.cls}`} style={{ alignSelf: 'flex-start' }}>
            <span className={`dot ${runState.pulse ? 'pulse' : ''}`} /> {runState.text}
          </span>
          {status?.user && (
            <button className="outline-btn btn-sm" onClick={onLogout} style={{ justifyContent: 'flex-start' }}>
              <LogOut size={15} /> Log out ({status.user})
            </button>
          )}
        </div>
      </div>

      {/* Main Content */}
      <div className="main-content">
        <div className="topbar">
          <h2 style={{ fontSize: '1.5rem', fontWeight: 600 }}>
            {TABS.find(t => t.id === activeTab)?.label}
          </h2>

          {status?.safe_test_mode && (
            <span className="badge badge-amber" style={{ fontSize: '0.85rem', padding: '6px 12px' }}>
              <span className="dot" /> TEST MODE — every message goes to {status.test_number}
            </span>
          )}
        </div>

        <div className="page-container">
          {activeTab === 'dashboard' && <Dashboard />}
          {activeTab === 'notices' && <DataTable />}
          {activeTab === 'settings' && <SettingsPage />}
        </div>
      </div>
    </>
  )
}

export default function App() {
  // 'checking' until the server says whether this browser is logged in
  const [session, setSession] = useState<'checking' | 'in' | 'out'>('checking')

  useEffect(() => {
    apiFetch('/api/auth/status')
      .then(r => r.json())
      .then(d => setSession(d.authenticated ? 'in' : 'out'))
      .catch(() => setSession('in'))   // server unreachable → dashboard shows "not connected"
    const loggedOut = () => setSession('out')
    window.addEventListener(LOGGED_OUT_EVENT, loggedOut)
    return () => window.removeEventListener(LOGGED_OUT_EVENT, loggedOut)
  }, [])

  const logout = async () => {
    await apiFetch('/api/auth/logout', { method: 'POST' }).catch(() => {})
    setSession('out')
  }

  if (session === 'checking') return null
  if (session === 'out') return <Login onLogin={() => setSession('in')} />
  return (
    <BackendProvider>
      <Shell onLogout={logout} />
    </BackendProvider>
  )
}
