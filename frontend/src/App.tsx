import { useCallback, useEffect, useState } from 'react'
import { LayoutDashboard, FileText, Settings, Star, LogOut, Users, BookUser, BookOpen, Calendar, FileCheck2, PhoneCall } from 'lucide-react'
import Dashboard from './components/Dashboard'
import DataTable from './components/DataTable'
import MonthlyRegister from './components/MonthlyRegister'
import RenewedSchedules from './components/RenewedSchedules'
import CallsPage from './components/CallsPage'
import SettingsPage from './components/Settings'
import AdminPage from './components/AdminPage'
import CustomersPage, { type CustomerFilter } from './components/CustomersPage'
import GuidePage, { GUIDE_SEEN } from './components/GuidePage'
import { BackendProvider } from './utils/BackendProvider'
import { useBackend } from './utils/backendState'
import { apiFetch, setActiveAdvisor, LOGGED_OUT_EVENT } from './utils/api'
import Login from './pages/Login'

interface Session {
  user: string
  name: string
  role: 'admin' | 'advisor'
  advisors?: { id: string, name: string }[]   // admin only
  laptop?: boolean                              // desktop install: always signed in, no log out
}

const WORKSPACE_TABS = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'customers', label: 'Customers', icon: BookUser },
  { id: 'monthly', label: 'Monthly Register', icon: Calendar },
  { id: 'calls', label: 'Calls', icon: PhoneCall },
  { id: 'schedules', label: 'Renewed Schedules', icon: FileCheck2 },
  { id: 'notices', label: 'Renewals CSV', icon: FileText },
  { id: 'settings', label: 'Settings', icon: Settings },
  { id: 'guide', label: 'Guide', icon: BookOpen },
]
// First visit on this computer → open the Guide (setup steps, how it works, precautions)
const guideSeen = () => { try { return !!localStorage.getItem(GUIDE_SEEN) } catch { return true } }
const ADMIN_TAB = { id: 'admin', label: 'Advisors', icon: Users }

const remembered = () => { try { return localStorage.getItem('viewAdvisor') || '' } catch { return '' } }
const remember = (id: string) => { try { localStorage.setItem('viewAdvisor', id) } catch { /* ignore */ } }

function RunBadge() {
  const { connected, status } = useBackend()
  const s = !connected
    ? { text: 'Backend offline', cls: 'badge-red', pulse: false }
    : status?.running
      ? { text: status.phase === 'send' ? 'Sending on WhatsApp…' : 'Scraping portal…', cls: 'badge-blue', pulse: true }
      : { text: 'Idle', cls: 'badge-green', pulse: false }
  return <span className={`badge ${s.cls}`} style={{ alignSelf: 'flex-start' }}><span className={`dot ${s.pulse ? 'pulse' : ''}`} /> {s.text}</span>
}

function TestModeBadge() {
  const { status } = useBackend()
  if (!status?.safe_test_mode) return null
  return (
    <span className="badge badge-amber" style={{ fontSize: '0.85rem', padding: '6px 12px' }}>
      <span className="dot" /> TEST MODE — every message goes to {status.test_number || '(no test number set)'}
    </span>
  )
}

interface ShellProps {
  session: Session
  advisor: string                     // whose workspace is shown ('' = none yet)
  onSelectAdvisor: (id: string) => void
  onAdvisorsChanged: () => void
  onLogout: () => void
}

function Shell({ session, advisor, onSelectAdvisor, onAdvisorsChanged, onLogout }: ShellProps) {
  const isAdmin = session.role === 'admin'
  const hasWorkspace = !isAdmin || !!advisor
  const tabs = [...(hasWorkspace ? WORKSPACE_TABS : []), ...(isAdmin ? [ADMIN_TAB] : [])]
  const [activeTab, setActiveTab] = useState(hasWorkspace ? (guideSeen() ? 'dashboard' : 'guide') : 'admin')
  const [customersFilter, setCustomersFilter] = useState<CustomerFilter>('all')
  const [monthNav, setMonthNav] = useState<{ month: string, seq: number }>({ month: '', seq: 0 })
  const tab = tabs.some(t => t.id === activeTab) ? activeTab : tabs[0].id
  const viewing = isAdmin ? session.advisors?.find(a => a.id === advisor) : undefined

  return (
    <>
      <div className="sidebar" style={{ justifyContent: 'space-between' }}>
        <div>
          <div style={{ padding: '2rem 1.5rem', display: 'flex', alignItems: 'center', gap: '12px' }}>
            <Star color="#f59e0b" size={32} fill="#f59e0b" />
            <div>
              <div style={{ fontWeight: 600, fontSize: '1.25rem', color: '#f2f3f5' }}>Star Health</div>
              <div style={{ fontSize: '0.8rem', color: '#b5bac1' }}>Renewal Automation</div>
            </div>
          </div>

          {isAdmin && !!session.advisors?.length && (
            <div style={{ margin: '0 1rem 1rem' }}>
              <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)', marginBottom: 6, fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                Viewing advisor
              </div>
              <select className="input-field" value={advisor} onChange={e => { onSelectAdvisor(e.target.value); setActiveTab('dashboard') }}>
                {session.advisors.map(a => <option key={a.id} value={a.id}>{a.name} ({a.id})</option>)}
              </select>
            </div>
          )}

          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
            {tabs.map(({ id, label, icon: Icon }) => (
              <div key={id} className={`sidebar-nav-item ${tab === id ? 'active' : ''}`} onClick={() => setActiveTab(id)}>
                <Icon size={20} /> {label}
              </div>
            ))}
          </div>
        </div>

        <div style={{ margin: '1rem', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
          {hasWorkspace && <RunBadge />}
          {!session.laptop && (
            <button className="outline-btn btn-sm" onClick={onLogout} style={{ justifyContent: 'flex-start' }}>
              <LogOut size={15} /> Log out ({session.user})
            </button>
          )}
        </div>
      </div>

      <div className="main-content">
        <div className="topbar">
          <h2 style={{ fontSize: '1.5rem', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 12 }}>
            {tabs.find(t => t.id === tab)?.label}
            {tab !== 'admin' && (isAdmin ? viewing && <span className="badge badge-blue">Viewing {viewing.name}</span>
                                         : <span className="badge badge-grey">{session.name}</span>)}
          </h2>
          {hasWorkspace && tab !== 'admin' && <TestModeBadge />}
        </div>

        <div className="page-container">
          {tab === 'dashboard' && <Dashboard onOpenSettings={() => setActiveTab('settings')}
            onOpenCustomers={f => { setCustomersFilter(f); setActiveTab('customers') }}
            onOpenMonth={m => { setMonthNav(prev => ({ month: m, seq: prev.seq + 1 })); setActiveTab('monthly') }} />}
          {tab === 'customers' && <CustomersPage filter={customersFilter} onFilter={setCustomersFilter} />}
          {tab === 'monthly' && <MonthlyRegister requestedMonth={monthNav.month} navSeq={monthNav.seq} />}
          {tab === 'calls' && <CallsPage />}
          {tab === 'schedules' && <RenewedSchedules />}
          {tab === 'notices' && <DataTable />}
          {tab === 'settings' && <SettingsPage />}
          {tab === 'guide' && <GuidePage onOpenSettings={() => setActiveTab('settings')} onOpenDashboard={() => setActiveTab('dashboard')} />}
          {tab === 'admin' && (
            <AdminPage onOpen={id => { onSelectAdvisor(id); setActiveTab('dashboard') }} onChanged={onAdvisorsChanged} />
          )}
        </div>
      </div>
    </>
  )
}

export default function App() {
  const [state, setState] = useState<'checking' | 'out' | Session>('checking')
  const [advisor, setAdvisor] = useState('')

  const selectAdvisor = useCallback((id: string) => {
    setActiveAdvisor(id)     // every API call / live stream now targets this advisor
    remember(id)
    setAdvisor(id)
  }, [])

  const loadSession = useCallback(async () => {
    try {
      const d = await (await apiFetch('/api/auth/status')).json()
      if (!d.authenticated) { setState('out'); return }
      const session: Session = { user: d.user, name: d.name, role: d.role, advisors: d.advisors, laptop: !!d.laptop }
      if (session.role === 'admin') {
        const ids = (session.advisors || []).map(a => a.id)
        const keep = [advisor, remembered()].find(id => id && ids.includes(id)) || ids[0] || ''
        selectAdvisor(keep)
      } else {
        setActiveAdvisor('')
        setAdvisor('')
      }
      setState(session)
    } catch {
      setState('out')
    }
  }, [advisor, selectAdvisor])

  useEffect(() => {
    loadSession()
    const loggedOut = () => setState('out')
    window.addEventListener(LOGGED_OUT_EVENT, loggedOut)
    return () => window.removeEventListener(LOGGED_OUT_EVENT, loggedOut)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const logout = async () => {
    await apiFetch('/api/auth/logout', { method: 'POST' }).catch(() => {})
    setActiveAdvisor('')
    setState('out')
  }

  if (state === 'checking') return null
  if (state === 'out') return <Login onLogin={loadSession} />

  const shell = (
    <Shell session={state} advisor={advisor} onSelectAdvisor={selectAdvisor}
      onAdvisorsChanged={loadSession} onLogout={logout} />
  )
  const hasWorkspace = state.role === 'advisor' || !!advisor
  // One live connection per workspace — re-created when the admin switches advisor
  return hasWorkspace ? <BackendProvider key={advisor || state.user}>{shell}</BackendProvider> : shell
}
