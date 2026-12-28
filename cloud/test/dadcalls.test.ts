import { beforeEach, describe, expect, it } from 'vitest';
import { buildEveningSummary, eveningCall, eveningRetry } from '../src/dadcalls';
import type { PlaceCall } from '../src/sarvam';
import type { TodoRow } from '../src/types';
import { callRowOf, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const EVENING = new Date('2026-12-21T13:00:00.000Z'); // 18:30 IST
const m = fakeMobile;
const names = { [m(1)]: 'Ramesh K', [m(2)]: 'Lakshmi P', [m(3)]: 'Anu S', [m(4)]: 'Bob T', [m(5)]: 'Chan D', [m(6)]: 'Dev R' };
const todo = (o: Partial<TodoRow>): TodoRow => ({ id: 't', kind: 'call_back_dad', mobile: m(4), policy_no: 'P/4',
  detail: 'Bob T has a question: Does it cover maternity?', call_id: 'c4', created_at: EVENING.toISOString(), done_at: null, ...o });

let placed: PlaceCall[] = [];
const fakePlace = async (_e: unknown, _s: unknown, req: PlaceCall) => { placed.push(req); return { attemptId: `dad${placed.length}` }; };
beforeEach(async () => { await reset(); placed = []; });

describe('buildEveningSummary', () => {
  it('nothing to say without customer calls today', () => {
    expect(buildEveningSummary([], [todo({})], names)).toBeNull();
  });

  it('call-backs first, then counts, then one line per other customer', () => {
    const calls = [
      callRowOf({ id: 'c1', mobile: m(1), disposition: 'will_pay', summary: 'Will pay on Monday.' }),
      callRowOf({ id: 'c2', mobile: m(2), disposition: 'will_pay', summary: 'Will pay tomorrow.' }),
      callRowOf({ id: 'c3', mobile: m(3), disposition: 'will_pay', summary: 'Paying on the 24th.' }),
      callRowOf({ id: 'c4', mobile: m(4), disposition: 'question_for_advisor', summary: 'Asked about maternity.' }),
      callRowOf({ id: 'c5', mobile: m(5), disposition: 'no_answer', connected: 0, summary: '' }),
      callRowOf({ id: 'c6', mobile: m(6), disposition: 'busy', connected: 0, summary: '' }),
    ];
    const text = buildEveningSummary(calls, [todo({})], names) ?? '';
    const lines = text.split('\n');
    expect(lines[0]).toBe('Please call back:');
    expect(lines[1]).toBe('Bob T — has a question: Does it cover maternity?');
    expect(text).toContain("I called 6 customers: 3 will pay, 1 asked for you, 2 didn't answer.");
    expect(text.indexOf('Ramesh K — Will pay on Monday.')).toBeGreaterThan(text.indexOf('I called 6'));
    expect(text).toContain("Chan D — didn't answer");
    expect(text).not.toMatch(/Bob T — Asked about maternity/);
  });

  it('counts each customer once, by their latest call', () => {
    const calls = [
      callRowOf({ id: 'a', mobile: m(1), disposition: 'no_answer', placed_at: '2026-12-21T05:00:00.000Z' }),
      callRowOf({ id: 'b', mobile: m(1), disposition: 'will_pay', placed_at: '2026-12-21T06:00:00.000Z', summary: 'Will pay.' }),
    ];
    expect(buildEveningSummary(calls, [], names)).toContain('I called 1 customer: 1 will pay.');
  });
});

describe('evening call', () => {
  async function customerCallToday() {
    await DB().batch([
      DB().prepare(`INSERT INTO contacts (mobile, display_name, updated_at) VALUES (?, 'Ramesh K', 'x')`).bind(m(1)),
      DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, connected, disposition, summary)
        VALUES ('c1', 'customer', ?, '["P/1"]', 'x', '2026-12-21T05:00:00.000Z', '2026-12-21T05:02:00.000Z', 1, 'will_pay', 'Will pay Monday.')`).bind(m(1)),
      DB().prepare("INSERT INTO settings (key, value) VALUES ('testNumber', ?), ('dadLang', '\"te\"')").bind(JSON.stringify(fakeMobile(99))),
    ]);
  }
  const dadCalls = () => DB().prepare("SELECT * FROM calls WHERE kind = 'dad_evening' ORDER BY placed_at")
    .all<Record<string, unknown>>().then((r) => r.results);

  it('no customer calls today → no call to Dad', async () => {
    expect(await eveningCall(testEnv, EVENING, fakePlace)).toBe(false);
    expect(placed).toEqual([]);
  });

  it('places a dad call with the summary in his language, once a day', async () => {
    await customerCallToday();
    expect(await eveningCall(testEnv, EVENING, fakePlace)).toBe(true);
    expect(await eveningCall(testEnv, EVENING, fakePlace)).toBe(false);
    expect(placed).toHaveLength(1);
    expect(placed[0]).toMatchObject({ agent: 'dad', variables: { language: 'te' } });
    expect(placed[0].variables.summary).toContain('Ramesh K — Will pay Monday.');
    const [d] = await dadCalls();
    expect(d).toMatchObject({ kind: 'dad_evening', sarvam_attempt_id: 'dad1', try_no: 1 });
    expect(d.summary).toContain('Ramesh K');
  });

  it('what happened after yesterday\'s summary is read out today, nothing twice (I2)', async () => {
    await customerCallToday();                                    // 10:30 IST, read out at 18:30
    expect(await eveningCall(testEnv, EVENING, fakePlace)).toBe(true);
    // 18:45 IST: a customer asks a question after the summary went out.
    await DB().batch([
      DB().prepare(`INSERT INTO contacts (mobile, display_name, call_consent, updated_at) VALUES (?, 'Lakshmi P', 'yes', 'x')`).bind(m(2)),
      DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, connected, disposition, summary)
        VALUES ('c2', 'customer', ?, '["P/2"]', 'x', '2026-12-21T13:15:00.000Z', '2026-12-21T13:17:00.000Z', 1, 'question_for_advisor', 'Asked about maternity.')`).bind(m(2)),
      DB().prepare(`INSERT INTO todos (id, kind, mobile, policy_no, detail, call_id, created_at)
        VALUES ('t2', 'call_back_dad', ?, 'P/2', 'Lakshmi P has a question: Does it cover maternity?', 'c2', '2026-12-21T13:17:00.000Z')`).bind(m(2)),
    ]);
    expect(await eveningCall(testEnv, new Date('2026-12-22T13:00:00.000Z'), fakePlace)).toBe(true);
    expect(placed).toHaveLength(2);
    const text = String(placed[1].variables.summary);
    expect(text).toContain('Lakshmi P — has a question: Does it cover maternity?');
    expect(text).not.toContain('Ramesh K');
  });

  it('retries once when Dad did not answer, never a third time', async () => {
    await customerCallToday();
    await eveningCall(testEnv, EVENING, fakePlace);
    await DB().prepare("UPDATE calls SET connected = 0, result_at = 'x' WHERE kind = 'dad_evening'").run();
    const later = new Date(EVENING.getTime() + 3600e3);
    expect(await eveningRetry(testEnv, later, fakePlace)).toBe(true);
    expect(await eveningRetry(testEnv, later, fakePlace)).toBe(false);
    const rows = await dadCalls();
    expect(rows).toHaveLength(2);
    expect(rows[1]).toMatchObject({ try_no: 2, retry_of: rows[0].id });
    expect(placed[1].variables.summary).toBe(placed[0].variables.summary);
  });

  it('a call with no result yet is retried too; an answered one is not', async () => {
    await customerCallToday();
    await eveningCall(testEnv, EVENING, fakePlace);
    expect(await eveningRetry(testEnv, new Date(EVENING.getTime() + 3600e3), fakePlace)).toBe(true);
    await reset(); placed = [];
    await customerCallToday();
    await eveningCall(testEnv, EVENING, fakePlace);
    await DB().prepare("UPDATE calls SET connected = 1, result_at = 'x' WHERE kind = 'dad_evening'").run();
    expect(await eveningRetry(testEnv, new Date(EVENING.getTime() + 3600e3), fakePlace)).toBe(false);
  });
});
