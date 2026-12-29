import { attemptSource, describeAttempt, type History, summarise } from './history';
import { differentPeople, normMobile, type CallableCtx, type TodayCall } from './rules';
import { addDays, istDate } from './time';
import type { CallRow, ContactRow, Disposition, PolicyRow, Settings } from './types';

export const DEFAULT_SETTINGS: Settings = {
  callTestMode: true,
  testNumber: '',
  consentRequired: true,
  dadPhone: '',
  dadLang: 'kn',
  ownNumbers: [],
  noSundayCalls: false,
  budgetInr: 3000,
  costPerMinuteInr: 4,
  customerAgentId: '',
  dadAgentId: '',
  customerAgentVersion: 0,
  dadAgentVersion: 0,
  connectionId: '',
  agentNumber: '',
  benefitLines: [],
  sarvamBalanceInr: null,
  sarvamBalanceAt: null,
  sarvamLowBalanceInr: 200,
};

export async function getSettings(db: D1Database): Promise<Settings> {
  const { results } = await db.prepare('SELECT key, value FROM settings').all<{ key: string; value: string }>();
  const s: Settings = structuredClone(DEFAULT_SETTINGS);
  for (const { key, value } of results) {
    if (key in s) (s as unknown as Record<string, unknown>)[key] = JSON.parse(value);
  }
  return s;
}

export async function putSettings(db: D1Database, values: Partial<Settings>): Promise<void> {
  const stmts = Object.entries(values)
    .filter(([k, v]) => k in DEFAULT_SETTINGS && v !== undefined)
    .map(([k, v]) => db.prepare('INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value')
      .bind(k, JSON.stringify(v)));
  if (stmts.length) await db.batch(stmts);
}

/** A definite provider refusal before dialing is retained for diagnostics, not counted as a customer attempt. */
export const notRejectedPlacement = (alias: string) =>
  `json_extract(CASE WHEN json_valid(${alias}.extracted) THEN ${alias}.extracted ELSE '{}' END, '$.placementRejected') IS NOT 1`;

/** A call journal entry can belong to a grouped submission spanning batch ids. The
 * policy's current assignment and creation time also identify it in that case. */
export async function batchCallRecords(db: D1Database, batchIds: string[], test: boolean) {
  const rows = (await db.prepare(`SELECT b.id AS planned_batch, j.value AS policy_no, c.disposition, c.result_at, c.placed_at, c.needs_review, c.extracted, c.sarvam_attempt_id
    FROM batches b JOIN calls c ON c.kind='customer'
    JOIN json_each(c.policy_nos) j JOIN policies p ON p.policy_no=j.value
    WHERE b.id IN (SELECT value FROM json_each(?))
      AND j.value IN (SELECT value FROM json_each(b.policy_nos))
      AND (c.batch_id=b.id OR (c.batch_id IS NOT NULL AND p.batch_id=b.id AND c.placed_at>=b.created_at))
      AND (c.dialled_number != c.mobile)=? AND ${notRejectedPlacement('c')}
    ORDER BY c.placed_at, c.id`).bind(JSON.stringify(batchIds), test ? 1 : 0)
    .all<Pick<CallRow, "disposition" | "result_at" | "placed_at" | "needs_review" | "extracted" | "sarvam_attempt_id"> & { planned_batch: string; policy_no: string }>()).results;
  return new Map(rows.map(r => [batchCallKey(r.planned_batch, r.policy_no), r]));
}

export const batchCallKey = (batchId: string, policyNo: string) => JSON.stringify([batchId, policyNo]);

/** A missing webhook is not proof that a previous call was never dialled.
 * Closing a review task must not clear this safety hold. */
export const unresolvedPlacement = (alias: string) =>
  `${alias}.kind='customer' AND ${alias}.dialled_number=${alias}.mobile
    AND ${alias}.result_at IS NULL AND ${alias}.disposition='result_unknown'
    AND ${notRejectedPlacement(alias)}`;

/** A renewal's calls all happen within this many days of its due date. An older lost result is about an
 * earlier renewal, so it says nothing about whether this one may be called. */
export const CYCLE_DAYS = 30;

export function customerConfigKey(s: Settings): string {
  return JSON.stringify([s.customerAgentId, s.customerAgentVersion, s.connectionId, s.agentNumber, s.callTestMode, s.testNumber]);
}

/** Short cooldown after a definite rejection, lifted immediately when voice configuration changes. */
export async function submissionPause(db: D1Database, s: Settings, now: Date): Promise<string | null> {
  const raw = await db.prepare("SELECT value FROM settings WHERE key = '_sarvam_submission_pause'").first<string>('value');
  if (!raw) return null;
  try {
    const v = JSON.parse(raw);
    return v.config === customerConfigKey(s) && Date.parse(v.until) > now.getTime()
      ? (v.reason === 'rate_limit' ? 'Sarvam rate limit: waiting before retry' : 'Sarvam configuration rejected: check Voice settings') : null;
  } catch { return null; }
}

export const uid = (): string => crypto.randomUUID();
export const nowIso = (now: Date = new Date()): string => now.toISOString();

// ---------------------------------------------------------------- policy facts shared by candidates, batches and dispatch

export interface LastOutcome { disposition: Disposition | null; at: string }
export interface PolicyFacts {
  policy: PolicyRow;
  contact: ContactRow;
  ctx: CallableCtx;
  last: LastOutcome | null;
  /** This policy's calls in the current renewal, with the remark to show. */
  history: History;
}

export const titleCase = (n: string): string =>
  n.toLowerCase().replace(/(^|[\s.'-])(\p{L})/gu, (_, a: string, b: string) => a + b.toUpperCase());

export function blankContact(p: PolicyRow): ContactRow {
  return { mobile: p.mobile, display_name: titleCase(p.name), preferred_language: null, language_source: 'learned',
    streak_language: null, streak_count: 0, call_consent: 'unknown', do_not_call: 0, dnc_reason: '', dnc_at: null,
    wrong_number: 0, family_ok: 0, dad_says_paid_at: null, answered_morning: 0, answered_lunch: 0,
    answered_evening: 0, updated_at: '' };
}

export async function policiesByNo(db: D1Database, nos: string[]): Promise<PolicyRow[]> {
  return (await db.prepare('SELECT * FROM policies WHERE policy_no IN (SELECT value FROM json_each(?))')
    .bind(JSON.stringify(nos)).all<PolicyRow>()).results;
}

export async function latestSyncAt(db: D1Database): Promise<string | null> {
  return db.prepare('SELECT MAX(synced_at) AS s FROM policies').first<string | null>('s');
}

/** Contact, rule context and last outcome for each policy, in three queries; keeps the input order. */
export async function loadPolicyFacts(db: D1Database, policies: PolicyRow[]): Promise<PolicyFacts[]> {
  const nos = JSON.stringify(policies.map((p) => p.policy_no));
  const calls = (await db.prepare(`SELECT j.value AS policy_no,
      CASE WHEN json_type(CASE WHEN json_valid(c.extracted) THEN c.extracted ELSE '{}' END,
                          '$.policyDispositions') = 'object'
        THEN (SELECT o.value FROM json_each(c.extracted, '$.policyDispositions') o
              WHERE o.key = replace(j.value, ' ', '') AND json_extract(c.extracted, '$.confident') = 1)
        ELSE c.disposition END AS disposition, c.disposition AS raw_disposition,
      COALESCE(
        CASE WHEN json_type(CASE WHEN json_valid(c.extracted) THEN c.extracted ELSE '{}' END, '$.policyPaymentContexts') = 'object'
          THEN (SELECT pc.value FROM json_each(c.extracted, '$.policyPaymentContexts') pc WHERE pc.key = replace(j.value, ' ', ''))
          ELSE NULL END,
        CASE WHEN json_valid(c.extracted) THEN json_extract(c.extracted, '$.paymentContext') ELSE NULL END
      ) AS payment_context,
      c.id, c.placed_at, c.result_at, c.connected, c.duration_sec, c.try_no, c.summary, c.extracted, c.policy_nos
      FROM calls c, json_each(c.policy_nos) j WHERE c.kind = 'customer'
      AND c.dialled_number = c.mobile -- test-mode calls rang the test number: not the customer's answer
      AND ${notRejectedPlacement('c')}
      AND j.value IN (SELECT value FROM json_each(?)) ORDER BY c.placed_at DESC`)
    .bind(nos).all<{ policy_no: string; disposition: Disposition | null; raw_disposition: Disposition | null; payment_context: string | null }
      & Pick<CallRow, 'id' | 'placed_at' | 'result_at' | 'connected' | 'duration_sec' | 'try_no' | 'summary' | 'extracted' | 'policy_nos'>>()).results;
  const promises = (await db.prepare(`SELECT policy_no, promised_date FROM promises WHERE state = 'open'
      AND promised_date IS NOT NULL AND policy_no IN (SELECT value FROM json_each(?)) ORDER BY created_at DESC`)
    .bind(nos).all<{ policy_no: string; promised_date: string }>()).results;
  const normSet = [...new Set(policies.flatMap((p) => [p.mobile, normMobile(p.mobile)]).filter(Boolean))];
  const mobiles = JSON.stringify(normSet);
  const contacts = new Map((await db.prepare('SELECT * FROM contacts WHERE mobile IN (SELECT value FROM json_each(?))')
    .bind(mobiles).all<ContactRow>()).results.map((c) => [normMobile(c.mobile) || c.mobile, c]));
  // Existing review tasks from low-confidence webhooks also hold the contact.
  const holds = (await db.prepare(`SELECT t.mobile, t.kind, t.call_id, c.disposition, c.placed_at, c.result_at, c.connected, c.duration_sec,
    c.try_no, c.summary, c.extracted, COALESCE(c.policy_nos, '[]') AS policy_nos FROM todos t
    LEFT JOIN calls c ON c.id=t.call_id WHERE t.done_at IS NULL
    AND t.mobile IN (SELECT value FROM json_each(?))`).bind(mobiles)
    .all<{ mobile: string; kind: string; call_id: string | null; disposition: Disposition | null }
      & Pick<CallRow, 'placed_at' | 'result_at' | 'connected' | 'duration_sec' | 'try_no' | 'summary' | 'extracted' | 'policy_nos'>>()).results
    // A call cut in the greeting is reviewed, but nobody is waiting for Dad because of it.
    .map((h) => ({ ...h, greeting: h.kind === 'review_result' && h.call_id !== null && describeAttempt(attemptSource(h)).kind === 'greeting' }));
  const unresolved = (await db.prepare(`SELECT c.mobile, MAX(c.placed_at) AS placed_at FROM calls c
      WHERE ${unresolvedPlacement('c')} AND substr(c.mobile,-10) IN (SELECT value FROM json_each(?)) GROUP BY c.mobile`).bind(mobiles)
    .all<{ mobile: string; placed_at: string }>()).results;
  const namesOn = new Map<string, string[]>();
  for (const r of (await db.prepare('SELECT mobile, name FROM policies WHERE mobile IN (SELECT value FROM json_each(?))')
    .bind(mobiles).all<{ mobile: string; name: string }>()).results) {
    const mk = normMobile(r.mobile) || r.mobile;
    namesOn.set(mk, [...(namesOn.get(mk) ?? []), r.name]);
  }
  return policies.map((p) => {
    const mine = calls.filter((c) => c.policy_no === p.policy_no);
    const paid = mine.find((c) =>
      (c.disposition === 'already_paid' && c.payment_context !== 'advisor_transfer_reported')
      || c.payment_context === 'insurer_payment_reported');
    const last = mine[0];
    const mk = normMobile(p.mobile) || p.mobile;
    const cycleStart = addDays(p.to_date, -CYCLE_DAYS);
    const cycle = mine.filter((c) => istDate(new Date(c.placed_at)) >= cycleStart).reverse();
    const attempts = cycle.map((c) => describeAttempt(attemptSource({ ...c, disposition: c.raw_disposition }, p.policy_no)));
    const history = summarise(attempts);
    const answerCall = [...cycle].reverse().find((c) => c.placed_at === history.answered_at)?.id;
    return {
      policy: p,
      history,
      contact: contacts.get(mk) ?? blankContact(p),
      ctx: {
        openPromiseDate: promises.find((r) => r.policy_no === p.policy_no)?.promised_date ?? null,
        claimsPaidAt: paid ? paid.result_at ?? paid.placed_at : null,
        lastSyncAt: p.synced_at,
        sharedMobile: differentPeople(namesOn.get(mk) ?? [p.name]),
        unresolvedCall: unresolved.some((r) => (normMobile(r.mobile) || r.mobile) === mk
          && istDate(new Date(r.placed_at)) >= addDays(p.to_date, -CYCLE_DAYS)),
        answered: history.answer !== null,
        answerOpen: Boolean(answerCall) && holds.some((h) => h.call_id === answerCall && ['review_result', 'send_notice'].includes(h.kind)),
        greetingCuts: history.greeting_cuts,
        advisorPending: holds.some(h => (normMobile(h.mobile ?? '') || h.mobile) === mk && (h.kind === 'call_back_dad' ||
          (h.kind === 'review_result' && !h.greeting && (['question_for_advisor', 'wants_human', 'needs_human'].includes(h.disposition ?? '') || (h.disposition === 'result_unknown' && !h.result_at))))),
        wrongNumberPending: holds.some(h => (normMobile(h.mobile ?? '') || h.mobile) === mk && h.kind === 'review_result' && h.disposition === 'wrong_number'),
      },
      last: last ? { disposition: last.disposition ?? (last.result_at ? (['question_for_advisor', 'wants_human', 'needs_human', 'wrong_number'].includes(last.raw_disposition ?? '') ? last.raw_disposition : 'result_unknown') : null), at: last.result_at ?? last.placed_at } : null,
    };
  });
}

/** Real customer calls placed on this IST day, per mobile, oldest first. */
export async function todaysCalls(db: D1Database, today: string): Promise<Map<string, TodayCall[]>> {
  const rows = (await db.prepare(`SELECT c.mobile, c.disposition, c.placed_at, c.result_at, c.connected, c.duration_sec, c.try_no, c.summary,
      c.extracted, c.policy_nos FROM calls c WHERE c.kind = 'customer' AND c.dialled_number = c.mobile AND ${notRejectedPlacement('c')}
      AND c.placed_at >= ? AND c.placed_at < ? ORDER BY c.placed_at`)
    .bind(...[today, addDays(today, 1)].map((d) => new Date(Date.parse(`${d}T00:00:00+05:30`)).toISOString()))
    .all<Pick<CallRow, 'mobile' | 'disposition' | 'placed_at' | 'result_at' | 'connected' | 'duration_sec' | 'try_no' | 'summary' | 'extracted' | 'policy_nos'>>()).results;
  const out = new Map<string, TodayCall[]>();
  for (const r of rows) {
    const key = normMobile(r.mobile);
    const { kind } = describeAttempt(attemptSource(r));
    out.set(key, [...(out.get(key) ?? []), { placed_at: r.placed_at, missed: ['no_answer', 'busy', 'failed'].includes(kind),
      waiting: kind === 'waiting' }]);
  }
  return out;
}
