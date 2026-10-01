import { useState, useEffect, useRef } from 'react'
import { motion } from 'framer-motion'
import { Send, Bell, StopCircle, FileText, Download, AlertTriangle } from 'lucide-react'
import ReviewModal from './ReviewModal'
import SendLog from './SendLog'

export default function Dashboard() {
  const [error, setError] = useState<string | null>(null)
  const [stats, setStats] = useState({ total: 0, notices: 0, reminders: 0, pending: 0, running: false })
  const [fromDate, setFromDate] = useState(new Date().toISOString().split('T')[0])
  const [toDate, setToDate] = useState(new Date().toISOString().split('T')[0])
  const [logs, setLogs] = useState<string[]>([])
  const [showReviewModal, setShowReviewModal] = useState(false)
  const [showPendingModal, setShowPendingModal] = useState(false)
  const [pendingCount, setPendingCount] = useState(0)
  const [pendingCustomers, setPendingCustomers] = useState<any[]>([])
  const [showSendLog, setShowSendLog] = useState(false)
  const [sendingPhase2, setSendingPhase2] = useState(false)
  const [sendDone, setSendDone] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [graceDone, setGraceDone] = useState(false)   // shown after grace scrape
  // isRunning is set to true IMMEDIATELY when the user clicks a run button.
  // stats.running comes from polling (5s lag) — too slow to show the Stop button instantly.
  const [isRunning, setIsRunning] = useState(false)
  // Store the dates AND mode that triggered scraping so the modal can pass them to phase2
  const pendingDates = useRef({ from: fromDate, to: toDate })
  const pendingMode  = useRef<'notice' | 'reminder'>('notice')

  const logsEndRef = useRef<HTMLDivElement>(null)

  const fetchStats = async () => {
    try {
      const res = await fetch('http://localhost:8000/api/stats')
      const data = await res.json()
      setStats(data)
      setError(null)
    } catch (e) {
      setError("Cannot reach backend. Make sure the Python server is running on port 8000.")
    }
  }

  const checkPending = async () => {
    try {
      const res = await fetch('http://localhost:8000/api/renewals/pending')
      const data = await res.json()
      setPendingCount(data.count || 0)
      setPendingCustomers(data.customers || [])
    } catch (e) {
      console.error('Failed to check pending:', e)
    }
  }

  useEffect(() => {
    fetchStats()
    const interval = setInterval(fetchStats, 5000)
    return () => clearInterval(interval)
  }, [])

  useEffect(() => {
    // Check immediately on mount
    checkPending()

    // Poll every 30 seconds
    const interval = setInterval(checkPending, 30000)
    return () => clearInterval(interval)
  }, [])

  useEffect(() => {
    const eventSource = new EventSource('http://localhost:8000/api/logs')
    eventSource.onmessage = (e) => {
      const raw: string = e.data

      // Detect SCRAPE_DONE signal from backend
      if (raw.includes('SCRAPE_DONE:')) {
        const match = raw.match(/SCRAPE_DONE:\d+:(notice|reminder)/)
        if (match && match[1]) {
          pendingMode.current = match[1] as 'notice' | 'reminder'
        }
        setIsRunning(false)
        setStopping(false)
        setShowReviewModal(true)
        checkPending()
        return
      }

      // Detect GRACE_DONE signal — scrape only, show Download CSV button
      if (raw.includes('GRACE_DONE:')) {
        setIsRunning(false)
        setStopping(false)
        setGraceDone(true)
        return
      }

      // Detect SEND_DONE signal from backend
      if (raw.includes('SEND_DONE')) {
        setIsRunning(false)
        setSendingPhase2(false)
        setSendDone(true)
        setStopping(false)
        setShowSendLog(true)
        setPendingCount(0)
        setPendingCustomers([])
        setShowPendingModal(false)
        fetchStats()
        setTimeout(checkPending, 2000)
        return
      }

      setLogs(prev => [...prev, raw])
    }
    return () => eventSource.close()
  }, [])

  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [logs])

  const handleRun = async (mode: 'notice' | 'reminder' | 'grace') => {
    setSendDone(false)
    setShowSendLog(false)
    setStopping(false)
    setGraceDone(false)
    setIsRunning(true)
    pendingDates.current = { from: fromDate, to: toDate }
    if (mode !== 'grace') pendingMode.current = mode as 'notice' | 'reminder'
    try {
      await fetch('http://localhost:8000/api/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        // Grace mode sends dummy dates — backend ignores them for grace
        body: JSON.stringify({ mode, from_date: fromDate, to_date: toDate })
      })
      fetchStats()
    } catch (e) {
      setIsRunning(false)
      console.error('Run request failed', e)
    }
  }

  const handleStop = async () => {
    setStopping(true)
    try {
      await fetch('http://localhost:8000/api/stop', { method: 'POST' })
    } catch (e) {
      console.error('Stop request failed', e)
    }
    fetchStats()
  }

  // Called by ReviewModal after phase2 has been kicked off
  const handleSendStarted = () => {
    setShowReviewModal(false)
    setSendingPhase2(true)
    fetchStats()
  }

  const getLogColor = (tag: string) => {
    if (tag === 'ok') return '#23a559'
    if (tag === 'err') return '#da373c'
    if (tag === 'warn') return '#f59e0b'
    if (tag === 'scrape_done') return '#5865f2'
    if (tag === 'grace_done') return '#f97316'
    if (tag === 'send_done') return '#23a559'
    return '#8b949e'
  }

  return (
    <>
      {error && (
        <div style={{
          background: "#fee2e2",
          border: "1px solid #ef4444",
          borderRadius: "8px",
          padding: "12px 16px",
          marginBottom: "16px",
          color: "#991b1b",
          fontWeight: 500
        }}>
          ⚠️ {error}
        </div>
      )}

      {/* Review Modal — shown after SCRAPE_DONE event or when Send Pending Notices is clicked */}
      {(showReviewModal || showPendingModal) && (
        <ReviewModal
          fromDate={pendingDates.current.from}
          toDate={pendingDates.current.to}
          mode={pendingMode.current}     // P1 FIX: pass the actual mode
          initialCustomers={showPendingModal ? pendingCustomers : undefined}
          onClose={() => {
            setShowReviewModal(false)
            setShowPendingModal(false)
          }}
          onSendStarted={() => {
            setShowReviewModal(false)
            setShowPendingModal(false)
            handleSendStarted()
          }}
        />
      )}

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
          <div style={{ display: 'flex', gap: '0.75rem', alignItems: 'center' }}>
            {sendDone && (
              <button
                className="outline-btn"
                style={{ fontSize: '0.82rem', padding: '0.4rem 1rem', display: 'flex', alignItems: 'center', gap: '6px' }}
                onClick={() => setShowSendLog(v => !v)}
              >
                <FileText size={15} /> {showSendLog ? 'Hide' : 'View'} Send Log
              </button>
            )}
          </div>
        </div>

        {/* Sending-in-progress banner */}
        {sendingPhase2 && !stats.running && (
          <div style={{ background: 'rgba(88,101,242,0.12)', border: '1px solid #5865f240', borderRadius: '8px', padding: '0.75rem 1.25rem', marginBottom: '1.5rem', display: 'flex', alignItems: 'center', gap: '10px', color: '#93a4f8', fontSize: '0.9rem' }}>
            <div style={{ width: 10, height: 10, borderRadius: '50%', background: '#5865f2', animation: 'pulse 1.5s infinite' }} />
            WhatsApp sending in progress… check the Live Log below.
          </div>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '1.5rem', marginBottom: '2.5rem' }}>

          {/* Step 1: Send Renewal Notices */}
          <div className="glass-card" style={{ padding: '1.5rem', display: 'flex', flexDirection: 'column' }}>
            <div style={{ display: 'inline-block', background: '#e0e7ff', color: '#4338ca', padding: '4px 12px', borderRadius: '16px', fontSize: '0.8rem', fontWeight: 600, marginBottom: '1rem', alignSelf: 'flex-start' }}>
              Step 1 · once a month
            </div>
            <h4 style={{ fontSize: '1.15rem', marginBottom: '0.75rem', fontWeight: 600 }}>Send Renewal Notices</h4>
            <p style={{ color: 'var(--text-muted)', fontSize: '0.95rem', marginBottom: '0.75rem', lineHeight: 1.5, flex: 1 }}>
              Scrapes the portal, downloads PDFs. You'll review and confirm each customer before sending.
            </p>
            <div style={{ color: '#5865f2', fontSize: '0.8rem', marginBottom: '1.25rem', display: 'flex', alignItems: 'center', gap: '5px' }}>
              <span style={{ background: '#5865f220', padding: '2px 8px', borderRadius: '4px', fontWeight: 600 }}>✋ Review gate before WhatsApp</span>
            </div>
            <button className="outline-btn" disabled={isRunning || stats.running || sendingPhase2} onClick={() => handleRun('notice')}>
              <Send size={18} /> Send Renewal Notices
            </button>

            {pendingCount > 0 && !isRunning && (
              <div style={{
                marginTop: "16px",
                padding: "16px",
                background: "#1a1200",
                border: "2px solid #d97706",
                borderRadius: "12px",
              }}>
                <p style={{
                  color: "#fbbf24", 
                  margin: "0 0 12px 0", 
                  fontWeight: 600,
                  fontSize: "15px"
                }}>
                  📋 {pendingCount} customer(s) scraped but notices not sent yet
                </p>
                <button
                  onClick={() => setShowPendingModal(true)}
                  style={{
                    background: "#d97706",
                    color: "white",
                    border: "none",
                    borderRadius: "8px",
                    padding: "12px 20px",
                    fontWeight: 700,
                    cursor: "pointer",
                    width: "100%",
                    fontSize: "14px"
                  }}
                >
                  📤 Send Pending Notices ({pendingCount})
                </button>
              </div>
            )}
          </div>

          {/* Step 2: Send Reminders */}
          <div className="glass-card" style={{ padding: '1.5rem', display: 'flex', flexDirection: 'column' }}>
            <div style={{ display: 'inline-block', background: '#dcfce7', color: '#166534', padding: '4px 12px', borderRadius: '16px', fontSize: '0.8rem', fontWeight: 600, marginBottom: '1rem', alignSelf: 'flex-start' }}>
              Step 2 · ~15 days later
            </div>
            <h4 style={{ fontSize: '1.15rem', marginBottom: '0.75rem', fontWeight: 600 }}>Send Reminders</h4>
            <p style={{ color: 'var(--text-muted)', fontSize: '0.95rem', marginBottom: '2rem', lineHeight: 1.5, flex: 1 }}>
              Re-checks the portal for unpaid policies and sends a text-only reminder to customers who haven't renewed.
            </p>
            <button className="outline-btn" disabled={isRunning || stats.running || sendingPhase2} onClick={() => handleRun('reminder')}>
              <Bell size={18} /> Send Reminders
            </button>
          </div>

          {/* Grace Period: scrape-only, no WhatsApp */}
          <div className="glass-card" style={{ padding: '1.5rem', display: 'flex', flexDirection: 'column', border: graceDone ? '1px solid #f9731640' : undefined }}>
            <div style={{ display: 'inline-block', background: '#fff7ed', color: '#c2410c', padding: '4px 12px', borderRadius: '16px', fontSize: '0.8rem', fontWeight: 600, marginBottom: '1rem', alignSelf: 'flex-start' }}>
              Grace Period · scrape only
            </div>
            <h4 style={{ fontSize: '1.15rem', marginBottom: '0.75rem', fontWeight: 600, display: 'flex', alignItems: 'center', gap: '6px' }}>
              <AlertTriangle size={16} color="#f97316" /> Grace Period Policies
            </h4>
            <p style={{ color: 'var(--text-muted)', fontSize: '0.95rem', marginBottom: '1.25rem', lineHeight: 1.5, flex: 1 }}>
              Scrapes all policies on the Grace tab — no date range needed. Downloads a CSV with expiry, grace expiry, premium, DOB, and mobile. No WhatsApp sending.
            </p>
            <button
              className="outline-btn"
              style={{ borderColor: '#f97316', color: '#f97316' }}
              disabled={isRunning || stats.running || sendingPhase2}
              onClick={() => handleRun('grace')}
            >
              <AlertTriangle size={18} /> Scrape Grace Period
            </button>

            {/* Download CSV button — shown after grace scrape completes */}
            {graceDone && (
              <a
                href="http://localhost:8000/api/renewals/export"
                download
                style={{
                  marginTop: '12px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: '8px',
                  background: '#f97316',
                  color: 'white',
                  border: 'none',
                  borderRadius: '8px',
                  padding: '10px 16px',
                  fontWeight: 700,
                  fontSize: '0.9rem',
                  textDecoration: 'none',
                  cursor: 'pointer',
                }}
              >
                <Download size={16} /> Download Grace Period CSV
              </a>
            )}
          </div>

        </div>

        {/* Full-width Stop button — shown whenever automation is active */}
        {(isRunning || stats.running || sendingPhase2) && (
          <button
            onClick={handleStop}
            disabled={stopping}
            style={{
              width: '100%',
              marginTop: '8px',
              marginBottom: '1.5rem',
              padding: '12px',
              background: stopping ? '#6b7280' : '#dc2626',
              color: 'white',
              border: 'none',
              borderRadius: '8px',
              fontSize: '14px',
              fontWeight: 700,
              cursor: stopping ? 'not-allowed' : 'pointer',
              letterSpacing: '0.5px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '8px',
              transition: 'background 0.2s',
            }}
          >
            <StopCircle size={18} />
            {stopping ? '⏳ Stopping after current customer...' : '⛔ STOP AUTOMATION'}
          </button>
        )}

        {/* Send Log (shown after send completes) */}
        {showSendLog && <SendLog />}

        {/* Console */}
        <h3 style={{ color: 'var(--text-muted)', fontSize: '0.85rem', marginBottom: '1rem', fontWeight: 600, textTransform: 'uppercase', letterSpacing: '0.05em' }}>LIVE LOG</h3>
        <div className="console-container">
          <div className="console-header">
            <div style={{ color: '#f2f3f5', fontSize: '0.9rem', fontWeight: 500 }}>{'>'}_  Output console</div>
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
    </>
  )
}
