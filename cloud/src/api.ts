import { callCostPaise, estimatedSarvamBalancePaise, IN_FLIGHT_RESERVE_PAISE, monthRange, monthSpendSummary, paiseToInr, RENTED_NUMBER_MONTHLY_INR, TYPICAL_CALL_EST_PAISE } from './billing';
import { coverage, evidence, lastRun, portalReason, portalTime, staleAtApproval, type PortalReason } from './portal';
import { attemptSource, describeAttempt, type History, isMissed, parseExtracted } from './history';
import { batchCallKey, batchCallRecords, CYCLE_DAYS, DEFAULT_SETTINGS, getSettings, type LastOutcome, latestSyncAt, loadPolicyFacts, nowIso, notRejectedPlacement, policiesByNo,
  putSettings, submissionPause, titleCase, todaysCalls, uid } from './db';
import { todaysCheck } from './health';
import { body, json, webhookUrl } from './http';
import { AUTO_TRIES, batchWork, bestSlot, callable, type Exclusion, FIRST_CALL_DAYS, heldToday, isTestCall, MAX_TRIES, normMobile } from './rules';
import { placeCall } from './sarvam';
import { addDays, inCallingWindow, istDate, nextCallCheck, slotOf } from './time';
import { type BatchRow, type CallRow, type Disposition, type Env, type Lang, LANGS, type PolicyRow, type Settings, SPOKE_DISPOSITIONS } from './types';

/** Proof-of-concept call: always goes to the test number, whatever the test-mode setting. */
export async function testCall(req: Request, env: Env): Promise<Response> {
  const b = await body<{ to?: string; agent?: 'customer' | 'dad'; variables?: Record<string, string> }>(req);
  const s = await getSettings(env.DB);
  try {
    const out = await placeCall(env, { ...s, callTestMode: true }, {
      to: b.to ?? '', agent: b.agent === 'dad' ? 'dad' : 'customer', variables: b.variables ?? {},
      webhookUrl: webhookUrl(env.PUBLIC_URL, env.WEBHOOK_SECRET),
    });
    return json(out);
  } catch (e) {
    return json({ error: (e as Error).message }, 400);
  }
}

// ---------------------------------------------------------------- sync, candidates, settings, contacts

const TEXT_FIELDS = ['product', 'premium', 'sum_insured', 'cumulative_bonus', 'addon_premium'] as const;
const YMD = /^\d{4}-\d{2}-\d{2}$/;
const SYNC_BATCH = 200;   // statements per database batch

interface SyncPolicy {
  policy_no?: unknown; mobile?: unknown; name?: unknown; to_date?: unknown; renewed?: unknown; members?: unknown;
  [k: string]: unknown;
}

const str = (v: unknown): string => (typeof v === 'string' || typeof v === 'number' ? String(v).trim() : '');
const relations = (v: unknown): string => JSON.stringify(
  Array.isArray(v) ? v.map((r) => str(r).toUpperCase()).filter((r) => /^[A-Z_ -]{1,30}$/.test(r)) : []);
const validIso = (v: unknown): string | null => (typeof v === 'string' && !Number.isNaN(Date.parse(v)) ? new Date(v).toISOString() : null);

/** Upsert the laptop's policies. Only the agreed fields are read; anything else in the payload is ignored. */
export async function syncPolicies(req: Request, env: Env): Promise<Response> {
  const b = await body<{ synced_at?: unknown; portal_run_at?: unknown; portal_dates?: unknown; policies?: unknown }>(req);
  if (!Array.isArray(b.policies)) return json({ error: 'policies must be a list' }, 400);
  const syncedAt = validIso(b.synced_at) ?? nowIso();
  const db = env.DB;
  const list = (b.policies as SyncPolicy[]).filter((raw) => str(raw?.policy_no) && YMD.test(str(raw?.to_date)));
  // One read for every policy in this push, then the writes in a few batches: a trip per policy timed out
  const known = new Map<string, { to_date: string; renewed: number; portal_run_at: string | null }>();
  if (list.length) {
    const found = await db.prepare(`SELECT policy_no, to_date, renewed, portal_run_at FROM policies
        WHERE policy_no IN (SELECT value FROM json_each(?))`)
      .bind(JSON.stringify(list.map((raw) => str(raw.policy_no))))
      .all<{ policy_no: string; to_date: string; renewed: number; portal_run_at: string | null }>();
    for (const row of found.results) known.set(row.policy_no, row);
  }
  const ceiling = [syncedAt, nowIso()].sort()[0];
  const run = portalTime(b.portal_run_at, ceiling);
  // Publish the watermark first. Mid-upload and empty scrapes must invalidate absent rows.
  const dates: Record<string,string> = {};
  let legacy = '';
  if (run && b.portal_dates && typeof b.portal_dates === 'object') {
    for (const [expiry, stamp] of Object.entries(b.portal_dates)) {
      const time = portalTime(stamp, run);
      if (!time) continue;
      if (expiry === '*') legacy = time;
      else if (YMD.test(expiry) && validIso(expiry)?.slice(0,10) === expiry) dates[expiry] = time;
    }
  }
  if (run && !Object.values(dates).includes(run)) legacy = run;
  if (legacy) await db.prepare(`INSERT INTO portal_snapshot VALUES (1, ?)
    ON CONFLICT(id) DO UPDATE SET started_at = MAX(started_at, excluded.started_at)`).bind(legacy).run();
  if (Object.keys(dates).length) await db.prepare(`INSERT INTO portal_dates(expiry,started_at)
    SELECT key,value FROM json_each(?) WHERE 1
    ON CONFLICT(expiry) DO UPDATE SET started_at=MAX(started_at,excluded.started_at)`)
    .bind(JSON.stringify(dates)).run();
  let upserted = 0;
  let renewedNow = 0;
  const stmts: D1PreparedStatement[] = [];
  for (const raw of list) {
    const policyNo = str(raw.policy_no);
    const toDate = str(raw.to_date);
    const mobile = normMobile(str(raw.mobile));
    const name = str(raw.name);
    const renewed = raw.renewed === true || raw.renewed === 1 ? 1 : 0;
    const seen = portalTime(raw.checked_at, ceiling);
    const source = seen && run && portalTime(raw.portal_run_at, seen);
    const trusted = source && source <= run ? source : null;
    const checkedAt = trusted && seen ? seen : '1970-01-01T00:00:00.000Z';
    const old = known.get(policyNo);
    // An offline laptop may push an older copy after a newer scrape. It can still report payment.
    if (!renewed && old?.renewed && old.to_date === toDate) continue;
    if (!renewed && old?.portal_run_at && trusted && old.portal_run_at > trusted && old.to_date === toDate) continue;
    const newCycle = !old || old.to_date !== toDate;
    const justRenewed = renewed === 1 && (newCycle || old?.renewed !== 1);
    known.set(policyNo, { to_date: toDate, renewed, portal_run_at: trusted });   // listed twice in one push: the second sees the first
    const fields = TEXT_FIELDS.map((f) => str(raw[f]));
    stmts.push(
      db.prepare(`INSERT INTO policies (policy_no, mobile, name, ${TEXT_FIELDS.join(', ')}, members, to_date, renewed,
          renewed_seen_at, synced_at, portal_run_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(policy_no) DO UPDATE SET mobile = excluded.mobile, name = excluded.name,
          ${TEXT_FIELDS.map((f) => `${f} = excluded.${f}`).join(', ')}, members = excluded.members,
          to_date = excluded.to_date, renewed = excluded.renewed, synced_at = excluded.synced_at, portal_run_at = excluded.portal_run_at,
          renewed_seen_at = CASE WHEN ? THEN excluded.renewed_seen_at WHEN excluded.renewed = 0 THEN NULL ELSE renewed_seen_at END,
          cycle_attempts = CASE WHEN ? THEN 0 ELSE cycle_attempts END,
          calls_stopped_at = CASE WHEN ? THEN NULL ELSE calls_stopped_at END,
          last_slot = CASE WHEN ? THEN NULL ELSE last_slot END,
          batch_id = CASE WHEN ? THEN NULL ELSE batch_id END,
          next_try_at = CASE WHEN ? OR excluded.renewed = 1 THEN NULL ELSE next_try_at END`)
        .bind(policyNo, mobile, name, ...fields, relations(raw.members), toDate, renewed,
          justRenewed ? syncedAt : null, checkedAt, trusted, justRenewed ? 1 : 0, newCycle ? 1 : 0, newCycle ? 1 : 0,
          newCycle ? 1 : 0, newCycle ? 1 : 0, newCycle ? 1 : 0),
      db.prepare(`INSERT INTO contacts (mobile, display_name, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(mobile) DO NOTHING`).bind(mobile, titleCase(name), syncedAt),
    );
    if (renewed) {
      stmts.push(db.prepare("UPDATE promises SET state = 'kept' WHERE policy_no = ? AND state = 'open'").bind(policyNo));
    }
    upserted += 1;
    if (justRenewed) renewedNow += 1;
  }
  // Renewed (or a new term): "couldn't reach" no longer matters unless another policy on that mobile is still open.
  if (renewedNow) {
    stmts.push(db.prepare(`UPDATE todos SET done_at = ? WHERE kind = 'not_reached' AND done_at IS NULL
      AND mobile IN (SELECT mobile FROM policies WHERE policy_no IN (SELECT value FROM json_each(?)))
      AND NOT EXISTS (SELECT 1 FROM policies p WHERE p.mobile = todos.mobile AND p.renewed = 0 AND p.to_date >= ?)`)
      .bind(nowIso(), JSON.stringify(list.map((raw) => str(raw.policy_no))), istDate(new Date())));
  }
  for (let i = 0; i < stmts.length; i += SYNC_BATCH) await db.batch(stmts.slice(i, i + SYNC_BATCH));
  return json({ upserted, renewed_now: renewedNow });
}

export type Hold = 'contact_today' | 'retry_scheduled' | 'in_active_batch';
type Reason = Exclusion | PortalReason | Hold;
/** Where Plan calls shows a customer. Everyone in the calling period is in exactly one. */
export type PlanGroup = 'not_connected' | 'to_call' | 'not_now';

interface PlanRow {
  group: PlanGroup;
  history: History;
  tries: number;
  max_tries: number;
  /** When this customer can be called, if that is known and not now. */
  ready_at: string | null;
  promise_passed: string | null;
}
interface CandidateOut extends PolicyRow, PlanRow {
  display_name: string;
  preferred_language: string | null;
  call_consent: string;
  family_ok: number;
  last_outcome: LastOutcome | null;
  claimed_paid_but_pending: boolean;
}
interface ExcludedOut extends PlanRow {
  policy_no: string; name: string; mobile: string; product: string; to_date: string; premium: string; reason: Reason;
  portal_seen_at?: string | null; portal_age_days?: number | null;
}

/** Reasons that only delay the next call. The others mean this customer should not get an AI call now. */
const ONLY_WAITING: ReadonlySet<Reason> = new Set<Reason>(['attempts', 'greeting_cuts', 'portal_old', 'portal_missing',
  'contact_today', 'retry_scheduled', 'in_active_batch', 'call_status_unknown']);

export function planGroup(h: History, reason: Reason | null): PlanGroup {
  if (reason && !ONLY_WAITING.has(reason)) return 'not_now';
  if (h.dialled && h.last !== 'answered') return 'not_connected';
  return reason ? 'not_now' : 'to_call';
}

/** A planned contact must not be redialled in a new batch while its retry is pending, while it is in another open batch, or on
 * the same day (except the one evening try for a policy due today or tomorrow). */
async function contactHolds(db: D1Database, now: Date): Promise<(p: Pick<PolicyRow, 'mobile' | 'to_date'>) => { reason: Hold; readyAt: string | null } | null> {
  const today = await todaysCalls(db, istDate(now));
  const waiting = new Set((await db.prepare(`SELECT DISTINCT c.mobile FROM calls c WHERE c.kind='customer' AND c.dialled_number=c.mobile
    AND ${notRejectedPlacement('c')} AND c.result_at IS NULL AND c.disposition IS NULL`).all<{ mobile: string }>()).results.map((r) => normMobile(r.mobile)));
  const open = new Map<string, { reason: Hold; readyAt: string | null }>();
  for (const r of (await db.prepare(`SELECT p.mobile, p.next_try_at FROM policies p JOIN batches b ON b.id = p.batch_id
    WHERE b.state IN ('awaiting_dad', 'approved', 'calling') AND p.renewed = 0`)
    .all<{ mobile: string; next_try_at: string | null }>()).results) {
    const key = normMobile(r.mobile);
    if (r.next_try_at !== null) open.set(key, { reason: 'retry_scheduled', readyAt: r.next_try_at });
    else if (!open.has(key)) open.set(key, { reason: 'in_active_batch', readyAt: null });
  }
  return (p) => {
    const key = normMobile(p.mobile);
    const booked = open.get(key);
    if (booked?.reason === 'retry_scheduled') return booked;
    if (waiting.has(key)) return { reason: 'contact_today', readyAt: null };
    const held = heldToday(today.get(key) ?? [], p.to_date, now);
    return held ? { reason: 'contact_today', readyAt: held.readyAt?.toISOString() ?? null } : booked ?? null;
  };
}

async function openBatchPolicyHolds(db: D1Database, nos: string[]): Promise<Map<string, 'retry_scheduled' | 'in_active_batch'>> {
  const rows = (await db.prepare(`SELECT p.policy_no, p.next_try_at, p.cycle_attempts, b.state, b.portal_skipped, b.dad_excluded
      FROM policies p JOIN batches b ON b.id = p.batch_id
      WHERE b.state IN ('awaiting_dad', 'approved', 'calling') AND p.renewed = 0
        AND p.policy_no IN (SELECT value FROM json_each(?))`)
    .bind(JSON.stringify(nos))
    .all<{ policy_no: string; next_try_at: string | null; cycle_attempts: number; state: string; portal_skipped: string; dad_excluded: string }>()).results;
  const out = new Map<string, 'retry_scheduled' | 'in_active_batch'>();
  for (const r of rows) {
    if (r.next_try_at !== null) out.set(r.policy_no, 'retry_scheduled');
    else out.set(r.policy_no, 'in_active_batch');
  }
  return out;
}

/**
 * Everyone in the calling period. `candidates` can be called now. `call_again` have used the automatic tries and can be
 * called only as an extra try the operator picks: they stay out of `candidates` because older dashboards tick all of those,
 * and are repeated in `excluded` as "attempts" so an older dashboard still shows them.
 */
export async function loadCandidates(env: Env, now: Date, s: Settings, lookbackDays = 15) {
  const todayYmd = istDate(now);
  const policies = (await env.DB.prepare(`SELECT * FROM policies WHERE to_date BETWEEN ? AND ?
      ORDER BY to_date, name, policy_no`)
    .bind(addDays(todayYmd, -lookbackDays), addDays(todayYmd, FIRST_CALL_DAYS)).all<PolicyRow>()).results;
  const latest = await coverage(env.DB);
  const candidates: CandidateOut[] = [];
  const callAgain: CandidateOut[] = [];
  const excluded: ExcludedOut[] = [];
  const booked = await openBatchPolicyHolds(env.DB, policies.map((p) => p.policy_no));
  const held = await contactHolds(env.DB, now);
  for (const { policy: p, contact: c, ctx, last, history } of await loadPolicyFacts(env.DB, policies)) {
    const portal = portalReason(p, latest, todayYmd);
    const rule = callable(p, c, ctx, todayYmd, s, { extra: true });
    const hold = rule || portal ? null : held(p);
    const reason: Reason | null = rule || portal || booked.get(p.policy_no) || hold?.reason || null;
    const plan: PlanRow = {
      group: planGroup(history, reason), history, tries: p.cycle_attempts, max_tries: MAX_TRIES,
      ready_at: reason === 'retry_scheduled' ? p.next_try_at ?? hold?.readyAt ?? null : reason ? hold?.readyAt ?? null : null,
      promise_passed: ctx.openPromiseDate && ctx.openPromiseDate < todayYmd ? ctx.openPromiseDate : null,
    };
    const extraTry = !reason && p.cycle_attempts >= AUTO_TRIES;
    if (reason || extraTry) {
      excluded.push({ policy_no: p.policy_no, name: c.display_name || titleCase(p.name), mobile: p.mobile, product: p.product,
        to_date: p.to_date, premium: p.premium, reason: reason ?? 'attempts', ...plan, ...(reason === portal ? evidence(p, todayYmd) : {}) });
    }
    if (reason) continue;
    (extraTry ? callAgain : candidates).push({
      ...p, ...evidence(p, todayYmd), ...plan, display_name: c.display_name, preferred_language: c.preferred_language, call_consent: c.call_consent,
      family_ok: c.family_ok, last_outcome: last, claimed_paid_but_pending: ctx.claimsPaidAt !== null,
    });
  }
  return { candidates, call_again: callAgain, excluded };
}

export async function candidates(req: Request, env: Env): Promise<Response> {
  const q = new URL(req.url).searchParams.get('today');
  // Another day is a read-only look at that evening, for tests.
  const now = q && YMD.test(q) && q !== istDate(new Date()) ? new Date(Date.parse(`${q}T18:00:00.000+05:30`)) : new Date();
  const today = istDate(now);
  const out = await loadCandidates(env, now, await getSettings(env.DB));
  // Lapsed policies are listed only when the operator looks back; the default view starts today.
  // Judge by the date, not the first reason found: an expired policy "not agreed to calls" would
  // otherwise vanish the moment it is marked as agreed.
  out.excluded = out.excluded.filter((e) => e.to_date >= today);
  const talked = (await env.DB.prepare(`SELECT j.value AS no, c.disposition, c.extracted FROM calls c, json_each(c.policy_nos) j
    JOIN policies p ON p.policy_no=j.value WHERE c.kind='customer' AND c.mobile=c.dialled_number
    AND c.mobile=p.mobile AND c.connected=1 AND c.result_at IS NOT NULL
    AND date(c.placed_at,'+330 minutes') BETWEEN date(p.to_date,'-'||?||' days') AND p.to_date
    AND p.to_date BETWEEN ? AND ?`).bind(FIRST_CALL_DAYS,today,addDays(today,FIRST_CALL_DAYS))
    .all<{ no: string; disposition: string | null; extracted: string | null }>()).results;
  const delivered = new Set<string>();
  const spoke = new Set<string>();
  for (const t of talked) {
    const ex = parseExtracted(t.extracted);
    const perPolicy = (ex.policyDispositions ?? {}) as Record<string, string>;
    if (ex.reminderDelivered === true) delivered.add(t.no);
    else if (SPOKE_DISPOSITIONS.has(perPolicy[t.no.replace(/\s+/g, '')] ?? t.disposition ?? '')) spoke.add(t.no);
  }
  return json({ ...out, delivered: [...delivered], spoke: [...spoke].filter((no) => !delivered.has(no)) });
}

export async function getSettingsApi(_req: Request, env: Env): Promise<Response> {
  return json(await getSettings(env.DB));
}

/** Partial settings update: unknown keys and values of the wrong type are ignored. */
export async function putSettingsApi(req: Request, env: Env): Promise<Response> {
  const b = await body<Record<string, unknown>>(req);
  const clean: Record<string, unknown> = {};
  for (const [k, def] of Object.entries(DEFAULT_SETTINGS)) {
    const v = b[k];
    if (v === undefined) continue;
    if (k === 'sarvamBalanceInr') {
      if (v === null || (typeof v === 'number' && Number.isFinite(v) && v >= 0)) clean[k] = v;
      continue;
    }
    if (k === 'sarvamBalanceAt') {
      if (v === null || validIso(v)) clean[k] = v === null ? null : validIso(v);
      continue;
    }
    const ok = Array.isArray(def) ? Array.isArray(v) && v.every((x) => typeof x === 'string') : typeof v === typeof def;
    if (!ok) continue;
    if (k === 'dadLang' && !LANGS.includes(v as Lang)) continue;
    if (typeof v === 'number' && !(Number.isFinite(v) && v >= 0)) continue;
    if ((k === 'customerAgentVersion' || k === 'dadAgentVersion') && !Number.isInteger(v)) continue;
    clean[k] = v;
  }
  if ('sarvamBalanceInr' in clean && typeof clean.sarvamBalanceInr === 'number' && !('sarvamBalanceAt' in clean)) {
    clean.sarvamBalanceAt = nowIso();
  }
  const before = await getSettings(env.DB);
  await putSettings(env.DB, clean as Partial<Settings>);
  if (typeof clean.sarvamBalanceInr === 'number' && clean.sarvamBalanceInr > 0) {
    await env.DB.prepare("DELETE FROM settings WHERE key = '_sarvam_exhausted_at'").run();
  }
  if (before.callTestMode && clean.callTestMode === false) await stopTestBatches(env.DB);
  return json(await getSettings(env.DB));
}

/** Batches planned while test mode was on were approved to ring the test number. Once it is off they would ring
 *  the real customers, which nobody approved: stop them and say so. */
async function stopTestBatches(db: D1Database): Promise<void> {
  const r = await db.prepare("UPDATE batches SET state = 'cancelled' WHERE state IN ('awaiting_dad', 'approved', 'calling')").run();
  if (!r.meta.changes) return;
  await db.prepare("INSERT INTO todos (id, kind, detail, created_at) VALUES (?, 'review_result', ?, ?)")
    .bind(uid(), `Test mode was switched off, so the batch planned during the test was stopped and no customer will be called from it. Plan calls again to call customers for real.`, nowIso()).run();
}

export async function patchContact(req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const mobile = normMobile(params.mobile ?? '');
  const b = await body<Record<string, unknown>>(req);
  const db = env.DB;
  const c = await db.prepare('SELECT mobile FROM contacts WHERE mobile = ?').bind(mobile).first();
  if (!c) return json({ error: 'unknown contact' }, 404);
  const sets: string[] = [];
  const args: unknown[] = [];
  if ('preferred_language' in b) {
    const l = b.preferred_language;
    if (l !== null && !LANGS.includes(l as Lang)) return json({ error: 'bad preferred_language' }, 400);
    sets.push('preferred_language = ?', 'language_source = ?', 'streak_language = NULL', 'streak_count = 0');
    args.push(l, l === null ? 'learned' : 'manual');
  }
  if ('call_consent' in b) {
    if (!['unknown', 'yes', 'no'].includes(b.call_consent as string)) return json({ error: 'bad call_consent' }, 400);
    sets.push('call_consent = ?');
    args.push(b.call_consent);
  }
  if ('do_not_call' in b) {
    if (b.do_not_call) {
      sets.push('do_not_call = 1', "dnc_reason = CASE WHEN do_not_call = 1 THEN dnc_reason ELSE ? END",
        'dnc_at = COALESCE(dnc_at, ?)');
      args.push(str(b.dnc_reason) || 'operator', nowIso());
    } else {
      sets.push('do_not_call = 0', "dnc_reason = ''", 'dnc_at = NULL');
    }
  }
  for (const f of ['family_ok', 'wrong_number'] as const) {
    if (f in b) { sets.push(`${f} = ?`); args.push(b[f] ? 1 : 0); }
  }
  if (sets.length) {
    await db.prepare(`UPDATE contacts SET ${sets.join(', ')}, updated_at = ? WHERE mobile = ?`)
      .bind(...args, nowIso(), mobile).run();
  }
  if (b.wrong_number === false) {
    await db.prepare(`UPDATE todos SET done_at=? WHERE mobile=? AND done_at IS NULL AND
      (kind='verify_number' OR (kind='review_result' AND call_id IN (SELECT id FROM calls WHERE disposition='wrong_number')))`)
      .bind(nowIso(), mobile).run();
  }
  return json(await db.prepare('SELECT * FROM contacts WHERE mobile = ?').bind(mobile).first());
}

// ---------------------------------------------------------------- batches


const LINK_TTL_MS = 24 * 3600 * 1000;

export const fyiText = (names: string[]): string => `The assistant is now calling: ${names.join(', ')}`;

function newToken(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/** Display names of the batch's customers, one per phone, in batch order. */
async function batchNames(db: D1Database, policyNos: string[]): Promise<string[]> {
  const rows = (await db.prepare(`SELECT p.policy_no, p.mobile, COALESCE(NULLIF(c.display_name, ''), p.name) AS n
      FROM policies p LEFT JOIN contacts c ON c.mobile = p.mobile
      WHERE p.policy_no IN (SELECT value FROM json_each(?))`).bind(JSON.stringify(policyNos))
    .all<{ policy_no: string; mobile: string; n: string }>()).results;
  const seen = new Set<string>();
  const names: string[] = [];
  for (const no of policyNos) {
    const r = rows.find((x) => x.policy_no === no);
    if (r && !seen.has(r.mobile)) { seen.add(r.mobile); names.push(r.n); }
  }
  return names;
}

export async function createBatch(req: Request, env: Env): Promise<Response> {
  return reserveBatch(req,env,false);
}
export async function reserveBatch(req: Request, env: Env, manual: boolean, now = new Date()): Promise<Response> {
  const b = await body<{ policy_nos?: unknown; skip_dad?: unknown; extra?: unknown }>(req);
  if (!Array.isArray(b.policy_nos) || !b.policy_nos.length) return json({ error: 'policy_nos must be a non-empty list' }, 400);
  const db = env.DB;
  const skip = b.skip_dad === true;
  // Serialize batch creation so two concurrent requests cannot create duplicate awaiting_dad batches
  // or reserve the same policy/mobile number across two batches.
  const lockToken = uid();
  const wallNow = Date.now();
  const lockRes = await db.prepare(`INSERT INTO settings (key, value) VALUES ('_batch_create_lock', ?)
      ON CONFLICT(key) DO UPDATE SET value = excluded.value WHERE CAST(json_extract(value, '$.until') AS INTEGER) <= ?`)
    .bind(JSON.stringify({ token: lockToken, until: wallNow + 15_000 }), wallNow).run();
  if (lockRes.meta.changes !== 1) {
    return json({ error: 'Another batch is being created right now. Please try again in a moment.' }, 409);
  }
  try {
    if (!skip) {
      const awaiting = await db.prepare("SELECT id FROM batches WHERE state = 'awaiting_dad' LIMIT 1").first<{ id: string }>();
      if (awaiting) {
        return json({ error: 'A batch is already waiting for Dad’s approval. Approve, skip Dad, or cancel it before creating another approval request.' }, 409);
      }
    }
    const [synced, byDate] = await Promise.all([lastRun(db), coverage(db)]);
    if (!synced || istDate(new Date(synced)) < addDays(istDate(now), -1)) {
      return json({ error: 'stale_data', synced_at: synced }, 409);
    }
    const nos = [...new Set(b.policy_nos.map(str).filter(Boolean))];
    const s = await getSettings(db);
    const today = istDate(now);
    const facts = new Map((await loadPolicyFacts(db, await policiesByNo(db, nos))).map((f) => [f.policy.policy_no, f]));
    const ok: string[] = [];
    const rejected: { policy_no: string; reason: Reason | 'unknown' }[] = [];
    const booked = await openBatchPolicyHolds(db, nos);
    const held = await contactHolds(db, now);
    // Tries past the automatic three need the operator's explicit choice: an older dashboard never sends it.
    const extra = b.extra === true;
    for (const no of nos) {
      const f = facts.get(no);
      const reason = f ? callable(f.policy, f.contact, f.ctx, today, s, { allowPastDue: true, extra })
        || portalReason(f.policy, byDate, today) || booked.get(no) || held(f.policy)?.reason || null : 'unknown';
      if (reason) rejected.push({ policy_no: no, reason }); else ok.push(no);
    }
    if (!ok.length) return json({ error: 'nobody to call', rejected }, 400);

    if (manual && rejected.length) return json({error:'Eligibility changed. Refresh and review the contact.'},409);
    const id = (manual ? 'manual-' : '') + uid();

    const token = skip ? null : newToken();
    await db.batch([
      db.prepare(`INSERT INTO batches (id, created_at, state, dad_approval, policy_nos, token, expires_at, decided_at,
          data_synced_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`)
        .bind(id, now.toISOString(), skip ? 'approved' : 'awaiting_dad', skip ? 'skipped_by_operator' : 'pending',
          JSON.stringify(ok), token, skip ? null : new Date(now.getTime() + LINK_TTL_MS).toISOString(),
          skip ? now.toISOString() : null, synced),
      db.prepare(`UPDATE policies SET batch_id = ?
          WHERE policy_no IN (SELECT value FROM json_each(?))
            AND (batch_id IS NULL OR batch_id NOT IN (SELECT id FROM batches WHERE state IN ('awaiting_dad', 'approved', 'calling')))`)
        .bind(id, JSON.stringify(ok)),
    ]);
    return json({
      id, state: skip ? 'approved' : 'awaiting_dad',
      approval_url: token ? `${env.PUBLIC_URL}/a/${token}` : null,
      fyi_text: skip ? fyiText(await batchNames(db, ok)) : null,
      rejected,
    });
  } finally {
    await db.prepare("DELETE FROM settings WHERE key = '_batch_create_lock' AND json_extract(value, '$.token') = ?")
      .bind(lockToken).run().catch(() => {});
  }
}

/** Operator takes over while Dad has not answered: approve without him; he gets the FYI. */
export async function skipDad(_req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const db = env.DB;
  const batch = await db.prepare("SELECT * FROM batches WHERE id = ? AND state = 'awaiting_dad'")
    .bind(params.id).first<BatchRow>();
  if (!batch) return json({ error: 'batch is not waiting for Dad' }, 409);
  const nos: string[] = JSON.parse(batch.policy_nos);
  const skipped = await staleAtApproval(db, nos, istDate(new Date()));
  const allowed = nos.filter(no => !skipped.includes(no));
  const state = allowed.length ? 'approved' : 'stale';
  const r = await db.prepare(`UPDATE batches SET state = ?, portal_skipped = ?, dad_approval = 'skipped_by_operator', decided_at = ?
      WHERE id = ? AND state = 'awaiting_dad' AND policy_nos = ?`).bind(state, JSON.stringify(skipped), nowIso(), params.id, batch.policy_nos).run();
  if (!r.meta.changes) return json({ error: 'batch is not waiting for Dad' }, 409);
  if (!allowed.length) return json({ error: 'stale_data' }, 409);
  return json({ id: params.id, state, fyi_text: fyiText(await batchNames(db, allowed)) });
}

export async function cancelBatch(_req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const r = await env.DB.prepare(`UPDATE batches SET state = 'cancelled'
      WHERE id = ? AND state IN ('awaiting_dad', 'approved', 'calling')`).bind(params.id).run();
  if (r.meta.changes !== 1) return json({ error: 'batch cannot be cancelled' }, 409);
  await env.DB.prepare('UPDATE policies SET next_try_at = NULL, batch_id = NULL WHERE batch_id = ?').bind(params.id).run();
  return json({ id: params.id, state: 'cancelled' });
}

/** Take one customer out of a batch that has not finished: they are not called, and can go in a later batch. */
export async function removeFromBatch(req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const db = env.DB;
  const no = str((await body<{ policy_no?: unknown }>(req)).policy_no);
  const b = await db.prepare('SELECT * FROM batches WHERE id = ?').bind(params.id).first<BatchRow>();
  if (!b || !['awaiting_dad', 'approved', 'calling'].includes(b.state)) return json({ error: 'batch has finished' }, 409);
  const nos: string[] = JSON.parse(b.policy_nos);
  if (!nos.includes(no)) return json({ error: 'not in this batch' }, 404);
  const selected = await db.prepare('SELECT mobile FROM policies WHERE policy_no=?').bind(no).first<string>('mobile');
  const group = selected ? (await policiesByNo(db,nos)).filter(p => p.mobile === selected).map(p => p.policy_no) : [no];
  const removed = new Set([no,...group]);
  const left = nos.filter(p => !removed.has(p));
  const state = left.length ? b.state : 'cancelled';
  const r = await db.prepare('UPDATE batches SET policy_nos = ?, state = ? WHERE id = ? AND policy_nos = ? AND state = ?')
    .bind(JSON.stringify(left), state, b.id, b.policy_nos, b.state).run();
  if (r.meta.changes !== 1) return json({ error: 'the batch changed meanwhile: try again' }, 409);
  await db.prepare('UPDATE policies SET batch_id = NULL, next_try_at=NULL WHERE policy_no IN (SELECT value FROM json_each(?)) AND batch_id = ?').bind(JSON.stringify([...removed]), b.id).run();
  return json({ id: b.id, state, policy_nos: left });
}

/** Raise this together with REQUIRED_WORKER_VERSION in frontend/src/components/CallsPage.tsx whenever the dashboard
 * needs something new from the Worker, so an older Worker is reported instead of its features silently missing. */
export const WORKER_VERSION = 4;

export const DELAYED_RESULT_SEC = 600; // 10 minutes without a final-result webhook

function policyPaymentContext(extracted: Record<string, unknown>, policyNo: string | null): string | null {
  const map = extracted.policyPaymentContexts;
  if (policyNo && map && typeof map === 'object') {
    const v = (map as Record<string, unknown>)[policyNo.replace(/\s+/g, '')];
    if (typeof v === 'string' && v && v !== 'unspecified') return v;
  }
  const top = extracted.paymentContext;
  return typeof top === 'string' && top && top !== 'unspecified' ? top : null;
}

function elapsedSecSince(placedAt: string | null | undefined, nowMs: number): number | null {
  if (!placedAt) return null;
  const ms = Date.parse(placedAt);
  if (!Number.isFinite(ms)) return null;
  return Math.max(0, Math.floor((nowMs - ms) / 1000));
}

async function queuePauseReason(db: D1Database, s: Settings, now: Date, reservedPaise: number): Promise<string | null> {
  if (reservedPaise + IN_FLIGHT_RESERVE_PAISE > Math.round(s.budgetInr * 100)) return 'Monthly calling budget reached';
  const balance = await estimatedSarvamBalancePaise(db, s);
  const exhausted = await db.prepare("SELECT value FROM settings WHERE key = '_sarvam_exhausted_at'").first();
  if (exhausted || (balance !== null && balance < IN_FLIGHT_RESERVE_PAISE)) return 'Sarvam credit balance too low';
  return submissionPause(db, s, now);
}

async function buildBatchDetail(db: D1Database, b: BatchRow, env: Env, settings: Settings, latest: Map<string, string>,
  pauseReason: string | null, now: Date) {
  const nos: string[] = JSON.parse(b.policy_nos);
  const excluded: Record<string, string> = JSON.parse(b.dad_excluded);
  const skipped = new Set<string>(JSON.parse(b.portal_skipped || '[]'));
  const facts = await loadPolicyFacts(db, await policiesByNo(db, nos));
  const testCalls = await batchCallRecords(db, [b.id], true);
  const tested = new Map(nos.flatMap(no => {
    const c = testCalls.get(batchCallKey(b.id,no));
    return c ? [[no, c.disposition ?? (c.result_at === null ? 'test_waiting' : 'test_done')] as const] : [];
  }));
  const active = ['approved', 'calling'].includes(b.state);
  const activeCalls = active ? (await db.prepare(`SELECT COUNT(*) AS n FROM calls WHERE batch_id = ? AND kind = 'customer'
      AND result_at IS NULL AND disposition IS NULL`).bind(b.id).first<number>('n')) ?? 0 : 0;
  const attempted = await batchCallRecords(db, [b.id], false);
  const today = istDate(now);
  const contacted = await todaysCalls(db, today);
  const states = new Map<string, string[]>();
  const pendingMobiles = new Set<string>();
  const queuedMobiles = new Set<string>();
  const retryMobiles = new Set<string>();
  let completedCount = 0;
  let skippedCount = 0;
  let pendingCount = 0;
  const earliestTimes: number[] = [];

  const policies = nos.flatMap((no) => {
    const f = facts.find((x) => x.policy.policy_no === no);
    if (!f) return [];
    const p = f.policy;
    const a = attempted.get(batchCallKey(b.id,no));
    const work = batchWork(p, settings.callTestMode ? tested.has(no) : Boolean(a), settings.callTestMode);
    function timing() {
      if (!active || !f || p.batch_id !== b.id || p.renewed || skipped.has(no) || no in excluded || tested.has(no)) return {};
      if (!work) return {};
      const first = work === 'planned';
      if (pauseReason) return { call_hold: pauseReason };
      const heldNow = !settings.callTestMode && first ? heldToday(contacted.get(normMobile(p.mobile)) ?? [], p.to_date, now) : null;
      if (heldNow && !heldNow.readyAt) return { call_hold: 'Already attempted today — waiting for another eligible day' };
      const check = nextCallCheck(now, settings.noSundayCalls, bestSlot(f.contact), first ? heldNow?.readyAt?.toISOString() ?? null : p.next_try_at);
      const day = istDate(check);
      if (portalReason(p, latest, day)) return { call_hold: 'Fresh scrape needed before calling' };
      const reason = callable(p, f.contact, f.ctx, day, settings, { extra: first, allowPastDue: first && !p.cycle_attempts && p.to_date < istDate(new Date(b.created_at)) });
      if (reason) return { call_hold: reason === 'call_status_unknown' ? 'Previous call unverified — check Sarvam before retrying' : 'Not eligible: ' + reason.replaceAll('_', ' ') };
      return { earliest_call_at: check.toISOString() };
    }
    const t = timing();
    const live = (a && !a.result_at && !a.disposition) || tested.get(no) === 'test_waiting';
    const awaitingResult = Boolean(a && !a.result_at && !a.disposition);
    const callElapsedSec = awaitingResult ? elapsedSecSince(a?.placed_at, now.getTime()) : null;
    const resultDelayed = callElapsedSec !== null && callElapsedSec >= DELAYED_RESULT_SEC;
    const ex = parseExtracted(a?.extracted);
    const pCtx = policyPaymentContext(ex, no);
    const greetingDisconnect = ex.greetingDisconnect === true;
    const state = skipped.has(no) || no in excluded ? 'skipped' : live ? 'calling'
      : a && !a.result_at && a.disposition ? 'failed'
      : t.earliest_call_at || t.call_hold || (b.state === 'awaiting_dad' && !p.renewed) ? 'pending'
      : !a && !tested.has(no) && !p.renewed ? 'not_called' : 'completed';
    const key = p.mobile || no;
    states.set(key,[...(states.get(key) ?? []),state]);
    if (state === 'pending') {
      if (p.next_try_at) retryMobiles.add(key);
      else queuedMobiles.add(key);
      if (t.earliest_call_at) pendingMobiles.add(key);
    }
    if (t.earliest_call_at) earliestTimes.push(Date.parse(t.earliest_call_at));
    return [{ policy_no: no, mobile: p.mobile, name: p.name, product: p.product, premium: p.premium, to_date: p.to_date,
      renewed: p.renewed, cycle_attempts: p.cycle_attempts, next_try_at: p.next_try_at,
      remark: f.history.remark, max_tries: MAX_TRIES,
      ...t,
      ...(f.ctx.unresolvedCall && !a && !p.renewed ? { call_hold: 'Previous call unverified — check Sarvam before retrying' } : {}),
      portal_skipped: skipped.has(no),
      dad_excluded: no in excluded ? excluded[no] : null,
      batch_status: state, needs_review: a?.needs_review ?? 0,
      call_placed_at: awaitingResult ? (a?.placed_at ?? null) : null,
      provider_accepted: awaitingResult ? Boolean(a?.sarvam_attempt_id) : null,
      call_elapsed_sec: callElapsedSec,
      result_delayed: resultDelayed,
      payment_context: pCtx,
      greeting_disconnect: greetingDisconnect,
      last_outcome: a ? { disposition: a.disposition ?? (a.result_at ? 'result_unknown' : null), at: a.result_at ?? a.placed_at } : null, test_outcome: tested.get(no) ?? null }];
  });

  let callingCount = 0;
  let failedCount = 0;
  for (const ss of states.values()) {
    if (ss.includes('calling')) callingCount++;
    else if (ss.includes('pending')) pendingCount++;
    else if (ss.includes('failed') || ss.includes('not_called')) failedCount++;
    else if (ss.every(x => x === 'skipped')) skippedCount++;
    else completedCount++;
  }
  let estimatedNextCallAt: string | null = null;
  let estimatedCompletionStart: string | null = null;
  let estimatedCompletionEnd: string | null = null;
  let etaReason: string | null = null;
  if (b.state === 'awaiting_dad') {
    etaReason = 'Waiting for Dad’s approval before scheduling calls';
  } else if (active) {
    if (pauseReason) {
      etaReason = `Paused: ${pauseReason}`;
    } else if (!earliestTimes.length) {
      etaReason = activeCalls > 0 ? 'Waiting for in-progress calls to finish' : pendingCount > 0 ? 'Waiting on portal check or eligibility' : 'All calls in this batch are finished';
    } else {
      const nextMs = Math.min(...earliestTimes);
      estimatedNextCallAt = new Date(nextMs).toISOString();
      const perTick = settings.callTestMode ? 1 : 5;
      const ticksNeeded = Math.max(1, Math.ceil(pendingMobiles.size / perTick));
      let cursor = nextMs;
      let ticksLeft = ticksNeeded - 1;
      let guard = 0;
      while (ticksLeft > 0 && guard < 1000) {
        cursor += 5 * 60_000;
        guard += 1;
        if (inCallingWindow(new Date(cursor), settings.noSundayCalls)) ticksLeft -= 1;
      }
      estimatedCompletionStart = new Date(cursor).toISOString();
      estimatedCompletionEnd = new Date(cursor + 15 * 60_000).toISOString();
    }
  }

  const { token, ...rest } = b;
  return {
    batch: {
      ...rest,
      approval_url: b.state === 'awaiting_dad' && token ? `${env.PUBLIC_URL}/a/${token}` : null,
      fyi_text: b.dad_approval === 'skipped_by_operator' ? fyiText(await batchNames(db, nos.filter(no => !skipped.has(no)))) : null,
      progress: {
        total: states.size,
        policies_total: nos.length,
        completed: completedCount,
        calling: callingCount,
        pending: pendingCount,
        queued: queuedMobiles.size,
        retries: retryMobiles.size,
        skipped: skippedCount,
        failed: failedCount,
      },
      estimated_next_call_at: estimatedNextCallAt,
      estimated_completion_start: estimatedCompletionStart,
      estimated_completion_end: estimatedCompletionEnd,
      eta_reason: etaReason,
    },
    policies,
  };
}

export async function getBatchById(_req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const db = env.DB;
  const b = await db.prepare('SELECT * FROM batches WHERE id = ?').bind(params.id).first<BatchRow>();
  if (!b) return json({ error: 'unknown batch' }, 404);
  const now = new Date();
  const [settings, latest, spend] = await Promise.all([getSettings(db), coverage(db), monthSpendSummary(db, now)]);
  const pauseReason = await queuePauseReason(db, settings, now, spend.totalReservedPaise);
  return json(await buildBatchDetail(db, b, env, settings, latest, pauseReason, now));
}

export async function listBatches(_req: Request, env: Env): Promise<Response> {
  const db = env.DB;
  const openRows = (await db.prepare("SELECT * FROM batches WHERE state IN ('awaiting_dad', 'approved', 'calling') ORDER BY created_at DESC").all<BatchRow>()).results;
  const recentDone = openRows.length
    ? []
    : (await db.prepare("SELECT * FROM batches ORDER BY created_at DESC LIMIT 1").all<BatchRow>()).results;
  const rows = [...openRows, ...recentDone];
  if (!rows.length) return json({ batches: [] });
  const now = new Date();
  const [settings, latest, spend] = await Promise.all([getSettings(db), coverage(db), monthSpendSummary(db, now)]);
  const pauseReason = await queuePauseReason(db, settings, now, spend.totalReservedPaise);
  const batches = await Promise.all(rows.map((b) => buildBatchDetail(db, b, env, settings, latest, pauseReason, now)));
  return json({ batches });
}

export async function currentBatch(_req: Request, env: Env): Promise<Response> {
  const db = env.DB;
  const openRows = (await db.prepare("SELECT * FROM batches WHERE state IN ('awaiting_dad', 'approved', 'calling') ORDER BY created_at DESC").all<BatchRow>()).results;
  const b = openRows[0] ?? await db.prepare('SELECT * FROM batches ORDER BY created_at DESC LIMIT 1').first<BatchRow>();
  if (!b) return json({ batch: null, policies: [], batches: [] });
  const now = new Date();
  const [settings, latest, spend] = await Promise.all([getSettings(db), coverage(db), monthSpendSummary(db, now)]);
  const pauseReason = await queuePauseReason(db, settings, now, spend.totalReservedPaise);
  const primary = await buildBatchDetail(db, b, env, settings, latest, pauseReason, now);
  const otherOpen = openRows.slice(1);
  const others = await Promise.all(otherOpen.map((row) => buildBatchDetail(db, row, env, settings, latest, pauseReason, now)));
  return json({ ...primary, batches: [primary, ...others] });
}

// ---------------------------------------------------------------- dashboard overview

const nameSql = "COALESCE(NULLIF(c.display_name, ''), p.name)";

const CALL_LIST_SQL = `SELECT cl.id, cl.batch_id, cl.kind, cl.mobile, COALESCE(c.display_name, '') AS name, cl.policy_nos,
      cl.placed_at, cl.result_at, cl.connected, cl.duration_sec, cl.disposition, cl.summary, cl.language, cl.needs_review,
      cl.try_no, cl.dialled_number, cl.extracted, cl.sarvam_attempt_id FROM calls cl LEFT JOIN contacts c ON c.mobile = cl.mobile`;

interface CallListRow {
  id: string; batch_id: string | null; kind: string; mobile: string; name: string; policy_nos: string;
  placed_at: string; result_at: string | null; connected: number | null; duration_sec: number | null;
  disposition: string | null; summary: string | null; language: string | null; needs_review: number;
  try_no: number | null; dialled_number: string; extracted: string | null; sarvam_attempt_id: string | null;
}

/** A real customer call with no usable result, old enough that the result is overdue: only the operator can settle it. */
function canReconcile(c: Pick<CallListRow, 'kind' | 'mobile' | 'dialled_number' | 'placed_at' | 'result_at' | 'connected' | 'duration_sec' | 'disposition'>,
  ex: Record<string, unknown>, now: Date): boolean {
  return c.kind === 'customer' && c.dialled_number === c.mobile
    && (c.disposition === null ? c.result_at === null : c.disposition === 'result_unknown')
    && c.connected !== 1 && !((c.duration_sec ?? 0) > 0)
    && ex.placementRejected !== true && ex.placementCode !== 'operator_verified_dialled'
    && (elapsedSecSince(c.placed_at, now.getTime()) ?? 0) >= DELAYED_RESULT_SEC;
}

export const REACH_DAYS = 30;
/** Below this many calls a percentage is luck, not a finding. */
export const REACH_ENOUGH = 20;
interface ReachRow { key: string; dialled: number; picked_up: number; talked: number; enough: boolean }

/** How many calls were picked up, and how many became a conversation, by time of day and by try. */
async function reachStats(db: D1Database, now: Date) {
  const rows = (await db.prepare(`SELECT c.placed_at, c.result_at, c.connected, c.duration_sec, c.try_no, c.summary, c.disposition, c.extracted, c.policy_nos
      FROM calls c WHERE c.kind = 'customer' AND c.dialled_number = c.mobile AND ${notRejectedPlacement('c')} AND c.result_at IS NOT NULL AND c.placed_at >= ? AND c.placed_at <= ?`)
    .bind(new Date(now.getTime() - REACH_DAYS * 86_400_000).toISOString(), now.toISOString()).all<CallRow>()).results;
  const total: ReachRow = { key: 'all', dialled: 0, picked_up: 0, talked: 0, enough: false };
  const by_time = ['10–12', '12–4', '4–7'].map((key) => ({ ...total, key }));
  const by_try = ['1', '2', '3', '4–5'].map((key) => ({ ...total, key }));
  for (const c of rows) {
    const { kind } = describeAttempt(attemptSource(c));
    if (kind === 'lost') continue;   // nobody knows whether it was picked up
    const slot = slotOf(new Date(c.placed_at));
    const buckets = [total, slot && by_time[['morning', 'lunch', 'evening'].indexOf(slot)], by_try[Math.min(c.try_no ?? 1, 4) - 1]];
    for (const b of buckets) {
      if (!b) continue;
      b.dialled += 1;
      if (!isMissed(kind)) b.picked_up += 1;
      if (['answered', 'callback', 'other_person', 'unclear'].includes(kind)) b.talked += 1;
    }
  }
  for (const b of [total, ...by_time, ...by_try]) b.enough = b.dialled >= REACH_ENOUGH;
  return { days: REACH_DAYS, enough_calls: REACH_ENOUGH, total, by_time, by_try };
}

export async function overview(req: Request, env: Env): Promise<Response> {
  const db = env.DB;
  const q = new URL(req.url).searchParams.get('today');
  const now = q && YMD.test(q) ? new Date(Date.parse(`${q}T12:00:00.000+05:30`)) : new Date();
  const today = istDate(now);
  const s = await getSettings(db);
  const payments = (await db.prepare(`SELECT pr.policy_no, ${nameSql} AS name, p.mobile, p.product, p.premium, p.to_date,
      pr.promised_date, pr.after_expiry, pr.source, cl.summary AS said, cl.placed_at AS call_placed_at, cl.extracted AS call_extracted
      FROM promises pr JOIN policies p ON p.policy_no = pr.policy_no LEFT JOIN contacts c ON c.mobile = p.mobile
      LEFT JOIN calls cl ON cl.id = pr.source_call_id
      WHERE pr.state = 'open' AND p.renewed = 0
      ORDER BY pr.promised_date IS NULL, pr.promised_date, name`).all<Record<string, unknown>>()).results
    .map(({ call_extracted, ...r }) => {
      const ex = parseExtracted(call_extracted);
      const pCtx = policyPaymentContext(ex, typeof r.policy_no === 'string' ? r.policy_no : null);
      return {
        ...r,
        payment_context: pCtx,
        payment_route: pCtx === 'advisor_transfer_planned' ? 'advisor_transfer_planned' : 'standard',
        said: r.source === 'dad' ? 'Dad says they will pay' : (r.said ?? ''),
        overdue: typeof r.promised_date === 'string' && r.promised_date < today,
      };
    });
  const todos = (await db.prepare(`SELECT t.*, COALESCE(c.display_name, '') AS name,
      cl.disposition AS call_disposition, cl.placed_at AS call_placed_at, cl.summary AS call_summary, cl.extracted AS call_extracted,
      COALESCE(p.to_date, (SELECT MIN(p2.to_date) FROM policies p2 WHERE p2.mobile = t.mobile AND p2.renewed = 0)) AS policy_to_date,
      COALESCE(p.product, '') AS policy_product,
      COALESCE(p.premium, '') AS policy_premium
      FROM todos t
      LEFT JOIN calls cl ON cl.id = t.call_id
      LEFT JOIN contacts c ON c.mobile = t.mobile
      LEFT JOIN policies p ON p.policy_no = t.policy_no
      WHERE t.done_at IS NULL ORDER BY t.created_at DESC`)
    .all<Record<string, unknown>>()).results;
  const tomorrow = addDays(today, 1);
  const priorityOf = (toDate: unknown): 'overdue' | 'urgent' | 'high' | 'normal' => {
    if (typeof toDate !== 'string' || !YMD.test(toDate)) return 'normal';
    if (toDate < today) return 'overdue';
    if (toDate === today) return 'urgent';
    if (toDate === tomorrow) return 'high';
    return 'normal';
  };
  const priorityRank = { overdue: 0, urgent: 1, high: 2, normal: 3 } as const;
  const forDad = (t: Record<string, unknown>) => t.kind === 'call_back_dad' || t.kind === 'not_reached' ||
    (t.kind === 'review_result' && ['question_for_advisor','wants_human','needs_human'].includes(String(t.call_disposition)));
  const enrichTodo = (t: Record<string, unknown>) => {
    const ex = parseExtracted(t.call_extracted);
    const pCtx = policyPaymentContext(ex, typeof t.policy_no === 'string' ? t.policy_no : null);
    const detail = String(t.detail ?? '');
    const greetingDisconnect = ex.greetingDisconnect === true || detail.startsWith('Incomplete greeting-only disconnect');
    let category = 'advisor_callback';
    let reportedAction = '';
    let nextAction = 'Call customer and mark Done after resolving';
    if (t.kind === 'not_reached') {
      category = 'not_reached';
      reportedAction = 'Not reached by the AI calls';
      nextAction = 'Call them yourself, or try again from Plan calls';
    } else if (pCtx === 'advisor_transfer_reported' || detail.startsWith('Payment verification —')) {
      category = 'payment_verification';
      reportedAction = 'Reported transfer to advisor (unverified)';
      nextAction = 'Verify receipt and wait for portal renewal confirmation';
    } else if (pCtx === 'payment_help_requested' || detail.startsWith('Payment assistance —')) {
      category = 'payment_assistance';
      reportedAction = 'Asked how to pay';
      nextAction = 'Share payment guidance and mark Done';
    } else if (pCtx === 'advisor_transfer_planned' || detail.startsWith('Transfer planned —')) {
      category = 'advisor_transfer_planned';
      reportedAction = 'Plans to transfer to advisor';
      nextAction = 'Confirm date and follow up before renewal due date';
    } else if (t.kind === 'review_result' && t.call_disposition === 'wrong_number') {
      category = 'verify_number';
      reportedAction = 'Wrong number reported';
      nextAction = 'Update mobile on portal and mark fixed';
    } else if (t.kind === 'send_notice') {
      category = 'send_notice';
      reportedAction = 'Requested renewal notice';
      nextAction = 'Send renewal notice on WhatsApp';
    } else if (t.kind === 'review_result') {
      category = greetingDisconnect ? 'greeting_disconnect' : 'review_result';
      reportedAction = greetingDisconnect ? 'Disconnected during greeting' : 'Unclear or mismatched call result';
      nextAction = greetingDisconnect ? 'Review call before deciding whether to follow up' : 'Inspect transcript and resolve manually';
    } else if (t.call_disposition === 'wants_human' || detail.includes('wants to speak with advisor')) {
      reportedAction = 'Wants to speak with Shiva';
    } else if (t.call_disposition === 'question_for_advisor') {
      reportedAction = 'Question for advisor';
    } else if (t.call_disposition === 'not_renewing') {
      reportedAction = 'Indicated not renewing';
    } else if (t.call_disposition === 'complaint') {
      reportedAction = 'Complaint raised';
    }
    return { category, payment_context: pCtx, greeting_disconnect: greetingDisconnect, reported_action: reportedAction, next_action: nextAction };
  };
  const insurerClaims = (await db.prepare(`SELECT p.policy_no, ${nameSql} AS name, p.mobile, p.product, p.premium, p.to_date,
      cl.placed_at AS call_placed_at, cl.result_at AS call_result_at, cl.summary AS call_summary, cl.extracted AS call_extracted
      FROM calls cl, json_each(cl.policy_nos) j
      JOIN policies p ON p.policy_no = j.value
      LEFT JOIN contacts c ON c.mobile = p.mobile
      WHERE cl.kind = 'customer' AND cl.dialled_number = cl.mobile AND p.renewed = 0
        AND (
          cl.disposition = 'already_paid'
          OR (json_valid(cl.extracted) AND (
            json_extract(cl.extracted, '$.paymentContext') = 'insurer_payment_reported'
            OR (json_type(cl.extracted, '$.policyPaymentContexts') = 'object'
                AND (SELECT pc.value FROM json_each(cl.extracted, '$.policyPaymentContexts') pc WHERE pc.key = replace(p.policy_no, ' ', '')) = 'insurer_payment_reported')
          ))
        )
      ORDER BY cl.placed_at DESC LIMIT 40`).all<Record<string, unknown>>()).results
    .filter((row, idx, arr) => {
      const ex = parseExtracted(row.call_extracted);
      const pCtx = policyPaymentContext(ex, typeof row.policy_no === 'string' ? row.policy_no : null);
      if (pCtx === 'advisor_transfer_reported') return false;
      return arr.findIndex((x) => x.policy_no === row.policy_no) === idx;
    })
    .map(({ call_extracted: _ex, ...row }) => ({
      ...row,
      reported_action: 'Reported direct insurer payment (unverified)',
      next_action: 'Confirm via next portal scrape before marking renewed',
    }));
  const describeCall = ({ dialled_number, extracted, sarvam_attempt_id, ...r }: CallListRow) => {
      const est = callCostPaise(r);
      const ex = parseExtracted(extracted);
      const awaiting = r.result_at === null && r.disposition === null;
      const elapsedSec = awaiting ? elapsedSecSince(r.placed_at, now.getTime()) : null;
      return {
        ...r,
        remark: r.kind === 'customer' ? describeAttempt(attemptSource({ ...r, extracted })).remark : null,
        cost_paise: est.paise,
        cost_inr: paiseToInr(est.paise),
        cost_status: est.status,
        placement_rejected: ex.placementRejected === true,
        provider_accepted: Boolean(sarvam_attempt_id),
        can_confirm_dialled: r.result_at === null && canReconcile({ ...r, dialled_number }, ex, now),
        can_confirm_not_dialled: canReconcile({ ...r, dialled_number }, ex, now),
        payment_context: policyPaymentContext(ex, null),
        reminder_delivered: ex.reminderDelivered === true, greeting_disconnect: ex.greetingDisconnect === true,
        elapsed_sec: elapsedSec,
        result_delayed: elapsedSec !== null && elapsedSec >= DELAYED_RESULT_SEC,
        test: r.kind === 'customer' && isTestCall({ mobile: String(r.mobile ?? ''), dialled_number: String(dialled_number ?? '') }),
      };
  };
  const recent = (await db.prepare(`${CALL_LIST_SQL} ORDER BY cl.placed_at DESC LIMIT 50`).all<CallListRow>()).results.map(describeCall);
  // Every lost result holding up this renewal, however old: the recent list alone can hide one.
  const unverified = (await db.prepare(`${CALL_LIST_SQL} WHERE cl.kind = 'customer' AND cl.dialled_number = cl.mobile AND cl.result_at IS NULL
      AND EXISTS (SELECT 1 FROM policies p WHERE substr(p.mobile, -10) = substr(cl.mobile, -10) AND p.renewed = 0 AND p.to_date >= ?
        AND date(cl.placed_at, '+330 minutes') >= date(p.to_date, '-${CYCLE_DAYS} days'))
      ORDER BY cl.placed_at`).bind(today).all<CallListRow>()).results.map(describeCall).filter((c) => c.can_confirm_dialled);

  const [mFrom, mTo] = monthRange(now);
  const monthCalls = (await db.prepare(`SELECT kind, mobile, dialled_number, connected, duration_sec, disposition, result_at
      FROM calls c WHERE placed_at >= ? AND placed_at < ? AND ${notRejectedPlacement('c')}`).bind(mFrom, mTo)
    .all<{ kind: string; mobile: string; dialled_number: string; connected: number | null; duration_sec: number | null; disposition: string | null; result_at: string | null }>()).results;
  const realConnectedDurs: number[] = [];
  let realConnectedPaise = 0;
  let realTotalCalls = 0;
  let testCallsCount = 0;
  let testCallsPaise = 0;
  for (const mc of monthCalls) {
    const isTest = mc.kind === 'customer' && isTestCall({ mobile: mc.mobile, dialled_number: mc.dialled_number });
    const est = callCostPaise(mc);
    if (isTest) {
      testCallsCount += 1;
      if (est.status === 'confirmed' || est.status === 'in_flight') testCallsPaise += est.paise;
    } else if (mc.kind === 'customer' && (mc.result_at !== null || mc.disposition !== null)) {
      realTotalCalls += 1;
      if (mc.connected === 1 && typeof mc.duration_sec === 'number' && mc.duration_sec > 0) {
        realConnectedDurs.push(mc.duration_sec);
        realConnectedPaise += est.paise;
      }
    }
  }
  const reach = await reachStats(db, now);
  const connectedCount = realConnectedDurs.length;
  const within60Count = realConnectedDurs.filter((d) => d <= 60).length;

  const spend = await monthSpendSummary(db, now);
  const sarvamBalancePaise = await estimatedSarvamBalancePaise(db, s);
  const sarvamBalanceInr = sarvamBalancePaise === null ? null : paiseToInr(sarvamBalancePaise);
  const exhaustedRaw = await db.prepare("SELECT value FROM settings WHERE key = '_sarvam_exhausted_at'").first<string>('value');
  let sarvamExhaustedAt: string | null = null;
  if (exhaustedRaw) {
    try { sarvamExhaustedAt = JSON.parse(exhaustedRaw); } catch { sarvamExhaustedAt = exhaustedRaw; }
  }
  const lastTestCall = await db.prepare(`SELECT placed_at, connected, disposition, summary FROM calls
      WHERE kind = 'customer' AND dialled_number != mobile ORDER BY placed_at DESC LIMIT 1`)
    .first<{ placed_at: string; connected: number | null; disposition: string | null; summary: string | null }>();
  const openPolicies = (await db.prepare(`SELECT p.* FROM policies p JOIN batches b ON b.id=p.batch_id
      WHERE b.state IN ('approved','calling') AND p.renewed=0
      AND p.policy_no IN (SELECT value FROM json_each(b.policy_nos))
      AND p.policy_no NOT IN (SELECT value FROM json_each(b.portal_skipped))
      AND p.policy_no NOT IN (SELECT key FROM json_each(b.dad_excluded))`).all<PolicyRow>()).results;
  const openAttempts = await batchCallRecords(db, [...new Set(openPolicies.map(p => p.batch_id!))], s.callTestMode);
  const pendingContacts = new Set(openPolicies.filter(p => batchWork(p,openAttempts.has(batchCallKey(p.batch_id!,p.policy_no)),s.callTestMode))
    .map(p => normMobile(p.mobile))).size;
  const missingVoiceConfig = [
    !s.customerAgentId && 'Customer agent ID',
    !(s.customerAgentVersion > 0) && 'Customer agent version',
    !s.dadAgentId && 'Dad agent ID',
    !(s.dadAgentVersion > 0) && 'Dad agent version',
    !s.connectionId && 'Sarvam connection ID',
    !s.agentNumber && 'Rented calling number',
  ].filter(Boolean) as string[];
  const callBackList = todos.filter(forDad)
    .map((t) => {
      const priority = priorityOf(t.policy_to_date);
      const meta = enrichTodo(t);
      return {
        id: t.id, mobile: t.mobile, name: t.name, detail: t.detail, created_at: t.created_at,
        policy_no: t.policy_no ?? null, product: t.policy_product || null,
        to_date: t.policy_to_date ?? null, premium: t.policy_premium || null,
        call_placed_at: t.call_placed_at ?? null, summary: t.call_summary ?? null,
        priority,
        followup_category: meta.category,
        payment_context: meta.payment_context,
        greeting_disconnect: meta.greeting_disconnect,
        reported_action: meta.reported_action,
        next_action: meta.next_action,
      };
    })
    .sort((a, b) => priorityRank[a.priority] - priorityRank[b.priority]
      || String(a.to_date || '9999').localeCompare(String(b.to_date || '9999'))
      || String(b.created_at).localeCompare(String(a.created_at)));

  // Null means "could not check", which the dashboard must not show as "nothing to do".
  const check = await todaysCheck(env, now, s).catch((e: unknown) => {
    console.error('todays check failed', (e as Error)?.name);
    return null;
  });

  return json({
    contact_workflow_version: 1,
    check,
    worker_version: WORKER_VERSION,
    delayed_result_sec: DELAYED_RESULT_SEC,
    payments_due: payments,
    insurer_claims: insurerClaims,
    call_back: callBackList,
    todos: todos.filter(t => !forDad(t)).map(t => {
      const meta = enrichTodo(t);
      const { call_extracted: _ex, ...rest } = t;
      return {
        ...rest,
        kind: t.kind === 'review_result' && t.call_disposition === 'wrong_number' ? 'verify_number' : t.kind,
        followup_category: meta.category,
        payment_context: meta.payment_context,
        greeting_disconnect: meta.greeting_disconnect,
        reported_action: meta.reported_action,
        next_action: meta.next_action,
        policy_no: t.policy_no ?? null,
        product: t.policy_product || null,
        to_date: t.policy_to_date ?? null,
        premium: t.policy_premium || null,
      };
    }),
    recent_calls: recent,
    unverified_calls: unverified,
    month_spend_inr: spend.confirmedInr,
    in_flight_spend_inr: spend.inFlightInr,
    pending_calls_est_inr: paiseToInr(pendingContacts * TYPICAL_CALL_EST_PAISE),
    unknown_duration_calls: spend.unknownDurationCalls,
    unknown_duration_reserve_inr: spend.unknownDurationReserveInr,
    rented_number_monthly_inr: RENTED_NUMBER_MONTHLY_INR,
    budget_inr: s.budgetInr,
    cost_per_minute_inr: paiseToInr(TYPICAL_CALL_EST_PAISE),
    reserve_per_call_inr: paiseToInr(IN_FLIGHT_RESERVE_PAISE),
    analytics: {
      period: mFrom.slice(0, 7),
      total_calls: realTotalCalls,
      connected_calls: connectedCount,
      avg_duration_sec: connectedCount ? Math.round(realConnectedDurs.reduce((a, b) => a + b, 0) / connectedCount) : null,
      within_60s_pct: connectedCount ? Math.round((within60Count / connectedCount) * 100) : null,
      avg_cost_inr: connectedCount ? paiseToInr(Math.round(realConnectedPaise / connectedCount)) : null,
      test_calls_count: testCallsCount,
      test_calls_spend_inr: paiseToInr(testCallsPaise),
    },
    reach,
    sarvam_balance_inr: sarvamBalanceInr,
    sarvam_balance_entered_inr: s.sarvamBalanceInr,
    sarvam_balance_at: s.sarvamBalanceAt,
    sarvam_low_balance_inr: s.sarvamLowBalanceInr,
    sarvam_exhausted_at: sarvamExhaustedAt,
    submission_pause: await submissionPause(db, s, now),
    customer_agent_version: s.customerAgentVersion,
    dad_agent_version: s.dadAgentVersion,
    customer_agent_id: s.customerAgentId,
    dad_agent_id: s.dadAgentId,
    connection_id: s.connectionId,
    agent_number: s.agentNumber,
    missing_voice_config: missingVoiceConfig,
    last_test_call: lastTestCall ?? null,
    manual_calls: true, test_mode: s.callTestMode,
    last_sync_at: await latestSyncAt(db), last_scrape_at: await lastRun(db),
  });
}

export async function todoDone(_req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const at = nowIso();
  // Closing a historical wrong-number review is not proof that the number was repaired.
  await env.DB.prepare(`UPDATE contacts SET wrong_number=1, updated_at=? WHERE mobile IN
    (SELECT t.mobile FROM todos t JOIN calls c ON c.id=t.call_id WHERE t.id=? AND t.done_at IS NULL AND c.disposition='wrong_number')`)
    .bind(at, params.id).run();
  const r = await env.DB.prepare('UPDATE todos SET done_at = COALESCE(done_at, ?) WHERE id = ?').bind(at, params.id).run();
  return r.meta.changes ? json({ ok: true }) : json({ error: 'unknown todo' }, 404);
}

export async function upcoming(_req: Request, env: Env): Promise<Response> {
  const rows = (await env.DB.prepare(`SELECT p.policy_no, p.mobile, p.product, ${nameSql} AS name, p.cycle_attempts + 1 AS try_no, p.next_try_at
      FROM policies p LEFT JOIN batches b ON b.id = p.batch_id LEFT JOIN contacts c ON c.mobile = p.mobile
      WHERE p.next_try_at IS NOT NULL AND p.renewed = 0 AND (b.id IS NULL OR b.state IN ('approved', 'calling')) ORDER BY p.next_try_at`)
    .all<{ policy_no: string; mobile: string; product: string; name: string; try_no: number; next_try_at: string }>()).results;
  return json({ upcoming: rows.map((r) => ({ ...r, slot: slotOf(new Date(r.next_try_at)) ?? 'morning' })) });
}

/** Operator stops calls to this policy for the rest of its cycle. */
export async function cancelRetry(_req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const r = await env.DB.prepare(`UPDATE policies SET next_try_at = NULL, calls_stopped_at = COALESCE(calls_stopped_at, ?)
      WHERE policy_no = ? OR (mobile = (SELECT mobile FROM policies WHERE policy_no=?) AND next_try_at IS NOT NULL)`)
      .bind(nowIso(), params.policy_no, params.policy_no).run();
  return r.meta.changes ? json({ ok: true }) : json({ error: 'unknown policy' }, 404);
}

export async function callDetail(_req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const c = await env.DB.prepare(`SELECT cl.*, COALESCE(k.display_name, '') AS name FROM calls cl
      LEFT JOIN contacts k ON k.mobile = cl.mobile WHERE cl.id = ?`).bind(params.id).first<Record<string, unknown>>();
  if (!c) return json({ error: 'unknown call' }, 404);
  let extracted: unknown = null;
  try { extracted = c.extracted ? JSON.parse(c.extracted as string) : null; } catch { /* keep null */ }
  return json({ ...c, extracted });
}

/** Explicit operator reconciliation, not a dispatch action. The operator must have
 * verified a terminal non-dial in Sarvam, not merely a missing result. */
export async function confirmNotDialled(req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const db = env.DB;
  if ((await body<{ confirmed?: boolean }>(req)).confirmed !== true)
    return json({ error: 'Confirm in Sarvam Monitor that this call was never dialled.' }, 400);
  const c = await db.prepare('SELECT * FROM calls WHERE id=?').bind(params.id).first<CallRow>();
  if (!c) return json({ error: 'Unknown call' }, 404);
  const ex = parseExtracted(c.extracted);
  const now = new Date();
  if (!canReconcile(c, ex, now) || c.transcript?.trim())
    return json({ error: 'This call is not eligible for non-dial reconciliation. Check Sarvam Monitor.' }, 409);
  const mobile = normMobile(c.mobile);
  const noActive = `NOT EXISTS (SELECT 1 FROM policies p JOIN batches b ON b.id=p.batch_id
    WHERE substr(p.mobile,-10)=? AND b.state IN ('approved','calling','awaiting_dad'))`;
  const noNewer = `NOT EXISTS (SELECT 1 FROM calls newer WHERE newer.kind='customer'
    AND newer.dialled_number=newer.mobile AND substr(newer.mobile,-10)=? AND newer.id!=?
    AND newer.placed_at>=? AND ${notRejectedPlacement('newer')})`;
  const policies = await policiesByNo(db, JSON.parse(c.policy_nos));
  const stamp = now.toISOString();
  const key = uid();
  const claim = Array.isArray(ex.claimPolicies) ? ex.claimPolicies as Array<Record<string,unknown>> : [];
  const originalDay = istDate(new Date(c.placed_at));
  // Exact journal snapshots support mixed attempt counts. Legacy records are
  // refunded only when the cycle and counter agree; before calls_stopped_at a 3/3 could be
  // a manual cancellation, so it is never reset by inference.
  const restorable = policies.flatMap(p => {
    if (p.renewed || normMobile(p.mobile)!==mobile || p.next_try_at || p.last_slot!==c.slot) return [];
    const snap = claim.find(x => x.policy_no===p.policy_no);
    if (snap && snap.to_date===p.to_date && typeof snap.cycle_attempts==='number'
      && p.cycle_attempts===snap.cycle_attempts+1)
      return [{ p, tries: snap.cycle_attempts, slot: typeof snap.last_slot==='string' ? snap.last_slot : null }];
    if (!snap && p.cycle_attempts===c.try_no && p.cycle_attempts>0 && p.cycle_attempts<AUTO_TRIES
      && p.to_date>=originalDay && p.to_date<=addDays(originalDay,FIRST_CALL_DAYS))
      return [{ p, tries: p.cycle_attempts-1, slot: null }];
    return [];
  });
  const marker = `EXISTS (SELECT 1 FROM calls WHERE id=? AND json_extract(extracted,'$.verificationId')=?)`;
  const won = await db.batch([
    db.prepare(`UPDATE calls SET result_at=?, connected=0, disposition='result_unknown', needs_review=0, extracted=?,
      summary='Operator verified in Sarvam that the call was never dialled'
      WHERE id=? AND result_at IS ? AND disposition IS ?
      AND COALESCE(connected,0)=0 AND COALESCE(duration_sec,0)=0 AND trim(COALESCE(transcript,''))=''
      AND ${noActive}`)
      .bind(stamp, JSON.stringify({...ex, placementRejected:true, placementCode:'operator_verified_not_dialled',
        verificationId:key, verifiedAt:stamp, previousSummary:c.summary}), c.id, c.result_at, c.disposition, mobile),
    ...restorable.map(({p,tries,slot}) => db.prepare(`UPDATE policies SET cycle_attempts=?, last_slot=?
      WHERE policy_no=? AND to_date=? AND mobile=? AND renewed=0 AND cycle_attempts=?
      AND next_try_at IS NULL AND last_slot IS ? AND ${marker} AND ${noNewer}`)
      .bind(tries,slot,p.policy_no,p.to_date,p.mobile,p.cycle_attempts,p.last_slot,c.id,key,mobile,c.id,c.placed_at)),
    db.prepare(`UPDATE todos SET done_at=? WHERE call_id=? AND kind='review_result' AND done_at IS NULL AND ${marker}`)
      .bind(stamp,c.id,c.id,key),
  ]);
  if (won[0].meta.changes!==1) return json({ error: 'Remove this contact from any open batch first, or refresh if the call result changed meanwhile.' },409);
  const restored = won.slice(1,-1).reduce((sum,r) => sum+r.meta.changes,0);
  return json({ ok:true, restored_policies:restored, total_policies:policies.length });
}

/** The operator checked Sarvam and the customer's phone was rung, but the result is lost for good. The attempt stays
 * used and nothing is called: this only ends the hold, so the contact can be planned again like any other. */
export async function confirmDialled(req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const db = env.DB;
  if ((await body<{ confirmed?: boolean }>(req)).confirmed !== true)
    return json({ error: 'Confirm in Sarvam Monitor that this call was dialled.' }, 400);
  const c = await db.prepare('SELECT * FROM calls WHERE id=?').bind(params.id).first<CallRow>();
  if (!c) return json({ error: 'Unknown call' }, 404);
  const ex = parseExtracted(c.extracted);
  const now = new Date();
  if (!canReconcile(c, ex, now) || c.result_at)
    return json({ error: 'This call already has a result, or the result may still arrive. Refresh and check again.' }, 409);
  const stamp = now.toISOString();
  const [won] = await db.batch([
    db.prepare(`UPDATE calls SET result_at=?, disposition='result_unknown', needs_review=0, extracted=?,
      summary='Operator verified in Sarvam that the call was dialled; no result was received'
      WHERE id=? AND result_at IS NULL AND disposition IS ?`)
      .bind(stamp, JSON.stringify({ ...ex, placementCode: 'operator_verified_dialled', verifiedAt: stamp, previousSummary: c.summary }),
        c.id, c.disposition),
    db.prepare(`UPDATE todos SET done_at=? WHERE call_id=? AND kind='review_result' AND done_at IS NULL
      AND EXISTS (SELECT 1 FROM calls WHERE id=? AND result_at=?)`).bind(stamp, c.id, c.id, stamp),
  ]);
  if (won.meta.changes !== 1) return json({ error: 'The call result changed meanwhile. Refresh and check again.' }, 409);
  return json({ ok: true });
}
