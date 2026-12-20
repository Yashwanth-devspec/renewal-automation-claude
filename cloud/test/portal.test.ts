import { beforeEach, describe, expect, it } from 'vitest';
import { call, fakeMobile, policyRow, reset, testEnv } from './helpers';
import { addDays, istDate } from '../src/time';
import { portalReason, portalTime } from '../src/portal';

const db = testEnv.DB;
const hoursAgo = (h: number) => new Date(Date.now() - h * 3600000).toISOString();
const term = (n: number, stamp: string) => ({
  policy_no: String(n), name: 'Test ' + n, mobile: fakeMobile(n), to_date: addDays(istDate(new Date()), 5),
  checked_at: stamp, portal_run_at: stamp,
});
async function push(run: string, policies: unknown[]) {
  const result = await call('/api/sync', { method: 'POST', body: JSON.stringify({ portal_run_at: run, policies }) });
  expect(result.status).toBe(200);
  await db.prepare("UPDATE contacts SET call_consent='yes'").run();
}
const batch = (nos: string[], skip = false) => call('/api/batches', {
  method: 'POST', body: JSON.stringify({ policy_nos: nos, skip_dad: skip }),
});
beforeEach(reset);

describe('portal evidence', () => {
  it('uses IST midnight, not elapsed hours', () => {
    const date = '2026-12-20';
    for (const [stamp, expected] of [
      ['2026-12-18T18:29:59.999Z', 'portal_old'],
      ['2026-12-18T18:30:00.000Z', null],
      ['2026-12-19T18:30:00.000Z', null],
      ['2026-12-20T18:30:00.000Z', 'portal_old'],
    ] as const) expect(portalReason(policyRow({ synced_at: stamp, portal_run_at: stamp }), stamp, date)).toBe(expected);
  });
  it('rejects unknown, invalid and future timestamps', () => {
    for (const stamp of [null, '', 'bad', '2026-02-30T12:00:00Z', '2027-01-01T00:00:00Z'])
      expect(portalTime(stamp, '2026-12-20T00:00:00.000Z')).toBeNull();
  });
  it('one fresh record cannot refresh others at planning or batch creation', async () => {
    const run = hoursAgo(1);
    await push(run, [term(1, run), term(2, hoursAgo(16*24)), term(3, hoursAgo(2)), { ...term(4, run), portal_run_at: undefined }]);
    const out = await (await call('/api/candidates')).json<{ candidates: {policy_no:string}[], excluded: unknown[] }>();
    expect(out.candidates.map(p => p.policy_no)).toEqual(['1']);
    expect(out.excluded).toContainEqual(expect.objectContaining({ policy_no: '2', reason: 'portal_old', portal_age_days: 16 }));
    expect(out.excluded).toContainEqual(expect.objectContaining({ policy_no: '3', reason: 'portal_missing' }));
    expect(out.excluded).toContainEqual(expect.objectContaining({ policy_no: '4', reason: 'portal_old' }));
    const result = await (await batch(['1','2','3'])).json<{ rejected: unknown[] }>();
    expect(result.rejected).toHaveLength(2);
    expect(await db.prepare('SELECT policy_nos FROM batches').first('policy_nos')).toBe('["1"]');
  });
  it('empty newer scrape supersedes an old laptop push on the same day', async () => {
    const old = hoursAgo(2);
    await push(old, [term(1, old)]);
    await push(hoursAgo(1), []);
    await push(old, [term(1, old)]);
    expect((await batch(['1'], true)).status).toBe(400);
    expect(await db.prepare('SELECT COUNT(*) n FROM batches').first('n')).toBe(0);
  });
  it.each(['dad', 'operator'])('checks the waiting list again at %s approval', async who => {
    const old = hoursAgo(2);
    await push(old, [term(1, old)]);
    const b = await (await batch(['1'])).json<{ id:string, approval_url:string }>();
    await push(hoursAgo(1), []);
    const review = await call(new URL(b.approval_url).pathname, {}, false);
    expect(await review.text()).toContain('Skipped: portal data old');
    if (who === 'dad') {
      await call(new URL(b.approval_url).pathname, { method:'POST', body:'call=1&shown=1',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' } }, false);
    } else await call('/api/batches/' + b.id + '/skip-dad', { method:'POST' });
    const out = await (await call('/api/batches/current')).json();
    expect(out).toMatchObject({ batch: { state:'stale' }, policies: [{ portal_skipped:true }] });
  });
});

it('keeps later expiries through a narrow empty scrape and a stale replay', async () => {
  const early = hoursAgo(2), later = hoursAgo(1);
  const today = istDate(new Date()), near = addDays(today,1), far = addDays(today,5);
  const wide = { portal_run_at: early, portal_dates: { [near]:early, [far]:early },
    policies: [{...term(1,early), to_date:near}, term(2,early)] };
  const narrow = { portal_run_at: later, portal_dates: { [near]:later }, policies: [] };
  for (const payload of [wide,narrow,wide]) {
    expect((await call('/api/sync',{method:'POST',body:JSON.stringify(payload)})).status).toBe(200);
  }
  await db.prepare("UPDATE contacts SET call_consent='yes'").run();
  const out = await (await call('/api/candidates')).json<{ candidates:{policy_no:string}[],excluded:unknown[] }>();
  expect(out.candidates.map(p=>p.policy_no)).toEqual(['2']);
  expect(out.excluded).toContainEqual(expect.objectContaining({policy_no:'1',reason:'portal_missing'}));
  const b = await (await batch(['2'])).json<{id:string}>();
  expect(b.id).toBeTruthy();
  await call('/api/batches/'+b.id+'/skip-dad',{method:'POST'});
  expect(await db.prepare('SELECT state FROM batches').first('state')).toBe('approved');
});

it('an older unpaid laptop cannot reopen a confirmed renewal', async () => {
  const run = hoursAgo(1);
  await push(run, [{...term(1,run),renewed:true}]);
  await push(run, [term(1,run)]);
  expect(await db.prepare('SELECT renewed FROM policies').first('renewed')).toBe(1);
});
