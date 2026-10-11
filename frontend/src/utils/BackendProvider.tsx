/** Opens the single live connection (see backendState.ts) and shares it with every screen. */
import { useEffect, useState, type ReactNode } from 'react'
import { API_BASE } from './api'
import { BackendContext, type LogLine, type Status } from './backendState'

const MAX_LINES = 2000

export function BackendProvider({ children }: { children: ReactNode }) {
  const [connected, setConnected] = useState(false)
  const [status, setStatus] = useState<Status | null>(null)
  const [logs, setLogs] = useState<LogLine[]>([])

  useEffect(() => {
    // EventSource reconnects by itself and sends Last-Event-ID, so no line is lost or repeated
    const es = new EventSource(`${API_BASE}/api/events`, { withCredentials: true })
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
    return () => es.close()
  }, [])

  return (
    <BackendContext.Provider value={{ connected, status, logs, clearLogs: () => setLogs([]) }}>
      {children}
    </BackendContext.Provider>
  )
}

