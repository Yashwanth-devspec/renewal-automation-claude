import { beforeEach, describe, expect, it } from 'vitest';
import { eveningCall } from '../src/dadcalls';
import { dispatchTick } from '../src/dispatch';
import type { PlaceCall } from '../src/sarvam';
import { addDays, istDate } from '../src/time';
import okPayload from './fixtures/sarvam-webhook.json';
import noAnswer from './fixtures/sarvam-webhook-noanswer.json';
import { call, fakeMobile, reset, testEnv } from './helpers';

// The plan's "End-to-end acceptance" run, with Sarvam faked: every step a person would see,
// through the same endpoints the dashboard and Dad's phone use. Real phones (steps 2, 3, 5, 6) are an operator check.
// Real-calling settings: test mode rings the test number and deliberately changes nothing about customers
// (dispatch.test.ts and webhook.test.ts cover that), so the effects below only happen for real calls.
const DB = () => testEnv.DB;
const today = istDate(new Date());
const tomorrow = addDays(today, 1);
const at = (ymd: string, utc: string) => new Date(`${ymd}T${utc}Z`);
const json = (path: string, body?: unknown) =>
  call(path, body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) });
const hook = (payload: unknown) => call(`/sarvam/webhook?key=test-webhook-secret`,
  { method: 'POST', body: JSON.stringify(payload), headers: { 'Content-Type': 'application/json' } }, false);
const scrape = new Date().toISOString();
const pol = (n: number, name: string, o: Record<string, unknown> = {}) => ({
  portal_run_at: scrape, checked_at: scrape, policy_no: `P/${n}`, mobile: fakeMobile(n), name, product: 'Family Health Optima', premium: '12500',
  sum_insured: '500000', to_date: addDays(today, 6), renewed: false, ...o,
});
const policies = [pol(1, 'RAMESH K'), pol(2, 'LAKSHMI P'), pol(3, 'ANU S')];

let placed: PlaceCall[] = [];
const fakePlace = async (_e: unknown, _s: unknown, req: PlaceCall) => {
  placed.push(req);
  return { attemptId: req.variables.name === 'Lakshmi P' ? okPayload.attempt_id : noAnswer.attempt_id };
};

beforeEach(async () => {
  await reset();
  placed = [];
});

describe('end-to-end acceptance (Sarvam faked)', () => {
  it('plan → Dad approves with one "will pay on" → calls → results → evening summary → renewed', async () => {
    await call('/api/settings', { method: 'PUT', body: JSON.stringify({ callTestMode: false, testNumber: '9876543210',
      dadPhone: '9999999999', consentRequired: true }) });
    // 1. Operator's laptop syncs; the 3 test policies appear once they agreed to calls; a batch goes to Dad.
    await json('/api/sync', { portal_run_at: scrape, synced_at: new Date().toISOString(), policies });
    for (const n of [1, 2, 3]) await call(`/api/contacts/${fakeMobile(n)}`, { method: 'PATCH', body: JSON.stringify({ call_consent: 'yes' }) });
    const cand = await (await json(`/api/candidates?today=${today}`)).json<{ candidates: { policy_no: string }[] }>();
    expect(cand.candidates.map((c) => c.policy_no).sort()).toEqual(['P/1', 'P/2', 'P/3']);
    const b = await (await json('/api/batches', { policy_nos: ['P/1', 'P/2', 'P/3'] })).json<{ id: string; approval_url: string }>();

    // 2. Dad unticks Ramesh with "Will pay on …" and approves the other two.
    const promised = addDays(today, 3);
    const form = new URLSearchParams([['shown', 'P/1'], ['shown', 'P/2'], ['shown', 'P/3'], ['call', 'P/2'], ['call', 'P/3'],
      ['reason_P/1', 'later'], ['date_P/1', promised]]);
    const r = await call(`/a/${b.approval_url.split('/a/')[1]}`, { method: 'POST', body: form.toString(),
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' } }, false);
    expect(r.status).toBe(200);
    expect(await DB().prepare('SELECT state FROM batches WHERE id = ?').bind(b.id).first('state')).toBe('approved');

    // 3. Tomorrow 10:30 IST: two calls placed, each to the customer's own number, Kannada first.
    await dispatchTick(testEnv, at(tomorrow, '05:00:00.000'), fakePlace);
    expect(placed.map((p) => p.variables.name).sort()).toEqual(['Anu S', 'Lakshmi P']);
    const dialled = await DB().prepare('SELECT dialled_number FROM calls').all<{ dialled_number: string }>();
    expect(new Set(dialled.results.map((c) => c.dialled_number))).toEqual(new Set([fakeMobile(2), fakeMobile(3)]));
    // One answers in Telugu, one does not answer.
    await hook({ ...okPayload, final_agent_variables: { ...okPayload.final_agent_variables, language: 'te', questions: '[]' } });
    await hook(noAnswer);

    // 4. Recent calls + payments due on the dashboard; the unanswered one gets try 2 the next day, another slot.
    const ov = await (await json('/api/overview')).json<{ recent_calls: { disposition: string }[];
      payments_due: { policy_no: string; source: string }[] }>();
    expect(ov.recent_calls.map((c) => c.disposition).sort()).toEqual(['no_answer', 'will_pay']);
    expect(ov.payments_due.map((p) => `${p.policy_no}:${p.source}`).sort()).toEqual(['P/1:dad', 'P/2:call']);
    const p3 = await DB().prepare("SELECT cycle_attempts, next_try_at FROM policies WHERE policy_no = 'P/3'")
      .first<{ cycle_attempts: number; next_try_at: string }>();
    expect(p3?.cycle_attempts).toBe(1);
    expect(p3?.next_try_at.slice(0, 10)).toBe(addDays(tomorrow, 1));
    expect(p3?.next_try_at.slice(11, 16)).not.toBe('05:00');
    expect(await DB().prepare(`SELECT preferred_language FROM contacts WHERE mobile = ?`).bind(fakeMobile(2))
      .first('preferred_language')).toBe('te');

    // 5. 18:30 IST: Dad's evening summary.
    placed = [];
    const dadPlace = async (_e: unknown, _s: unknown, req: PlaceCall) => { placed.push(req); return { attemptId: 'att_dad_1' }; };
    expect(await eveningCall(testEnv, at(tomorrow, '13:00:00.000'), dadPlace)).toBe(true);
    expect(placed).toHaveLength(1);
    const summary = String(placed[0].variables.summary ?? JSON.stringify(placed[0].variables));
    expect(summary).toContain('Lakshmi P');
    expect(await DB().prepare("SELECT dialled_number FROM calls WHERE kind = 'dad_evening'").first('dialled_number')).toBe('9999999999');

    // 7. A later sync showing Ramesh renewed keeps his promise.
    await json('/api/sync', { portal_run_at: scrape, synced_at: new Date().toISOString(), policies: [pol(1, 'RAMESH K', { renewed: true })] });
    expect(await DB().prepare("SELECT state FROM promises WHERE policy_no = 'P/1'").first('state')).toBe('kept');
  });
});
