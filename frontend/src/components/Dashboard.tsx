import { useState, useEffect, useRef } from 'react'
import { motion } from 'framer-motion'
import { Send, Bell, StopCircle } from 'lucide-react'

export default function Dashboard() {
  const [stats, setStats] = useState({ total: 0, notices: 0, reminders: 0, pending: 0, running: false })
  const [fromDate, setFromDate] = useState(new Date().toISOString().split('T')[0])
  const [toDate, setToDate] = useState(new Date().toISOString().split('T')[0])
  const [logs, setLogs] = useState<string[]>([])
  
  const logsEndRef = useRef<HTMLDivElement>(null)

  const fetchStats = async () => {
    try {
      const res = await fetch('http://localhost:8000/api/stats')
      const data = await res.json()
      setStats(data)
    } catch (e) {}
  }

  useEffect(() => {
    fetchStats()
    const interval = setInterval(fetchStats, 5000)
    return () => clearInterval(interval)
  }, [])

  useEffect(() => {
    const eventSource = new EventSource('http://localhost:8000/api/logs')
    eventSource.onmessage = (e) => {
      setLogs(prev => [...prev, e.data])
    }
    return () => eventSource.close()
  }, [])

  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [logs])

  const handleRun = async (mode: 'notice' | 'reminder') => {
    await fetch('http://localhost:8000/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode, from_date: fromDate, to_date: toDate })
    })
    fetchStats()
  }

  const handleStop = async () => {
    await fetch('http://localhost:8000/api/stop', { method: 'POST' })
    fetchStats()
  }

  const getLogColor = (tag: string) => {
    if (tag === 'ok') return '#23a559'
    if (tag === 'err') return '#da373c'
    if (tag === 'warn') return '#f59e0b'
    return '#8b949e'
  }

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      
      {/* Stats Row */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: '1.25rem', marginBottom: '2.5rem' }}>
        {[
          { label: 'Total', value: stats.total, color: '#f2f3f5', icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg> },
          { label: 'Notices sent', value: stats.notices, color: '#5865f2', icon: <Send size={16} /> },
          { label: 'Reminders sent', value: stats.reminders, color: '#23a559', icon: <Bell size={16} /> },
          { label: 'Pending', value: stats.pending, color: '#f59e0b', icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg> },
        ].map(s => (
          <div key={s.label} className="glass-card stat-card">
            <div className="stat-header">
              {s.icon} {s.label}
            </div>
            <div className="stat-value" style={{ color: s.color }}>{s.value}</div>
          </div>
        ))}
      </div>

      {/* Renewal Period */}
      <h3 style={{ color: 'var(--text-muted)', fontSize: '0.85rem', marginBottom: '1rem', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em' }}>RENEWAL PERIOD</h3>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1.5rem', marginBottom: '2.5rem' }}>
        <div>
          <label style={{ display: 'block', marginBottom: '0.5rem', color: 'var(--text-main)', fontSize: '0.9rem', fontWeight: 500 }}>From date</label>
          <input type="date" className="input-field" value={fromDate} onChange={e => setFromDate(e.target.value)} />
        </div>
        <div>
          <label style={{ display: 'block', marginBottom: '0.5rem', color: 'var(--text-main)', fontSize: '0.9rem', fontWeight: 500 }}>To date</label>
          <input type="date" className="input-field" value={toDate} onChange={e => setToDate(e.target.value)} />
        </div>
      </div>

      {/* Workflows */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
        <h3 style={{ color: 'var(--text-muted)', fontSize: '0.85rem', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em', margin: 0 }}>RUN WORKFLOW</h3>
        {stats.running && (
           <button className="premium-btn danger" style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '0.4rem 1rem', fontSize: '0.85rem' }} onClick={handleStop}>
             <StopCircle size={16} /> Stop Execution
           </button>
        )}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: '1.5rem', marginBottom: '2.5rem' }}>
        <div className="glass-card" style={{ padding: '1.5rem', display: 'flex', flexDirection: 'column' }}>
          <div style={{ display: 'inline-block', background: '#e0e7ff', color: '#4338ca', padding: '4px 12px', borderRadius: '16px', fontSize: '0.8rem', fontWeight: 600, marginBottom: '1rem', alignSelf: 'flex-start' }}>
            Step 1 · once a month
          </div>
          <h4 style={{ fontSize: '1.15rem', marginBottom: '0.75rem', fontWeight: 600 }}>Send Renewal Notices</h4>
          <p style={{ color: 'var(--text-muted)', fontSize: '0.95rem', marginBottom: '2rem', lineHeight: 1.5, flex: 1 }}>
            Scrapes the portal, downloads PDFs, and sends each customer their renewal notice with PDF attached.
          </p>
          <button className="outline-btn" disabled={stats.running} onClick={() => handleRun('notice')}>
            <Send size={18} /> Send Renewal Notices
          </button>
        </div>

        <div className="glass-card" style={{ padding: '1.5rem', display: 'flex', flexDirection: 'column' }}>
          <div style={{ display: 'inline-block', background: '#dcfce7', color: '#166534', padding: '4px 12px', borderRadius: '16px', fontSize: '0.8rem', fontWeight: 600, marginBottom: '1rem', alignSelf: 'flex-start' }}>
            Step 2 · ~15 days later
          </div>
          <h4 style={{ fontSize: '1.15rem', marginBottom: '0.75rem', fontWeight: 600 }}>Send Reminders</h4>
          <p style={{ color: 'var(--text-muted)', fontSize: '0.95rem', marginBottom: '2rem', lineHeight: 1.5, flex: 1 }}>
            Re-checks the portal for unpaid policies and sends a text-only reminder to customers who haven't renewed.
          </p>
          <button className="outline-btn" disabled={stats.running} onClick={() => handleRun('reminder')}>
            <Bell size={18} /> Send Reminders
          </button>
        </div>
      </div>

      {/* Console */}
      <h3 style={{ color: 'var(--text-muted)', fontSize: '0.85rem', marginBottom: '1rem', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em' }}>LIVE LOG</h3>
      <div className="console-container">
        <div className="console-header">
          <div style={{ color: '#f2f3f5', fontSize: '0.9rem', fontWeight: 500 }}>{'>_'} Output console</div>
          <button style={{ background: 'transparent', border: 'none', color: '#b5bac1', cursor: 'pointer', fontSize: '0.85rem' }} onClick={() => setLogs([])}>
            Clear
          </button>
        </div>
        <div className="console-body">
          {logs.length === 0 && <div style={{ color: '#4f545c' }}>[00:00:00] Ready. Pick a date range, then choose Send Renewal Notices or Send Reminders.</div>}
          {logs.map((log, i) => {
            const [tag, ...rest] = log.split('|')
            const content = rest.join('|')
            return <div key={i} style={{ color: getLogColor(tag), marginBottom: '2px' }}>{content}</div>
          })}
          <div ref={logsEndRef} />
        </div>
      </div>

    </motion.div>
  )
}
