import { loadCandidates } from './api';
import { estimatedSarvamBalancePaise, IN_FLIGHT_RESERVE_PAISE } from './billing';
import { getSettings } from './db';
import { normMobile } from './rules';
import { addDays, inCallingWindow, istDate, istMonth } from './time';
import type { Env, Settings } from './types';

/**
 * "Is everything all right today?" The background jobs leave a mark each time they finish or fail, and `todaysCheck`
 * turns that and the customers due soon into a short list of things a person has to do. An empty list means nothing.
 */
export type Job = 'calls' | 'results' | 'notes' | 'cleanup' | 'evening';
const JOB_KEY = '_job_';
const MIN = 60_000;
/** Three missed five-minute runs in a row. */
const STOPPED_AFTER_MS = 16 * MIN;
const APPROVAL_SLOW_MS = 2 * 3600_000;

interface JobMark { ok_at?: string; failed_at?: string }

/** Run one background job. A failure is recorded, never thrown, so the other jobs still run. */
export async function runJob(env: Env, now: Date, job: Job, work: () => Promise<unknown>): Promise<void> {
  const field = await work().then(() => 'ok_at', (e: unknown) => {
    // The name only: a database error can quote the row it failed on.
    console.error(`job ${job} failed`, (e as Error)?.name);
    return 'failed_at';
  });
  await env.DB.prepare(`INSERT INTO settings (key, value) VALUES (?, json_object('${field}', ?))
      ON CONFLICT(key) DO UPDATE SET value = json_set(value, '$.${field}', ?)`)
    .bind(JOB_KEY + job, now.toISOString(), now.toISOString()).run()
    .catch(() => console.error(`job ${job}: could not be recorded`));
}

/** Close what has settled itself, so only notes that need a person stay on the list. */
export async function tidyUp(env: Env, now: Date): Promise<void> {
  const db = env.DB;
  const at = now.toISOString();
  const s = await getSettings(db);
  // Dad's link ran out unanswered: let its customers go, or they could not be planned again.
  await db.prepare("UPDATE batches SET state = 'expired' WHERE state = 'awaiting_dad' AND expires_at IS NOT NULL AND expires_at <= ?").bind(at).run();
  // Every policy on this mobile is renewed: nothing is left to send, check or reach. Numbers to correct, opt-outs,
  // complaints and questions for Dad stay, because a renewal does not answer them.
  await db.prepare(`UPDATE todos SET done_at = ? WHERE done_at IS NULL AND mobile IS NOT NULL
      AND kind IN ('not_reached', 'send_notice', 'review_result')
      AND EXISTS (SELECT 1 FROM policies p WHERE p.mobile = todos.mobile AND p.renewed = 1)
      AND NOT EXISTS (SELECT 1 FROM policies p WHERE p.mobile = todos.mobile AND p.renewed = 0)
      AND NOT EXISTS (SELECT 1 FROM calls c WHERE c.id = todos.call_id AND (c.result_at IS NULL OR c.disposition IN
        ('wrong_number', 'do_not_call', 'complaint', 'question_for_advisor', 'wants_human', 'needs_human')))`).bind(at).run();
  const month = istMonth(now);
  await db.prepare(`UPDATE todos SET done_at = ? WHERE done_at IS NULL AND kind = 'review_result' AND mobile IS NULL
      AND detail LIKE 'Calling paused: budget reached for %' AND detail NOT LIKE ?`).bind(at, `%budget reached for ${month}%`).run();
  const exhausted = await db.prepare("SELECT 1 FROM settings WHERE key = '_sarvam_exhausted_at'").first();
  const balance = await estimatedSarvamBalancePaise(db, s);
  if (!exhausted && balance !== null && balance >= IN_FLIGHT_RESERVE_PAISE) {
    await db.prepare(`UPDATE todos SET done_at = ? WHERE done_at IS NULL AND kind = 'review_result' AND mobile IS NULL
        AND detail LIKE 'Calling paused: Sarvam credit balance%'`).bind(at).run();
  }
}

export interface CheckItem { id: string; level: 'stop' | 'act'; text: string; action: string; tab: 'plan' | 'queue' | 'followups' | 'scrape' | 'settings' | null }

const people = (n: number): string => `${n} customer${n === 1 ? '' : 's'}`;
const mobilesOf = (rows: { mobile: string }[]): number => new Set(rows.map((r) => normMobile(r.mobile))).size;

export async function todaysCheck(env: Env, now: Date, s: Settings): Promise<CheckItem[]> {
  const db = env.DB;
  const out: CheckItem[] = [];
  const marks = new Map((await db.prepare(`SELECT key, value FROM settings WHERE key LIKE '\\_job\\_%' ESCAPE '\\'`).all<{ key: string; value: string }>())
    .results.map((r) => { try { return [r.key.slice(JOB_KEY.length), JSON.parse(r.value) as JobMark] as const; } catch { return [r.key, {}] as const; } }));
  const latest = (m?: JobMark) => [m?.ok_at ?? '', m?.failed_at ?? ''].sort()[1];
  const failing = (m?: JobMark) => Boolean(m?.failed_at) && (m?.failed_at ?? '') > (m?.ok_at ?? '');
  const calls = marks.get('calls');
  // No mark at all only means this Worker has just been installed.
  if (calls && now.getTime() - Date.parse(latest(calls)) > STOPPED_AFTER_MS) {
    out.push({ id: 'stopped', level: 'stop', text: 'The calling service has stopped checking the queue. No calls are going out.',
      action: 'Ask the person who maintains the app to look at the Voice Worker.', tab: null });
  } else if (failing(calls)) {
    out.push({ id: 'calls_failing', level: 'stop', text: 'The last check of the call queue failed, so calls may not be going out.',
      action: 'It tries again every 5 minutes. If this stays, ask the person who maintains the app.', tab: null });
  }
  if (failing(marks.get('results'))) {
    out.push({ id: 'results_failing', level: 'act', text: 'Missing call results could not be looked up.',
      action: 'Check Call history before calling anyone again.', tab: 'followups' });
  }
  const dad = await db.prepare(`SELECT detail FROM todos WHERE kind = 'review_result' AND done_at IS NULL
      AND detail LIKE 'The evening call to Dad could not be placed%' ORDER BY created_at DESC LIMIT 1`).first<string>('detail');
  if (dad || failing(marks.get('evening'))) {
    out.push({ id: 'dad_call', level: 'act', text: 'Dad did not get his last evening summary call.',
      action: 'Tell him about the follow-ups yourself, and check the Dad agent in Voice settings.', tab: 'followups' });
  }

  const today = istDate(now);
  const tomorrow = addDays(today, 1);
  const { candidates, call_again, excluded } = await loadCandidates(env, now, s, 0);
  const soon = <T extends { to_date: string }>(rows: T[]) => rows.filter((r) => r.to_date <= tomorrow);
  const ready = soon([...candidates, ...call_again]);
  const missed = ready.filter((r) => r.group === 'not_connected');
  const never = ready.filter((r) => r.group !== 'not_connected' && !r.tries);
  const unpaid = ready.filter((r) => r.group !== 'not_connected' && r.tries);
  const waiting = [never.length && `${mobilesOf(never)} not called yet`, missed.length && `${mobilesOf(missed)} not connected`,
    unpaid.length && `${mobilesOf(unpaid)} answered earlier but not renewed`].filter(Boolean).join(', ');
  if (waiting) {
    out.push({ id: 'due_soon', level: 'act', text: `${people(mobilesOf(ready))} due today or tomorrow: ${waiting}. No call is booked for them.`,
      action: s.callTestMode ? 'Test mode is on, so calls would ring only your test number. Turn it off in Voice settings, or ring them yourself.'
        : inCallingWindow(now, s.noSundayCalls) ? 'Plan their calls now, or ring them yourself.' : 'Calls go out from 10 am to 7 pm. Ring them yourself if they are due today.',
      tab: s.callTestMode ? 'settings' : 'plan' });
  }
  // Everyone else due that soon whom the system will not call by itself, by what has to happen instead.
  const again = new Set(call_again.map((r) => r.policy_no));
  const left = soon(excluded).filter((r) => !again.has(r.policy_no));
  const add = (id: string, rows: typeof left, text: string, action: string, tab: CheckItem['tab']) => {
    if (rows.length) out.push({ id, level: 'act', text: `${people(mobilesOf(rows))} due today or tomorrow: ${text}`, action, tab });
  };
  const because = (...reasons: string[]) => left.filter((r) => reasons.includes(r.reason));
  // Missed today and due today: there is no later call left to wait for.
  const lastDay = because('contact_today').filter((r) => r.to_date === today && !r.ready_at && r.group === 'not_connected' && r.history.last !== 'waiting');
  add('ring_yourself', [...because('greeting_cuts', 'attempts'), ...lastDay], 'the AI calls could not reach them and will not try again.', 'Ask Dad to ring them personally.', 'plan');
  add('dad_pending', because('advisor_pending'), 'waiting for Dad to ring them back.', 'AI calls stay off until the follow-up is marked Done.', 'followups');
  add('answered', because('answered'), 'they gave an answer that still needs a person.', 'Read the note and follow up.', 'followups');
  add('verify', because('call_status_unknown'), 'the result of an earlier call is missing.', 'Settle it under Calls to verify.', 'followups');
  add('number', because('wrong_number', 'invalid_mobile', 'shared_mobile'), 'the mobile number needs checking.', 'Correct it, or ring them on another number.', 'plan');
  add('scrape', because('portal_old', 'portal_missing'), 'they cannot be called because the portal data is old.', 'Scrape these dates again.', 'scrape');
  add('consent', because('no_consent'), 'they have not agreed to calls yet.', 'Ask them, or ring them yourself.', 'plan');
  const slow = await db.prepare(`SELECT COUNT(*) AS n FROM batches WHERE state = 'awaiting_dad' AND created_at <= ?`)
    .bind(new Date(now.getTime() - APPROVAL_SLOW_MS).toISOString()).first<number>('n');
  if (slow) {
    out.push({ id: 'approval', level: 'act', text: 'Calls are still waiting for Dad to open his approval link.',
      action: 'Send the link again, or approve without him.', tab: 'queue' });
  }
  return out;
}
