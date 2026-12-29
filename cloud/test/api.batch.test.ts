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
    await DB().prepare("UPDATE batches SET state = 'done' WHERE id = 'b1'").run();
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

describe('non-blocking multiple batch management', () => {
  it('allows creating a new approved batch while another approved batch has pending/retry policies, and excludes reserved contacts', async () => {
    await seed('approved', ['A'], 'b1');
    const seen = new Date().toISOString();
    await DB().batch([
      DB().prepare(`UPDATE policies SET portal_run_at = ?, synced_at = ? WHERE policy_no = 'A'`).bind(seen, seen),
      DB().prepare(`INSERT OR REPLACE INTO portal_dates (expiry, started_at) VALUES ('2026-12-28', ?)`).bind(seen),
      DB().prepare(`INSERT INTO policies (policy_no, mobile, name, to_date, synced_at, portal_run_at)
          VALUES ('B', ?, 'CUSTOMER 2', '2026-12-28', ?, ?)`).bind(fakeMobile(2), seen, seen),
      DB().prepare(`INSERT OR REPLACE INTO contacts (mobile, display_name, call_consent, updated_at) VALUES (?, 'CUSTOMER 1', 'yes', ?)`).bind(fakeMobile(1), seen),
      DB().prepare(`INSERT OR REPLACE INTO contacts (mobile, display_name, call_consent, updated_at) VALUES (?, 'CUSTOMER 2', 'yes', ?)`).bind(fakeMobile(2), seen),
    ]);

    const r = await post('/api/batches', { policy_nos: ['A', 'B'], skip_dad: true });
    expect(r.status).toBe(200);
    const created = await r.json<{ id: string, rejected: { policy_no: string, reason: string }[] }>();
    expect(created.rejected).toEqual([{ policy_no: 'A', reason: 'in_active_batch' }]);

    const list = await (await call('/api/batches')).json<{ batches: { batch: { id: string } }[] }>();
    expect(list.batches.map((x) => x.batch.id)).toEqual([created.id, 'b1']);

    // Cancelling b1 leaves the second batch intact
    const cancel = await post('/api/batches/b1/cancel');
    expect(cancel.status).toBe(200);
    expect((await batchRow(created.id))?.state).toBe('approved');
    expect((await batchRow('b1'))?.state).toBe('cancelled');
  });

  it('rejects a second awaiting_dad batch with 409 while allowing skip_dad batches', async () => {
    await seed('awaiting_dad', ['A'], 'b-dad');
    const seen = new Date().toISOString();
    await DB().batch([
      DB().prepare(`INSERT OR REPLACE INTO portal_dates (expiry, started_at) VALUES ('2026-12-28', ?)`).bind(seen),
      DB().prepare(`INSERT INTO policies (policy_no, mobile, name, to_date, synced_at, portal_run_at)
          VALUES ('B', ?, 'CUSTOMER 2', '2026-12-28', ?, ?)`).bind(fakeMobile(2), seen, seen),
      DB().prepare(`INSERT OR REPLACE INTO contacts (mobile, display_name, call_consent, updated_at) VALUES (?, 'CUSTOMER 2', 'yes', ?)`).bind(fakeMobile(2), seen),
    ]);

    const blocked = await post('/api/batches', { policy_nos: ['B'], skip_dad: false });
    expect(blocked.status).toBe(409);

    const allowed = await post('/api/batches', { policy_nos: ['B'], skip_dad: true });
    expect(allowed.status).toBe(200);
    expect((await batchRow('b-dad'))?.state).toBe('awaiting_dad');

    // Explicit GET /api/batches/:id returns the requested batch, not just the newest one
    const fetchedDad = await (await call('/api/batches/b-dad')).json<{ batch: { id: string, state: string } }>();
    expect(fetchedDad.batch).toMatchObject({ id: 'b-dad', state: 'awaiting_dad' });
  });

  it('prevents reserving another policy sharing the same normalized mobile number across batches', async () => {
    await seed('approved', ['A'], 'b1');
    const seen = new Date().toISOString();
    await DB().batch([
      DB().prepare(`UPDATE policies SET portal_run_at = ?, synced_at = ? WHERE policy_no = 'A'`).bind(seen, seen),
      DB().prepare(`INSERT OR REPLACE INTO portal_dates (expiry, started_at) VALUES ('2026-12-28', ?)`).bind(seen),
      // Policy B shares the same mobile number as Policy A, with +91 formatting
      DB().prepare(`INSERT INTO policies (policy_no, mobile, name, to_date, synced_at, portal_run_at)
          VALUES ('B', ?, 'CUSTOMER 1', '2026-12-28', ?, ?)`).bind(`+91${fakeMobile(1)}`, seen, seen),
      DB().prepare(`INSERT OR REPLACE INTO contacts (mobile, display_name, call_consent, updated_at) VALUES (?, 'CUSTOMER 1', 'yes', ?)`).bind(fakeMobile(1), seen),
    ]);
    const r = await post('/api/batches', { policy_nos: ['B'], skip_dad: true });
    expect(r.status).toBe(400);
    expect(await r.json()).toMatchObject({ error: 'nobody to call', rejected: [{ policy_no: 'B', reason: 'in_active_batch' }] });
  });

  it('serializes concurrent batch creation using _batch_create_lock', async () => {
    const seen = new Date().toISOString();
    await DB().batch([
      DB().prepare(`INSERT OR REPLACE INTO portal_dates (expiry, started_at) VALUES ('2026-12-28', ?)`).bind(seen),
      DB().prepare(`INSERT INTO policies (policy_no, mobile, name, to_date, synced_at, portal_run_at)
          VALUES ('B', ?, 'CUSTOMER 2', '2026-12-28', ?, ?)`).bind(fakeMobile(2), seen, seen),
      DB().prepare(`INSERT OR REPLACE INTO contacts (mobile, display_name, call_consent, updated_at) VALUES (?, 'CUSTOMER 2', 'yes', ?)`).bind(fakeMobile(2), seen),
      DB().prepare(`INSERT OR REPLACE INTO settings (key, value) VALUES ('_batch_create_lock', ?)`)
        .bind(JSON.stringify({ token: 'other', until: Date.now() + 10_000 })),
    ]);
    const r = await post('/api/batches', { policy_nos: ['B'], skip_dad: true });
    expect(r.status).toBe(409);
  });
});

it('shows a provider refusal as paused and still queued, not a completed customer attempt', async () => {
  await seed('approved', ['A']);
  const now = new Date().toISOString();
  await DB().batch([
    DB().prepare("INSERT INTO settings (key,value) VALUES ('_sarvam_exhausted_at', ?)").bind(JSON.stringify(now)),
    DB().prepare("INSERT INTO calls (id,batch_id,kind,mobile,dialled_number,policy_nos,placed_at,result_at,connected,disposition,extracted) VALUES ('rejected','b1','customer',?,?,'[\"A\"]',?,?,0,'result_unknown',?)")
      .bind(fakeMobile(1), fakeMobile(1), now, now, JSON.stringify({ placementRejected:true })),
  ]);
  const r = await (await call('/api/batches/b1')).json<{batch:{progress:unknown;eta_reason:string},policies:{last_outcome:unknown;batch_status:string;call_hold:string}[]}>();
  expect(r.batch.progress).toMatchObject({ pending: 1, completed: 0 });
  expect(r.batch.eta_reason).toContain('Sarvam credit balance');
  expect(r.policies[0]).toMatchObject({last_outcome: null, batch_status:'pending', call_hold:'Sarvam credit balance too low'});
  const ov = await (await call('/api/overview')).json<{recent_calls:{id:string;placement_rejected:boolean;cost_paise:number}[]}>();
  expect(ov.recent_calls.find(c => c.id === 'rejected')).toMatchObject({placement_rejected:true,cost_paise:0});
});

describe('verified non-dial recovery', () => {
  async function uncertain(active = false, count = 2) {
    await seed(active ? 'approved' : 'done',['A']);
    const now = new Date();
    const at = new Date(now.getTime()-60*60e3).toISOString();
    const due = new Date(now.getTime()+86400e3).toISOString().slice(0,10);
    await DB().batch([
      DB().prepare("UPDATE policies SET to_date=?, cycle_attempts=?, last_slot='morning', synced_at=?, portal_run_at=? WHERE policy_no='A'").bind(due,count,now.toISOString(),now.toISOString()),
      DB().prepare(`INSERT INTO calls (id,batch_id,kind,mobile,policy_nos,dialled_number,placed_at,disposition,slot,try_no,needs_review)
        VALUES ('unknown','b1','customer',?,'["A"]',?,?,'result_unknown','morning',?,1)`).bind(fakeMobile(1),fakeMobile(1),at,count),
      DB().prepare("INSERT INTO todos (id,kind,mobile,detail,call_id,created_at) VALUES ('review','review_result',?,'Check call','unknown',?)").bind(fakeMobile(1),at),
    ]);
  }
  it('requires explicit confirmation, restores an attributable legacy attempt once, and does not dial', async () => {
    await uncertain();
    expect((await post('/api/calls/unknown/confirm-not-dialled',{})).status).toBe(400);
    const r = await post('/api/calls/unknown/confirm-not-dialled',{confirmed:true});
    expect(r.status).toBe(200);
    expect(await r.json()).toMatchObject({ok:true,restored_policies:1});
    expect(await DB().prepare("SELECT cycle_attempts FROM policies WHERE policy_no='A'").first('cycle_attempts')).toBe(1);
    expect(await DB().prepare("SELECT connected FROM calls WHERE id='unknown'").first('connected')).toBe(0);
    expect((await post('/api/calls/unknown/confirm-not-dialled',{confirmed:true})).status).toBe(409);
    expect(await DB().prepare('SELECT COUNT(*) AS n FROM calls').first('n')).toBe(1);
  });
  it('requires removing a contact from an approved batch before verifying a non-dial', async () => {
    await uncertain(true);
    expect((await post('/api/calls/unknown/confirm-not-dialled',{confirmed:true})).status).toBe(409);
    expect((await post('/api/batches/b1/remove',{policy_no:'A'})).status).toBe(200);
    expect((await post('/api/calls/unknown/confirm-not-dialled',{confirmed:true})).status).toBe(200);
  });
  it('rejects connected-call verification and never refunds over a later attempt', async () => {
    await uncertain();
    await DB().prepare("UPDATE calls SET connected=1,duration_sec=20 WHERE id='unknown'").run();
    expect((await post('/api/calls/unknown/confirm-not-dialled',{confirmed:true})).status).toBe(409);
    await DB().prepare("UPDATE calls SET connected=NULL,duration_sec=NULL WHERE id='unknown'").run();
    await DB().prepare(`INSERT INTO calls (id,kind,mobile,dialled_number,placed_at,policy_nos) VALUES ('new','customer',?,?,?,'["A"]')`)
      .bind(fakeMobile(1),fakeMobile(1),new Date().toISOString()).run();
    expect(await (await post('/api/calls/unknown/confirm-not-dialled',{confirmed:true})).json()).toMatchObject({restored_policies:0});
    expect(await DB().prepare("SELECT cycle_attempts FROM policies WHERE policy_no='A'").first('cycle_attempts')).toBe(2);
  });
  it('does not reset a legacy 3/3 counter which may be a deliberate cancellation', async () => {
    await uncertain(false,3);
    expect(await (await post('/api/calls/unknown/confirm-not-dialled',{confirmed:true})).json()).toMatchObject({restored_policies:0});
    expect(await DB().prepare("SELECT cycle_attempts FROM policies WHERE policy_no='A'").first('cycle_attempts')).toBe(3);
  });
});

it('shows a newly planned policy with previous tries as queued, not awaiting a result', async () => {
  await call('/api/settings', {method:'PUT', body:JSON.stringify({callTestMode:false})});
  await seed('approved',['A']);
  const now = new Date();
  const due = new Date(now.getTime()+86400e3).toISOString().slice(0,10);
  await DB().batch([
    DB().prepare("UPDATE policies SET to_date=?,cycle_attempts=2,portal_run_at=?,synced_at=?").bind(due,now.toISOString(),now.toISOString()),
    DB().prepare("INSERT INTO contacts (mobile,display_name,call_consent,updated_at) VALUES (?,'Customer','yes',?)").bind(fakeMobile(1),now.toISOString()),
  ]);
  const r = await (await call('/api/batches/b1')).json<{batch:{progress:unknown},policies:unknown[]}>();
  expect(r.batch.progress).toMatchObject({total:1,pending:1,calling:0});
  expect(r.policies[0]).toMatchObject({batch_status:'pending',cycle_attempts:2,last_outcome:null,call_placed_at:null});
});
