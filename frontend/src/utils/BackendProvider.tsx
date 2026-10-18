/** Opens the single live connection (see backendState.ts) and shares it with every screen. */
import { useEffect, useState, type ReactNode } from 'react'
import { eventsUrl } from './api'
import { BackendContext, type LogLine, type Status } from './backendState'

const MAX_LINES = 2000

export function BackendProvider({ children }: { children: ReactNode }) {
  const [connected, setConnected] = useState(false)
  // Only the newest dashboard tab stays live. Each live tab holds one connection open, and
  // Chrome allows just 6 per site — old tabs piling up (every update opens one) would
  // leave the newest one "offline". An older tab steps aside, like WhatsApp Web does.
  const [standby, setStandby] = useState(false)
  const [status, setStatus] = useState<Status | null>(null)
  const [logs, setLogs] = useState<LogLine[]>([])

  useEffect(() => {
    // EventSource reconnects by itself and sends Last-Event-ID, so no line is lost or repeated
    const es = new EventSource(eventsUrl(), { withCredentials: true })
    es.onopen = () => setConnected(true)
    es.onerror = () => setConnected(false)
    es.addEventListener('status', (e) => setStatus(JSON.parse((e as MessageEvent).data)))
    es.addEventListener('log', (e) => {
      const line: LogLine = JSON.parse((e as MessageEvent).data)
      setLogs(prev => {
        if (prev.length && prev[prev.length - 1].id >= line.id) return prev
        const next = [...prev, line]
        return next.length > MAX_LINES ? next.slice(-MAX_LINES) : next
      })
    })
    let channel: BroadcastChannel | null = null
    try {
      channel = new BroadcastChannel('star-renewals-dashboard')
      channel.onmessage = (e) => {
        if (e.data === 'opened') { es.close(); setConnected(false); setStandby(true) }
      }
      channel.postMessage('opened')       // tell older tabs to step aside
    } catch { /* very old browser: every tab stays live */ }
    return () => { es.close(); channel?.close() }
  }, [])

  if (standby) {
    return (
      <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', background: 'var(--bg, #111214)',
                    color: 'var(--text, #f2f3f5)', padding: 16, textAlign: 'center' }}>
        <div style={{ display: 'grid', gap: 12, maxWidth: 420 }}>
          <div style={{ fontSize: '1.3rem', fontWeight: 600 }}>Star Renewals is open in another tab</div>
          <div style={{ color: 'var(--text-muted, #b5bac1)' }}>
            Only one tab stays connected. Close this one, or use the dashboard here instead.
          </div>
          <div><button className="premium-btn" onClick={() => window.location.reload()}>Use here</button></div>
        </div>
      </div>
    )
  }

  return (
    <BackendContext.Provider value={{ connected, status, logs, clearLogs: () => setLogs([]) }}>
      {children}
    </BackendContext.Provider>
  )
}

