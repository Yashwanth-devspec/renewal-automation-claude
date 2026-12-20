import { policiesByNo } from './db';
import { addDays, istDate, daysBetween } from './time';
import type { PolicyRow } from './types';

export type PortalReason = 'portal_old' | 'portal_missing';

// The scraper sends UTC ISO strings. Reject impossible dates and future clock readings.
export function portalTime(value: unknown, ceiling: string): string | null {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(value)) return null;
  const ms = Date.parse(value);
  if (!Number.isFinite(ms)) return null;
  const iso = new Date(ms).toISOString();
  return iso <= ceiling && iso.slice(0, 19) === value.slice(0, 19) ? iso : null;
}

export function lastRun(db: D1Database) {
  return db.prepare('SELECT MAX(started_at) AS started_at FROM (SELECT started_at FROM portal_snapshot UNION ALL SELECT started_at FROM portal_dates)').first<string>('started_at');
}

// Legacy snapshots have no scope and remain a floor for all expiries.
export async function coverage(db: D1Database) {
  const rows = await db.prepare(`SELECT expiry, started_at FROM portal_dates
    UNION ALL SELECT '*' AS expiry, started_at FROM portal_snapshot`).all<{expiry:string, started_at:string}>();
  return new Map(rows.results.map(r => [r.expiry, r.started_at]));
}

export function evidence(p: PolicyRow, today: string) {
  const seen = p.portal_run_at && portalTime(p.synced_at, today + 'T23:59:59.999Z');
  const date = seen ? istDate(new Date(seen)) : null;
  return { portal_seen_at: seen || null, portal_age_days: date ? daysBetween(date, today) : null };
}

export function portalReason(p: PolicyRow, latest: string | null | Map<string,string>, today: string): PortalReason | null {
  const { portal_seen_at: seen } = evidence(p, today);
  if (!seen || !p.portal_run_at || !portalTime(p.portal_run_at, seen)) return 'portal_old';
  const day = istDate(new Date(seen));
  if (day > today || day < addDays(today, -1)) return 'portal_old';
  const required = latest instanceof Map
    ? [latest.get('*') || '', latest.get(p.to_date) || ''].sort()[1] : latest;
  return required && p.portal_run_at < required ? 'portal_missing' : null;
}

// Recheck the exact terms at approval time. Missing records are unsafe too.
export async function staleAtApproval(db: D1Database, nos: string[], today: string) {
  const rows = new Map((await policiesByNo(db, nos)).map(p => [p.policy_no, p]));
  const latest = await coverage(db);
  return nos.filter(no => {
    const p = rows.get(no);
    return !p || !!portalReason(p, latest, today);
  });
}
