import { beforeEach, describe, expect, it } from 'vitest';
import { dispatchTick } from '../src/dispatch';
import { WORKER_VERSION } from '../src/api';
import type { PlaceCall } from '../src/sarvam';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const HOUR = 3600e3;
const NOW = new Date();
// A Monday 10:30 IST, so dispatching does not depend on when the tests run.
const MON_1030 = new Date('2026-12-21T05:00:00.000Z');
const before = (d: Date, hours: number) => new Date(d.getTime() - hours * HOUR).toISOString();
const ymd = (d: Date, days: number) => new Date(d.getTime() + days * 24 * HOUR).toISOString().slice(0, 10);
const post = (path: string, b: unknown) => call(path, { method: 'POST', body: JSON.stringify(b) });

async function insert(table: string, row: Record<string, unknown>) {
  const keys = Object.keys(row);
  await DB().prepare(`INSERT INTO ${table} (${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`)
    .bind(...Object.values(row)).run();
}
const contact = (n: number) => insert('contacts', { mobile: fakeMobile(n), display_name: `Customer ${n}`, call_consent: 'yes', updated_at: 'x' });
const policy = (no: string, n: number, now: Date, o: Record<string, unknown> = {}) => insert('policies', {
  policy_no: no, mobile: fakeMobile(n), name: `CUSTOMER ${n}`, product: 'FAMILY HEALTH OPTIMA', premium: '12500', sum_insured: '500000',
  to_date: ymd(now, 5), portal_run_at: before(now, 1), synced_at: before(now, 1), ...o });
const callRow = (id: string, n: number, nos: string[], placedAt: string, o: Record<string, unknown> = {}) => insert('calls', {
  id, kind: 'customer', mobile: fakeMobile(n), dialled_number: fakeMobile(n), policy_nos: JSON.stringify(nos), placed_at: placedAt, slot: 'morning', try_no: 1, ...o });
const lost = (id: string, n: number, nos: string[], placedAt: string, o: Record<string, unknown> = {}) =>
  callRow(id, n, nos, placedAt, { disposition: 'result_unknown', needs_review: 1, sarvam_attempt_id: `att-${id}`, ...o });
const batch = (nos: string[], now: Date) => insert('batches', { id: 'b1', created_at: before(now, 2), state: 'approved', dad_approval: 'approved',
  policy_nos: JSON.stringify(nos), dad_excluded: '{}', data_synced_at: before(now, 1) });
const callOf = (id: string) => DB().prepare('SELECT * FROM calls WHERE id=?').bind(id).first<Record<string, unknown>>();
const triesOf = (no: string) => DB().prepare('SELECT cycle_attempts FROM policies WHERE policy_no=?').bind(no).first('cycle_attempts');

let placed: PlaceCall[] = [];
const tick = () => dispatchTick(testEnv, MON_1030, async (_e, _s, req) => { placed.push(req); return { attemptId: `new${placed.length}` }; });
const webhook = (payload: unknown) => call('/sarvam/webhook?key=test-webhook-secret', { method: 'POST', body: JSON.stringify(payload) }, false);

beforeEach(async () => {
  await reset();
  placed = [];
  await insert('settings', { key: 'callTestMode', value: 'false' });
});

describe('a call whose result never arrived', () => {
  it('from an earlier renewal does not block this one', async () => {
    await contact(1); await policy('A', 1, MON_1030, { batch_id: 'b1' }); await batch(['A'], MON_1030);
    await lost('old', 1, ['A'], '2025-12-20T05:00:00.000Z');
    expect((await tick()).placed).toBe(1);
  });

  it('from this renewal still blocks another call', async () => {
    await contact(1); await policy('A', 1, MON_1030, { batch_id: 'b1', cycle_attempts: 1 }); await batch(['A'], MON_1030);
    await lost('recent', 1, ['A'], before(MON_1030, 48));
    expect(await tick()).toMatchObject({ placed: 0, skipped: { call_status_unknown: 1 } });
  });

  it('can be called again in a later batch once the operator confirms it was dialled', async () => {
    await contact(1); await policy('A', 1, MON_1030, { batch_id: 'b1', cycle_attempts: 1, last_slot: 'morning' }); await batch(['A'], MON_1030);
    await lost('recent', 1, ['A'], before(MON_1030, 48));
    expect((await post('/api/calls/recent/confirm-dialled', { confirmed: true })).status).toBe(200);
    expect((await tick()).placed).toBe(1);
  });
});

describe('confirming that a call was dialled', () => {
  const seed = async (o: Record<string, unknown> = {}) => {
    await contact(1); await policy('A', 1, NOW, { cycle_attempts: 1, last_slot: 'morning' });
    await lost('c', 1, ['A'], before(NOW, 5), o);
    await insert('todos', { id: 't', kind: 'review_result', mobile: fakeMobile(1), detail: 'check', call_id: 'c', created_at: before(NOW, 3) });
  };

  it('needs explicit confirmation', async () => {
    await seed();
    expect((await post('/api/calls/c/confirm-dialled', {})).status).toBe(400);
    expect((await callOf('c'))?.result_at).toBeNull();
  });

  it('keeps the attempt used and closes the review task', async () => {
    await seed();
    await post('/api/calls/c/confirm-dialled', { confirmed: true });
    expect(await triesOf('A')).toBe(1);
    expect(await DB().prepare("SELECT done_at FROM todos WHERE id='t'").first('done_at')).not.toBeNull();
    expect(await callOf('c')).toMatchObject({ disposition: 'result_unknown', needs_review: 0 });
  });

  it('is refused for a call that already has a real result', async () => {
    await seed({ connected: 1, duration_sec: 30, disposition: 'will_pay', result_at: before(NOW, 4) });
    expect((await post('/api/calls/c/confirm-dialled', { confirmed: true })).status).toBe(409);
  });

  it('is refused while the result may still be on its way', async () => {
    await contact(1); await policy('A', 1, NOW);
    await callRow('fresh', 1, ['A'], before(NOW, 0.05), { sarvam_attempt_id: 'x' });
    expect((await post('/api/calls/fresh/confirm-dialled', { confirmed: true })).status).toBe(409);
  });

  it('still honours an opt-out in a result that arrives later', async () => {
    await seed();
    await post('/api/calls/c/confirm-dialled', { confirmed: true });
    expect((await webhook({ attempt_id: 'att-c', connected: true, duration: 40,
      final_agent_variables: { name_confirmed: true, disposition: 'do_not_call', dnc_requested: true, confident: true } })).status).toBe(200);
    expect(await callOf('c')).toMatchObject({ disposition: 'do_not_call', connected: 1 });
    expect(await DB().prepare('SELECT do_not_call FROM contacts WHERE mobile=?').bind(fakeMobile(1)).first('do_not_call')).toBe(1);
  });
});

describe('overview: calls to verify', () => {
  type Ov = { unverified_calls: { id: string; can_confirm_dialled: boolean }[]; recent_calls: { id: string }[]; worker_version: number };
  const overview = async () => (await call('/api/overview')).json<Ov>();

  it('lists a stuck call even after 50 newer calls', async () => {
    await contact(1); await contact(2); await policy('A', 1, NOW, { cycle_attempts: 1 });
    await lost('stuck', 1, ['A'], before(NOW, 100));
    for (let i = 0; i < 50; i++) await callRow(`n${i}`, 2, ['Z'], before(NOW, 50 - i / 2), { result_at: NOW.toISOString(), disposition: 'no_answer', connected: 0 });
    const ov = await overview();
    expect(ov.recent_calls.some((c) => c.id === 'stuck')).toBe(false);
    expect(ov.unverified_calls).toMatchObject([{ id: 'stuck', can_confirm_dialled: true }]);
  });

  it('leaves out verified calls, renewed customers and earlier renewals', async () => {
    for (const n of [1, 2, 3]) await contact(n);
    await policy('A', 1, NOW, { cycle_attempts: 1 }); await policy('B', 2, NOW, { renewed: 1 }); await policy('C', 3, NOW);
    await lost('verified', 1, ['A'], before(NOW, 5)); await lost('renewed', 2, ['B'], before(NOW, 5));
    await lost('last-year', 3, ['C'], before(NOW, 24 * 360));
    await post('/api/calls/verified/confirm-dialled', { confirmed: true });
    expect((await overview()).unverified_calls).toEqual([]);
  });

  it('reports which Worker version is running', async () => {
    expect((await overview()).worker_version).toBe(WORKER_VERSION);
  });
});

describe('candidates: who has been spoken to', () => {
  const lists = async () => (await call('/api/candidates')).json<{ delivered: string[]; spoke: string[] }>();
  const talked = (id: string, n: number, nos: string[], disposition: string, extracted: unknown = {}, o: Record<string, unknown> = {}) =>
    callRow(id, n, nos, before(NOW, 30), { result_at: before(NOW, 30), connected: 1, duration_sec: 60, disposition, extracted: JSON.stringify(extracted), ...o });

  it('separates a conversation without delivery proof from a confirmed delivery', async () => {
    await contact(1); await contact(2); await policy('A', 1, NOW); await policy('B', 2, NOW);
    await talked('a', 1, ['A'], 'will_pay');
    await talked('b', 2, ['B'], 'will_pay', { reminderDelivered: true });
    expect(await lists()).toMatchObject({ delivered: ['B'], spoke: ['A'] });
  });

  it.each(['no_answer', 'dropped', 'result_unknown', 'not_policyholder', 'wrong_number', 'callback_requested'])(
    'does not count %s as spoken to', async (d) => {
      await contact(1); await policy('A', 1, NOW); await talked('a', 1, ['A'], d);
      expect((await lists()).spoke).toEqual([]);
    });

  it('uses the outcome of each policy in a shared call', async () => {
    await contact(1); await policy('A 1', 1, NOW); await policy('B', 1, NOW);
    await talked('a', 1, ['A 1', 'B'], 'will_pay', { policyDispositions: { A1: 'will_pay', B: 'result_unknown' } });
    expect((await lists()).spoke).toEqual(['A 1']);
  });

  it('ignores a conversation from an earlier renewal', async () => {
    await contact(1); await policy('A', 1, NOW);
    await talked('a', 1, ['A'], 'will_pay', {}, { placed_at: before(NOW, 24 * 360) });
    expect((await lists()).spoke).toEqual([]);
  });
});
