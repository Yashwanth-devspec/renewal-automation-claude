import { useState, useEffect } from 'react'
import { LayoutDashboard, FileText, Settings, Star } from 'lucide-react'
import Dashboard from './components/Dashboard'
import DataTable from './components/DataTable'
import SettingsPage from './components/Settings'

function App() {
  const [activeTab, setActiveTab] = useState('dashboard')
  const [config, setConfig] = useState({ SAFE_TEST_MODE: false, TEST_NUMBER: '' })

  useEffect(() => {
    fetch('http://localhost:8000/api/config')
      .then(r => r.json())
      .then(d => setConfig(d))
      .catch(() => {})
  }, [activeTab]) // refresh when tab changes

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
            <div 
              className={`sidebar-nav-item ${activeTab === 'dashboard' ? 'active' : ''}`}
              onClick={() => setActiveTab('dashboard')}
            >
              <LayoutDashboard size={20} /> Dashboard
            </div>
            <div 
              className={`sidebar-nav-item ${activeTab === 'notices' ? 'active' : ''}`}
              onClick={() => setActiveTab('notices')}
            >
              <FileText size={20} /> Renewals CSV
            </div>
            <div 
              className={`sidebar-nav-item ${activeTab === 'settings' ? 'active' : ''}`}
              onClick={() => setActiveTab('settings')}
            >
              <Settings size={20} /> Settings
            </div>
          </div>
        </div>
        
        {/* Safe Test Mode Badge at Bottom */}
        {config.SAFE_TEST_MODE && (
          <div style={{ margin: '1rem', padding: '1rem', background: '#3d280e', border: '1px solid #784814', borderRadius: '8px' }}>
            <div style={{ color: '#f59e0b', fontSize: '0.85rem', fontWeight: 700, display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '4px' }}>
              <div style={{ width: 8, height: 8, borderRadius: '50%', background: '#f59e0b' }} /> TEST MODE
            </div>
            <div style={{ color: '#d97706', fontSize: '0.8rem' }}>→ {config.TEST_NUMBER}</div>
          </div>
        )}
      </div>

      {/* Main Content */}
      <div className="main-content">
        <div className="topbar">
          <h2 style={{ fontSize: '1.5rem', fontWeight: 600 }}>
            {activeTab === 'dashboard' && 'Dashboard'}
            {activeTab === 'notices' && 'Renewals CSV'}
            {activeTab === 'settings' && 'Settings'}
          </h2>
          
          {config.SAFE_TEST_MODE && (
            <div style={{ background: '#fef3c7', border: '1px solid #fcd34d', color: '#92400e', padding: '6px 12px', borderRadius: '20px', fontSize: '0.85rem', fontWeight: 600, display: 'flex', alignItems: 'center', gap: '6px' }}>
              <div style={{ width: 8, height: 8, borderRadius: '50%', background: '#d97706' }} />
              TEST MODE — all messages → {config.TEST_NUMBER}
            </div>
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

export default App
