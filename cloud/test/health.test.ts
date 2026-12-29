import { beforeEach, describe, expect, it } from 'vitest';
import { eveningCall, eveningRetry } from '../src/dadcalls';
import { getSettings } from '../src/db';
import { runJob, tidyUp, todaysCheck } from '../src/health';
import { placeCall, type PlaceCall, SarvamError } from '../src/sarvam';
import type { Settings } from '../src/types';
import { fakeMobile as m, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const NOW = new Date('2026-12-29T06:00:00.000Z');        // 11:30 IST, a Tuesday
const later = (min: number) => new Date(NOW.getTime() + min * 60_000);
const run = (sql: string, ...args: unknown[]) => DB().prepare(sql).bind(...args).run();
const openTodos = async () => (await DB().prepare('SELECT id, detail FROM todos WHERE done_at IS NULL ORDER BY id').all<{ id: string; detail: string }>()).results;
const live = async (o: Partial<Settings> = {}): Promise<Settings> => ({ ...await getSettings(DB()), callTestMode: false, ...o });
beforeEach(reset);

async function person(n: number, o: { due?: string; renewed?: number; tries?: number; consent?: string; wrong?: number; seen?: string } = {}) {
  const seen = o.seen ?? '2026-12-29T03:00:00.000Z';
  await run(`INSERT INTO policies (policy_no, mobile, name, product, premium, sum_insured, cumulative_bonus, addon_premium, members, to_date, renewed, cycle_attempts, synced_at, portal_run_at)
    VALUES (?, ?, ?, 'Plan', '9000', '', '', '', '[]', ?, ?, ?, ?, ?)`, `P/${n}`, m(n), `Person ${n}`, o.due ?? '2026-12-30', o.renewed ?? 0, o.tries ?? 0, seen, seen);
  await run('INSERT INTO contacts (mobile, display_name, call_consent, wrong_number, updated_at) VALUES (?, ?, ?, ?, ?)', m(n), `Person ${n}`, o.consent ?? 'yes', o.wrong ?? 0, seen);
}
const called = (n: number, o: { id?: string; disposition?: string; connected?: number; at?: string; test?: boolean; summary?: string } = {}) =>
  run(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, connected, disposition, summary, try_no)
    VALUES (?, 'customer', ?, ?, ?, ?, ?, ?, ?, ?, 1)`, o.id ?? `c${n}`, m(n), JSON.stringify([`P/${n}`]), o.test ? m(99) : m(n),
  o.at ?? '2026-12-28T06:00:00.000Z', o.at ?? '2026-12-28T06:01:00.000Z', o.connected ?? 0, o.disposition ?? 'no_answer', o.summary ?? '');
const todo = (id: string, kind: string, n: number | null, o: { call?: string; detail?: string } = {}) =>
  run('INSERT INTO todos (id, kind, mobile, detail, call_id, created_at) VALUES (?, ?, ?, ?, ?, ?)', id, kind, n === null ? null : m(n), o.detail ?? 'x', o.call ?? null, NOW.toISOString());

describe("today's check", () => {
  const ids = async (now = NOW, s?: Settings) => (await todaysCheck(testEnv, now, s ?? await live())).map((i) => i.id);

  it('has nothing to say when nobody due soon is waiting', async () => {
    await person(1, { due: '2027-01-06' });
    await person(2, { renewed: 1 });
    expect(await ids()).toEqual([]);
  });

  it('names customers due soon with no call booked, counting people rather than policies', async () => {
    await person(1);
    await person(2, { tries: 1 });
    await called(2);
    const [item] = await todaysCheck(testEnv, NOW, await live());
    expect(item).toMatchObject({ id: 'due_soon', tab: 'plan' });
    expect(item.text).toContain('2 customers due today or tomorrow: 1 not called yet, 1 not connected');
  });

  it('says that test mode is what stops them', async () => {
    await person(1);
    const [item] = await todaysCheck(testEnv, NOW, await live({ callTestMode: true }));
    expect(item).toMatchObject({ id: 'due_soon', tab: 'settings' });
    expect(item.action).toContain('Test mode is on');
  });

  it('never says all good while someone due soon needs a person', async () => {
    await person(1, { wrong: 1 });
    await person(2, { consent: 'unknown' });
    await person(3, { seen: '2026-12-20T03:00:00.000Z' });
    await person(4, { tries: 5 });
    await person(5);
    await todo('t5', 'call_back_dad', 5);
    expect((await ids()).sort()).toEqual(['consent', 'dad_pending', 'number', 'ring_yourself', 'scrape']);
  });

  it('reports a queue that stopped or fails, and forgets it once it works', async () => {
    await runJob(testEnv, NOW, 'calls', async () => {});
    expect(await ids(later(10))).toEqual([]);
    expect(await ids(later(20))).toEqual(['stopped']);
    await runJob(testEnv, later(20), 'calls', async () => { throw new Error('boom'); });
    expect(await ids(later(21))).toEqual(['calls_failing']);
    await runJob(testEnv, later(25), 'calls', async () => {});
    expect(await ids(later(26))).toEqual([]);
  });
});

describe('tidying up', () => {
  it('closes notes a renewal has settled and keeps the ones it has not', async () => {
    await person(1, { renewed: 1 });
    await person(2);
    await called(1, { id: 'unclear', disposition: 'result_unknown', connected: 1 });
    await called(1, { id: 'wrong', disposition: 'wrong_number', connected: 1 });
    await todo('a', 'review_result', 1, { call: 'unclear' });
    await todo('b', 'send_notice', 1);
    await todo('c', 'review_result', 1, { call: 'wrong' });
    await todo('d', 'call_back_dad', 1);
    await todo('e', 'review_result', 2);
    await tidyUp(testEnv, NOW);
    expect((await openTodos()).map((t) => t.id)).toEqual(['c', 'd', 'e']);
  });

  it('lets customers go when Dad\'s link ran out, but not before', async () => {
    const add = (id: string, until: Date) => run(`INSERT INTO batches (id, created_at, state, dad_approval, policy_nos, token, expires_at, data_synced_at)
      VALUES (?, ?, 'awaiting_dad', 'pending', '["P/1"]', ?, ?, 'x')`, id, NOW.toISOString(), id, until.toISOString());
    await add('old', later(-1));
    await add('open', later(60));
    await tidyUp(testEnv, NOW);
    const states = (await DB().prepare('SELECT id, state FROM batches ORDER BY id').all()).results;
    expect(states).toEqual([{ id: 'old', state: 'expired' }, { id: 'open', state: 'awaiting_dad' }]);
  });
});

describe('the evening call reaches Dad', () => {
  const EVENING = new Date('2026-12-29T13:00:00.000Z');
  const refusal = () => new SarvamError(`sarvam 422: {"details":"Agent variables '{'language'}' not found in agent variables of app 'x'"}`, 422, 'invalid_config', false);
  let sent: PlaceCall[] = [];
  beforeEach(async () => {
    sent = [];
    await person(1);
    await called(1, { at: '2026-12-29T06:00:00.000Z', connected: 1, disposition: 'will_pay', summary: 'Will pay tomorrow.' });
    await run("INSERT INTO settings (key, value) VALUES ('callTestMode', 'false'), ('dadLang', '\"te\"')");
  });
  const ok = async (_e: unknown, _s: unknown, r: PlaceCall) => { sent.push(r); return { attemptId: `d${sent.length}` }; };

  it('is placed without the language variable when the agent does not have it, still starting in his language', async () => {
    const strict = async (e: unknown, s: unknown, r: PlaceCall) => { if ('language' in r.variables) throw refusal(); return ok(e, s, r); };
    expect(await eveningCall(testEnv, EVENING, strict)).toBe(true);
    expect(Object.keys(sent[0].variables)).toEqual(['summary']);
    expect(sent[0].startLanguage).toBe('te');
    expect(await openTodos()).toEqual([]);
  });

  it('is tried again at 19:30 when it could not be placed, leaving one note at most and none after it works', async () => {
    const down = async () => { throw new SarvamError('sarvam 402', 402, 'insufficient_balance', false); };
    await eveningCall(testEnv, EVENING, down);
    await eveningRetry(testEnv, new Date(EVENING.getTime() + 3600e3), down);
    expect((await openTodos()).map((t) => t.detail)).toEqual(['The evening call to Dad could not be placed: Sarvam has no credit left. Top up in Sarvam Billing.']);
    expect((await todaysCheck(testEnv, EVENING, await live())).map((i) => i.id)).toContain('dad_call');
    expect(await eveningRetry(testEnv, new Date(EVENING.getTime() + 3600e3), ok)).toBe(true);
    expect(await openTodos()).toEqual([]);
  });

  it('repeats a summary he never heard, and leaves test calls out of a real one', async () => {
    await person(2);
    await called(2, { at: '2026-12-29T07:00:00.000Z', connected: 1, disposition: 'will_pay', summary: 'Rehearsal.', test: true });
    await eveningCall(testEnv, EVENING, ok);
    expect(sent[0].variables.summary).toContain('I called 1 customer');
    await run("UPDATE calls SET connected = 0, result_at = 'x' WHERE kind = 'dad_evening'");
    const next = new Date(EVENING.getTime() + 86_400_000);
    expect(await eveningCall(testEnv, next, ok)).toBe(true);
    expect(sent[1].variables.summary).toContain('Will pay tomorrow.');
    await run("UPDATE calls SET connected = 1, result_at = 'x' WHERE kind = 'dad_evening' AND sarvam_attempt_id = 'd2'");
    expect(await eveningCall(testEnv, new Date(next.getTime() + 86_400_000), ok)).toBe(false);
  });

  it('asks Sarvam to start in the given language even without the variable', async () => {
    const real = globalThis.fetch;
    let body: { app_config: Record<string, unknown> } | null = null;
    globalThis.fetch = (async (_u: unknown, i: RequestInit) => { body = JSON.parse(String(i.body)); return Response.json({ attempt_id: 'x' }); }) as typeof fetch;
    try {
      await placeCall(testEnv, await live({ dadAgentId: 'a', dadAgentVersion: 1, connectionId: 'c', agentNumber: m(98) }),
        { to: m(5), agent: 'dad', variables: { summary: 'x' }, webhookUrl: 'https://voice.test/w', startLanguage: 'te' });
    } finally { globalThis.fetch = real; }
    expect(body!.app_config).toMatchObject({ agent_variables: { summary: 'x' }, app_overrides: { initial_language_name: 'Telugu' } });
  });
});
