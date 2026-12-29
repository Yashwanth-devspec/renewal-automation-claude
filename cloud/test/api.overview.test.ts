import { beforeEach, describe, expect, it } from 'vitest';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
beforeEach(reset);

async function seed() {
  const p = (no: string, n: number, name: string) => DB().prepare(`INSERT INTO policies (policy_no, mobile, name, premium, to_date, synced_at)
      VALUES (?, ?, ?, '12500', '2026-12-28', '2026-12-19T03:00:00.000Z')`).bind(no, fakeMobile(n), name);
  const pr = (id: string, no: string, date: string | null, src = 'call', call: string | null = null) =>
    DB().prepare(`INSERT INTO promises (id, policy_no, promised_date, source, source_call_id, created_at) VALUES (?, ?, ?, ?, ?, 'x')`)
      .bind(id, no, date, src, call);
  await DB().batch([
    p('P/1', 1, 'A ONE'), p('P/2', 2, 'B TWO'), p('P/3', 3, 'C THREE'), p('P/4', 4, 'D FOUR'), p('P/5', 5, 'E FIVE'),
    DB().prepare(`INSERT INTO contacts (mobile, display_name, updated_at) VALUES (?, 'Anu One', 'x')`).bind(fakeMobile(1)),
    DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, duration_sec, disposition, summary)
      VALUES ('c1', 'customer', ?, '["P/1"]', 'x', '2026-12-18T05:00:00.000Z', 61, 'will_pay', 'Will pay Monday.')`).bind(fakeMobile(1)),
    pr('u', 'P/1', '2026-12-24', 'call', 'c1'), pr('n', 'P/2', null), pr('t', 'P/3', '2026-12-19', 'dad'),
    pr('o', 'P/4', '2026-12-17'), pr('k', 'P/5', '2026-12-18'),
    DB().prepare("UPDATE promises SET state = 'kept' WHERE id = 'k'"),
    DB().prepare(`INSERT INTO todos (id, kind, mobile, detail, created_at) VALUES ('t1', 'call_back_dad', ?, 'Anu One called back', '2026-12-19T06:00:00Z'),
      ('t2', 'send_notice', ?, 'Send the renewal notice to Anu One', '2026-12-19T06:00:00Z')`).bind(fakeMobile(1), fakeMobile(1)),
  ]);
}

describe('GET /api/overview', () => {
  it('payments due: overdue, today, upcoming, then undated', async () => {
    await seed();
    const o = await (await call('/api/overview?today=2026-12-19')).json<Record<string, any>>();
    expect(o.contact_workflow_version).toBe(1);
    expect(o.payments_due.map((p: { policy_no: string }) => p.policy_no)).toEqual(['P/4', 'P/3', 'P/1', 'P/2']);
    expect(o.payments_due[2]).toMatchObject({ name: 'Anu One', premium: '12500', promised_date: '2026-12-24', source: 'call',
      said: 'Will pay Monday.', after_expiry: 0 });
    expect(o.call_back).toMatchObject([{ mobile: fakeMobile(1), name: 'Anu One', detail: 'Anu One called back', created_at: '2026-12-19T06:00:00Z', id: 't1', priority: 'normal' }]);
    expect(o.todos.map((t: { id: string }) => t.id)).toEqual(['t2']);
    expect(o.recent_calls[0]).toMatchObject({ id: 'c1', disposition: 'will_pay', name: 'Anu One' });
    expect(o.recent_calls[0]).not.toHaveProperty('transcript');
    expect(o.last_sync_at).toBe('2026-12-19T03:00:00.000Z');
  });

  it('month spend uses the dispatcher formula', async () => {
    await seed();
    const o = await (await call('/api/overview?today=2026-12-19')).json<{ month_spend_inr: number }>();
    expect(o.month_spend_inr).toBe(7.6); // 61 s → 2×350 + 3×20 = 760 paise (₹7.60)
  });

  it('flags delayed final-result webhooks (>=10 min) and separates insurer_claims from verified renewals', async () => {
    await seed();
    await DB().batch([
      DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at)
        VALUES ('c-delayed', 'customer', ?, '["P/2"]', ?, '2026-12-19T06:00:00.000Z')`).bind(fakeMobile(2), fakeMobile(2)),
      DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, connected, disposition, extracted, summary)
        VALUES ('c-ins', 'customer', ?, '["P/3"]', ?, '2026-12-19T06:10:00.000Z', '2026-12-19T06:11:00.000Z', 1, 'already_paid',
                '{"paymentContext":"insurer_payment_reported"}', 'Paid Star Health directly')`).bind(fakeMobile(3), fakeMobile(3)),
    ]);
    const o = await (await call('/api/overview?today=2026-12-19')).json<Record<string, any>>();
    expect(o.delayed_result_sec).toBe(600);
    const delayed = o.recent_calls.find((c: { id: string }) => c.id === 'c-delayed');
    expect(delayed.result_delayed).toBe(true);
    expect(o.insurer_claims.map((c: { policy_no: string }) => c.policy_no)).toEqual(['P/3']);
  });
});

describe('GET /api/calls/:id', () => {
  it('returns one call with its transcript', async () => {
    await seed();
    await DB().prepare("UPDATE calls SET transcript = 'agent: hello', extracted = '{\"promisedDateText\":\"Monday\"}'").run();
    const c = await (await call('/api/calls/c1')).json<Record<string, unknown>>();
    expect(c).toMatchObject({ id: 'c1', transcript: 'agent: hello', extracted: { promisedDateText: 'Monday' } });
    expect((await call('/api/calls/nope')).status).toBe(404);
  });
});

describe('todos, upcoming retries, cancel retry', () => {
  it('marks a todo done', async () => {
    await seed();
    expect((await call('/api/todos/t1/done', { method: 'POST' })).status).toBe(200);
    expect(await DB().prepare("SELECT done_at FROM todos WHERE id = 't1'").first('done_at')).toBeTruthy();
    expect((await call('/api/todos/nope/done', { method: 'POST' })).status).toBe(404);
  });

  it('lists upcoming retries and cancels one for the rest of the cycle', async () => {
    await seed();
    await DB().prepare("UPDATE policies SET next_try_at = '2026-12-20T11:00:00.000Z', cycle_attempts = 1 WHERE policy_no = 'P/1'").run();
    const u = await (await call('/api/upcoming')).json<{ upcoming: unknown[] }>();
    expect(u.upcoming).toEqual([expect.objectContaining({ policy_no: 'P/1', name: 'Anu One', try_no: 2, next_try_at: '2026-12-20T11:00:00.000Z', slot: 'evening' })]);
    expect((await call('/api/policies/P%2F1/cancel-retry', { method: 'POST' })).status).toBe(200);
    expect(await DB().prepare("SELECT next_try_at, cycle_attempts, calls_stopped_at IS NOT NULL AS stopped FROM policies WHERE policy_no = 'P/1'").first())
      .toEqual({ next_try_at: null, cycle_attempts: 1, stopped: 1 });
  });
});
