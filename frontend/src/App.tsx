import { useState } from 'react'
import { LayoutDashboard, FileText, Settings, Star, User } from 'lucide-react'
import Dashboard from './components/Dashboard'
import DataTable from './components/DataTable'
import SettingsPage from './components/Settings'
import { BackendProvider } from './utils/BackendProvider'
import { useBackend } from './utils/backendState'

const TABS = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'notices', label: 'Renewals & Portfolios', icon: FileText },
  { id: 'settings', label: 'Settings', icon: Settings },
]

function Shell() {
  const [activeTab, setActiveTab] = useState('dashboard')
  const { connected, status } = useBackend()

  const runState = !connected
    ? { text: 'Backend offline', cls: 'badge-red', pulse: false }
    : status?.running
      ? { text: status.phase === 'send' ? 'Sending on WhatsApp…' : 'Scraping portal…', cls: 'badge-blue', pulse: true }
      : { text: 'System Ready', cls: 'badge-green', pulse: false }

  return (
    <>
      {/* Sidebar */}
      <div className="sidebar" style={{ justifyContent: 'space-between' }}>
        <div>
          <div style={{ padding: '1.75rem 1.5rem', display: 'flex', alignItems: 'center', gap: '12px' }}>
            <Star color="#f59e0b" size={32} fill="#f59e0b" />
            <div>
              <div style={{ fontWeight: 600, fontSize: '1.25rem', color: '#f2f3f5' }}>Star Health</div>
              <div style={{ fontSize: '0.8rem', color: '#b5bac1' }}>Renewal Automation</div>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
            {TABS.map(({ id, label, icon: Icon }) => (
              <div
                key={id}
                className={`sidebar-nav-item ${activeTab === id ? 'active' : ''}`}
                onClick={() => setActiveTab(id)}
              >
                <Icon size={19} /> {label}
              </div>
            ))}
          </div>
        </div>

        {/* Advisor Profile & Status Footer */}
        <div style={{ margin: '1.25rem', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
          <div
            className="glass-card"
            style={{
              padding: '0.75rem 0.9rem',
              display: 'flex',
              alignItems: 'center',
              gap: '10px',
              background: 'rgba(255, 255, 255, 0.03)',
              borderRadius: '8px',
              border: '1px solid rgba(255, 255, 255, 0.06)',
            }}
          >
            <div
              style={{
                width: 32,
                height: 32,
                borderRadius: '50%',
                background: 'rgba(88, 101, 242, 0.2)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#a5b0ff',
                flexShrink: 0,
              }}
            >
              <User size={16} />
            </div>
            <div style={{ minWidth: 0, overflow: 'hidden' }}>
              <div style={{ fontSize: '0.85rem', fontWeight: 600, color: '#f2f3f5', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                N SHIVA
              </div>
              <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                Senior Insurance Advisor
              </div>
            </div>
          </div>

          <span className={`badge ${runState.cls}`} style={{ alignSelf: 'flex-start' }}>
            <span className={`dot ${runState.pulse ? 'pulse' : ''}`} /> {runState.text}
          </span>
        </div>
      </div>

      {/* Main Content */}
      <div className="main-content">
        <div className="topbar">
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <h2 style={{ fontSize: '1.45rem', fontWeight: 600, color: '#f2f3f5' }}>
              {TABS.find(t => t.id === activeTab)?.label}
            </h2>
            <span
              className="badge badge-grey"
              style={{
                fontSize: '0.75rem',
                padding: '3px 8px',
                borderRadius: '999px',
                textTransform: 'none',
                letterSpacing: 'normal',
                fontWeight: 500,
              }}
            >
              N shiva
            </span>
          </div>

          {status?.safe_test_mode && (
            <span className="badge badge-amber" style={{ fontSize: '0.85rem', padding: '6px 12px' }}>
              <span className="dot" /> TEST MODE — sending to {status.test_number}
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
  return (
    <BackendProvider>
      <Shell />
    </BackendProvider>
  )
}
