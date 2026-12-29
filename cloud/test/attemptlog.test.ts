import { beforeEach, describe, expect, it } from 'vitest';
import { checkAttemptLog } from '../src/attemptlog';
import { attemptSource, describeAttempt } from '../src/history';
import type { CallRow } from '../src/types';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const now = new Date('2026-12-21T12:00:00+05:30');
const later = (min: number) => new Date(now.getTime() + min * 60e3);
const row = (id: string) => DB().prepare('SELECT * FROM calls WHERE id = ?').bind(id).first<CallRow>().then((r) => r!);
const remark = async (id: string) => describeAttempt(attemptSource(await row(id))).remark;
const env = { ...testEnv, SARVAM_BASE_URL: 'https://sarvam.test', SARVAM_ORG_ID: 'org', SARVAM_WORKSPACE_ID: 'ws', SARVAM_API_KEY: 'k' };

let asked: { url: URL; init: RequestInit }[] = [];
const log = (items: unknown, status = 200, headers = {}) => async (url: string, init: RequestInit) => {
  asked.push({ url: new URL(url), init });
  return new Response(JSON.stringify({ items }), { status, headers });
};
async function insert(table: string, r: Record<string, unknown>) {
  await DB().prepare(`INSERT INTO ${table} (${Object.keys(r).join(',')}) VALUES (${Object.keys(r).map(() => '?').join(',')})`).bind(...Object.values(r)).run();
}
/** A call placed `min` minutes ago. */
const dialled = (id: string, min: number, o: Record<string, unknown> = {}) => insert('calls', { id, kind: 'customer', mobile: fakeMobile(1),
  dialled_number: fakeMobile(1), policy_nos: '["A"]', sarvam_attempt_id: `att-${id}`, placed_at: later(-min).toISOString(), slot: 'morning', try_no: 1, ...o });
const done = (o = {}) => ({ result_at: later(-5).toISOString(), ...o });
const greeting = done({ connected: 1, duration_sec: 6, disposition: 'result_unknown', extracted: '{"greetingDisconnect":true,"confident":false}' });
const failed = done({ connected: 0, disposition: 'switched_off', extracted: '{"confident":true}' });

beforeEach(async () => {
  await reset(); asked = [];
  await insert('settings', { key: 'customerAgentId', value: '"agent-1"' });
  await insert('contacts', { mobile: fakeMobile(1), display_name: 'Customer 1', call_consent: 'yes', updated_at: 'x' });
  await insert('policies', { policy_no: 'A', mobile: fakeMobile(1), name: 'CUSTOMER 1', to_date: '2026-12-28', synced_at: 'x', cycle_attempts: 1 });
});

describe('checkAttemptLog', () => {
  it('asks nothing when no call needs it', async () => {
    await dialled('fresh', 3);
    await dialled('fine', 60, done({ connected: 0, disposition: 'busy' }));
    await dialled('old', 25 * 60, greeting);
    expect(await checkAttemptLog(env, now, log([]))).toBe(0);
    expect(asked).toEqual([]);
  });

  it('fills who ended a cut greeting and why a call failed, in one request', async () => {
    await dialled('g', 20, greeting);
    await dialled('f', 20, failed);
    expect(await checkAttemptLog(env, now, log([
      { attempt_id: 'att-g', connectivity_status: 'connected', failure_reason: 'NO_FAILURE_REASON', ended_by: 'USER_ENDS', user_contact: '+919000000001' },
      { attempt_id: 'att-f', connectivity_status: 'failed', failure_reason: 'telco: number not reachable', ended_by: 'NO_END_REASON' },
    ]))).toBe(2);
    expect(await remark('g')).toBe('Picked up, then cut the call during the greeting (6 sec)');
    expect(await remark('f')).toBe('Could not connect: number not reachable');
    expect((await row('g')).extracted).not.toContain('9000000001');
    expect(asked).toHaveLength(1);
    expect(asked[0].url.pathname).toBe('/api/analytics/v1/org/ws/agent-1/attempts');
    expect(asked[0].url.search).toContain('%2B00%3A00');
    expect(JSON.parse(asked[0].url.searchParams.get('filter_conditions')!).map((f: { value: string }) => f.value).sort()).toEqual(['att-f', 'att-g']);
    // Filled: never asked for again.
    await checkAttemptLog(env, later(120), log([]));
    expect(asked).toHaveLength(1);
  });

  it('settles a lost call that was not picked up exactly like a normal result, and closes its review note', async () => {
    await dialled('lost', 150, { disposition: 'result_unknown', needs_review: 1 });
    await insert('todos', { id: 't', kind: 'review_result', mobile: fakeMobile(1), call_id: 'lost', detail: 'x', created_at: 'x' });
    expect(await checkAttemptLog(env, now, log([{ attempt_id: 'att-lost', connectivity_status: 'busy', failure_reason: null }]))).toBe(1);
    expect(await row('lost')).toMatchObject({ disposition: 'busy', connected: 0, needs_review: 0 });
    expect(await DB().prepare("SELECT done_at FROM todos WHERE id = 't'").first('done_at')).toBeTruthy();
    expect(await DB().prepare('SELECT next_try_at FROM policies').first('next_try_at')).toBeTruthy();
  });

  it('a conversation that arrives after the log settled the call is applied once; a repeated miss changes nothing', async () => {
    await dialled('lost', 30);
    await checkAttemptLog(env, now, log([{ attempt_id: 'att-lost', connectivity_status: 'no_answer' }]));
    const hook = (o: object) => call('/sarvam/webhook?key=test-webhook-secret', { method: 'POST', body: JSON.stringify({ attempt_id: 'att-lost', ...o }) }, false);
    const before = await row('lost');
    await hook({ status: 'no_answer' });
    expect(await row('lost')).toEqual(before);
    const real = { status: 'connected', duration: 40, final_agent_variables: { disposition: 'do_not_call', confident: true, dnc_requested: true } };
    await hook(real); await hook(real);
    expect(await row('lost')).toMatchObject({ disposition: 'do_not_call', connected: 1 });
    expect(await DB().prepare('SELECT do_not_call FROM contacts').first('do_not_call')).toBe(1);
    expect(await DB().prepare('SELECT next_try_at FROM policies').first('next_try_at')).toBeNull();
  });

  it('a lost call that was picked up is left for a person, with an honest remark', async () => {
    await dialled('lost', 30);
    await checkAttemptLog(env, now, log([{ attempt_id: 'att-lost', connectivity_status: 'connected' }]));
    expect(await row('lost')).toMatchObject({ result_at: null, disposition: null });
    expect(await remark('lost')).toBe('Picked up, but the result did not reach us: check it in Sarvam');
    await checkAttemptLog(env, later(60), log([]));
    expect(asked).toHaveLength(1);
  });

  it('asks less and less often while the log has nothing', async () => {
    await dialled('g', 10, greeting);
    for (let m = 0; m <= 60; m += 5) await checkAttemptLog(env, later(m), log([]));
    expect(asked).toHaveLength(4);   // when the call is 10, 15, 20 and 40 minutes old; next at 80
    await checkAttemptLog(env, later(70), log([]));
    expect(asked).toHaveLength(5);
  });

  it('never asks for more than 20 calls at once', async () => {
    for (let i = 0; i < 25; i += 1) await dialled(`g${i}`, 30 + i, greeting);
    await checkAttemptLog(env, now, log([]));
    expect(JSON.parse(asked[0].url.searchParams.get('filter_conditions')!)).toHaveLength(20);
  });

  it.each([
    ['429 waits as told', 429, { 'Retry-After': '1800' }, 25, 31],
    ['a refused key waits 6 hours', 403, {}, 355, 361],
    ['a server error waits 15 minutes', 500, {}, 14, 16],
  ])('%s', async (_n, status, headers, still, again) => {
    await dialled('g', 10, greeting);
    expect(await checkAttemptLog(env, now, log([], status, headers))).toBe(0);
    await checkAttemptLog(env, later(still), log([]));
    expect(asked).toHaveLength(1);
    await checkAttemptLog(env, later(again), log([]));
    expect(asked).toHaveLength(2);
  });

  it('a network failure or an unreadable answer changes nothing and never throws', async () => {
    await dialled('g', 10, greeting);
    expect(await checkAttemptLog(env, now, async () => { throw new Error('down'); })).toBe(0);
    expect(await checkAttemptLog(env, later(20), async () => new Response('<html>'))).toBe(0);
    expect(await remark('g')).toBe('Picked up, call ended during the greeting (6 sec)');
  });
});
