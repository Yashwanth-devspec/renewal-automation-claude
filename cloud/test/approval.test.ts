import { beforeEach, describe, expect, it } from 'vitest';
import { addDays, istDate } from '../src/time';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const today = () => istDate(new Date());
const pol = (n: number, name: string, o: Record<string, unknown> = {}) => ({
  policy_no: `P/${n}`, mobile: fakeMobile(n), name, product: 'Family Health Optima', premium: '12500',
  sum_insured: '500000', to_date: addDays(today(), 5), renewed: false, ...o,
});
async function seed(policies = [pol(1, 'RAMESH K'), pol(2, 'LAKSHMI P')], syncedAt = new Date().toISOString()) {
  await call('/api/sync', { method: 'POST', body: JSON.stringify({ synced_at: syncedAt, portal_run_at: syncedAt, policies: policies.map(p => ({ ...p, checked_at: syncedAt, portal_run_at: syncedAt })) }) });
  await DB().prepare("UPDATE contacts SET call_consent = 'yes'").run();
}
const create = (policy_nos: string[], skip_dad = false) =>
  call('/api/batches', { method: 'POST', body: JSON.stringify({ policy_nos, skip_dad }) });
type Created = { id: string; state: string; approval_url: string | null; fyi_text: string | null;
  rejected: { policy_no: string; reason: string }[] };
const tokenOf = (b: Created) => (b.approval_url ?? '').split('/a/')[1];
const page = (token: string, form?: [string, string][]) => call(`/a/${token}`, form
  ? { method: 'POST', body: new URLSearchParams(form).toString(), headers: { 'Content-Type': 'application/x-www-form-urlencoded' } }
  : {}, false);
const batchRow = (id: string) => DB().prepare('SELECT * FROM batches WHERE id = ?').bind(id).first<Record<string, unknown>>();

beforeEach(reset);

describe('POST /api/batches', () => {
  it('creates a batch waiting for Dad, with a 24 h link, and reports rejected policies', async () => {
    await seed([pol(1, 'RAMESH K'), pol(2, 'LAKSHMI P'), pol(3, 'DONE', { renewed: true })]);
    const before = Date.now();
    const b = await (await create(['P/1', 'P/2', 'P/3', 'P/404'])).json<Created>();
    expect(b.state).toBe('awaiting_dad');
    expect(b.fyi_text).toBeNull();
    expect(b.rejected).toEqual([{ policy_no: 'P/3', reason: 'renewed' }, { policy_no: 'P/404', reason: 'unknown' }]);
    expect(b.approval_url).toMatch(/^https:\/\/voice\.test\/a\/[A-Za-z0-9_-]{43}$/);
    const row = await batchRow(b.id);
    expect(row).toMatchObject({ dad_approval: 'pending', token: tokenOf(b), policy_nos: '["P/1","P/2"]' });
    const ttl = Date.parse(row?.expires_at as string) - before;
    expect(ttl).toBeGreaterThan(24 * 3600e3 - 5000);
    expect(ttl).toBeLessThan(24 * 3600e3 + 5000);
    expect(await DB().prepare('SELECT batch_id FROM policies WHERE policy_no = ?').bind('P/1').first('batch_id')).toBe(b.id);
  });

  it('a policy whose retry is already booked in an approved batch stays there (I3)', async () => {
    await seed([pol(1, 'RAMESH K'), pol(2, 'LAKSHMI P')]);
    await DB().batch([
      DB().prepare(`INSERT INTO batches (id, created_at, state, dad_approval, policy_nos, dad_excluded, data_synced_at)
        VALUES ('old', ?, 'calling', 'approved', '["P/1"]', '{}', ?)`).bind(new Date().toISOString(), new Date().toISOString()),
      DB().prepare(`UPDATE policies SET batch_id = 'old', cycle_attempts = 1, next_try_at = ? WHERE policy_no = 'P/1'`)
        .bind(new Date(Date.now() + 86400e3).toISOString()),
    ]);
    const c = await (await call(`/api/candidates?today=${today()}`)).json<{ candidates: { policy_no: string }[];
      excluded: { policy_no: string; reason: string }[] }>();
    expect(c.candidates.map((x) => x.policy_no)).toEqual(['P/2']);
    expect(c.excluded).toContainEqual(expect.objectContaining({ policy_no: 'P/1', reason: 'retry_scheduled' }));
    const b = await (await create(['P/1', 'P/2'])).json<Created>();
    expect(b.rejected).toEqual([{ policy_no: 'P/1', reason: 'retry_scheduled' }]);
    expect(await DB().prepare("SELECT batch_id FROM policies WHERE policy_no = 'P/1'").first('batch_id')).toBe('old');
  });

  it('a past-due policy can be added by hand', async () => {
    await seed([pol(1, 'RAMESH K', { to_date: addDays(today(), -2) })]);
    const b = await (await create(['P/1'])).json<Created>();
    expect(b.rejected).toEqual([]);
  });

  it('skip Dad: approved at once, no link, an FYI listing the names', async () => {
    await seed();
    const b = await (await create(['P/1', 'P/2'], true)).json<Created>();
    expect(b).toMatchObject({ state: 'approved', approval_url: null,
      fyi_text: 'The assistant is now calling: Ramesh K, Lakshmi P' });
    expect(await batchRow(b.id)).toMatchObject({ dad_approval: 'skipped_by_operator', token: null });
  });

  it('a new batch replaces the one waiting for Dad', async () => {
    await seed();
    const old = await (await create(['P/1'])).json<Created>();
    const fresh = await (await create(['P/2'])).json<Created>();
    expect((await batchRow(old.id))?.state).toBe('cancelled');
    expect((await batchRow(fresh.id))?.state).toBe('awaiting_dad');
    const r = await page(tokenOf(old));
    expect(r.status).toBe(410);
    expect(await r.text()).toContain('replaced');
  });

  it('refuses when the data is more than 3 days old', async () => {
    await seed(undefined, new Date(Date.now() - 4 * 86400e3).toISOString());
    const r = await create(['P/1']);
    expect(r.status).toBe(409);
    expect(await r.json()).toMatchObject({ error: 'stale_data' });
  });

  it('refuses a batch with nobody callable', async () => {
    await seed([pol(1, 'DONE', { renewed: true })]);
    expect((await create(['P/1'])).status).toBe(400);
  });

  it('GET current and cancel', async () => {
    await seed();
    const b = await (await create(['P/1', 'P/2'])).json<Created>();
    const cur = await (await call('/api/batches/current')).json<{ batch: { id: string }; policies: { policy_no: string }[] }>();
    expect(cur.batch.id).toBe(b.id);
    expect(cur.policies.map((p) => p.policy_no)).toEqual(['P/1', 'P/2']);
    expect((await call(`/api/batches/${b.id}/cancel`, { method: 'POST' })).status).toBe(200);
    expect((await batchRow(b.id))?.state).toBe('cancelled');
    expect((await call(`/api/batches/${b.id}/cancel`, { method: 'POST' })).status).toBe(409);
  });
});

describe("Dad's page", () => {
  it('lists name, premium, due date and last outcome, never a phone number', async () => {
    await seed();
    await DB().prepare("INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, disposition) VALUES ('c1','customer',?,'[\"P/1\"]',?,?, 'busy')")
      .bind(fakeMobile(1), fakeMobile(1), new Date(Date.now() - 86400e3).toISOString()).run();
    const b = await (await create(['P/1', 'P/2'])).json<Created>();
    const r = await page(tokenOf(b));
    expect(r.status).toBe(200);
    const html = await r.text();
    expect(html).toContain('Ramesh K');
    expect(html).toContain('₹12,500');
    expect(html).toContain('Busy');
    expect(html).not.toContain(fakeMobile(1));
    expect(html).not.toContain(fakeMobile(2));
    expect(html).toContain('TEST MODE');
    expect(r.headers.get('Cache-Control')).toBe('no-store');
  });

  it('approving with exclusions and reasons', async () => {
    await seed([pol(1, 'RAMESH K'), pol(2, 'LAKSHMI P'), pol(3, 'ANU S'), pol(4, 'BOB T'), pol(5, 'CHAN D')]);
    const b = await (await create(['P/1', 'P/2', 'P/3', 'P/4', 'P/5'])).json<Created>();
    const r = await page(tokenOf(b), [['excluded', 'P/1'], ['excluded', 'P/2'], ['reason_P/2', 'later'],
      ['date_P/2', '2026-12-24'], ['excluded', 'P/3'], ['reason_P/3', 'paid'], ['excluded', 'P/4'], ['reason_P/4', 'dnc']]);
    expect(r.status).toBe(200);
    expect(await r.text()).toContain('1 call');
    const row = await batchRow(b.id);
    expect(row).toMatchObject({ state: 'approved', dad_approval: 'approved' });
    expect(JSON.parse(row?.dad_excluded as string)).toEqual({ 'P/1': '', 'P/2': 'later', 'P/3': 'paid', 'P/4': 'dnc' });
    expect(await DB().prepare('SELECT policy_no, promised_date, source, state FROM promises').all().then((x) => x.results))
      .toEqual([{ policy_no: 'P/2', promised_date: '2026-12-24', source: 'dad', state: 'open' }]);
    const c = (n: number) => DB().prepare('SELECT * FROM contacts WHERE mobile = ?').bind(fakeMobile(n)).first<Record<string, unknown>>();
    expect((await c(3))?.dad_says_paid_at).toBeTruthy();
    expect(await c(4)).toMatchObject({ do_not_call: 1, dnc_reason: 'dad' });
    expect(await c(1)).toMatchObject({ do_not_call: 0, dad_says_paid_at: null });
  });

  it('the page form: unticked rows are the excluded ones', async () => {
    await seed();
    const b = await (await create(['P/1', 'P/2'])).json<Created>();
    await page(tokenOf(b), [['shown', 'P/1'], ['shown', 'P/2'], ['call', 'P/2']]);
    expect(JSON.parse((await batchRow(b.id))?.dad_excluded as string)).toEqual({ 'P/1': '' });
  });

  it('excluding everyone closes the batch', async () => {
    await seed();
    const b = await (await create(['P/1', 'P/2'])).json<Created>();
    await page(tokenOf(b), [['excluded', 'P/1'], ['excluded', 'P/2']]);
    expect((await batchRow(b.id))?.state).toBe('done');
  });

  it('expired link: page says so, POST changes nothing', async () => {
    await seed();
    const b = await (await create(['P/1'])).json<Created>();
    await DB().prepare('UPDATE batches SET expires_at = ? WHERE id = ?').bind(new Date(Date.now() - 1000).toISOString(), b.id).run();
    expect(await (await page(tokenOf(b))).text()).toContain('expired');
    const r = await page(tokenOf(b), [['excluded', 'P/1'], ['reason_P/1', 'dnc']]);
    expect(r.status).toBe(410);
    expect(await batchRow(b.id)).toMatchObject({ state: 'awaiting_dad', dad_approval: 'pending', dad_excluded: '{}' });
    expect(await DB().prepare('SELECT do_not_call FROM contacts WHERE mobile = ?').bind(fakeMobile(1)).first('do_not_call')).toBe(0);
  });

  it('operator skipped while the page was open: 409 already approved', async () => {
    await seed();
    const b = await (await create(['P/1'])).json<Created>();
    await call(`/api/batches/${b.id}/skip-dad`, { method: 'POST' });
    const r = await page(tokenOf(b), [['excluded', 'P/1']]);
    expect(r.status).toBe(409);
    expect(await r.text()).toContain('already approved');
    expect((await batchRow(b.id))?.dad_excluded).toBe('{}');
  });

  it('first decision wins', async () => {
    await seed();
    const b = await (await create(['P/1', 'P/2'])).json<Created>();
    expect((await page(tokenOf(b), [['excluded', 'P/1']])).status).toBe(200);
    const r = await page(tokenOf(b), [['excluded', 'P/2']]);
    expect(r.status).toBe(409);
    expect(await r.text()).toContain('already decided');
    expect(JSON.parse((await batchRow(b.id))?.dad_excluded as string)).toEqual({ 'P/1': '' });
  });

  it('an unknown token is a plain 404', async () => {
    expect((await page('nope')).status).toBe(404);
  });
});

describe('contact-level repeat protection', () => {
  it('a call today on one policy blocks a new batch for all policies on that mobile', async () => {
    await seed([pol(1,'RAMESH K'),pol(2,'RAMESH K',{mobile:fakeMobile(1)}),pol(3,'LAKSHMI P')]);
    await DB().prepare(`INSERT INTO calls (id,kind,mobile,policy_nos,dialled_number,placed_at,result_at,disposition)
      VALUES ('ran','customer',?,'["P/1"]',?,?,?,'no_answer')`)
      .bind(fakeMobile(1),fakeMobile(1),new Date().toISOString(),new Date().toISOString()).run();
    const c = await (await call('/api/candidates')).json<{candidates:{policy_no:string}[],excluded:{policy_no:string,reason:string}[]}>();
    expect(c.candidates.map(p => p.policy_no)).toEqual(['P/3']);
    expect(c.excluded.filter(p => p.reason==='contact_today').map(p=>p.policy_no).sort()).toEqual(['P/1','P/2']);
    expect((await create(['P/1','P/2'])).status).toBe(400);
  });
});
