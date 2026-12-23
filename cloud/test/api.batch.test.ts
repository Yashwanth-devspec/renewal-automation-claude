import { beforeEach, describe, expect, it } from 'vitest';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const post = (path: string, body: unknown = {}) => call(path, { method: 'POST', body: JSON.stringify(body) });
const batchRow = (id = 'b1') => DB().prepare('SELECT * FROM batches WHERE id = ?').bind(id).first<Record<string, unknown>>();

async function seed(state = 'approved', nos = ['A', 'B'], id = 'b1') {
  const seen = new Date().toISOString();
  await DB().batch([
    ...nos.map((no, i) => DB().prepare(`INSERT OR REPLACE INTO policies (policy_no, mobile, name, to_date, synced_at, portal_run_at, batch_id)
        VALUES (?, ?, ?, '2026-12-28', ?, ?, ?)`).bind(no, fakeMobile(i + 1), `CUSTOMER ${i + 1}`, seen, seen, id)),
    DB().prepare(`INSERT INTO batches (id, created_at, state, dad_approval, policy_nos, token, expires_at, data_synced_at)
        VALUES (?, '2026-12-19T03:00:00.000Z', ?, ?, ?, ?, '2999-01-01T00:00:00.000Z', 'x')`)
      .bind(id, state, state === 'awaiting_dad' ? 'pending' : 'approved', JSON.stringify(nos), `tok-${id}`),
  ]);
}

beforeEach(reset);

describe('POST /api/batches/:id/remove — take one customer out', () => {
  it('drops the policy from the batch so it is never called, and frees it for a later batch', async () => {
    await seed();
    const r = await post('/api/batches/b1/remove', { policy_no: 'A' });
    expect(r.status).toBe(200);
    expect(await r.json()).toMatchObject({ id: 'b1', state: 'approved', policy_nos: ['B'] });
    expect(JSON.parse((await batchRow())?.policy_nos as string)).toEqual(['B']);
    expect(await DB().prepare("SELECT batch_id FROM policies WHERE policy_no = 'A'").first('batch_id')).toBeNull();
  });

  it('removing the last customer cancels the batch', async () => {
    await seed('awaiting_dad', ['A']);
    expect(await (await post('/api/batches/b1/remove', { policy_no: 'A' })).json()).toMatchObject({ state: 'cancelled' });
    expect((await batchRow())?.state).toBe('cancelled');
  });

  it('refuses a finished batch or a policy that is not in it', async () => {
    await seed('done');
    expect((await post('/api/batches/b1/remove', { policy_no: 'A' })).status).toBe(409);
    await seed('approved', ['A'], 'b2');
    expect((await post('/api/batches/b2/remove', { policy_no: 'Z' })).status).toBe(404);
  });

  it("Dad ticking a customer who was removed meanwhile does not bring them back", async () => {
    await seed('awaiting_dad');
    await post('/api/batches/b1/remove', { policy_no: 'A' });
    const form = new URLSearchParams([['shown', 'A'], ['shown', 'B'], ['call', 'A'], ['call', 'B']]);
    await call('/a/tok-b1', { method: 'POST', body: form.toString(),
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' } }, false);
    expect(await batchRow()).toMatchObject({ state: 'approved', policy_nos: '["B"]' });
  });
});

describe('switching test mode off', () => {
  it('stops batches approved during the test, so real customers are not rung by surprise', async () => {
    await call('/api/settings', { method: 'PUT', body: JSON.stringify({ callTestMode: true }) });
    await seed('approved', ['A'], 'b1');
    await seed('awaiting_dad', ['B'], 'b2');
    const r = await (await call('/api/settings', { method: 'PUT', body: JSON.stringify({ callTestMode: false }) })).json<Record<string, unknown>>();
    expect(r.callTestMode).toBe(false);
    expect((await batchRow('b1'))?.state).toBe('cancelled');
    expect((await batchRow('b2'))?.state).toBe('cancelled');
    const todo = await DB().prepare('SELECT detail FROM todos').first<string>('detail');
    expect(todo).toContain('Test mode was switched off');
  });

  it('saving settings again with test mode already off stops nothing', async () => {
    await call('/api/settings', { method: 'PUT', body: JSON.stringify({ callTestMode: false }) });
    await seed('approved', ['A']);
    await call('/api/settings', { method: 'PUT', body: JSON.stringify({ callTestMode: false, budgetInr: 500 }) });
    expect((await batchRow())?.state).toBe('approved');
  });
});

describe('recent calls say which were test calls', () => {
  it('marks a call that rang another number than the customer as test', async () => {
    await DB().batch([
      DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at) VALUES
        ('t', 'customer', ?, '[]', '9876543210', '2026-12-19T05:00:00.000Z'),
        ('r', 'customer', ?, '[]', ?, '2026-12-19T05:01:00.000Z')`).bind(fakeMobile(1), fakeMobile(2), fakeMobile(2)),
    ]);
    const o = await (await call('/api/overview')).json<{ recent_calls: { id: string; test: boolean }[] }>();
    expect(Object.fromEntries(o.recent_calls.map((c) => [c.id, c.test]))).toEqual({ t: true, r: false });
  });
});

describe('what a test call said is not taken as the customer speaking', () => {
  async function testCallSaying(disposition: string) {
    await seed('calling', ['A']);
    await DB().batch([
      DB().prepare(`INSERT INTO contacts (mobile, display_name, call_consent, updated_at) VALUES (?, 'Anu', 'yes', 'x')`).bind(fakeMobile(1)),
      DB().prepare("UPDATE policies SET to_date = ?, synced_at = ?").bind(new Date(Date.now() + 5 * 86400e3).toISOString().slice(0, 10), new Date().toISOString()),
      DB().prepare(`INSERT INTO calls (id, batch_id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, disposition)
        VALUES ('t', 'b1', 'customer', ?, '["A"]', '9876543210', ?, ?, ?)`).bind(fakeMobile(1), new Date().toISOString(), new Date().toISOString(), disposition),
    ]);
  }

  it('a test "already paid" does not stop the real customer being called', async () => {
    await testCallSaying('already_paid');
    const c = await (await call('/api/candidates')).json<{ candidates: { policy_no: string, last_outcome: unknown }[] }>();
    expect(c.candidates.map((x) => x.policy_no)).toEqual(['A']);
    expect(c.candidates[0].last_outcome).toBeNull();
  });

  it('the current batch shows the test result separately', async () => {
    await testCallSaying('will_pay');
    const b = await (await call('/api/batches/current')).json<{ policies: { last_outcome: unknown, test_outcome: string | null }[] }>();
    expect(b.policies[0]).toMatchObject({ last_outcome: null, test_outcome: 'will_pay' });
  });
});

describe('contact-centred batch operations', () => {
  it('removes all policies for a selected phone, leaving other contacts untouched', async () => {
    await seed('approved', ['A','B','C']);
    await DB().prepare("UPDATE policies SET mobile=? WHERE policy_no='B'").bind(fakeMobile(1)).run();
    const r = await post('/api/batches/b1/remove', { policy_no: 'A' });
    expect(await r.json()).toMatchObject({policy_nos:['C']});
    expect(await DB().prepare("SELECT COUNT(*) AS n FROM policies WHERE batch_id='b1'").first('n')).toBe(1);
  });
  it('counts one contact and displays an actual advisor outcome for a malformed grouped result', async () => {
    await call('/api/settings', { method:'PUT', body:JSON.stringify({callTestMode:false}) });
    await seed('calling', ['A','B']);
    await DB().batch([
      DB().prepare("UPDATE policies SET mobile=?, cycle_attempts=1").bind(fakeMobile(1)),
      DB().prepare(`INSERT INTO calls (id,batch_id,kind,mobile,policy_nos,dialled_number,placed_at,result_at,disposition,needs_review)
        VALUES ('call','b1','customer',?,'["A","B"]',?,?,?,'question_for_advisor',1)`)
        .bind(fakeMobile(1), fakeMobile(1), new Date().toISOString(), new Date().toISOString())
    ]);
    const r = await (await call('/api/batches/current')).json<{batch:{progress:unknown},policies:{last_outcome:unknown}[]}>();
    expect(r.batch.progress).toMatchObject({total:1,completed:1,pending:0,calling:0});
    expect(r.policies.every(p => (p.last_outcome as {disposition:string}).disposition === 'question_for_advisor')).toBe(true);
  });
});
