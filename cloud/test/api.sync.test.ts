import { beforeEach, describe, expect, it } from 'vitest';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const pol = (o: Record<string, unknown> = {}) => ({
  policy_no: 'P/1', mobile: '9876543210', name: 'RAMESH KUMAR', product: 'Family Health Optima',
  premium: '25000', sum_insured: '500000', to_date: '2026-12-29', renewed: false, ...o,
});
const sync = (policies: unknown[], synced_at = '2026-12-19T03:00:00.000Z') =>
  call('/api/sync', { method: 'POST', body: JSON.stringify({ synced_at, policies }) });

beforeEach(reset);

describe('POST /api/sync', () => {
  it('needs the operator token', async () => {
    const r = await call('/api/sync', { method: 'POST', body: '{}' }, false);
    expect(r.status).toBe(401);
  });

  it('upserts: the same policy twice keeps one row', async () => {
    await sync([pol()]);
    const r = await sync([pol({ premium: '26000' })]);
    expect(await r.json()).toEqual({ upserted: 1, renewed_now: 0 });
    const rows = await DB().prepare('SELECT premium FROM policies').all<{ premium: string }>();
    expect(rows.results).toEqual([{ premium: '26000' }]);
  });

  it('a new to_date starts a new cycle', async () => {
    await sync([pol()]);
    await DB().prepare("UPDATE policies SET cycle_attempts = 2, next_try_at = 'x'").run();
    await sync([pol()]);
    expect(await DB().prepare('SELECT cycle_attempts FROM policies').first('cycle_attempts')).toBe(2);
    await sync([pol({ to_date: '2027-12-29' })]);
    const p = await DB().prepare('SELECT cycle_attempts, next_try_at FROM policies').first();
    expect(p).toEqual({ cycle_attempts: 0, next_try_at: null });
  });

  it('renewed: open promise kept, retries cleared, counted once', async () => {
    await sync([pol()]);
    await DB().batch([
      DB().prepare("UPDATE policies SET next_try_at = '2026-12-20T05:00:00.000Z'"),
      DB().prepare("INSERT INTO promises (id, policy_no, promised_date, source, created_at) VALUES ('pr1','P/1','2026-12-22','call','2026-12-19T05:00:00Z')"),
    ]);
    const r = await sync([pol({ renewed: true })], '2026-12-20T03:00:00.000Z');
    expect(await r.json()).toEqual({ upserted: 1, renewed_now: 1 });
    expect(await DB().prepare('SELECT state FROM promises').first('state')).toBe('kept');
    const p = await DB().prepare('SELECT renewed, next_try_at, renewed_seen_at FROM policies').first();
    expect(p).toEqual({ renewed: 1, next_try_at: null, renewed_seen_at: '2026-12-20T03:00:00.000Z' });
    expect(await (await sync([pol({ renewed: true })])).json()).toEqual({ upserted: 1, renewed_now: 0 });
  });

  it('creates a title-case contact and never overwrites its settings', async () => {
    await sync([pol()]);
    expect(await DB().prepare('SELECT display_name FROM contacts').first('display_name')).toBe('Ramesh Kumar');
    await DB().prepare("UPDATE contacts SET preferred_language='te', language_source='manual', do_not_call=1, call_consent='yes'").run();
    await sync([pol({ name: 'R KUMAR' })]);
    const c = await DB().prepare('SELECT preferred_language, language_source, do_not_call, call_consent FROM contacts').first();
    expect(c).toEqual({ preferred_language: 'te', language_source: 'manual', do_not_call: 1, call_consent: 'yes' });
  });

  it('stores only the allowed fields, members as relations', async () => {
    await sync([pol({ members: ['self', 'Spouse'], dob: '1970-01-01', member_names: ['X'], cumulative_bonus: '50000' })]);
    const p = await DB().prepare('SELECT * FROM policies').first<Record<string, unknown>>();
    expect(p?.members).toBe('["SELF","SPOUSE"]');
    expect(p?.cumulative_bonus).toBe('50000');
    expect(Object.keys(p ?? {})).not.toContain('dob');
  });

  it('rejects a payload without a policies list', async () => {
    const r = await call('/api/sync', { method: 'POST', body: JSON.stringify({ synced_at: 'x' }) });
    expect(r.status).toBe(400);
  });
});

describe('GET /api/candidates', () => {
  it('lists due policies in order, with exclusions and their reasons', async () => {
    await testEnv.DB.prepare("INSERT INTO settings (key, value) VALUES ('consentRequired', 'false')").run();
    await sync([
      pol({ policy_no: 'P/3', mobile: fakeMobile(3), name: 'ZED', to_date: '2026-12-24' }),
      pol({ policy_no: 'P/2', mobile: fakeMobile(2), name: 'ANU', to_date: '2026-12-24' }),
      pol({ policy_no: 'P/1', mobile: fakeMobile(1), name: 'BOB', to_date: '2026-12-21' }),
      pol({ policy_no: 'P/4', mobile: fakeMobile(4), name: 'DONE', to_date: '2026-12-22', renewed: true }),
      pol({ policy_no: 'P/5', mobile: fakeMobile(5), name: 'LATER', to_date: '2027-03-01' }),
    ]);
    const r = await call('/api/candidates?today=2026-12-19');
    const b = await r.json<{ candidates: { policy_no: string }[]; excluded: { policy_no: string; reason: string }[] }>();
    expect(b.candidates.map((c) => c.policy_no)).toEqual(['P/1', 'P/2', 'P/3']);
    expect(b.excluded).toEqual([{ policy_no: 'P/4', name: 'Done', mobile: fakeMobile(4), reason: 'renewed' }]);
  });

  it('flags a customer who said paid but still shows unpaid 3 days later', async () => {
    await sync([pol({ to_date: '2026-12-25' })], '2026-12-19T03:00:00.000Z');
    await testEnv.DB.batch([
      testEnv.DB.prepare("UPDATE contacts SET call_consent = 'yes'"),
      testEnv.DB.prepare("INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, disposition) VALUES ('c1','customer','9876543210','[\"P/1\"]','x','2026-12-15T05:00:00Z','2026-12-15T05:02:00Z','already_paid')"),
    ]);
    const b = await (await call('/api/candidates?today=2026-12-19')).json<{ candidates: Record<string, unknown>[] }>();
    expect(b.candidates[0]).toMatchObject({ policy_no: 'P/1', claimed_paid_but_pending: true,
      last_outcome: { disposition: 'already_paid' } });
  });
});

describe('settings and contacts', () => {
  it('PUT /api/settings saves a partial update and ignores unknown or mistyped keys', async () => {
    const r = await call('/api/settings', { method: 'PUT', body: JSON.stringify({ noSundayCalls: true, budgetInr: 'lots', bogus: 1 }) });
    const s = await r.json<Record<string, unknown>>();
    expect(s.noSundayCalls).toBe(true);
    expect(s.budgetInr).toBe(3000);
    expect(s).not.toHaveProperty('bogus');
  });

  it('PATCH /api/contacts: manual language, consent, DNC on and off', async () => {
    await sync([pol()]);
    const patch = (b: unknown) => call('/api/contacts/9876543210', { method: 'PATCH', body: JSON.stringify(b) });
    await patch({ preferred_language: 'hi', call_consent: 'yes', do_not_call: true });
    let c = await DB().prepare('SELECT * FROM contacts').first<Record<string, unknown>>();
    expect(c).toMatchObject({ preferred_language: 'hi', language_source: 'manual', call_consent: 'yes', do_not_call: 1, dnc_reason: 'operator' });
    await patch({ do_not_call: false });
    c = await DB().prepare('SELECT * FROM contacts').first<Record<string, unknown>>();
    expect(c).toMatchObject({ do_not_call: 0, dnc_reason: '', dnc_at: null });
    expect((await patch({ preferred_language: 'fr' })).status).toBe(400);
    expect((await call(`/api/contacts/${fakeMobile(9)}`, { method: 'PATCH', body: '{}' })).status).toBe(404);
  });
});
