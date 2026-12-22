/**
 * backend.tsx — one live connection to the backend, shared by every screen.
 *
 * The backend pushes two kinds of events on /api/events:
 *   status — run state, progress, counts, test mode (the single source of truth)
 *   log    — one log line; the browser resumes after the last id on reconnect
 * A refresh or a second tab therefore always shows the same state and log.
 */
import { createContext, useContext } from 'react'

export type Mode = 'notice' | 'reminder' | 'grace' | 'book'

export interface LastEvent {
  id: number
  type: 'scrape_done' | 'grace_done' | 'book_done' | 'send_done' | 'birthday_done' | 'schedules_done' | 'schedules_send_done' | 'dadlink_done' | 'failed' | 'partial' | 'stopped'
  mode: Mode
  phase: 'scrape' | 'send' | 'dadlink'
  message: string
  at: string
  batch_id?: string
  count?: number
  sent?: number
  not_sent?: number
}

export interface CsvSummary {
  total: number
  notices: number
  reminders: number
  pending: number
  sent: number
  not_sent: number
  run_label: string
  scraped_at: string
  pending_mode: 'notice' | 'reminder'
  pending_scraped_at: string
  version: number
}

export interface RunIssue {
  id: string
  at: string
  phase: string
  mode: string
  operation: string
  outcome: 'failed' | 'partial'
  title: string
  action: string
  version: string
  stage?: string
  portal_evidence?: { stage?: string, requested?: string, applied_period?: string, option_count?: number, radio_count?: number, apply_count?: number, selected?: boolean | null }[]
  result: {
    kind?: string
    inspected?: number
    ready?: number
    missing?: number
    selected?: number
    sent?: number
    not_sent?: number
    already_sent?: number
    unconfirmed?: number
    scan_complete?: boolean
    test_mode?: boolean
  }
  retry?: { filter_range: string, from_date: string, to_date: string, day: string } | null
}

export interface Status {
  running: boolean
  phase: 'scrape' | 'send' | 'dadlink' | null
  mode: Mode | null
  started_at: string | null
  progress: { done: number, total: number }
  stopping: boolean
  last_event: LastEvent | null
  run_issues?: RunIssue[]
  csv: CsvSummary
  safe_test_mode: boolean
  test_number: string
  // set while the portal login (OTP) or WhatsApp QR waits for a person
  attention: { screen: ScreenName, reason: string } | null
  screens: Record<ScreenName, boolean>   // is that server browser open right now?
  advisor: { id: string, name: string }  // whose workspace this is
  // last known login state, checked by the remote screen and by runs
  connections: Record<ScreenName, { state: ConnectionState, checked_at: string, expires?: string }>
  details_ready: boolean                 // name, phone and (in test mode) a test number are set
  checking: boolean                      // the daily health check is running
  health: Health                         // last health check ({} if never)
  update?: UpdateInfo | null             // desktop install only: installed / latest version
  sync?: SyncSummary | null              // desktop install only: sync between computers
}

export interface SyncSummary {
  on: boolean
  last?: string          // when the last sync round finished
  ok?: boolean
  error?: string
  computers?: string[]   // the other computers' names
}

export type ConnectionState = 'linked' | 'unlinked' | 'logged_in' | 'logged_out' | 'not_setup' | 'unknown'

export type ScreenName = 'portal' | 'whatsapp' | 'operator_whatsapp'

export interface UpdateInfo {
  source_copy?: boolean
  current: string
  latest: string
  available: boolean
  notes: string
  error: string
  checked_at: string
  installing: boolean
  configured: boolean
}

export type HealthStatus = 'ok' | 'needs_login' | 'needs_link' | 'broken' | 'skipped'
export interface Health {
  at?: string
  why?: string
  overall?: 'ok' | 'attention' | 'broken'
  parts?: Partial<Record<ScreenName, { status: HealthStatus, message: string }>>
  snapshots?: string[]
}

export interface LogLine {
  id: number
  tag: string
  text: string
}

export interface Backend {
  refreshKey: string
  refresh: () => void
  connected: boolean
  status: Status | null
  logs: LogLine[]
  clearLogs: () => void
}

export const BackendContext = createContext<Backend>({ refreshKey: '', refresh: () => {}, connected: false, status: null, logs: [], clearLogs: () => {} })

export const useBackend = () => useContext(BackendContext)
