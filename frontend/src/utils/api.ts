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
 * Download the current renewals.csv export (or saved month export, e.g. ?month=2026-12).
 * Resolves only once the file content is in hand, so a run started right
 * after this can't clear the CSV before it is saved.
 */
export const downloadCsv = (month?: string) =>
  downloadFrom(
    `/api/renewals/export${month ? `?month=${encodeURIComponent(month)}` : ''}`,
    month ? `Renewals_${month}.csv` : 'renewals.csv',
    'No renewals data to download',
  )

/**
 * Download the consolidated Print-Ready Bundle PDF containing Page 1 of every
 * customer's renewal notice, sorted chronologically date-wise.
 */
export const downloadPrintBundle = (month?: string) =>
  downloadFrom(
    `/api/renewals/print-bundle?download=true${month ? `&month=${encodeURIComponent(month)}` : ''}`,
    'Print_Notices_Bundle.pdf',
    'No renewal notice PDFs available to bundle',
  )

/** Download all renewal notice PDFs of the current list (or saved month), as one zip. */
export const downloadPdfs = (month?: string) =>
  downloadFrom(
    `/api/renewals/pdfs${month ? `?month=${encodeURIComponent(month)}` : ''}`,
    month ? `Renewal_PDFs_${month}.zip` : 'Renewal_PDFs.zip',
    'No renewal PDFs in this selection',
  )

/** Open a single customer's saved Renewal Notice PDF inline in a new browser tab. */
export async function openRenewalPdf(policyNo: string): Promise<void> {
  const res = await apiFetch(`/api/renewals/pdf/${encodeURIComponent(policyNo)}`)
  if (!res.ok) {
    let msg = 'Renewal notice PDF not found'
    try {
      const err = await res.json()
      if (err.detail) msg = err.detail
    } catch {}
    throw new Error(msg)
  }
  const url = URL.createObjectURL(await res.blob())
  // With noopener the browser can return null even when a tab was opened.
  const link = document.createElement('a')
  link.href = url
  link.target = '_blank'
  link.rel = 'noopener'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

export type ManualStatus = 'renewed' | 'not_renewed' | 'pending' | ''

/** Mark a policy in Monthly Register as Renewed (green), Not Renewed (red), or Pending. */
export async function setPolicyManualStatus(policyNo: string, manualStatus: ManualStatus): Promise<void> {
  const res = await apiFetch(`/api/renewals/policy/${encodeURIComponent(policyNo)}/status`, {
    method: 'PATCH',
    body: JSON.stringify({ manual_status: manualStatus }),
  })
  if (!res.ok) {
    let msg = 'Could not update policy status'
    try {
      const err = await res.json()
      if (err.detail) msg = err.detail
    } catch {}
    throw new Error(msg)
  }
}

export interface AddonToggleResponse {
  status: string
  policy_no: string
  exclude_addon: boolean
  premium: string
  total_premium: string
  addon_premium: string
  base_premium: string
}

/** Toggle optional Add-on Premium for a policy (unticked = exclude add-on, base premium only). */
export async function setPolicyAddonToggle(policyNo: string, excludeAddon: boolean): Promise<AddonToggleResponse> {
  const res = await apiFetch(`/api/renewals/policy/${encodeURIComponent(policyNo)}/addon`, {
    method: 'PATCH',
    body: JSON.stringify({ exclude_addon: excludeAddon }),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || 'Could not update add-on option')
  return data
}

/** A failure snapshot (screenshot + page) as a zip — what to send when a website changed. */
export const downloadSnapshot = (name: string, advisor?: string) =>
  downloadFrom(`/api/snapshots/${encodeURIComponent(name)}`, `snapshot_${name}.zip`, 'That snapshot is no longer available', advisor)

/** An encrypted backup (admin) — opens only with the private backup key, kept off the server. */
export const downloadBackup = (name: string) =>
  downloadFrom(`/api/admin/backups/${encodeURIComponent(name)}`, name, 'That backup is no longer available')


export type PortfolioFormat = 'pdf' | 'xlsx' | 'html'
export type PortfolioMode = 'due' | 'renewed'

/**
 * Generate and download a family portfolio statement (Single-Scroll PDF, Excel Breakdown, or Web HTML).
 */
export async function generatePortfolio(
  policyNos: string[],
  title: string,
  format: PortfolioFormat = 'pdf',
  portfolioMode: PortfolioMode = 'due',
): Promise<void> {
  const res = await apiFetch('/api/renewals/generate-portfolio', {
    method: 'POST',
    body: JSON.stringify({ policy_nos: policyNos, title, format, portfolio_mode: portfolioMode }),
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
  const name = disposition.match(/filename="?([^";]+)"?/)?.[1] || `Portfolio.${format}`
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export interface RenewedScheduleRow {
  policy_no: string
  current_policy_no: string
  name: string
  product_type: string
  mobile: string
  premium: string
  sum_insured: string
  cumulative_bonus: string
  renewed_date: string
  from_date: string
  to_date: string
  expiry_date: string
  has_schedule_pdf: boolean
  schedule_sent_at: string
  preview_message: string
  schedule_warnings?: string[]
}

export async function fetchScheduleRows(): Promise<RenewedScheduleRow[]> {
  const res = await apiFetch('/api/schedules')
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || 'Could not load renewed schedules')
  return data.rows || []
}

export async function startScheduleFetch(opts: {
  filter_range?: string
  from_date?: string
  to_date?: string
  force?: boolean
  fallback_policies?: Record<string, unknown>[]
}): Promise<{ status: string; message?: string }> {
  const res = await apiFetch('/api/schedules/fetch', {
    method: 'POST',
    body: JSON.stringify(opts),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || data.message || 'Could not start schedule fetch')
  return data
}

export interface SchedulePreviewResponse {
  policy_count: number
  group_count: number
  has_grouped: boolean
  already_sent: {
    policy_no: string
    current_policy_no: string
    name: string
    mobile: string
    schedule_sent_at: string
  }[]
  groups: { mobile: string; count: number; names: string[]; policies: string[] }[]
  preview_message: string
}

export async function previewScheduleSend(policyNos: string[], forceResend = false): Promise<SchedulePreviewResponse> {
  const res = await apiFetch('/api/schedules/preview', {
    method: 'POST',
    body: JSON.stringify({ policy_nos: policyNos, force_resend: forceResend }),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || 'Could not build send preview')
  return data
}

export async function sendScheduleMessages(policyNos: string[], forceResend = false): Promise<{ status: string; count?: number }> {
  const res = await apiFetch('/api/schedules/send', {
    method: 'POST',
    body: JSON.stringify({ policy_nos: policyNos, force_resend: forceResend }),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.detail || 'Could not start sending Policy Schedules')
  return data
}

export async function openSchedulePdf(policyNo: string): Promise<void> {
  const res = await apiFetch(`/api/schedules/pdf/${encodeURIComponent(policyNo)}`)
  if (!res.ok) {
    const d = await res.json().catch(() => ({}))
    throw new Error(d.detail || 'Policy Schedule PDF not found')
  }
  const url = URL.createObjectURL(await res.blob())
  window.open(url, '_blank', 'noopener')
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

/** Voice calling: the backend relays /api/voice/* to the cloud helper. Never throws. */
export type VoiceReply<T> = { ok: boolean, status: number, data: T, error: string }
export async function voice<T = Record<string, unknown>>(path: string, method = 'GET', body?: unknown): Promise<VoiceReply<T>> {
  try {
    const res = await apiFetch(`/api/voice${path}`, { method, ...(body !== undefined ? { body: JSON.stringify(body) } : {}) })
    const data = await res.json().catch(() => null)
    if (!data || typeof data !== 'object') return { ok: false, status: res.status, data: {} as T, error: 'Invalid voice response' }
    const error = res.ok ? '' : String(data?.error || data?.detail || `Failed (${res.status})`)
    return { ok: res.ok, status: res.status, data: data as T, error }
  } catch {
    return { ok: false, status: 0, data: {} as T, error: 'Could not reach the app' }
  }
}
