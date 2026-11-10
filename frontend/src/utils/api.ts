/**
 * api.ts — central fetch wrapper for all calls to the backend.
 *
 * In production the backend serves this dashboard, so calls go to the same
 * address (relative URLs). During development (`npm run dev` on :5173) they go
 * to the backend on :8000. The login cookie is sent with every call; a 401
 * means the session ended, so the app shows the login page again.
 */

export const API_BASE = import.meta.env.DEV ? 'http://localhost:8000' : ''

export const LOGGED_OUT_EVENT = 'sr:logged-out'

// The admin views one advisor's workspace at a time; every call says which.
// (An advisor's own login always reaches only their own workspace.)
let activeAdvisor = ''
export const setActiveAdvisor = (id: string) => { activeAdvisor = id }
export const eventsUrl = () =>
  `${API_BASE}/api/events${activeAdvisor ? `?advisor=${encodeURIComponent(activeAdvisor)}` : ''}`

export async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(activeAdvisor ? { 'X-Advisor': activeAdvisor } : {}),
      ...(options.headers as Record<string, string> | undefined),
    },
  })
  if (res.status === 401 && !path.startsWith('/api/auth/')) {
    window.dispatchEvent(new Event(LOGGED_OUT_EVENT))
  }
  return res
}

/** Upload one file (multipart). Returns the JSON reply, or throws with the server's message. */
export async function uploadFile(path: string, file: File): Promise<any> {
  const body = new FormData()
  body.append('file', file)
  const res = await fetch(`${API_BASE}${path}`, {
    method: 'POST', body, credentials: 'include',
    headers: activeAdvisor ? { 'X-Advisor': activeAdvisor } : {},   // no Content-Type: the browser sets the multipart boundary
  })
  if (res.status === 401) window.dispatchEvent(new Event(LOGGED_OUT_EVENT))
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || 'Upload failed')
  return data
}

/** Download a file the backend returns as an attachment, keeping its file name. */
async function downloadFrom(path: string, fallbackName: string, emptyMessage: string, advisor?: string): Promise<void> {
  const res = await apiFetch(path, advisor ? { headers: { 'X-Advisor': advisor } } : {})
  if (!res.ok) throw new Error(emptyMessage)
  const disposition = res.headers.get('Content-Disposition') || ''
  const name = disposition.match(/filename="?([^";]+)"?/)?.[1] || fallbackName
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/**
 * Download the current renewals.csv export (e.g. Renewal_2026-10-25.csv).
 * Resolves only once the file content is in hand, so a run started right
 * after this can't clear the CSV before it is saved.
 */
export const downloadCsv = () =>
  downloadFrom('/api/renewals/export', 'renewals.csv', 'No renewals data to download')

/**
 * Download the consolidated Print-Ready Bundle PDF containing Page 1 of every
 * customer's renewal notice, sorted chronologically date-wise.
 */
export const downloadPrintBundle = () =>
  downloadFrom('/api/renewals/print-bundle?download=true', 'Print_Notices_Bundle.pdf', 'No renewal notice PDFs available to bundle')

/** Download all renewal notice PDFs of the current list as one zip. */
export const downloadPdfs = () =>
  downloadFrom('/api/renewals/pdfs', 'Renewal_PDFs.zip', 'No renewal PDFs in the current list')

/** A failure snapshot (screenshot + page) as a zip — what to send when a website changed. */
export const downloadSnapshot = (name: string, advisor?: string) =>
  downloadFrom(`/api/snapshots/${encodeURIComponent(name)}`, `snapshot_${name}.zip`, 'That snapshot is no longer available', advisor)

/** An encrypted backup (admin) — opens only with the private backup key, kept off the server. */
export const downloadBackup = (name: string) =>
  downloadFrom(`/api/admin/backups/${encodeURIComponent(name)}`, name, 'That backup is no longer available')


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
