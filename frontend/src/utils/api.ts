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

/**
 * Download the consolidated Print-Ready Bundle PDF containing Page 1 of every
 * customer's renewal notice, sorted chronologically date-wise.
 */
export async function downloadPrintBundle(): Promise<void> {
  const res = await apiFetch('/api/renewals/print-bundle?download=true')
  if (!res.ok) {
    let msg = 'Failed to generate print bundle'
    try {
      const err = await res.json()
      if (err.detail) msg = err.detail
    } catch {}
    throw new Error(msg)
  }
  const disposition = res.headers.get('Content-Disposition') || ''
  const name = disposition.match(/filename="?([^";]+)"?/)?.[1] || 'Print_Notices_Bundle.pdf'
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/**
 * Generate and download a family portfolio HTML for selected policy numbers.
 */
export async function generatePortfolio(policyNos: string[], title: string): Promise<void> {
  const res = await apiFetch('/api/renewals/generate-portfolio', {
    method: 'POST',
    body: JSON.stringify({ policy_nos: policyNos, title }),
  })
  if (!res.ok) {
    let msg = 'Failed to generate portfolio'
    try {
      const err = await res.json()
      if (err.detail) msg = err.detail
    } catch {}
    throw new Error(msg)
  }
  const disposition = res.headers.get('Content-Disposition') || ''
  const name = disposition.match(/filename="?([^";]+)"?/)?.[1] || 'Portfolio.html'
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
