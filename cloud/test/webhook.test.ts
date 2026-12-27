import { loadPolicyFacts, policiesByNo } from '../src/db';
import { beforeEach, describe, expect, it } from 'vitest';
import okPayload from './fixtures/sarvam-webhook.json';
import noAnswer from './fixtures/sarvam-webhook-noanswer.json';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const hook = (payload: unknown, key = 'test-webhook-secret') =>
  call(`/sarvam/webhook?key=${key}`, { method: 'POST', body: typeof payload === 'string' ? payload : JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' } }, false);
const all = (sql: string) => DB().prepare(sql).all<Record<string, unknown>>().then((r) => r.results);

async function seed(kind = 'customer', attempt = 'att_test_0001', placedAt = '2026-12-19T05:00:00.000Z', dialled = fakeMobile(1)) {
  await DB().batch([
    DB().prepare(`INSERT OR IGNORE INTO batches (id, created_at, state, dad_approval, policy_nos, data_synced_at)
      VALUES ('b1', '2026-12-19T03:00:00.000Z', 'calling', 'approved', '["P/1"]', 'x')`),
    DB().prepare(`INSERT OR IGNORE INTO contacts (mobile, display_name, preferred_language, call_consent, updated_at)
      VALUES (?, 'Ramesh K', 'kn', 'yes', 'x')`).bind(fakeMobile(1)),
    DB().prepare(`INSERT OR IGNORE INTO policies (policy_no, mobile, name, to_date, cycle_attempts, synced_at, batch_id)
      VALUES ('P/1', ?, 'RAMESH K', '2026-12-25', 1, 'x', 'b1')`).bind(fakeMobile(1)),
    DB().prepare(`INSERT INTO calls (id, batch_id, kind, mobile, policy_nos, sarvam_attempt_id, dialled_number, placed_at, slot, try_no)
      VALUES (?, 'b1', ?, ?, ?, ?, ?, ?, 'morning', 1)`)
      .bind(`call-${attempt}`, kind, fakeMobile(1), kind === 'customer' ? '["P/1"]' : '[]', attempt, dialled, placedAt),
  ]);
}

beforeEach(reset);

describe('POST /sarvam/webhook', () => {
  it('rejects a wrong key', async () => {
    expect((await hook(okPayload, 'nope')).status).toBe(401);
  });

  it('stores the result on the matching call and applies its effects', async () => {
    await seed();
    const r = await hook(okPayload);
    expect(r.status).toBe(200);
    expect(await r.json()).toEqual({ ok: true });
    const [c] = await all('SELECT * FROM calls');
    expect(c).toMatchObject({ disposition: 'will_pay', language: 'kn', connected: 1, duration_sec: 65, needs_review: 0,
      summary: 'Will pay on Monday; asked whether his wife is covered.' });
    expect(c.result_at).toBeTruthy();
    expect(c.transcript).toContain('I will pay on Monday.');
    expect(JSON.parse(c.extracted as string)).toMatchObject({ promisedDateText: 'Monday', whatsappRequested: true });
    expect(await all('SELECT policy_no, promised_date, source, source_call_id, state FROM promises'))
      .toEqual([{ policy_no: 'P/1', promised_date: '2026-12-21', source: 'call', source_call_id: 'call-att_test_0001', state: 'open' }]);
    const todos = await all('SELECT kind, mobile, call_id, detail FROM todos ORDER BY kind');
    expect(todos.map((t) => t.kind)).toEqual(['call_back_dad', 'send_notice']);
    expect(todos[0]).toMatchObject({ mobile: fakeMobile(1), call_id: 'call-att_test_0001' });
    expect(todos[0].detail).toContain('Does it cover my wife?');
    expect((await all('SELECT answered_morning FROM contacts'))[0].answered_morning).toBe(1);
  });

  it('a test call (rang the test number) keeps its result but changes nothing about the customer', async () => {
    await seed('customer', 'att_test_0001', '2026-12-19T05:00:00.000Z', '9876543210');
    expect((await hook(okPayload)).status).toBe(200);
    expect((await all('SELECT disposition FROM calls'))[0].disposition).toBe('will_pay');
    expect(await all('SELECT id FROM promises')).toEqual([]);
    expect(await all('SELECT id FROM todos')).toEqual([]);
    expect((await all('SELECT answered_morning, preferred_language FROM contacts'))[0]).toEqual({ answered_morning: 0, preferred_language: 'kn' });
  });

  it('a test no-answer books no retry', async () => {
    await seed('customer', 'att_test_0002', '2026-12-19T05:00:00.000Z', '9876543210');
    await hook(noAnswer);
    expect((await all('SELECT next_try_at FROM policies'))[0].next_try_at).toBeNull();
  });

  it('the same payload twice changes nothing more', async () => {
    await seed();
    await hook(okPayload);
    expect((await hook(okPayload)).status).toBe(200);
    expect(await all('SELECT id FROM promises')).toHaveLength(1);
    expect(await all('SELECT id FROM todos')).toHaveLength(2);
    expect((await all('SELECT answered_morning FROM contacts'))[0].answered_morning).toBe(1);
  });

  it('an unknown attempt is acknowledged and nothing is stored', async () => {
    const r = await hook({ ...okPayload, attempt_id: 'att_unknown' });
    expect(r.status).toBe(200);
    expect(await all('SELECT id FROM promises')).toEqual([]);
    expect(await all('SELECT id FROM todos')).toEqual([]);
  });

  it('a no-answer schedules the retry', async () => {
    await seed('customer', 'att_test_0002');
    await hook(noAnswer);
    expect((await all('SELECT disposition, connected FROM calls'))[0]).toEqual({ disposition: 'no_answer', connected: 0 });
    expect((await all('SELECT next_try_at FROM policies'))[0].next_try_at).toBe('2026-12-20T11:00:00.000Z');
  });

  it('a late result for a call already marked unknown is still stored, and its review todo closes', async () => {
    await seed();
    await DB().batch([
      DB().prepare("UPDATE calls SET disposition = 'result_unknown', needs_review = 1"),
      DB().prepare("INSERT INTO todos (id, kind, call_id, detail, created_at) VALUES ('t1', 'review_result', 'call-att_test_0001', 'x', 'x')"),
    ]);
    await hook(okPayload);
    expect((await all('SELECT disposition, needs_review FROM calls'))[0]).toEqual({ disposition: 'will_pay', needs_review: 0 });
    expect((await all("SELECT done_at FROM todos WHERE id = 't1'"))[0].done_at).toBeTruthy();
  });

  it('a Dad call records only whether he answered and for how long', async () => {
    await seed('dad_evening');
    await hook(okPayload);
    const [c] = await all('SELECT connected, duration_sec, disposition, result_at FROM calls');
    expect(c).toMatchObject({ connected: 1, duration_sec: 65, disposition: null });
    expect(c.result_at).toBeTruthy();
    expect(await all('SELECT id FROM promises')).toEqual([]);
    expect(await all('SELECT id FROM todos')).toEqual([]);
  });

  it('an inbound call from a customer cancels pending retries and tells Dad', async () => {
    await seed();
    await DB().prepare("UPDATE policies SET next_try_at = '2026-12-20T11:00:00.000Z'").run();
    const inbound = { attempt_id: 'att_in_1', direction: 'inbound', phone_number: `+91${fakeMobile(1)}`, connected: true };
    await hook(inbound);
    await hook(inbound);
    expect((await all('SELECT next_try_at FROM policies'))[0].next_try_at).toBeNull();
    const todos = await all('SELECT kind, detail FROM todos');
    expect(todos).toEqual([{ kind: 'call_back_dad', detail: 'Ramesh K called back' }]);
  });

  it('malformed JSON → 200 and a review todo', async () => {
    const r = await hook('{not json');
    expect(r.status).toBe(200);
    expect((await all('SELECT kind FROM todos'))[0].kind).toBe('review_result');
  });
});

describe('policy-specific outcomes and opt-outs', () => {
  it('keeps a payment claim separate from a promise, even on duplicate delivery', async () => {
    await seed();
    await DB().batch([
      DB().prepare("INSERT INTO policies (policy_no,mobile,name,to_date,synced_at,next_try_at) SELECT 'P/2', mobile,'Test',to_date,synced_at,'later' FROM policies"),
      DB().prepare("UPDATE calls SET policy_nos = ?").bind(JSON.stringify(['P/1','P/2'])),
    ]);
    const payload = { ...okPayload, final_agent_variables: {
      confident: true, disposition: 'will_pay', promised_date_text: 'Monday',
      policy_outcomes: JSON.stringify([
        {policy_number:'P/1', disposition:'will_pay', promised_date:'tomorrow'},
        {policy_number:'P/2', disposition:'already_paid'},
      ]),
    }};
    await hook(payload);
    await hook(payload);
    expect(await all('SELECT policy_no, promised_date FROM promises')).toEqual([
      {policy_no:'P/1', promised_date:'2026-12-20'},
    ]);
    const facts = await loadPolicyFacts(DB(), await policiesByNo(DB(), ['P/1','P/2']));
    expect(facts.find(f => f.policy.policy_no === 'P/1')?.ctx.claimsPaidAt).toBeNull();
    const paid = facts.find(f => f.policy.policy_no === 'P/2');
    expect(paid?.ctx.claimsPaidAt).toBeTruthy();
    expect(paid?.policy).toMatchObject({renewed:0, next_try_at:null});
  });

  it('blocks an explicit opt-out despite low confidence and renewal during the call', async () => {
    await seed();
    await DB().prepare("UPDATE policies SET renewed = 1, next_try_at = 'later'").run();
    await hook({...okPayload, final_agent_variables: {
      confident:false, disposition:'needs_human', dnc_requested:'true',
    }});
    expect((await all('SELECT do_not_call FROM contacts'))[0].do_not_call).toBe(1);
    expect((await all('SELECT next_try_at FROM policies'))[0].next_try_at).toBeNull();
    expect(await all('SELECT kind FROM todos')).toEqual([{kind:'review_result'}]);
  });

  it('does not reactivate retries when a late no_answer webhook arrives for a cancelled batch or removed policy', async () => {
    await seed();
    await DB().batch([
      DB().prepare(`INSERT INTO batches (id, created_at, state, dad_approval, policy_nos, decided_at, data_synced_at)
          VALUES ('b-cancel', '2026-12-19T03:00:00.000Z', 'cancelled', 'approved', '["P/1"]', '2026-12-19T04:00:00.000Z', 'x')`),
      DB().prepare("UPDATE policies SET batch_id = NULL, next_try_at = NULL WHERE policy_no = 'P/1'"),
      DB().prepare("UPDATE calls SET batch_id = 'b-cancel' WHERE id = 'call-att_test_0001'"),
    ]);
    await hook({ attempt_id: 'att_test_0001', call_status: 'no_answer', duration_seconds: 0 });
    expect((await all("SELECT next_try_at FROM policies WHERE policy_no = 'P/1'"))[0].next_try_at).toBeNull();
    expect((await all("SELECT disposition FROM calls WHERE id = 'call-att_test_0001'"))[0].disposition).toBe('no_answer');
  });

  it('tracks advisor_transfer_reported as payment verification (unrenewed, calls paused) and keeps legacy payloads compatible', async () => {
    await seed();
    await hook({
      attempt_id: 'att_test_0001',
      connected: true,
      duration_seconds: 45,
      final_agent_variables: {
        disposition: 'already_paid',
        payment_context: 'advisor_transfer_reported',
        confident: true,
        summary: 'Transferred to Shiva via PhonePe',
      },
    });
    expect((await all("SELECT renewed, next_try_at FROM policies WHERE policy_no = 'P/1'"))[0])
      .toEqual({ renewed: 0, next_try_at: null });
    expect((await all("SELECT kind, detail FROM todos WHERE done_at IS NULL"))[0]).toMatchObject({
      kind: 'call_back_dad',
    });
    const facts = await loadPolicyFacts(DB(), await policiesByNo(DB(), ['P/1']));
    expect(facts[0].ctx.advisorPending).toBe(true);
    expect(facts[0].ctx.claimsPaidAt).toBeNull();
  });
});
