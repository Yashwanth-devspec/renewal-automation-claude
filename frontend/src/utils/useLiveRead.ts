import { useEffect, useEffectEvent, useState } from 'react'
import { apiFetch } from './api'
import { useBackend } from './backendState'

// Only GET requests here. Refreshing must never replay a send or discard a form.
export function useLiveRead<T>(path: string, apply: (data: T) => void, delay = 0, revision?: number) {
  const { refreshKey } = useBackend()
  const [failed, setFailed] = useState(false)
  const [loading, setLoading] = useState(false)
  const commit = useEffectEvent(apply)
  useEffect(() => {
    if (!path) { setLoading(false); setFailed(false); return }
    const controller = new AbortController()
    const { signal } = controller
    const timer = setTimeout(async () => {
      setLoading(true)
      const timeout = setTimeout(() => controller.abort('timeout'), 20000)
      try {
        const res = await apiFetch(path, { signal, cache: 'no-store' })
        if (!res.ok) throw new Error('Read failed')
        const data = await res.json()
        if (!signal.aborted) { commit(data); setFailed(false) }
      } catch {
        if (!signal.aborted || signal.reason === 'timeout') setFailed(true)
      } finally {
        clearTimeout(timeout)
        if (!signal.aborted || signal.reason === 'timeout') setLoading(false)
      }
    }, delay)
    return () => { clearTimeout(timer); controller.abort() }
  }, [path, delay, refreshKey, revision])
  return { failed, loading }
}
