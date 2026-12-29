// Shared by the Calls page and its parts: what the cloud helper says about a customer, and how it is shown.

/** One earlier call, in the Worker's words (cloud/src/history.ts), so every screen says the same thing. */
export type Attempt = { at: string, kind: string, remark: string, seconds: number | null, try_no: number | null }
export type CallHistory = { attempts: Attempt[], dialled: number, missed: number, greeting_cuts: number, answer: string | null, last: string | null, remark: string }
/** Sent by Worker version 3. Absent from an older one, which then shows everyone as before. */
export type PlanInfo = {
  group?: 'not_connected' | 'to_call' | 'not_now', history?: CallHistory, tries?: number, max_tries?: number,
  ready_at?: string | null, promise_passed?: string | null,
}
export type PlanPolicy = PlanInfo & {
  policy_no: string, name: string, mobile: string, product?: string, to_date?: string, premium?: string, reason?: string,
  portal_seen_at?: string | null, portal_age_days?: number | null,
}

/** Tries the calls make on their own. Later ones happen only when the operator picks them. */
export const AUTO_TRIES = 3
/** The Worker's limit; one that does not say it stops at 3. */
export const maxTries = (rows: { max_tries?: number }[]) => rows.find(r => r.max_tries)?.max_tries ?? AUTO_TRIES

export function contactGroups<T extends { mobile?: string, policy_no: string }>(rows: T[]): T[][] {
  const groups = new Map<string, T[]>()
  for (const row of rows) {
    const digits = row.mobile?.replace(/\D/g, '') ?? ''
    const key = digits.length === 12 && digits.startsWith('91') ? digits.slice(2) : digits.length === 10 ? digits : row.policy_no
    groups.set(key, [...(groups.get(key) ?? []), row])
  }
  return [...groups.values()]
}
export const groupName = (rows: { name: string }[]) => [...new Set(rows.map(r => r.name))].join(' / ')
export const totalPremium = (rows: { premium?: string }[]) => rows.reduce((sum, r) => sum + (Number((r.premium ?? '').replace(/[,₹\s]/g, '')) || 0), 0)

export const rupees = (v: string | number) => {
  const n = Number(String(v).replace(/[,₹\s]/g, ''))
  return Number.isFinite(n) && String(v) !== '' ? `₹${Math.round(n).toLocaleString('en-IN')}` : String(v || '')
}
export const day = (ymd: string | null) => ymd ? new Date(`${ymd}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) : '—'
export const when = (iso: string | null) => iso ? new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' }) : '—'
export const todayYmd = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date()) // IST
export const daysLeft = (ymd: string) => Math.round((new Date(`${ymd}T00:00:00`).getTime() - new Date(`${todayYmd()}T00:00:00`).getTime()) / 86400000)
export const dueText = (ymd: string) => {
  const left = daysLeft(ymd)
  return left === 0 ? 'today' : left < 0 ? `${-left} day${left === -1 ? '' : 's'} ago` : `in ${left} day${left === 1 ? '' : 's'}`
}

const portalDay = (iso: string) => new Date(iso).toLocaleDateString('en-GB', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short' })
export function seenText(row: { portal_seen_at?: string | null, portal_age_days?: number | null }) {
  if (!row.portal_seen_at || row.portal_age_days == null) return 'No verified portal date'
  const age = row.portal_age_days
  return `Last seen on the portal ${portalDay(row.portal_seen_at)} (${age === 0 ? 'today' : age === 1 ? 'yesterday' : age + ' days ago'})`
}
