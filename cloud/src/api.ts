import { DEFAULT_SETTINGS, getSettings, nowIso, putSettings } from './db';
import { body, json, webhookUrl } from './http';
import { callable, type Exclusion, FIRST_CALL_DAYS, normMobile } from './rules';
import { placeCall } from './sarvam';
import { addDays, istDate } from './time';
import { type ContactRow, type Env, type Lang, LANGS, type PolicyRow, type Settings } from './types';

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

interface SyncPolicy {
  policy_no?: unknown; mobile?: unknown; name?: unknown; to_date?: unknown; renewed?: unknown; members?: unknown;
  [k: string]: unknown;
}

const str = (v: unknown): string => (typeof v === 'string' || typeof v === 'number' ? String(v).trim() : '');
const titleCase = (n: string): string => n.toLowerCase().replace(/(^|[\s.'-])(\p{L})/gu, (_, a, b) => a + b.toUpperCase());
const relations = (v: unknown): string => JSON.stringify(
  Array.isArray(v) ? v.map((r) => str(r).toUpperCase()).filter((r) => /^[A-Z_ -]{1,30}$/.test(r)) : []);
const validIso = (v: unknown): string | null => (typeof v === 'string' && !Number.isNaN(Date.parse(v)) ? new Date(v).toISOString() : null);

/** Upsert the laptop's policies. Only the agreed fields are read; anything else in the payload is ignored. */
export async function syncPolicies(req: Request, env: Env): Promise<Response> {
  const b = await body<{ synced_at?: unknown; policies?: unknown }>(req);
  if (!Array.isArray(b.policies)) return json({ error: 'policies must be a list' }, 400);
  const syncedAt = validIso(b.synced_at) ?? nowIso();
  const db = env.DB;
  let upserted = 0;
  let renewedNow = 0;
  for (const raw of b.policies as SyncPolicy[]) {
    const policyNo = str(raw?.policy_no);
    const toDate = str(raw?.to_date);
    if (!policyNo || !YMD.test(toDate)) continue;
    const mobile = normMobile(str(raw.mobile));
    const name = str(raw.name);
    const renewed = raw.renewed === true || raw.renewed === 1 ? 1 : 0;
    const old = await db.prepare('SELECT to_date, renewed FROM policies WHERE policy_no = ?')
      .bind(policyNo).first<{ to_date: string; renewed: number }>();
    const newCycle = !old || old.to_date !== toDate;
    const justRenewed = renewed === 1 && (newCycle || old?.renewed !== 1);
    const fields = TEXT_FIELDS.map((f) => str(raw[f]));
    const stmts: D1PreparedStatement[] = [
      db.prepare(`INSERT INTO policies (policy_no, mobile, name, ${TEXT_FIELDS.join(', ')}, members, to_date, renewed,
          renewed_seen_at, synced_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(policy_no) DO UPDATE SET mobile = excluded.mobile, name = excluded.name,
          ${TEXT_FIELDS.map((f) => `${f} = excluded.${f}`).join(', ')}, members = excluded.members,
          to_date = excluded.to_date, renewed = excluded.renewed, synced_at = excluded.synced_at,
          renewed_seen_at = CASE WHEN ? THEN excluded.renewed_seen_at WHEN excluded.renewed = 0 THEN NULL ELSE renewed_seen_at END,
          cycle_attempts = CASE WHEN ? THEN 0 ELSE cycle_attempts END,
          last_slot = CASE WHEN ? THEN NULL ELSE last_slot END,
          batch_id = CASE WHEN ? THEN NULL ELSE batch_id END,
          next_try_at = CASE WHEN ? OR excluded.renewed = 1 THEN NULL ELSE next_try_at END`)
        .bind(policyNo, mobile, name, ...fields, relations(raw.members), toDate, renewed,
          justRenewed ? syncedAt : null, syncedAt, justRenewed ? 1 : 0, newCycle ? 1 : 0, newCycle ? 1 : 0,
          newCycle ? 1 : 0, newCycle ? 1 : 0),
      db.prepare(`INSERT INTO contacts (mobile, display_name, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(mobile) DO NOTHING`).bind(mobile, titleCase(name), syncedAt),
    ];
    if (renewed) {
      stmts.push(db.prepare("UPDATE promises SET state = 'kept' WHERE policy_no = ? AND state = 'open'").bind(policyNo));
    }
    await db.batch(stmts);
    upserted += 1;
    if (justRenewed) renewedNow += 1;
  }
  return json({ upserted, renewed_now: renewedNow });
}

interface CandidateOut extends PolicyRow {
  display_name: string;
  preferred_language: string | null;
  call_consent: string;
  family_ok: number;
  last_outcome: { disposition: string | null; at: string } | null;
  claimed_paid_but_pending: boolean;
}

/** Policy-level facts the rules need, read in three queries for the whole list. */
export async function loadCandidates(env: Env, todayYmd: string, s: Settings, lookbackDays = 15) {
  const db = env.DB;
  const policies = (await db.prepare(`SELECT * FROM policies WHERE to_date BETWEEN ? AND ?
      ORDER BY to_date, name, policy_no`)
    .bind(addDays(todayYmd, -lookbackDays), addDays(todayYmd, FIRST_CALL_DAYS)).all<PolicyRow>()).results;
  const nos = JSON.stringify(policies.map((p) => p.policy_no));
  const calls = (await db.prepare(`SELECT j.value AS policy_no, c.disposition, c.placed_at, c.result_at
      FROM calls c, json_each(c.policy_nos) j WHERE c.kind = 'customer'
      AND j.value IN (SELECT value FROM json_each(?)) ORDER BY c.placed_at DESC`)
    .bind(nos).all<{ policy_no: string; disposition: string | null; placed_at: string; result_at: string | null }>()).results;
  const promises = (await db.prepare(`SELECT policy_no, promised_date FROM promises WHERE state = 'open'
      AND policy_no IN (SELECT value FROM json_each(?)) ORDER BY created_at DESC`)
    .bind(nos).all<{ policy_no: string; promised_date: string | null }>()).results;
  const mobiles = JSON.stringify([...new Set(policies.map((p) => p.mobile))]);
  const contacts = new Map((await db.prepare('SELECT * FROM contacts WHERE mobile IN (SELECT value FROM json_each(?))')
    .bind(mobiles).all<ContactRow>()).results.map((c) => [c.mobile, c]));

  const candidates: CandidateOut[] = [];
  const excluded: { policy_no: string; name: string; reason: Exclusion }[] = [];
  for (const p of policies) {
    const mine = calls.filter((c) => c.policy_no === p.policy_no);
    const last = mine[0];
    const paid = mine.find((c) => c.disposition === 'already_paid');
    const claimsPaidAt = paid ? paid.result_at ?? paid.placed_at : null;
    const promise = promises.find((r) => r.policy_no === p.policy_no && r.promised_date);
    const c = contacts.get(p.mobile) ?? blankContact(p);
    const reason = callable(p, c, { openPromiseDate: promise?.promised_date ?? null, claimsPaidAt, lastSyncAt: p.synced_at },
      todayYmd, s);
    if (reason) {
      excluded.push({ policy_no: p.policy_no, name: p.name, reason });
      continue;
    }
    candidates.push({
      ...p, display_name: c.display_name, preferred_language: c.preferred_language, call_consent: c.call_consent,
      family_ok: c.family_ok, last_outcome: last ? { disposition: last.disposition, at: last.result_at ?? last.placed_at } : null,
      claimed_paid_but_pending: claimsPaidAt !== null,
    });
  }
  return { candidates, excluded };
}

function blankContact(p: PolicyRow): ContactRow {
  return { mobile: p.mobile, display_name: titleCase(p.name), preferred_language: null, language_source: 'learned',
    streak_language: null, streak_count: 0, call_consent: 'unknown', do_not_call: 0, dnc_reason: '', dnc_at: null,
    wrong_number: 0, family_ok: 0, dad_says_paid_at: null, answered_morning: 0, answered_lunch: 0,
    answered_evening: 0, updated_at: '' };
}

export async function candidates(req: Request, env: Env): Promise<Response> {
  const q = new URL(req.url).searchParams.get('today');
  const today = q && YMD.test(q) ? q : istDate(new Date());
  const out = await loadCandidates(env, today, await getSettings(env.DB));
  // Lapsed policies are listed only when the operator looks back; the default view starts today.
  out.excluded = out.excluded.filter((e) => e.reason !== 'past_due');
  return json(out);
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
    const ok = Array.isArray(def) ? Array.isArray(v) && v.every((x) => typeof x === 'string') : typeof v === typeof def;
    if (!ok) continue;
    if (k === 'dadLang' && !LANGS.includes(v as Lang)) continue;
    if (typeof v === 'number' && !(Number.isFinite(v) && v >= 0)) continue;
    clean[k] = v;
  }
  await putSettings(env.DB, clean as Partial<Settings>);
  return json(await getSettings(env.DB));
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
  return json(await db.prepare('SELECT * FROM contacts WHERE mobile = ?').bind(mobile).first());
}
