import { beforeEach, describe, expect, it } from 'vitest';
import { syncPolicies } from '../src/api';
import { call, fakeMobile, reset, testEnv } from './helpers';

const DB = () => testEnv.DB;
const pol = (o: Record<string, unknown> = {}) => ({
  portal_run_at: '2026-12-19T03:00:00Z', checked_at: '2026-12-19T03:00:00Z', policy_no: 'P/1', mobile: '9876543210', name: 'RAMESH KUMAR', product: 'Family Health Optima',
  premium: '25000', sum_insured: '500000', to_date: '2026-12-29', renewed: false, ...o,
});
const sync = (policies: unknown[], synced_at = '2026-12-19T03:00:00.000Z') =>
  call('/api/sync', { method: 'POST', body: JSON.stringify({ synced_at, portal_run_at: synced_at, policies }) });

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

  it('future and missing sightings cannot borrow the push time (C1)', async () => {
    await sync([pol({ portal_run_at: '2026-12-10T03:00:00Z', checked_at: '2026-12-10T04:00:00Z' }), pol({ policy_no: 'P/2', checked_at: '2027-01-01T00:00:00Z' }),
      pol({ policy_no: 'P/3', checked_at: null })], '2026-12-19T03:00:00.000Z');
    const rows = await DB().prepare('SELECT policy_no, synced_at FROM policies ORDER BY policy_no').all();
    expect(rows.results).toEqual([
      { policy_no: 'P/1', synced_at: '2026-12-10T04:00:00.000Z' },
      { policy_no: 'P/2', synced_at: '1970-01-01T00:00:00.000Z' },
      { policy_no: 'P/3', synced_at: '1970-01-01T00:00:00.000Z' },
    ]);
  });

  it('a push of old portal data is refused as a batch (stale_data), however recently it was pushed (C1)', async () => {
    const old = new Date(Date.now() - 5 * 86400e3).toISOString();
    const due = new Date(Date.now() + 5 * 86400e3).toISOString().slice(0, 10);
    await sync([pol({ to_date: due, checked_at: old, portal_run_at: old })], old);
    await DB().prepare("UPDATE contacts SET call_consent = 'yes'").run();
    const r = await call('/api/batches', { method: 'POST', body: JSON.stringify({ policy_nos: ['P/1'] }) });
    expect(r.status).toBe(409);
    expect((await r.json<{ error: string }>()).error).toBe('stale_data');
  });

  it('rejects a payload without a policies list', async () => {
    const r = await call('/api/sync', { method: 'POST', body: JSON.stringify({ synced_at: 'x' }) });
    expect(r.status).toBe(400);
  });
});

describe('GET /api/candidates', () => {
  it('left out lists only policies still to come, each with its due date, so marking one never makes it vanish', async () => {
    await sync([
      pol({ policy_no: 'P/OLD', mobile: fakeMobile(1), name: 'EXPIRED', to_date: '2026-12-15' }),
      pol({ policy_no: 'P/NEW', mobile: fakeMobile(2), name: 'SOON', to_date: '2026-12-23', premium: '18000' }),
    ]);
    const b = await (await call('/api/candidates?today=2026-12-19'))
      .json<{ excluded: { policy_no: string; reason: string; to_date: string; premium: string }[] }>();
    expect(b.excluded).toEqual([expect.objectContaining({ policy_no: 'P/NEW', reason: 'no_consent', to_date: '2026-12-23', premium: '18000' })]);
  });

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
    expect(b.excluded).toEqual([expect.objectContaining({ policy_no: 'P/4', name: 'Done', mobile: fakeMobile(4), reason: 'renewed', group: 'not_now',
      to_date: '2026-12-22', premium: '25000' })]);
  });

  it('a number shared by different people is left out and flagged; one person with several policies is not (I6)', async () => {
    await testEnv.DB.prepare("INSERT INTO settings (key, value) VALUES ('consentRequired', 'false')").run();
    await sync([
      pol({ policy_no: 'P/1', mobile: fakeMobile(1), name: 'RAMESH K', to_date: '2026-12-21' }),
      pol({ policy_no: 'P/2', mobile: fakeMobile(1), name: 'LAKSHMI R', to_date: '2026-12-22' }),
      pol({ policy_no: 'P/3', mobile: fakeMobile(3), name: 'ANU SHREE', to_date: '2026-12-21' }),
      pol({ policy_no: 'P/4', mobile: fakeMobile(3), name: 'ANU', to_date: '2026-12-23' }),
    ]);
    const b = await (await call('/api/candidates?today=2026-12-19'))
      .json<{ candidates: { policy_no: string }[]; excluded: { policy_no: string; reason: string }[] }>();
    expect(b.candidates.map((c) => c.policy_no)).toEqual(['P/3', 'P/4']);
    expect(b.excluded.map((e) => `${e.policy_no}:${e.reason}`)).toEqual(['P/1:shared_mobile', 'P/2:shared_mobile']);
  });

  it('flags a customer who said paid but still shows unpaid 3 days later', async () => {
    await sync([pol({ to_date: '2026-12-25' })], '2026-12-19T03:00:00.000Z');
    await testEnv.DB.batch([
      testEnv.DB.prepare("UPDATE contacts SET call_consent = 'yes'"),
      testEnv.DB.prepare("INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, disposition) VALUES ('c1','customer','9876543210','[\"P/1\"]','9876543210','2026-12-15T05:00:00Z','2026-12-15T05:02:00Z','already_paid')"),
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

describe('POST /api/sync speed', () => {
  /** Counts every trip to the database (a batch is one trip). */
  function countingDb(db: D1Database) {
    const real = new Map<unknown, D1PreparedStatement>();
    const trips = { n: 0 };
    const wrap = (st: D1PreparedStatement): D1PreparedStatement => {
      const p = new Proxy(st, {
        get(t, k) {
          const v = (t as unknown as Record<string | symbol, unknown>)[k];
          if (typeof v !== 'function') return v;
          if (k === 'bind') return (...a: unknown[]) => wrap((v as (...x: unknown[]) => D1PreparedStatement).apply(t, a));
          if (['first', 'all', 'run', 'raw'].includes(String(k))) trips.n += 1;
          return (v as (...x: unknown[]) => unknown).bind(t);
        },
      });
      real.set(p, st);
      return p;
    };
    const proxy = new Proxy(db, {
      get(t, k) {
        if (k === 'prepare') return (q: string) => wrap(t.prepare(q));
        if (k === 'batch') return (stmts: D1PreparedStatement[]) => { trips.n += 1; return t.batch(stmts.map((x) => real.get(x) ?? x)); };
        const v = (t as unknown as Record<string | symbol, unknown>)[k];
        return typeof v === 'function' ? (v as (...x: unknown[]) => unknown).bind(t) : v;
      },
    });
    return { db: proxy as D1Database, trips };
  }

  it('saves many policies in a handful of database trips, not two per policy', async () => {
    const { db, trips } = countingDb(testEnv.DB);
    const policies = Array.from({ length: 60 }, (_, i) => pol({ policy_no: `P/${i}`, mobile: fakeMobile(i), renewed: i % 10 === 0 }));
    const req = new Request('https://voice.test/api/sync', { method: 'POST',
      body: JSON.stringify({ synced_at: '2026-12-19T03:00:00.000Z', policies }) });
    const r = await syncPolicies(req, { ...testEnv, DB: db });
    expect(await r.json()).toEqual({ upserted: 60, renewed_now: 6 });
    expect(trips.n).toBeLessThanOrEqual(4);
    const n = await DB().prepare('SELECT COUNT(*) AS n FROM policies').first<{ n: number }>();
    expect(n?.n).toBe(60);
  });

  it('a policy listed twice in one push behaves as two pushes in a row', async () => {
    const r = await sync([pol({ renewed: true }), pol({ renewed: true, premium: '26000' })]);
    expect(await r.json()).toEqual({ upserted: 2, renewed_now: 1 });
    const rows = await DB().prepare('SELECT premium FROM policies').all<{ premium: string }>();
    expect(rows.results).toEqual([{ premium: '26000' }]);
  });
});
