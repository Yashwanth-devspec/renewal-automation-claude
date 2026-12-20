import { useCallback, useEffect, useRef, useState } from 'react'
import { LayoutDashboard, FileText, Settings, Star, Menu, X, LogOut, Users, BookUser, BookOpen, Calendar, FileCheck2, PhoneCall } from 'lucide-react'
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
  { id: 'notices', label: 'Renewals CSV', icon: FileText },
  { id: 'calls', label: 'Calls', icon: PhoneCall },
  { id: 'schedules', label: 'Renewed Schedules', icon: FileCheck2 },
  { id: 'customers', label: 'Customers', icon: BookUser },
  { id: 'monthly', label: 'Monthly Register', icon: Calendar },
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
      ? { text: status.phase === 'send' ? 'Sending on WhatsApp…' : status.phase === 'scrape' ? 'Scraping portal…' : 'Task in progress…', cls: 'badge-blue', pulse: true }
      : { text: 'Online', cls: 'badge-green', pulse: false }
  return <span className={`badge run-badge ${s.cls}`}><span className={`dot ${s.pulse ? 'pulse' : ''}`} /> {s.text}</span>
}

function TestModeBadge() {
  const { status } = useBackend()
  if (!status?.safe_test_mode) return null
  // Without a valid test number the runs refuse to send anything at all
  const detail = status.test_number ? `messages go only to ${status.test_number}` : 'nothing is sent until you add a test number'
  return (
    <span className="badge badge-amber test-badge" title={`Test mode — ${detail}`}>
      <span className="dot" /> <b>WhatsApp test</b><span className="test-detail"> — {detail}</span>
    </span>
  )
}

// Today's date in the header — re-checked every minute so a dashboard left open overnight shows the new day
function HeaderDate() {
  const label = () => new Date().toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' })
  const [text, setText] = useState(label)
  useEffect(() => {
    const t = setInterval(() => setText(label()), 60_000)
    return () => clearInterval(t)
  }, [])
  return <span className="header-date"><Calendar size={16} /> {text}</span>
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

  const [voiceJump, setVoiceJump] = useState(false)
  const drawer = useRef<HTMLDialogElement>(null)
  const main = useRef<HTMLDivElement>(null)
  useEffect(() => { main.current?.scrollTo(0, 0) }, [tab, advisor])
  // The phone menu is only for narrow screens: close it if the window is widened past that
  useEffect(() => {
    const wide = window.matchMedia('(min-width: 901px)')
    const close = () => { if (wide.matches) drawer.current?.close() }
    wide.addEventListener('change', close)
    return () => wide.removeEventListener('change', close)
  }, [])
  const navigation = (
    <div className="sidebar">
      <div className="brand">
        <span><Star size={21} fill="currentColor" /></span> StarRenewals
        <button className="mobile-toggle" aria-label="Close navigation" onClick={() => drawer.current?.close()}><X /></button>
      </div>
      {isAdmin && !!session.advisors?.length && (
        <div style={{ margin: '0 1rem 1rem' }}>
          <div style={{ fontSize: '0.75rem', color: '#bed1db', marginBottom: 6, fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em' }}>
            Viewing advisor
          </div>
          <select className="input-field" value={advisor} onChange={e => { drawer.current?.close(); onSelectAdvisor(e.target.value); setActiveTab('dashboard') }}>
            {session.advisors.map(a => <option key={a.id} value={a.id}>{a.name} ({a.id})</option>)}
          </select>
        </div>
      )}
      <nav aria-label="Main">
        <h3>Daily work</h3>
        {tabs.map(({ id, label, icon: Icon }) => (
          <div key={id}>
            {id === 'customers' && <h3>Records</h3>}
            {id === 'settings' && <h3>Tools</h3>}
            <button aria-current={tab === id ? 'page' : undefined}
              onClick={() => { setVoiceJump(false); setActiveTab(id); drawer.current?.close() }}>
              <Icon size={18} /> {label}
            </button>
          </div>
        ))}
      </nav>
      <div className="account">
        <span className="avatar">{(session.name || session.user).slice(0, 1).toUpperCase()}</span>
        <div><strong>{session.name || session.user}</strong><small>{isAdmin ? 'Administrator' : 'Insurance advisor'}</small></div>
        {!session.laptop && <button onClick={onLogout} aria-label="Log out" title={`Log out (${session.user})`}><LogOut size={17} /></button>}
      </div>
    </div>
  )

  return (
    <>
      <aside>{navigation}</aside>
      <dialog className="nav-drawer" ref={drawer}
        onClick={e => { if (e.target === e.currentTarget) drawer.current?.close() }}>{navigation}</dialog>
      <div className="main-content" ref={main}>
        <header className="topbar">
          <button className="mobile-toggle" aria-label="Open navigation" onClick={() => drawer.current?.showModal()}><Menu /></button>
          <h1>{tabs.find(t => t.id === tab)?.label}</h1>
          {tab !== 'admin' && viewing && <span className="badge badge-blue">Viewing {viewing.name}</span>}
          {hasWorkspace && tab !== 'admin' && <TestModeBadge />}
          <HeaderDate />
          {hasWorkspace && <RunBadge />}
        </header>

        <div className="page-container">
          {tab === 'dashboard' && <Dashboard onOpenSettings={() => setActiveTab('settings')}
            onOpenCustomers={f => { setCustomersFilter(f); setActiveTab('customers') }}
            onOpenMonth={m => { setMonthNav(prev => ({ month: m, seq: prev.seq + 1 })); setActiveTab('monthly') }} />}
          {tab === 'customers' && <CustomersPage filter={customersFilter} onFilter={setCustomersFilter} />}
          {tab === 'monthly' && <MonthlyRegister requestedMonth={monthNav.month} navSeq={monthNav.seq} />}
          {tab === 'calls' && <CallsPage onVoiceSettings={() => { setVoiceJump(true); setActiveTab('settings') }} onScrape={() => setActiveTab('dashboard')} />}
          {tab === 'schedules' && <RenewedSchedules />}
          {tab === 'notices' && <DataTable />}
          {tab === 'settings' && <SettingsPage voiceJump={voiceJump} />}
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
