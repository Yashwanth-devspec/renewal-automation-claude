/**
 * api.ts — central fetch wrapper for all calls to the local FastAPI backend.
 */

export const API_BASE = 'http://localhost:8000'

export function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  return fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers as Record<string, string> | undefined),
    },
  })
}

/**
 * Download the current renewals.csv export (e.g. Renewal_2026-10-25.csv).
 * Resolves only once the file content is in hand, so a run started right
 * after this can't clear the CSV before it is saved.
 */
export async function downloadCsv(): Promise<void> {
  const res = await apiFetch('/api/renewals/export')
  if (!res.ok) throw new Error('No renewals data to download')
  const disposition = res.headers.get('Content-Disposition') || ''
  const name = disposition.match(/filename="?([^";]+)"?/)?.[1] || 'renewals.csv'
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
