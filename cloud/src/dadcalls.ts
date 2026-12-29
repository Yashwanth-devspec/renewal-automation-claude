import { getSettings, notRejectedPlacement, uid } from './db';
import type { Placer } from './dispatch';
import { webhookUrl } from './http';
import { normMobile } from './rules';
import { placeCall } from './sarvam';
import { addDays, istDate } from './time';
import type { CallRow, Disposition, Env, TodoRow } from './types';

/** How a customer's day is counted for Dad, in the order the counts are read out. */
const CATEGORY: Record<Disposition, string> = {
  will_pay: 'will pay', already_paid: 'say they already paid', question_for_advisor: 'asked for you',
  wants_human: 'asked for you', needs_human: 'asked for you', complaint: 'asked for you', not_renewing: "won't renew",
  callback_requested: 'asked me to call later', not_policyholder: 'asked me to call later', send_notice: 'want the notice',
  no_answer: "didn't answer", busy: "didn't answer", switched_off: "didn't answer", dropped: "didn't answer",
  wrong_number: 'were a wrong number', do_not_call: 'asked not to be called', result_unknown: 'were unclear',
};
const ORDER = ['will pay', 'say they already paid', 'asked for you', "won't renew", 'asked me to call later',
  'want the notice', "didn't answer", 'were a wrong number', 'asked not to be called', 'were unclear'];

/** English text the Dad agent reads out in his language; null when no customer was called since the last summary. */
export function buildEveningSummary(calls: CallRow[], todos: TodoRow[], names: Record<string, string>): string | null {
  const latest = new Map<string, CallRow>();
  for (const c of [...calls].filter((x) => x.kind === 'customer').sort((a, b) => (a.placed_at < b.placed_at ? -1 : 1))) {
    latest.set(c.mobile, c);
  }
  if (!latest.size) return null;
  const lines: string[] = [];
  // Customers waiting for him first, then those the calls could not reach.
  const callBack = (['call_back_dad', 'not_reached'] as const).flatMap((k) => todos.filter((t) => t.kind === k && !t.done_at));
  if (callBack.length) {
    lines.push('Please call back:');
    for (const t of callBack) {
      const name = (t.mobile && names[t.mobile]) || '';
      const rest = name && t.detail.startsWith(name) ? t.detail.slice(name.length).trim() : t.detail;
      lines.push(name ? `${name} — ${rest}` : t.detail);
    }
  }
  const counts = new Map<string, number>();
  for (const c of latest.values()) {
    const cat = CATEGORY[c.disposition ?? 'result_unknown'];
    counts.set(cat, (counts.get(cat) ?? 0) + 1);
  }
  const n = latest.size;
  const parts = ORDER.filter((k) => counts.has(k)).map((k) => `${counts.get(k)} ${k}`);
  lines.push(`I called ${n} customer${n === 1 ? '' : 's'}: ${parts.join(', ')}.`);
  const escalated = new Set(callBack.map((t) => t.mobile));
  for (const [mobile, c] of latest) {
    if (escalated.has(mobile)) continue;
    const name = names[mobile] || 'A customer';
    lines.push(`${name} — ${c.summary?.trim() || CATEGORY[c.disposition ?? 'result_unknown']}`);
  }
  return lines.join('\n');
}

/** UTC ISO bounds of an IST day. */
function istDayRange(now: Date): [string, string] {
  const day = istDate(now);
  const at = (d: string) => new Date(Date.parse(`${d}T00:00:00.000+05:30`)).toISOString();
  return [at(day), at(addDays(day, 1))];
}

async function dadCallsToday(db: D1Database, now: Date): Promise<CallRow[]> {
  const [from, to] = istDayRange(now);
  return (await db.prepare(`SELECT * FROM calls WHERE kind = 'dad_evening' AND placed_at >= ? AND placed_at < ?
      ORDER BY placed_at`).bind(from, to).all<CallRow>()).results;
}

async function callDad(env: Env, now: Date, summary: string, place: Placer, tryNo: number, retryOf: string | null): Promise<boolean> {
  const db = env.DB;
  const s = await getSettings(db);
  let attemptId: string;
  try {
    ({ attemptId } = await place(env, s, { to: s.dadPhone, agent: 'dad', variables: { summary, language: s.dadLang },
      webhookUrl: webhookUrl(env.PUBLIC_URL, env.WEBHOOK_SECRET) }));
  } catch (e) {
    console.error('dad call failed', (e as Error).message);
    await db.prepare("INSERT INTO todos (id, kind, detail, created_at) VALUES (?, 'review_result', ?, ?)")
      .bind(uid(), `The evening call to Dad could not be placed (${(e as Error).message}). Check Settings.`, now.toISOString()).run();
    return false;
  }
  await db.prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, sarvam_attempt_id, dialled_number, placed_at, summary,
      try_no, retry_of) VALUES (?, 'dad_evening', ?, '[]', ?, ?, ?, ?, ?, ?)`)
    .bind(uid(), normMobile(s.dadPhone), attemptId, s.callTestMode ? s.testNumber : s.dadPhone, now.toISOString(), summary,
      tryNo, retryOf).run();
  return true;
}

/** 18:30 IST: call Dad with the day's summary. At most once a day. */
export async function eveningCall(env: Env, now: Date, place: Placer = placeCall): Promise<boolean> {
  const db = env.DB;
  if ((await dadCallsToday(db, now)).length) return false;
  // Everything since the previous summary went out (calls and call-backs after 18:30 included), else since today began.
  const [startOfToday, to] = istDayRange(now);
  const prev = await db.prepare(`SELECT MAX(placed_at) AS at FROM calls WHERE kind = 'dad_evening' AND try_no = 1
      AND placed_at < ?`).bind(startOfToday).first<{ at: string | null }>();
  const from = prev?.at ?? startOfToday;
  const calls = (await db.prepare(`SELECT * FROM calls c WHERE kind = 'customer' AND ${notRejectedPlacement('c')} AND placed_at < ?
      AND (placed_at >= ? OR result_at >= ?)`).bind(to, from, from).all<CallRow>()).results;
  const todos = (await db.prepare(`SELECT * FROM todos WHERE kind IN ('call_back_dad', 'not_reached') AND done_at IS NULL
      AND created_at >= ? AND created_at < ? ORDER BY created_at`).bind(from, to).all<TodoRow>()).results;
  const mobiles = JSON.stringify([...new Set([...calls.map((c) => c.mobile), ...todos.map((t) => t.mobile ?? '')])]);
  const names = Object.fromEntries((await db.prepare(`SELECT mobile, display_name FROM contacts
      WHERE mobile IN (SELECT value FROM json_each(?))`).bind(mobiles).all<{ mobile: string; display_name: string }>())
    .results.map((r) => [r.mobile, r.display_name]));
  const summary = buildEveningSummary(calls, todos, names);
  if (!summary) return false;
  return callDad(env, now, summary, place, 1, null);
}

/** 19:30 IST: one retry if Dad did not pick up the evening call. */
export async function eveningRetry(env: Env, now: Date, place: Placer = placeCall): Promise<boolean> {
  const today = await dadCallsToday(env.DB, now);
  if (today.length !== 1 || today[0].connected === 1) return false;
  return callDad(env, now, today[0].summary ?? '', place, 2, today[0].id);
}
