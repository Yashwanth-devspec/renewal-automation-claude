import { beforeEach, describe, expect, it } from 'vitest';
import { claimCustomerCall, dispatchTick, markUnknown, purgeOldTranscripts } from '../src/dispatch';
import type { PolicyRow } from '../src/types';
import { policyFacts } from '../src/rules';
import { type PlaceCall, SarvamError } from '../src/sarvam';
import { call, fakeMobile, policyRow, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const MON_1030 = new Date('2026-12-21T05:00:00.000Z'); // Monday 10:30 IST, morning slot
const hoursBefore = (d: Date, h: number) => new Date(d.getTime() - h * 3600e3).toISOString();

let placed: PlaceCall[] = [];
const fakePlace = async (_env: unknown, _s: unknown, req: PlaceCall) => {
  placed.push(req);
  return { attemptId: `att${placed.length}` };
};
const tick = (now = MON_1030) => dispatchTick(testEnv, now, fakePlace);

async function contact(n: number, o: Record<string, unknown> = {}) {
  const row = { mobile: fakeMobile(n), display_name: `Customer ${n}`, call_consent: 'yes', updated_at: 'x', ...o };
  const keys = Object.keys(row);
  await DB().prepare(`INSERT OR REPLACE INTO contacts (${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`)
    .bind(...Object.values(row)).run();
}
async function policy(no: string, n: number, o: Record<string, unknown> = {}, now = MON_1030) {
  const row = { policy_no: no, mobile: fakeMobile(n), name: `CUSTOMER ${n}`, product: 'FAMILY HEALTH OPTIMA',
    premium: '12500', sum_insured: '500000', to_date: '2026-12-28', portal_run_at: hoursBefore(now, 1), synced_at: hoursBefore(now, 1), batch_id: 'b1', ...o };
  const keys = Object.keys(row);
  await DB().prepare(`INSERT INTO policies (${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`)
    .bind(...Object.values(row)).run();
}
async function batch(nos: string[], o: Record<string, unknown> = {}, id = 'b1') {
  const row = { id, created_at: hoursBefore(MON_1030, 2), state: 'approved', dad_approval: 'approved',
    policy_nos: JSON.stringify(nos), dad_excluded: '{}', data_synced_at: hoursBefore(MON_1030, 1), ...o };
  const keys = Object.keys(row);
  await DB().prepare(`INSERT INTO batches (${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`)
    .bind(...Object.values(row)).run();
}
const pol = (no: string) => DB().prepare('SELECT * FROM policies WHERE policy_no = ?').bind(no).first<Record<string, unknown>>();
const calls = () => DB().prepare('SELECT * FROM calls ORDER BY placed_at, id').all<Record<string, unknown>>().then((r) => r.results);
const batchState = (id = 'b1') => DB().prepare('SELECT state FROM batches WHERE id = ?').bind(id).first('state');
const setting = (k: string, v: unknown) => DB().prepare('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)').bind(k, JSON.stringify(v)).run();

// These tests describe real calling; test mode has its own block below.
beforeEach(async () => { await reset(); placed = []; await setting('callTestMode', false); });

describe('dispatchTick — what is called', () => {
  it('places nothing outside the calling window', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    expect((await tick(new Date('2026-12-21T03:00:00.000Z'))).placed).toBe(0);
    expect(placed).toEqual([]);
  });

  it('one call per phone, all its policies in the variables, attempts on every policy', async () => {
    await contact(1); await contact(2);
    await policy('A', 1); await policy('B', 1, { to_date: '2026-12-29' }); await policy('C', 2);
    await batch(['A', 'B', 'C']);
    expect((await tick()).placed).toBe(2);
    const ab = placed.find((p) => p.to === fakeMobile(1));
    expect(ab?.variables.policies.split('\n')).toHaveLength(2);
    for (const no of ['A', 'B', 'C']) expect((await pol(no))?.cycle_attempts).toBe(1);
    const rows = await calls();
    expect(rows.map((c) => JSON.parse(c.policy_nos as string)).sort()).toEqual([['A', 'B'], ['C']]);
    expect(rows[0]).toMatchObject({ kind: 'customer', batch_id: 'b1', try_no: 1, slot: 'morning' });
    expect(await batchState()).toBe('calling');
  });

  it('re-checks at dispatch: renewed or do-not-call after approval are skipped', async () => {
    await contact(1); await contact(2, { do_not_call: 1 }); await contact(3);
    await policy('A', 1, { renewed: 1 }); await policy('B', 2); await policy('C', 3);
    await batch(['A', 'B', 'C']);
    const r = await tick();
    expect(r.placed).toBe(1);
    expect(r.skipped).toMatchObject({ renewed: 1, do_not_call: 1 });
    expect(placed.map((p) => p.to)).toEqual([fakeMobile(3)]);
  });

  it('Dad-excluded policies are never called', async () => {
    await contact(1); await contact(2); await policy('A', 1); await policy('B', 2);
    await batch(['A', 'B'], { dad_excluded: JSON.stringify({ A: 'paid' }) });
    await tick();
    expect(placed.map((p) => p.to)).toEqual([fakeMobile(2)]);
  });

  it('a policy already called is not called again on the next tick', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    await tick();
    await tick(new Date(MON_1030.getTime() + 5 * 60e3));
    expect(placed).toHaveLength(1);
  });

  it('paces at 5 calls a tick, closest due date first', async () => {
    for (let i = 1; i <= 7; i++) { await contact(i); await policy(`P${i}`, i, { to_date: `2026-12-${20 + 8 - i}` }); }
    await batch(['P1', 'P2', 'P3', 'P4', 'P5', 'P6', 'P7']);
    expect((await tick()).placed).toBe(5);
    expect(placed.map((p) => p.to)).toEqual([7, 6, 5, 4, 3].map(fakeMobile));
  });

  it("first try waits for the contact's best slot", async () => {
    await contact(1, { answered_evening: 2 }); await policy('A', 1); await batch(['A']);
    expect((await tick()).placed).toBe(0);
    expect((await tick(new Date('2026-12-21T11:00:00.000Z'))).placed).toBe(1);
  });

  it('a first try whose best slot has passed today goes now', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    expect((await tick(new Date('2026-12-21T09:00:00.000Z'))).placed).toBe(1); // 14:30 IST, best = morning
  });
});

describe('dispatchTick — retries', () => {
  it('a due retry is placed with the next try number and clears next_try_at', async () => {
    await contact(1);
    await policy('A', 1, { cycle_attempts: 1, next_try_at: hoursBefore(MON_1030, 0.1), last_slot: 'evening' });
    await batch(['A'], { state: 'calling' });
    expect((await tick()).placed).toBe(1);
    expect((await calls())[0]).toMatchObject({ try_no: 2, slot: 'morning' });
    expect(await pol('A')).toMatchObject({ cycle_attempts: 2, next_try_at: null, last_slot: 'morning' });
  });

  it('a retry in the future waits', async () => {
    await contact(1);
    await policy('A', 1, { cycle_attempts: 1, next_try_at: new Date(MON_1030.getTime() + 3600e3).toISOString() });
    await batch(['A'], { state: 'calling' });
    expect((await tick()).placed).toBe(0);
  });

  it('Sundays are calling days unless noSundayCalls', async () => {
    const SUN = new Date('2026-12-20T05:00:00.000Z');
    await contact(1);
    await policy('A', 1, { cycle_attempts: 1, next_try_at: hoursBefore(SUN, 1) }, SUN);
    await batch(['A'], { state: 'calling' });
    await setting('noSundayCalls', true);
    expect((await tick(SUN)).placed).toBe(0);
    await setting('noSundayCalls', false);
    expect((await tick(SUN)).placed).toBe(1);
  });

  it('no retries when the portal was last checked more than 7 days ago', async () => {
    await contact(1);
    await policy('A', 1, { cycle_attempts: 1, next_try_at: hoursBefore(MON_1030, 1), synced_at: hoursBefore(MON_1030, 8 * 24) });
    await batch(['A'], { state: 'calling' });
    const r = await tick();
    expect(r.placed).toBe(0);
    expect(r.skipped.portal_old).toBe(1);
  });

  it('never retries after the due date', async () => {
    await contact(1);
    await policy('A', 1, { to_date: '2026-12-20', cycle_attempts: 1, next_try_at: hoursBefore(MON_1030, 1) });
    await batch(['A'], { state: 'calling' });
    expect((await tick()).skipped.past_due).toBe(1);
  });
});

describe('dispatchTick — guards and batch state', () => {
  it('stops at the monthly budget and tells the operator once', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, dialled_number, placed_at, duration_sec, connected)
      VALUES ('old', 'customer', 'x', 'x', '2026-12-02T05:00:00.000Z', ?, 1)`).bind(800 * 60).run();
    expect((await tick()).placed).toBe(0);
    await tick(new Date(MON_1030.getTime() + 5 * 60e3));
    const todos = await DB().prepare("SELECT detail FROM todos WHERE kind = 'review_result'").all<{ detail: string }>();
    expect(todos.results).toHaveLength(1);
    expect(todos.results[0].detail).toContain('budget reached');
  });

  it('last month spend does not count', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, dialled_number, placed_at, duration_sec)
      VALUES ('old', 'customer', 'x', 'x', '2026-11-30T05:00:00.000Z', ?)`).bind(750 * 60).run();
    expect((await tick()).placed).toBe(1);
  });

  it('a batch whose data is more than 3 days old goes stale', async () => {
    await contact(1);
    await policy('A', 1, { synced_at: hoursBefore(MON_1030, 4 * 24) });
    await batch(['A'], { data_synced_at: hoursBefore(MON_1030, 4 * 24) });
    expect((await tick()).placed).toBe(0);
    expect(await batchState()).toBe('stale');
  });

  it('a batch with nothing left to do is done', async () => {
    await contact(1); await contact(2); await policy('A', 1); await policy('B', 2, { renewed: 1 });
    await batch(['A', 'B']);
    await tick();
    expect(await batchState()).toBe('calling'); // A's result not in yet
    await DB().prepare("UPDATE calls SET result_at = ?, disposition = 'will_pay'").bind(MON_1030.toISOString()).run();
    await tick(new Date(MON_1030.getTime() + 5 * 60e3));
    expect(await batchState()).toBe('done');
  });

  it('a batch never approved is never dialled', async () => {
    await contact(1); await policy('A', 1); await batch(['A'], { state: 'awaiting_dad', dad_approval: 'pending' });
    expect((await tick()).placed).toBe(0);
  });

  it('own numbers are never dialled', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    await setting('ownNumbers', [fakeMobile(1)]);
    expect((await tick()).skipped.own_number).toBe(1);
  });
});

describe('call variables', () => {
  it('name, language, advisor, benefit lines and policy facts', async () => {
    await contact(1, { display_name: 'Ramesh K', preferred_language: 'te' }); await contact(2, { display_name: 'Anu' });
    await policy('A', 1, { name: 'RAMESH K', members: '["SELF","SPOUSE"]' }); await policy('B', 2, { name: 'ANU' });
    await batch(['A', 'B']);
    await setting('benefitLines', ['Cashless at 14,000+ hospitals', 'Tax benefit under 80D']);
    await tick();
    const v = placed.find((p) => p.to === fakeMobile(1))?.variables;
    expect(v).toMatchObject({ name: 'Ramesh K', language: 'te', advisor_name: 'Shiva',
      benefit_lines: 'Cashless at 14,000+ hospitals\nTax benefit under 80D' });
    expect(v?.policy_facts).toContain('Covers you and your spouse');
    expect(v?.policies).toContain('renewal date Mon, 28 Dec 2026');
    expect(placed.find((p) => p.to === fakeMobile(2))?.variables.language).toBe('kn');
  });

  it('matches the agent prompt: policies with holder and number, facts with date and premium, total, today', async () => {
    // Monday 21 Dec 2026, 10:30 IST. Two policyholders of one family on one number.
    await contact(1, { display_name: 'Ramesh K', family_ok: 1 });
    await policy('1111000000000001', 1, { name: 'RAMESH K', premium: '12500', to_date: '2026-12-28', members: '["SELF","SPOUSE"]' });
    await policy('1111000000000002', 1, { name: 'LAKSHMI R', premium: '8000', to_date: '2026-12-21', members: '["SELF"]' });
    await batch(['1111000000000001', '1111000000000002']);
    await tick();
    expect(placed).toHaveLength(1);
    const v = placed[0].variables;
    expect(v.today).toBe('Mon, 21 Dec 2026');
    expect(v.total_premium).toBe('₹20,500');
    expect(v.policies.split('\n')).toEqual([
      'Lakshmi R — Family Health Optima, policy no. 1111000000000002, renewal date Mon, 21 Dec 2026, premium ₹8,000',
      'Ramesh K — Family Health Optima, policy no. 1111000000000001, renewal date Mon, 28 Dec 2026, premium ₹12,500',
    ]);
    const facts = v.policy_facts.split('\n');
    expect(facts[0]).toBe('Lakshmi R — Family Health Optima: renewal date Mon, 21 Dec 2026 (today), premium ₹8,000. '
      + 'Covers the policyholder; sum insured ₹5,00,000.');
    expect(facts[1]).toBe('Ramesh K — Family Health Optima: renewal date Mon, 28 Dec 2026 (in 7 days), premium ₹12,500. '
      + 'Covers you and your spouse; sum insured ₹5,00,000.');
  });

  it('a number shared by different names is called only once marked "same family"', async () => {
    await contact(1, { display_name: 'Ramesh K' });
    await policy('A', 1, { name: 'RAMESH K' }); await policy('B', 1, { name: 'LAKSHMI R' });
    await batch(['A', 'B']);
    await tick();
    expect(placed).toHaveLength(0);
    // The operator ticks "Same family" in Left out and plans the calls again.
    await DB().batch([DB().prepare('UPDATE contacts SET family_ok = 1'), DB().prepare("UPDATE batches SET state = 'approved'")]);
    await tick();
    expect(placed).toHaveLength(1);
  });

  it('policyFacts', () => {
    const p = policyRow({ product: 'FAMILY HEALTH OPTIMA', members: '["SELF","SPOUSE","SON","DAUGHTER"]',
      sum_insured: '500000', cumulative_bonus: '100000', addon_premium: '' });
    expect(policyFacts(p)).toBe('Family Health Optima: covers you, your spouse, son and daughter; sum insured ₹5,00,000 + no-claim bonus ₹1,00,000 = total cover ₹6,00,000.');
    expect(policyFacts({ ...p, cumulative_bonus: '' }))
      .toBe('Family Health Optima: covers you, your spouse, son and daughter; sum insured ₹5,00,000.');
    expect(policyFacts({ ...p, addon_premium: '1200' })).toMatch(/₹6,00,000\. Includes add-on cover\.$/);
    expect(policyFacts({ ...p, members: '["SON","SON"]', cumulative_bonus: '' }))
      .toBe('Family Health Optima: covers your 2 sons; sum insured ₹5,00,000.');
  });
});

describe('housekeeping', () => {
  it('markUnknown: no result after 2 h → result_unknown, review todo, no re-call', async () => {
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at) VALUES
      ('c1', 'customer', ?, '["A"]', 'x', ?), ('c2', 'customer', ?, '["B"]', 'x', ?)`)
      .bind(fakeMobile(1), hoursBefore(MON_1030, 3), fakeMobile(2), hoursBefore(MON_1030, 1)).run();
    await markUnknown(testEnv, MON_1030);
    await markUnknown(testEnv, MON_1030);
    const rows = await calls();
    expect(rows.find((c) => c.id === 'c1')).toMatchObject({ disposition: 'result_unknown', needs_review: 1 });
    expect(rows.find((c) => c.id === 'c2')).toMatchObject({ disposition: null, needs_review: 0 });
    const todos = await DB().prepare('SELECT kind, call_id FROM todos').all();
    expect(todos.results).toEqual([{ kind: 'review_result', call_id: 'c1' }]);
  });

  it('purgeOldTranscripts: 90 days after the due date', async () => {
    await policy('OLD', 1, { to_date: '2026-09-01' }); await policy('NEW', 2, { to_date: '2026-12-01' });
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, transcript) VALUES
      ('c1', 'customer', 'x', '["OLD"]', 'x', '2026-08-25T05:00:00Z', 'hello'),
      ('c2', 'customer', 'x', '["NEW"]', 'x', '2026-11-25T05:00:00Z', 'hello'),
      ('d1', 'dad_evening', 'x', '[]', 'x', '2026-08-25T13:00:00Z', 'hi dad'),
      ('d2', 'dad_evening', 'x', '[]', 'x', '2026-12-20T13:00:00Z', 'hi dad')`).run();
    await purgeOldTranscripts(testEnv, MON_1030);
    const t = Object.fromEntries((await calls()).map((c) => [c.id, c.transcript]));
    expect(t).toEqual({ c1: '', c2: 'hello', d1: '', d2: 'hi dad' });
  });
});

describe('dispatchTick — test mode is a rehearsal that leaves customers untouched', () => {
  beforeEach(async () => { await setting('callTestMode', true); await setting('testNumber', '9876543210'); });

  it('rings the test number one call at a time and uses up none of the customer\'s tries', async () => {
    await contact(1); await contact(2); await policy('A', 1); await policy('B', 2);
    await batch(['A', 'B']);
    const r = await tick();
    expect(r.placed).toBe(1);
    expect(r.skipped).toMatchObject({ paced: 1 });
    for (const no of ['A', 'B']) expect(await pol(no)).toMatchObject({ cycle_attempts: 0, next_try_at: null });
    const [c] = await calls();
    expect(c).toMatchObject({ dialled_number: '9876543210', try_no: 1 });
    expect(await batchState()).toBe('calling');
  });

  it('waits for a previous rehearsal to finish even for another selected customer', async () => {
    await contact(1); await contact(2); await policy('A', 1); await policy('B', 2); await batch(['A', 'B']);
    expect((await tick()).placed).toBe(1);
    expect((await tick(new Date(MON_1030.getTime() + 5 * 60e3))).placed).toBe(0);
    expect(placed).toHaveLength(1);
    await DB().prepare("UPDATE calls SET result_at = ?, disposition = 'no_answer'").bind(MON_1030.toISOString()).run();
    expect((await tick(new Date(MON_1030.getTime() + 10 * 60e3))).placed).toBe(1);
    expect(placed).toHaveLength(2);
  });

  it('never marks the real customer as restricted when the test number is blocked', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    const result = await dispatchTick(testEnv, MON_1030, async () => {
      throw new SarvamError('Test number registered under NDNC', 403, 'permanent_restriction', false);
    });
    expect(result.skipped.permanent_restriction).toBe(1);
    expect(await DB().prepare('SELECT do_not_call FROM contacts').first('do_not_call')).toBe(0);
    expect(await pol('A')).toMatchObject({ cycle_attempts: 0, next_try_at: null });
    expect((await calls())[0]).toMatchObject({ connected: 0, disposition: 'result_unknown' });
    expect(await DB().prepare('SELECT mobile FROM todos').first('mobile')).toBeNull();
  });

  it('each customer is rehearsed once per batch; the batch then finishes', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    await tick();
    await DB().prepare("UPDATE calls SET result_at = 'x', disposition = 'no_answer'").run();
    const later = new Date(MON_1030.getTime() + 10 * 60e3);
    expect((await tick(later)).placed).toBe(0);
    expect(placed).toHaveLength(1);
    expect(await batchState()).toBe('done');
  });
});

describe('recheck portal evidence at dial time', () => {
  it.each([0, 1])('blocks an aged policy after approval, attempts=%i', async attempts => {
    await contact(1);
    const old = hoursBefore(MON_1030, 48);
    await policy('A', 1, { portal_run_at: old, synced_at: old, cycle_attempts: attempts,
      next_try_at: attempts ? hoursBefore(MON_1030, 1) : null });
    await batch(['A'], { state: attempts ? 'calling' : 'approved' });
    expect((await tick()).placed).toBe(0);
    expect(await batchState()).toBe('stale');
    expect((await pol('A'))?.next_try_at).toBeNull();
  });
  it('permits a yesterday retry but leaves out a policy missing from a newer scrape', async () => {
    const run = hoursBefore(MON_1030, 24);
    await DB().prepare('INSERT INTO portal_snapshot VALUES (1, ?)').bind(run).run();
    for (const n of [1, 2]) {
      const time = n === 1 ? run : hoursBefore(MON_1030, 25);
      await contact(n);
      await policy(String(n), n, { portal_run_at: time, synced_at: time,
        cycle_attempts: 1, next_try_at: hoursBefore(MON_1030, 1) });
    }
    await batch(['1','2'], { state:'calling' });
    expect((await tick()).placed).toBe(1);
    expect(placed[0].to).toBe(fakeMobile(1));
    await DB().prepare("UPDATE calls SET disposition='will_pay'").run();
    await tick();
    expect(await batchState()).toBe('stale');
    expect(await DB().prepare('SELECT portal_skipped FROM batches').first('portal_skipped')).toBe('["2"]');
  });
  it('a newer scrape arriving between calls blocks the second dial', async () => {
    await contact(1); await contact(2); await policy('A',1); await policy('B',2); await batch(['A','B']);
    const result = await dispatchTick(testEnv, MON_1030, async () => {
      await DB().prepare('INSERT INTO portal_snapshot VALUES (1, ?)').bind(MON_1030.toISOString()).run();
      return { attemptId:'one' };
    });
    expect(result.placed).toBe(1);
    expect(result.skipped.changed_before_call).toBe(1);
    expect(await DB().prepare('SELECT portal_skipped FROM batches').first('portal_skipped')).toBe('["B"]');
  });
});

it.each([0,1])('respects only overlapping rechecks at dial time, attempts=%i', async attempts => {
  for (const n of [1,2]) {
    await contact(n);
    await policy(String(n),n,{to_date:n===1?'2026-12-23':'2026-12-25',cycle_attempts:attempts,
      next_try_at: attempts ? hoursBefore(MON_1030,1) : null});
  }
  await batch(['1','2'],{state:attempts?'calling':'approved'});
  await DB().prepare('INSERT INTO portal_dates VALUES (?,?)').bind('2026-12-23',MON_1030.toISOString()).run();
  expect((await tick()).placed).toBe(1);
  expect(placed[0].to).toBe(fakeMobile(2));
});

describe('dispatchTick — reliability and balance protection', () => {
  it('does not blindly redial after an ambiguous provider timeout', async () => {
    await contact(1);
    await policy('P1', 1);
    await batch(['P1']);
    const r1 = await dispatchTick(testEnv, MON_1030, async () => {
      throw new SarvamError('sarvam timeout: AbortError', 0, 'timeout', true);
    });
    expect(r1.placed).toBe(0);
    expect(r1.skipped.error).toBe(1);
    // Second tick 5 minutes later must NOT redial blindly
    const r2 = await tick(new Date(MON_1030.getTime() + 5 * 60e3));
    expect(r2.placed).toBe(0);
    const call = await DB().prepare('SELECT disposition, needs_review FROM calls LIMIT 1').first<{ disposition: string; needs_review: number }>();
    expect(call?.disposition).toBe('result_unknown');
    expect(call?.needs_review).toBe(1);
    const todo = await DB().prepare("SELECT detail FROM todos WHERE kind = 'review_result'").first<string>('detail');
    expect(todo).toContain('timed out');
  });

  it('halts calling on 402 insufficient balance until balance is updated', async () => {
    await contact(1); await policy('P1', 1);
    await contact(2); await policy('P2', 2);
    await batch(['P1', 'P2']);
    const r1 = await dispatchTick(testEnv, MON_1030, async () => {
      throw new SarvamError('sarvam 402: insufficient_quota', 402, 'insufficient_balance', false);
    });
    expect(r1.placed).toBe(0);
    expect(r1.skipped.insufficient_balance).toBe(1);
    // Subsequent tick stays paused without dialing P2
    const r2 = await tick(new Date(MON_1030.getTime() + 5 * 60e3));
    expect(r2.placed).toBe(0);
    expect(r2.skipped.insufficient_balance).toBe(1);
    expect(await pol('P1')).toMatchObject({ cycle_attempts: 0, next_try_at: null });
    expect((await calls())[0]).toMatchObject({ connected: 0, result_at: MON_1030.toISOString() });
    // A real top-up through the settings endpoint clears the hold and the same
    // approved contact remains eligible for its original first attempt.
    await call('/api/settings', { method: 'PUT', body: JSON.stringify({ sarvamBalanceInr: 100 }) });
    expect((await tick(new Date(MON_1030.getTime() + 10 * 60e3))).placed).toBe(2);
    expect(placed.map(r => r.to)).toContain(fakeMobile(1));
    expect((await pol('P1'))?.cycle_attempts).toBe(1);
  });

  it('halts tick on 422 invalid agent version/config and records a review todo', async () => {
    await contact(1); await policy('P1', 1);
    await contact(2); await policy('P2', 2);
    await batch(['P1', 'P2']);
    let callsAttempted = 0;
    const r1 = await dispatchTick(testEnv, MON_1030, async () => {
      callsAttempted += 1;
      throw new SarvamError('sarvam 422: invalid app_version', 422, 'invalid_config', false);
    });
    expect(callsAttempted).toBe(1);
    expect(r1.skipped.error).toBe(1);
    const todo = await DB().prepare("SELECT detail FROM todos WHERE kind = 'review_result'").first<string>('detail');
    expect(todo).toContain('Voice settings');
    expect((await pol('P1'))?.cycle_attempts).toBe(0);
    const later = new Date(MON_1030.getTime() + 5 * 60e3);
    expect((await tick(later)).skipped.submission_paused).toBe(1);
    // Correcting the version allows resumption immediately.
    await setting('customerAgentVersion', 2);
    expect((await tick(later)).placed).toBe(2);
    expect((await pol('P1'))?.cycle_attempts).toBe(1);
  });

  it('restores every policy in a grouped retry when rate limited', async () => {
    await contact(1);
    const next = hoursBefore(MON_1030, 1);
    await policy('A', 1, { cycle_attempts: 1, last_slot: 'lunch', next_try_at: next });
    await policy('B', 1, { cycle_attempts: 1, last_slot: 'evening', next_try_at: next });
    await batch(['A', 'B'], { state: 'calling' });
    const res = await dispatchTick(testEnv, MON_1030, async () => {
      throw new SarvamError('rate limit', 429, 'provider_error', false);
    });
    expect(res.placed).toBe(0);
    expect(await pol('A')).toMatchObject({ cycle_attempts: 1, last_slot: 'lunch', next_try_at: next });
    expect(await pol('B')).toMatchObject({ cycle_attempts: 1, last_slot: 'evening', next_try_at: next });
    expect((await tick(new Date(MON_1030.getTime() + 5 * 60e3))).skipped.submission_paused).toBe(1);
    expect((await tick(new Date(MON_1030.getTime() + 15 * 60e3))).placed).toBe(1);
    expect((await pol('B'))?.cycle_attempts).toBe(2);
  });

  it('keeps ambiguous timeouts on advisor review even on the next day', async () => {
    await contact(1); await policy('A', 1); await batch(['A']);
    await dispatchTick(testEnv, MON_1030, async () => { throw new SarvamError('timeout', 0, 'timeout', true); });
    const tomorrow = new Date(MON_1030.getTime() + 24 * 3600e3);
    await DB().prepare("UPDATE policies SET cycle_attempts=0, portal_run_at=?, synced_at=?").bind(tomorrow.toISOString(), tomorrow.toISOString()).run();
    expect((await tick(tomorrow)).placed).toBe(0);
    expect(placed).toHaveLength(0);
  });

  it('prevents dialing the same mobile while a call is already in flight', async () => {
    await contact(1);
    await policy('P1', 1);
    await batch(['P1']);
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, dialled_number, placed_at)
      VALUES ('inflight1', 'customer', ?, ?, ?)`).bind(fakeMobile(1), fakeMobile(1), hoursBefore(MON_1030, 0.1)).run();
    const r = await tick();
    expect(r.placed).toBe(0);
    expect(r.skipped.in_flight).toBe(1);
  });

  it('prevents overlapping concurrent dispatchTick executions', async () => {
    await contact(1);
    await policy('P1', 1);
    await batch(['P1']);
    const [r1, r2] = await Promise.all([tick(), tick()]);
    expect(r1.placed + r2.placed).toBe(1);
    expect(r1.skipped.locked || r2.skipped.locked).toBe(1);
  });
});

describe('atomic group claims and settings changes', () => {
  it('never consumes any member when one policy changed after planning', async () => {
    await contact(1); await policy('A', 1); await policy('B', 1); await batch(['A','B']);
    const snapshot = (await DB().prepare('SELECT * FROM policies ORDER BY policy_no').all<PolicyRow>()).results;
    await setting('_dispatch_lock', { token: 'test-lock', until: Date.now() + 120000 });
    await DB().prepare("UPDATE policies SET renewed=1 WHERE policy_no='B'").run();
    const claimed = await claimCustomerCall(DB(), {
      callId: 'claim', batchId: 'b1', mobile: fakeMobile(1), policies: snapshot,
      dialled: fakeMobile(1), at: MON_1030.toISOString(), slot: 'morning', tryNo: 1,
      test: false, lockToken: 'test-lock', consentRequired: true,
    });
    expect(claimed).toBe(false);
    expect((await pol('A'))?.cycle_attempts).toBe(0);
    expect((await pol('B'))?.cycle_attempts).toBe(0);
    expect(await calls()).toHaveLength(0);
  });
  it('does not start the next live call after test mode is enabled during a tick', async () => {
    await contact(1); await contact(2); await policy('A', 1); await policy('B', 2); await batch(['A','B']);
    const result = await dispatchTick(testEnv, MON_1030, async (env, s, req) => {
      await setting('callTestMode', true);
      return fakePlace(env,s,req);
    });
    expect(result.placed).toBe(1);
    expect(result.skipped.settings_changed).toBe(1);
    expect((await pol('B'))?.cycle_attempts).toBe(0);
  });
  it('keeps a missing rehearsal result out of live customer review holds', async () => {
    await setting('callTestMode', true); await setting('testNumber', fakeMobile(99));
    await contact(1); await policy('A', 1); await batch(['A']);
    await tick();
    await markUnknown(testEnv, new Date(MON_1030.getTime() + 3*3600e3));
    const todos = await DB().prepare('SELECT mobile, policy_no FROM todos').all();
    expect(todos.results).toEqual([{mobile:null, policy_no:null}]);
    expect((await pol('A'))?.cycle_attempts).toBe(0);
  });
});

describe('re-planned approved contacts', () => {
  it('calls a newly planned contact with previous tries but no scheduled retry, and does not repeat in the same batch', async () => {
    await contact(1); await policy('A',1,{cycle_attempts:1,last_slot:'evening'});
    await batch(['A']);
    await DB().prepare(`INSERT INTO calls (id,batch_id,kind,mobile,policy_nos,dialled_number,placed_at,result_at,disposition,connected)
      VALUES ('old','older','customer',?,'["A"]',?,?,?,'no_answer',0)`)
      .bind(fakeMobile(1),fakeMobile(1),hoursBefore(MON_1030,24),hoursBefore(MON_1030,24)).run();
    expect((await tick()).placed).toBe(1);
    expect(await pol('A')).toMatchObject({cycle_attempts:2});
    expect((await calls()).find(c=>c.id!=='old')).toMatchObject({try_no:2,batch_id:'b1'});
    expect((await tick(new Date(MON_1030.getTime()+5*60e3))).placed).toBe(0);
    await DB().prepare("UPDATE calls SET result_at=?, disposition='will_pay' WHERE batch_id='b1'").bind(MON_1030.toISOString()).run();
    expect((await tick(new Date(MON_1030.getTime()+10*60e3))).placed).toBe(0);
    expect(await batchState()).toBe('done');
  });
  it('does not redial a newly approved re-plan on the same day after a real attempt', async () => {
    await contact(1); await policy('A',1,{cycle_attempts:1,last_slot:'morning'}); await batch(['A']);
    await DB().prepare(`INSERT INTO calls (id,batch_id,kind,mobile,policy_nos,dialled_number,placed_at,result_at,disposition,connected)
      VALUES ('old','older','customer',?,'["A"]',?,?,?,'no_answer',0)`)
      .bind(fakeMobile(1),fakeMobile(1),hoursBefore(MON_1030,1),hoursBefore(MON_1030,1)).run();
    expect((await tick()).placed).toBe(0);
    expect(placed).toHaveLength(0);
    expect(await pol('A')).toMatchObject({cycle_attempts:1});
  });
  it('never redials an unverified timeout even if the review task was marked done', async () => {
    await contact(1); await policy('A',1,{cycle_attempts:1}); await batch(['A']);
    await DB().prepare(`INSERT INTO calls (id,batch_id,kind,mobile,policy_nos,dialled_number,placed_at,disposition,needs_review)
      VALUES ('old','older','customer',?,'["A"]',?,?,'result_unknown',1)`)
      .bind(fakeMobile(1),fakeMobile(1),hoursBefore(MON_1030,24)).run();
    expect((await tick()).placed).toBe(0);
    expect(placed).toHaveLength(0);
  });
});

it('recovers a partially dispatched 16-contact batch without repeating outcomes, bypassing Dad or splitting phones', async () => {
  const nos: string[] = [];
  const retry = '2026-12-22T11:00:00.000Z';
  for (let i=1;i<=16;i++) {
    await contact(i);
    for (const suffix of i>=15 ? ['a','b'] : ['a']) {
      const no = String(i)+suffix;
      nos.push(no);
      await policy(no,i,{cycle_attempts:i>=5 && i<=11 ? 2 : 1,next_try_at:i<=2 ? retry : null});
    }
  }
  await batch(nos,{state:'calling',dad_excluded:JSON.stringify({'4a':'later'})});
  for (const [idx,outcome] of ['no_answer','busy','will_pay'].entries()) {
    const n=idx+1;
    await DB().prepare(`INSERT INTO calls (id,batch_id,kind,mobile,policy_nos,dialled_number,placed_at,result_at,disposition,connected)
      VALUES (?,'b1','customer',?,?,?,?,?,?,?)`)
      .bind('existing'+n,fakeMobile(n),JSON.stringify([n+'a']),fakeMobile(n),hoursBefore(MON_1030,1),hoursBefore(MON_1030,1),outcome,n===3?1:0).run();
  }
  for (const [round,count] of [5,5,2,0].entries()) {
    expect((await tick(new Date(MON_1030.getTime()+round*300000))).placed).toBe(count);
  }
  expect(placed.map(x=>x.to).sort()).toEqual(Array.from({length:12},(_,i)=>fakeMobile(i+5)).sort());
  expect(placed.filter(x=>x.variables.policies.split('\n').length===2)).toHaveLength(2);
  for (const no of ['1a','2a']) expect(await pol(no)).toMatchObject({cycle_attempts:1,next_try_at:retry});
  for (const no of ['3a','4a']) expect(await pol(no)).toMatchObject({cycle_attempts:1,next_try_at:null});
  expect(await pol('5a')).toMatchObject({cycle_attempts:3});
  expect(await pol('16b')).toMatchObject({cycle_attempts:2});
},60000);

import { callNow } from '../src/manual';
import { parseResult } from '../src/sarvam';
describe('immediate calls',()=>{
  const request = (extra={}) => new Request('https://example.test/api/call-now',{method:'POST',body:JSON.stringify({
    confirmed:true,test:false,batch:'b1',mobile:fakeMobile(1),policy_nos:['A'],...extra,
  })});
  it('creates a single-contact reservation without an approval link and never splits eligible policies',async()=>{
    await contact(1);
    await policy('A',1,{batch_id:null}); await policy('B',1,{batch_id:null});
    await DB().prepare('INSERT OR REPLACE INTO portal_snapshot(id,started_at) VALUES(1,?)').bind(hoursBefore(MON_1030,1)).run();
    expect((await callNow(request({batch:''}),testEnv,MON_1030,fakePlace)).status).toBe(409);
    const response=await callNow(request({batch:'',policy_nos:['A','B']}),testEnv,MON_1030,fakePlace);
    expect(response.status).toBe(200);
    expect(placed).toHaveLength(1);
    expect(placed[0].variables.policies.split('\n')).toHaveLength(2);
    expect((await tick()).placed).toBe(0);
  });
  it('never leaves an immediate call queued after a budget block',async()=>{
    await setting('budgetInr',0);await contact(1);await policy('A',1,{batch_id:null});
    await DB().prepare('INSERT OR REPLACE INTO portal_snapshot(id,started_at) VALUES(1,?)').bind(hoursBefore(MON_1030,1)).run();
    expect((await callNow(request({batch:''}),testEnv,MON_1030,fakePlace)).status).toBe(409);
    expect(await pol('A')).toMatchObject({batch_id:null,cycle_attempts:0});
    await setting('budgetInr',100);
    expect((await tick()).placed).toBe(0);
  });
  it('only calls the confirmed phone and rejects repeat clicks',async()=>{
    await contact(1); await contact(2); await policy('A',1); await policy('B',2); await batch(['A','B']);
    expect((await callNow(request(),testEnv,MON_1030,fakePlace)).status).toBe(200);
    expect((await callNow(request(),testEnv,MON_1030,fakePlace)).status).toBe(409);
    expect(placed.map(x=>x.to)).toEqual([fakeMobile(1)]);
    expect((await pol('B'))?.cycle_attempts).toBe(0);
  });
  it('honours exclusions, confirmation and mode',async()=>{
    await contact(1); await policy('A',1); await batch(['A'],{dad_excluded:'{"A":"later"}'});
    for(const options of [{confirmed:false},{test:true},{},{mobile:fakeMobile(2)}])
      expect((await callNow(request(options),testEnv,MON_1030,fakePlace)).ok).toBe(false);
    expect(placed).toHaveLength(0);
  });
  it('brings forward a missed call once and consumes the retry',async()=>{
    await contact(1);await policy('A',1,{cycle_attempts:1,next_try_at:'2026-12-21T11:00:00.000Z'});await batch(['A']);
    await DB().prepare(`INSERT INTO calls(id,batch_id,kind,mobile,dialled_number,policy_nos,placed_at,result_at,disposition)
      VALUES ('prev','b1','customer',?,?,'["A"]',?,?,'busy')`).bind(fakeMobile(1),fakeMobile(1),hoursBefore(MON_1030,24),hoursBefore(MON_1030,24)).run();
    expect((await callNow(request(),testEnv,MON_1030,fakePlace)).ok).toBe(true);
    expect(await pol('A')).toMatchObject({cycle_attempts:2,next_try_at:null});
    expect((await tick(new Date('2026-12-21T11:00:00.000Z'))).placed).toBe(0);
  });
  it('requires explicit delivery evidence after verification',()=>{
    const payload={connected:true,duration:35,final_agent_variables:{name_confirmed:true,disposition:'will_pay'}};
    expect(parseResult(payload,'').reminderDelivered).toBeFalsy();
    Object.assign(payload.final_agent_variables,{reminder_delivered:true});
    expect(parseResult(payload,'').reminderDelivered).toBe(true);
    expect(parseResult({...payload,duration:6,interaction_transcript:[]},'').reminderDelivered).toBeFalsy();
  });
});
