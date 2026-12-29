import { getSettings } from './db';
import { plainReason } from './history';
import { applyCallResult } from './results';
import type { CallRow, Env } from './types';

/**
 * Sarvam's own list of call attempts, read to fill what the webhook left out: who ended a call that stopped in the
 * greeting, why a call failed, and what happened to a call whose result never arrived. Read-only at Sarvam: it never
 * places or repeats a call, and anything it cannot learn stays as it was. The list contains full phone numbers, so its
 * content is never logged and only the status, the reason and who ended the call are stored.
 */
const PAUSE_KEY = '_attempt_log_pause';
const MIN = 60_000;
const MAX_IDS = 20;
const WINDOW_MS = 24 * 60 * MIN;
const LOST_AFTER_MS = 10 * MIN;
const DETAIL_AFTER_MS = 5 * MIN;
const ENDED_BY = new Set(['USER_ENDS', 'AGENT_ENDS', 'VOICEMAIL']);
const MISSED = new Set(['no_answer', 'busy', 'failed']);

interface LogItem { attempt_id?: unknown; connectivity_status?: unknown; failure_reason?: unknown; ended_by?: unknown }
type Fetcher = (url: string, init: RequestInit) => Promise<Response>;

async function pauseUntil(db: D1Database, until: number): Promise<void> {
  await db.prepare('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)')
    .bind(PAUSE_KEY, JSON.stringify(new Date(until).toISOString())).run();
}

async function paused(db: D1Database, now: Date): Promise<boolean> {
  const raw = await db.prepare('SELECT value FROM settings WHERE key = ?').bind(PAUSE_KEY).first<string>('value');
  try { return raw !== null && Date.parse(JSON.parse(raw)) > now.getTime(); } catch { return false; }
}

/** How long to leave the list alone after a refusal. */
function backOffMs(res: Response, now: Date): number {
  if (res.status === 429) {
    const h = res.headers.get('Retry-After') ?? '';
    const ms = /^\d+$/.test(h.trim()) ? Number(h) * 1000 : Date.parse(h) - now.getTime();
    return Number.isFinite(ms) ? Math.min(Math.max(ms, MIN), 6 * 60 * MIN) : 5 * MIN;
  }
  // The key or the agent may not read this list: asking every 5 minutes would not change that.
  return [401, 403, 404].includes(res.status) ? 6 * 60 * MIN : 15 * MIN;
}

type Wanted = CallRow & { checks: number };

/** Calls of the last day with something missing, each asked for less and less often. */
async function callsToCheck(db: D1Database, now: Date): Promise<Wanted[]> {
  const json = "CASE WHEN json_valid(c.extracted) THEN c.extracted ELSE '{}' END";
  const rows = (await db.prepare(`SELECT c.*, COALESCE(json_extract(${json}, '$.logChecks'), 0) AS checks FROM calls c
      WHERE c.kind = 'customer' AND COALESCE(c.sarvam_attempt_id, '') != '' AND c.placed_at >= ? AND c.placed_at <= ?
        AND json_extract(${json}, '$.placementRejected') IS NOT 1
        AND ((c.result_at IS NULL AND json_extract(${json}, '$.logStatus') IS NULL)
          OR (c.result_at IS NOT NULL AND c.connected = 1 AND json_extract(${json}, '$.greetingDisconnect') = 1
            AND json_extract(${json}, '$.endedBy') IS NULL)
          OR (c.result_at IS NOT NULL AND c.connected = 0 AND c.disposition = 'switched_off'
            AND json_extract(${json}, '$.failureReason') IS NULL))
      ORDER BY c.placed_at DESC`)
    .bind(new Date(now.getTime() - WINDOW_MS).toISOString(), now.toISOString()).all<Wanted>()).results;
  return rows.filter((c) => now.getTime() - Date.parse(c.placed_at)
    >= (c.result_at ? DETAIL_AFTER_MS : LOST_AFTER_MS) * 2 ** c.checks).slice(0, MAX_IDS);
}

/** Merge a few fields into the stored details without touching what a webhook may be writing. */
async function note(db: D1Database, id: string, fields: Record<string, string | number>): Promise<void> {
  const keys = Object.keys(fields);
  await db.prepare(`UPDATE calls SET extracted = json_set(CASE WHEN json_valid(extracted) THEN extracted ELSE '{}' END${
    keys.map((k) => `, '$.${k}', ?`).join('')}) WHERE id = ?`).bind(...Object.values(fields), id).run();
}

/** Returns how many calls gained something. Never throws: calling carries on whatever happens here. */
export async function checkAttemptLog(env: Env, now: Date, fetcher: Fetcher = (u, i) => fetch(u, i)): Promise<number> {
  const db = env.DB;
  try {
    const s = await getSettings(db);
    if (!env.SARVAM_API_KEY || !env.SARVAM_ORG_ID || !env.SARVAM_WORKSPACE_ID || !s.customerAgentId) return 0;
    if (await paused(db, now)) return 0;
    const calls = await callsToCheck(db, now);
    if (!calls.length) return 0;

    const from = Math.min(...calls.map((c) => Date.parse(c.placed_at))) - 5 * MIN;
    const query = new URLSearchParams({
      start_datetime: new Date(from).toISOString().replace('Z', '+00:00'),
      end_datetime: now.toISOString().replace('Z', '+00:00'),
      filter_conditions: JSON.stringify(calls.map((c) => ({ field: 'attempt_id', operator: 'equals', value: c.sarvam_attempt_id }))),
      limit: String(MAX_IDS),
    });
    const base = env.SARVAM_BASE_URL.replace(/\/+$/, '').replace(/\/api$/, '');
    let res: Response;
    try {
      res = await fetcher(`${base}/api/analytics/v1/${env.SARVAM_ORG_ID}/${env.SARVAM_WORKSPACE_ID}/${s.customerAgentId}/attempts?${query}`,
        { headers: { 'X-API-Key': env.SARVAM_API_KEY }, signal: AbortSignal.timeout(10_000) });
    } catch {
      await pauseUntil(db, now.getTime() + 15 * MIN);
      console.log('attempts log: no answer');
      return 0;
    }
    if (!res.ok) {
      await pauseUntil(db, now.getTime() + backOffMs(res, now));
      console.log('attempts log: refused', res.status);
      return 0;
    }
    const data = await res.json().catch(() => null) as { items?: unknown } | null;
    const items = new Map((Array.isArray(data?.items) ? data.items as LogItem[] : [])
      .filter((i) => i && typeof i === 'object').map((i) => [String(i.attempt_id ?? ''), i]));

    let filled = 0;
    for (const c of calls) {
      const item = items.get(c.sarvam_attempt_id ?? '');
      const status = String(item?.connectivity_status ?? '').trim().toLowerCase();
      const why = plainReason(item?.failure_reason);
      const endedBy = ENDED_BY.has(String(item?.ended_by)) ? String(item?.ended_by) : '';
      if (!c.result_at && MISSED.has(status)) {
        if (await applyCallResult(env, c, { attempt_id: c.sarvam_attempt_id, status, ...(why ? { failure_reason: String(item?.failure_reason) } : {}) },
          { placementCode: 'attempts_log', ...(endedBy ? { endedBy } : {}) })) filled += 1;
        continue;
      }
      // Picked up, but what was said is not in this list: a person must read it in Sarvam.
      const fields: Record<string, string> = c.result_at ? { ...(endedBy ? { endedBy } : {}), ...(why && c.connected !== 1 ? { failureReason: why } : {}) }
        : status === 'connected' ? { logStatus: status } : {};
      if (Object.keys(fields).length) filled += 1;
      await note(db, c.id, { ...fields, logChecks: c.checks + 1 });
    }
    return filled;
  } catch (e) {
    console.error('attempts log: check failed', (e as Error)?.name);
    return 0;
  }
}
