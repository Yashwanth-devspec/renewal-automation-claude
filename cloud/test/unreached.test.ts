import { beforeEach, describe, expect, it } from 'vitest';
import { loadCandidates, planGroup, reserveBatch } from '../src/api';
import { getSettings } from '../src/db';
import { dispatchTick } from '../src/dispatch';
import { callNow } from '../src/manual';
import { summarise } from '../src/history';
import type { PlaceCall } from '../src/sarvam';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const at = (day: string, ist: string) => new Date(`${day}T${ist}:00+05:30`);
const MON = '2026-12-21';
let placed: PlaceCall[] = [];
const place = async (_e: unknown, _s: unknown, req: PlaceCall) => { placed.push(req); return { attemptId: `att-new-${placed.length}` }; };
const all = (sql: string) => DB().prepare(sql).all<Record<string, unknown>>().then((r) => r.results);
const policyOf = (no: string) => DB().prepare('SELECT * FROM policies WHERE policy_no = ?').bind(no).first<Record<string, unknown>>();

async function insert(table: string, row: Record<string, unknown>) {
  await DB().prepare(`INSERT INTO ${table} (${Object.keys(row).join(',')}) VALUES (${Object.keys(row).map(() => '?').join(',')})`)
    .bind(...Object.values(row)).run();
}
const contact = (n: number, o = {}) => insert('contacts', { mobile: fakeMobile(n), display_name: `Customer ${n}`, call_consent: 'yes', updated_at: 'x', ...o });
const seen = (now: Date) => new Date(now.getTime() - 3600e3).toISOString();
const policy = (no: string, n: number, o = {}, now = at(MON, '10:30')) => insert('policies', { policy_no: no, mobile: fakeMobile(n),
  name: `CUSTOMER ${n}`, product: 'FAMILY HEALTH OPTIMA', premium: '12500', to_date: '2026-12-28', portal_run_at: seen(now), synced_at: seen(now), ...o });
let id = 0;
/** One finished call; a miss unless told otherwise. */
const past = (nos: string[], n: number, when: Date, o: Record<string, unknown> = {}) => insert('calls', { id: `old${id += 1}`, kind: 'customer',
  mobile: fakeMobile(n), dialled_number: fakeMobile(n), policy_nos: JSON.stringify(nos), placed_at: when.toISOString(), result_at: when.toISOString(),
  connected: 0, duration_sec: 0, disposition: 'no_answer', slot: 'morning', try_no: 1, ...o });
const watermark = (now: Date) => DB().prepare('INSERT OR REPLACE INTO portal_snapshot(id,started_at) VALUES(1,?)').bind(seen(now)).run();
const list = async (now: Date) => loadCandidates(testEnv, now, await getSettings(DB()));
const plan = (nos: string[], now: Date, o = {}) => reserveBatch(new Request('https://x.test/api/batches',
  { method: 'POST', body: JSON.stringify({ policy_nos: nos, skip_dad: true, ...o }) }), testEnv, false, now);
const missedThree = async () => {
  await contact(1); await policy('A', 1, { cycle_attempts: 3 });
  for (const [i, d] of ['2026-12-17', '2026-12-18', '2026-12-19'].entries()) await past(['A'], 1, at(d, '11:00'), { try_no: i + 1 });
};

beforeEach(async () => {
  await reset(); placed = [];
  await insert('settings', { key: 'callTestMode', value: 'false' });
});

describe('Plan calls keeps customers we could not reach', () => {
  const now = at(MON, '10:30');
  beforeEach(() => watermark(now));

  it('after three misses: in call_again, and still "attempts" for an older dashboard, never in candidates', async () => {
    await missedThree();
    await insert('todos', { id: 'n', kind: 'not_reached', mobile: fakeMobile(1), detail: "Couldn't reach Customer 1 after 3 tries", created_at: 'x' });
    const out = await list(now);
    expect(out.candidates).toEqual([]);
    expect(out.call_again).toEqual([expect.objectContaining({ policy_no: 'A', group: 'not_connected', tries: 3, max_tries: 5 })]);
    expect(out.call_again[0].history).toMatchObject({ dialled: 3, missed: 3, remark: 'Not picked up (3 times)' });
    expect(out.excluded.map((e) => e.reason)).toEqual(['attempts']);
  });
  it('a blocker is shown on the not-connected row, not instead of it', async () => {
    await missedThree();
    await DB().prepare("UPDATE policies SET synced_at='2026-12-15T05:00:00.000Z', portal_run_at='2026-12-15T04:00:00.000Z'").run();
    const out = await list(now);
    expect(out.call_again).toEqual([]);
    expect(out.excluded[0]).toMatchObject({ reason: 'portal_old', group: 'not_connected' });
  });
  it('one miss: callable now and not connected; never called: to call', async () => {
    await contact(1); await policy('A', 1, { cycle_attempts: 1 }); await past(['A'], 1, at('2026-12-19', '11:00'), { disposition: 'busy' });
    await contact(2); await policy('B', 2);
    expect((await list(now)).candidates.map((c) => [c.policy_no, c.group])).toEqual([['A', 'not_connected'], ['B', 'to_call']]);
  });
  it('someone who answered on the third try is not "not connected"', async () => {
    await missedThree();
    await past(['A'], 1, at('2026-12-20', '11:00'), { connected: 1, duration_sec: 50, disposition: 'will_pay' });
    expect((await list(now)).excluded[0]).toMatchObject({ reason: 'answered', group: 'not_now', history: { answer: 'Said they will pay' } });
  });
  it('a passed promise can be called again', async () => {
    await contact(1); await policy('A', 1, { cycle_attempts: 1 });
    await past(['A'], 1, at('2026-12-18', '11:00'), { connected: 1, duration_sec: 50, disposition: 'will_pay' });
    await insert('promises', { id: 'p', policy_no: 'A', promised_date: '2026-12-20', source: 'call', created_at: 'x' });
    expect((await list(now)).candidates[0]).toMatchObject({ group: 'to_call', promise_passed: '2026-12-20' });
  });
  it('a greeting cut under review stays callable; two of them mean Dad calls', async () => {
    await contact(1); await policy('A', 1, { cycle_attempts: 1 });
    const cut = { connected: 1, duration_sec: 6, disposition: 'needs_human', extracted: '{"greetingDisconnect":true,"confident":false}' };
    await past(['A'], 1, at('2026-12-18', '11:00'), { ...cut, id: 'g1' });
    await insert('todos', { id: 't', kind: 'review_result', mobile: fakeMobile(1), call_id: 'g1', detail: 'x', created_at: 'x' });
    expect((await list(now)).candidates[0]).toMatchObject({ group: 'not_connected' });
    await past(['A'], 1, at('2026-12-19', '11:00'), cut);
    expect((await list(now)).excluded[0]).toMatchObject({ reason: 'greeting_cuts', group: 'not_connected',
      history: { remark: 'Call ended during the greeting, 2 times' } });
  });
  it('every reason puts a customer in exactly one group', () => {
    const none = summarise([]);
    expect(planGroup(none, null)).toBe('to_call');
    expect(planGroup(none, 'portal_old')).toBe('not_now');
    for (const r of ['do_not_call', 'wrong_number', 'open_promise', 'answered', 'stopped', 'advisor_pending'] as const) expect(planGroup(none, r)).toBe('not_now');
  });
});

describe('extra tries are the operator’s choice', () => {
  const now = at(MON, '10:30');
  beforeEach(async () => { await watermark(now); await missedThree(); });

  it('a plan without extra is refused as before; with it, try 4 is dialled once and books no retry', async () => {
    const refused = await plan(['A'], now);
    expect(refused.status).toBe(400);
    expect(await refused.json()).toMatchObject({ rejected: [{ policy_no: 'A', reason: 'attempts' }] });
    expect((await plan(['A'], now, { extra: true })).status).toBe(200);
    expect((await dispatchTick(testEnv, now, place)).placed).toBe(1);
    expect(placed[0].variables.try_no).toBe('4');
    await call('/sarvam/webhook?key=test-webhook-secret', { method: 'POST', body: JSON.stringify({ attempt_id: 'att-new-1', status: 'busy' }) }, false);
    expect(await policyOf('A')).toMatchObject({ cycle_attempts: 4, next_try_at: null });
    expect(await all("SELECT detail FROM todos WHERE kind = 'not_reached' AND done_at IS NULL")).toEqual([{ detail: "Couldn't reach Customer 1 after 4 tries" }]);
    expect((await dispatchTick(testEnv, new Date(now.getTime() + 300e3), place)).placed).toBe(0);
  });
  it('a sixth try is impossible', async () => {
    await DB().prepare('UPDATE policies SET cycle_attempts = 5').run();
    expect((await plan(['A'], now, { extra: true })).status).toBe(400);
    expect((await list(now)).call_again).toEqual([]);
  });
  it('Call now needs the same explicit choice', async () => {
    const press = (o = {}) => callNow(new Request('https://x.test/api/call-now', { method: 'POST',
      body: JSON.stringify({ confirmed: true, test: false, mobile: fakeMobile(1), policy_nos: ['A'], ...o }) }), testEnv, now, place);
    expect((await press()).status).toBe(409);
    expect((await press({ extra: true })).status).toBe(200);
    expect(placed).toHaveLength(1);
  });
  it('a customer the operator stopped stays stopped, even in an approved batch', async () => {
    expect((await plan(['A'], now, { extra: true })).status).toBe(200);
    await call('/api/policies/A/cancel-retry', { method: 'POST' });
    expect((await dispatchTick(testEnv, now, place)).placed).toBe(0);
    expect((await plan(['A'], now, { extra: true })).status).toBe(400);
  });
  it('an opt-out after approval still blocks', async () => {
    await plan(['A'], now, { extra: true });
    await DB().prepare('UPDATE contacts SET do_not_call = 1').run();
    expect((await dispatchTick(testEnv, now, place)).placed).toBe(0);
  });
});

describe('a second call on the same day', () => {
  const morning = at(MON, '10:30');
  const setup = async (due: string, now: Date) => {
    await watermark(now); await contact(1);
    await policy('A', 1, { cycle_attempts: 1, to_date: due }, now); await past(['A'], 1, morning);
  };
  it('due tomorrow: held until 17:30 with the time shown, then planned and dialled', async () => {
    const early = at(MON, '17:25');
    await setup('2026-12-22', early);
    expect((await list(early)).excluded[0]).toMatchObject({ reason: 'contact_today', group: 'not_connected', ready_at: at(MON, '17:30').toISOString() });
    expect((await plan(['A'], early)).status).toBe(400);
    const evening = at(MON, '17:30');
    expect((await list(evening)).candidates).toHaveLength(1);
    expect((await plan(['A'], evening)).status).toBe(200);
    expect((await dispatchTick(testEnv, evening, place)).placed).toBe(1);
  });
  it('due in two days: another day', async () => {
    const evening = at(MON, '18:00');
    await setup('2026-12-23', evening);
    expect((await list(evening)).excluded[0]).toMatchObject({ reason: 'contact_today', ready_at: null });
  });
  it('one mobile, two policies: planned only for the one due tomorrow', async () => {
    const evening = at(MON, '18:00');
    await setup('2026-12-22', evening);
    await policy('B', 1, { to_date: '2026-12-28' }, evening);
    const out = await list(evening);
    expect(out.candidates.map((c) => c.policy_no)).toEqual(['A']);
    expect(out.excluded.map((e) => [e.policy_no, e.reason])).toEqual([['B', 'contact_today']]);
  });
  it('a call that appears while the tick is running is noticed before dialling', async () => {
    await watermark(morning);
    for (const n of [1, 2]) { await contact(n); await policy(`P${n}`, n, { to_date: `2026-12-2${n + 5}` }); }
    expect((await plan(['P1', 'P2'], morning)).status).toBe(200);
    const slow = async (e: unknown, s: unknown, req: PlaceCall) => {
      await past(['P2'], 2, new Date(morning.getTime() + 1000));
      return place(e, s, req);
    };
    expect(await dispatchTick(testEnv, morning, slow)).toMatchObject({ placed: 1, skipped: { contact_today: 1 } });
  });
  it('a booked retry never becomes the third call of a day', async () => {
    const evening = at(MON, '18:30');
    await setup('2026-12-22', evening);
    await past(['A'], 1, at(MON, '14:00'));
    await DB().prepare("UPDATE policies SET batch_id = 'b', next_try_at = ?").bind(at(MON, '18:00').toISOString()).run();
    await insert('batches', { id: 'b', created_at: morning.toISOString(), state: 'calling', dad_approval: 'approved', policy_nos: '["A"]', data_synced_at: 'x' });
    expect(await dispatchTick(testEnv, evening, place)).toMatchObject({ placed: 0, skipped: { contact_today: 1 } });
  });
});

describe('answers are saved, and notes for Dad stay current', () => {
  const hook = (o: Record<string, unknown>) => call('/sarvam/webhook?key=test-webhook-secret', { method: 'POST', body: JSON.stringify({ attempt_id: 'live', ...o }) }, false);
  const live = (nos: string[], tryNo = 1, ist = '10:30') => insert('calls', { id: 'live', kind: 'customer', mobile: fakeMobile(1), dialled_number: fakeMobile(1),
    policy_nos: JSON.stringify(nos), sarvam_attempt_id: 'live', placed_at: at(MON, ist).toISOString(), slot: 'morning', try_no: tryNo });
  const pays = (label: string) => hook({ status: 'connected', duration: 60, final_agent_variables: { disposition: 'will_pay', confident: true,
    name_confirmed: true, policy_outcomes: [{ policy_number: label, disposition: 'will_pay', promised_date: 'tomorrow' }] } });

  it('one policy with the product name as its label: the promise is saved', async () => {
    await contact(1); await policy('A', 1); await live(['A']); await pays('Family Health Optima');
    expect(await all('SELECT policy_no, promised_date FROM promises')).toEqual([{ policy_no: 'A', promised_date: '2026-12-22' }]);
    expect(await all('SELECT id FROM todos')).toEqual([]);
  });
  it('two policies with an unknown label: a person looks at it, nothing is guessed', async () => {
    await contact(1); await policy('A', 1); await policy('B', 1); await live(['A', 'B']); await pays('Family Health Optima');
    expect(await all('SELECT id FROM promises')).toEqual([]);
    expect((await all('SELECT kind FROM todos')).map((t) => t.kind)).toEqual(['review_result', 'review_result']);
  });
  it('one open "couldn’t reach" note per mobile; reaching the customer closes it', async () => {
    await contact(1); await policy('A', 1, { cycle_attempts: 3 });
    await insert('todos', { id: 'old', kind: 'not_reached', mobile: fakeMobile(1), detail: 'x', created_at: 'x' });
    await live(['A'], 4); await hook({ status: 'no_answer' });
    expect(await all("SELECT id FROM todos WHERE kind = 'not_reached' AND done_at IS NULL")).toHaveLength(1);
    await DB().prepare("UPDATE calls SET id = 'live4', sarvam_attempt_id = 'x4'").run();
    await live(['A'], 5); await pays('A');
    expect(await all("SELECT id FROM todos WHERE kind = 'not_reached' AND done_at IS NULL")).toEqual([]);
  });
  it('a second cut greeting asks Dad to call; the agent ending the first does not count', async () => {
    const cut = { connected: 1, duration_sec: 6, disposition: 'result_unknown' };
    await contact(1); await policy('A', 1);
    await past(['A'], 1, at('2026-12-19', '11:00'), { ...cut, extracted: '{"greetingDisconnect":true,"endedBy":"AGENT_ENDS"}' });
    await live(['A'], 2); await hook({ status: 'connected', duration: 5 });
    expect(await all("SELECT id FROM todos WHERE kind = 'not_reached'")).toEqual([]);
    await DB().prepare("UPDATE calls SET id = 'l2', sarvam_attempt_id = 'x2' WHERE id = 'live'").run();
    await live(['A'], 3, '15:00'); await hook({ status: 'connected', duration: 5 });
    expect((await all("SELECT detail FROM todos WHERE kind = 'not_reached'"))[0].detail).toContain('picked up 2 times');
  });
  it('renewing closes the note, unless another policy on that mobile is still open', async () => {
    const day = (n: number) => new Date(Date.now() + n * 86400e3).toISOString().slice(0, 10);
    const sync = (policies: unknown[]) => call('/api/sync', { method: 'POST', body: JSON.stringify({ policies }) });
    const p = (no: string, renewed: boolean) => ({ policy_no: no, mobile: fakeMobile(1), name: 'CUSTOMER 1', to_date: day(3), renewed });
    await sync([p('A', false), p('B', false)]);
    await insert('todos', { id: 'n', kind: 'not_reached', mobile: fakeMobile(1), detail: 'x', created_at: 'x' });
    await sync([p('A', true)]);
    expect(await all('SELECT id FROM todos WHERE done_at IS NULL')).toHaveLength(1);
    await sync([p('B', true)]);
    expect(await all('SELECT id FROM todos WHERE done_at IS NULL')).toHaveLength(0);
  });
});

describe('overview', () => {
  it('lists the note for Dad, gives every call its remark, and counts reach without over-claiming', async () => {
    const now = new Date();
    await contact(1); await policy('A', 1);
    await insert('todos', { id: 'n', kind: 'not_reached', mobile: fakeMobile(1), detail: "Couldn't reach Customer 1 after 3 tries", created_at: 'x' });
    await past(['A'], 1, new Date(now.getTime() - 3 * 3600e3));
    await past(['A'], 1, new Date(now.getTime() - 2 * 3600e3), { connected: 1, duration_sec: 6, disposition: 'result_unknown', try_no: 2 });
    await past(['A'], 1, new Date(now.getTime() - 3600e3), { connected: 1, duration_sec: 50, disposition: 'will_pay', try_no: 3 });
    const o = await (await call('/api/overview')).json<any>();
    expect(o.worker_version).toBe(4);
    expect(o.call_back[0]).toMatchObject({ id: 'n', followup_category: 'not_reached' });
    expect(o.recent_calls.map((c: any) => c.remark)).toEqual(['Said they will pay', 'Picked up, call ended during the greeting (6 sec)', 'Not picked up']);
    expect(o.reach).toMatchObject({ days: 30, enough_calls: 20, total: { dialled: 3, picked_up: 2, talked: 1, enough: false } });
  });
});

describe('migration 0004', () => {
  it('marks stopped policies and converts only "couldn’t reach" notes, newest kept open', async () => {
    await contact(1); await policy('STOPPED', 1, { cycle_attempts: 3 }); await past(['STOPPED'], 1, at('2026-12-19', '11:00'));
    await contact(2); await policy('MISSED', 2, { cycle_attempts: 3 });
    for (const d of ['2026-12-17', '2026-12-18', '2026-12-19']) await past(['MISSED'], 2, at(d, '11:00'));
    for (const [i, detail] of ["Couldn't reach C after 3 tries", "Couldn't reach C after 2 tries", 'C has a question'].entries()) {
      await insert('todos', { id: `t${i}`, kind: 'call_back_dad', mobile: fakeMobile(2), detail, created_at: `2026-12-1${i}` });
    }
    const m = (testEnv as unknown as { TEST_MIGRATIONS: { name: string; queries: string[] }[] }).TEST_MIGRATIONS.find((x) => x.name.startsWith('0004'))!;
    for (const q of m.queries.filter((x) => !/ALTER TABLE/.test(x))) await DB().prepare(q).run();
    expect((await policyOf('STOPPED'))?.calls_stopped_at).toBeTruthy();
    expect((await policyOf('MISSED'))?.calls_stopped_at).toBeNull();
    expect(await all('SELECT id, kind, done_at IS NULL AS open FROM todos ORDER BY id')).toEqual([
      { id: 't0', kind: 'not_reached', open: 0 }, { id: 't1', kind: 'not_reached', open: 1 }, { id: 't2', kind: 'call_back_dad', open: 1 }]);
  });
});
