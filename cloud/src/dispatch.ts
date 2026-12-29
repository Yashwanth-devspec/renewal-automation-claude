import { checkAttemptLog } from './attemptlog';
import { runJob, tidyUp } from './health';
import { estimatedSarvamBalancePaise, IN_FLIGHT_RESERVE_PAISE, monthSpendSummary, paiseToInr } from './billing';
import { coverage, portalReason } from './portal';
import { batchCallKey, batchCallRecords, customerConfigKey, getSettings, loadPolicyFacts, notRejectedPlacement, type PolicyFacts, submissionPause, titleCase, todaysCalls, uid } from './db';
import { webhookUrl } from './http';
import { batchWork, bestSlot, callable, differentPeople, factLine, heldToday, inr, MAX_CALLS_A_DAY, isTestCall, normMobile, policyLine, type TodayCall, totalPremium } from './rules';
import { type PlaceCall, placeCall, SarvamError } from './sarvam';
import { addDays, dayLabel, inCallingWindow, istDate, istMonth, slotOf, weekdayLabel } from './time';
import type { BatchRow, Env, PolicyRow, Settings, Slot } from './types';

export type Placer = (env: Env, s: Settings, req: PlaceCall) => Promise<{ attemptId: string }>;

export const ADVISOR_NAME = 'Shiva';
const MAX_PER_TICK = 5;
// Each provider submission can wait up to 15s. Keep the lease longer than a full tick.
const DISPATCH_LEASE_MS = 120_000;
const SUBMISSION_COOLDOWN_MS = 15 * 60_000;
const UNKNOWN_AFTER_MS = 2 * 3600_000;
const SLOT_ORDER: Record<Slot, number> = { morning: 0, lunch: 1, evening: 2 };

/** Confirmed and in-flight spend this IST month (INR), using centralized Sarvam paise rates. */
export async function monthSpendBreakdown(db: D1Database, now: Date, _s?: Settings): Promise<{ confirmedInr: number; inFlightInr: number }> {
  const m = await monthSpendSummary(db, now);
  return { confirmedInr: m.confirmedInr, inFlightInr: m.inFlightInr };
}

/** Estimated spend this IST month (INR). */
export async function monthSpendInr(db: D1Database, now: Date, s?: Settings): Promise<number> {
  const { confirmedInr } = await monthSpendBreakdown(db, now, s);
  return confirmedInr;
}

/** Estimated remaining Sarvam wallet balance (INR) based on optional manual entry minus subsequent calls. */
export async function estimatedSarvamBalanceInr(db: D1Database, s: Settings): Promise<number | null> {
  const paise = await estimatedSarvamBalancePaise(db, s);
  return paise === null ? null : paiseToInr(paise);
}

async function budgetTodo(db: D1Database, now: Date, s: Settings): Promise<void> {
  const month = istMonth(now);
  const detail = `Calling paused: budget reached for ${month} (${inr(s.budgetInr)}). Raise the budget in Settings to continue.`;
  await db.prepare(`INSERT INTO todos (id, kind, detail, created_at) SELECT ?, 'review_result', ?, ?
      WHERE NOT EXISTS (SELECT 1 FROM todos WHERE kind = 'review_result' AND detail LIKE ?)`)
    .bind(uid(), detail, now.toISOString(), `%budget reached for ${month}%`).run();
}

async function balanceTodo(db: D1Database, now: Date, detail: string): Promise<void> {
  await db.prepare(`INSERT INTO todos (id, kind, detail, created_at) SELECT ?, 'review_result', ?, ?
      WHERE NOT EXISTS (SELECT 1 FROM todos WHERE kind = 'review_result' AND done_at IS NULL AND detail LIKE '%Sarvam credit balance%')`)
    .bind(uid(), detail, now.toISOString()).run();
}

interface Due { f: PolicyFacts; batch: BatchRow; tryNo: number; newInBatch: boolean }

function variables(group: Due[], s: Settings, now: Date): Record<string, string> {
  const c = group[0].f.contact;
  const ps = group.map((d) => d.f.policy).sort((a, b) => a.to_date.localeCompare(b.to_date) || a.name.localeCompare(b.name));
  const last = group.map((d) => d.f.last).filter((l) => l).sort((a, b) => (a!.at < b!.at ? 1 : -1))[0];
  const name = c.display_name || titleCase(ps[0].name);
  const today = istDate(now);
  return {
    name,
    language: c.preferred_language ?? 'kn',
    advisor_name: ADVISOR_NAME,
    today: weekdayLabel(today),
    policies: ps.map(policyLine).join('\n'),
    policy_facts: ps.map((p) => factLine(p, !differentPeople([name, p.name]), today)).join('\n'),
    total_premium: totalPremium(ps),
    due_date: dayLabel(ps[0].to_date, true),
    last_outcome: last?.disposition ?? '',
    benefit_lines: s.benefitLines.join('\n'),
    family_ok: c.family_ok ? 'yes' : 'no',
    try_no: String(Math.max(...group.map((d) => d.tryNo))),
  };
}

/** Journal and consume attempts only when the full group still matches the planned snapshot. */
export async function claimCustomerCall(db: D1Database, req: {
  callId: string; batchId: string; mobile: string; policies: PolicyRow[]; dialled: string;
  at: string; slot: Slot; tryNo: number; test: boolean; lockToken: string; consentRequired: boolean;
}): Promise<boolean> {
  const { callId, batchId, mobile, policies, dialled, at, slot, tryNo, test, lockToken, consentRequired } = req;
  if (!policies.length) return false;
  const nos = JSON.stringify(policies.map(p => p.policy_no));
  const expected = JSON.stringify(policies.map(p => ({
    policy_no: p.policy_no, batch_id: p.batch_id, mobile: p.mobile, mobile_key: normMobile(p.mobile), to_date: p.to_date,
    synced_at: p.synced_at, portal_run_at: p.portal_run_at, cycle_attempts: p.cycle_attempts,
    next_try_at: p.next_try_at, last_slot: p.last_slot,
  })));
  const insert = db.prepare(`INSERT INTO calls (id, batch_id, kind, mobile, policy_nos, sarvam_attempt_id,
      dialled_number, placed_at, slot, try_no, extracted)
    SELECT ?, ?, 'customer', ?, ?, NULL, ?, ?, ?, ?, ?
    WHERE EXISTS (SELECT 1 FROM settings WHERE key='_dispatch_lock'
      AND json_extract(value, '$.token')=? AND CAST(json_extract(value, '$.until') AS INTEGER)>?)
    AND NOT EXISTS (SELECT 1 FROM calls c WHERE c.kind='customer'
      AND c.result_at IS NULL AND c.disposition IS NULL AND (c.mobile=? OR c.dialled_number=?))
    AND (SELECT COUNT(*) FROM json_each(?) j JOIN policies p ON p.policy_no=json_extract(j.value,'$.policy_no')
      JOIN batches b ON b.id=p.batch_id
      WHERE p.batch_id=json_extract(j.value,'$.batch_id') AND b.state IN ('approved','calling')
      AND p.policy_no IN (SELECT value FROM json_each(b.policy_nos))
      AND p.policy_no NOT IN (SELECT value FROM json_each(b.portal_skipped))
      AND NOT EXISTS (SELECT 1 FROM json_each(b.dad_excluded) x WHERE x.key=p.policy_no)
      AND p.renewed=0 AND p.calls_stopped_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM contacts k WHERE k.mobile IN (p.mobile,json_extract(j.value,'$.mobile_key'))
        AND (k.do_not_call=1 OR k.wrong_number=1 OR (?=1 AND k.call_consent!='yes')))
      AND p.mobile=json_extract(j.value,'$.mobile') AND p.to_date=json_extract(j.value,'$.to_date')
      AND p.synced_at=json_extract(j.value,'$.synced_at') AND p.portal_run_at IS json_extract(j.value,'$.portal_run_at')
      AND p.cycle_attempts=json_extract(j.value,'$.cycle_attempts')
      AND p.next_try_at IS json_extract(j.value,'$.next_try_at')
      AND p.last_slot IS json_extract(j.value,'$.last_slot'))=?`)
    .bind(callId,batchId,mobile,nos,dialled,at,slot,tryNo,JSON.stringify({claimPolicies:JSON.parse(expected)}),lockToken,Date.now(),mobile,dialled,expected,consentRequired ? 1 : 0,policies.length);
  const writes = test ? [insert] : [insert, db.prepare(`UPDATE policies
    SET cycle_attempts=cycle_attempts+1, next_try_at=NULL, last_slot=?
    WHERE policy_no IN (SELECT value FROM json_each(?)) AND EXISTS (SELECT 1 FROM calls WHERE id=?)`)
    .bind(slot,nos,callId)];
  const results = await db.batch(writes);
  return results[0].meta.changes === 1;
}

/** One dispatcher pass: place the calls that are due now, at most MAX_PER_TICK, closest due date first. */
export interface ManualTarget { batch: string; mobile: string; policies: string[]; test: boolean }
export async function dispatchTick(env: Env, now: Date, place: Placer = placeCall, target?: ManualTarget):
  Promise<{ placed: number; skipped: Record<string, number> }> {
  const db = env.DB;
  const lockToken = uid();
  const wallNow = Date.now();
  const lockRes = await db.prepare(`INSERT INTO settings (key, value) VALUES ('_dispatch_lock', ?)
      ON CONFLICT(key) DO UPDATE SET value = excluded.value WHERE CAST(json_extract(value, '$.until') AS INTEGER) <= ?`)
    .bind(JSON.stringify({ token: lockToken, until: wallNow + DISPATCH_LEASE_MS }), wallNow).run();
  if (lockRes.meta.changes !== 1) return { placed: 0, skipped: { locked: 1 } };

  try {
    return await runDispatchTick(env, now, place, lockToken, target);
  } finally {
    await db.prepare("DELETE FROM settings WHERE key = '_dispatch_lock' AND json_extract(value, '$.token') = ?")
      .bind(lockToken).run().catch(() => {});
  }
}

async function runDispatchTick(env: Env, now: Date, place: Placer, lockToken: string, target?: ManualTarget):
  Promise<{ placed: number; skipped: Record<string, number> }> {
  const db = env.DB;
  const s = await getSettings(db);
  if (target && target.test !== s.callTestMode) return {placed:0, skipped:{mode_changed:1}};
  const skipped: Record<string, number> = {};
  const skip = (k: string) => { skipped[k] = (skipped[k] ?? 0) + 1; };
  const slot = slotOf(now);
  if (!slot || !inCallingWindow(now, s.noSundayCalls)) return { placed: 0, skipped: { outside_window: 1 } };
  const spend = await monthSpendSummary(db, now);
  let reservedPaise = spend.totalReservedPaise;
  const budgetPaise = Math.round(s.budgetInr * 100);
  if (reservedPaise >= budgetPaise) {
    await budgetTodo(db, now, s);
    return { placed: 0, skipped: { budget: 1 } };
  }
  const exhausted = await db.prepare("SELECT value FROM settings WHERE key = '_sarvam_exhausted_at'").first<string>('value');
  const estBalancePaise = await estimatedSarvamBalancePaise(db, s);
  if (exhausted || (estBalancePaise !== null && estBalancePaise < IN_FLIGHT_RESERVE_PAISE)) {
    await balanceTodo(db, now, 'Calling paused: Sarvam credit balance is exhausted or too low. Top up in Sarvam Billing and update balance in Calls.');
    return { placed: 0, skipped: { insufficient_balance: 1 } };
  }

  if (await submissionPause(db, s, now)) return { placed: 0, skipped: { submission_paused: 1 } };

  const today = istDate(now);
  const nowMs = now.getTime();
  const batches = (await db.prepare("SELECT * FROM batches WHERE state IN ('approved', 'calling')").all<BatchRow>()).results;
  const policies = (await db.prepare(`SELECT p.* FROM policies p JOIN batches b ON b.id = p.batch_id
      WHERE b.state IN ('approved', 'calling')`).all<PolicyRow>()).results;
  const facts = await loadPolicyFacts(db, policies);
  const latest = await coverage(db);
  const due: Due[] = [];
  // Test mode rehearses each customer once per batch on the test number, and leaves their tries alone.
  const test = s.callTestMode;
  const attempted = await batchCallRecords(db, batches.map(b => b.id), test);
  const finished: string[] = [];
  const stale: string[] = [];
  const callsToday = test ? new Map<string, TodayCall[]>() : await todaysCalls(db, today);

  for (const b of batches) {
    // An immediate request that crashes before submission must never run unattended.
    if (target ? b.id !== target.batch : b.id.startsWith('manual-') && b.state === 'approved') continue;
    const mine = facts.filter(f => f.policy.batch_id === b.id && (!target ||
      (normMobile(f.policy.mobile) === target.mobile && target.policies.includes(f.policy.policy_no))));
    const skippedPortal = new Set<string>(JSON.parse(b.portal_skipped || '[]'));
    const dadExcluded: Record<string, string> = JSON.parse(b.dad_excluded || '{}');
    const inBatch = new Set<string>(JSON.parse(b.policy_nos));
    const createdDay = istDate(new Date(b.created_at));
    let pending = 0;
    for (const f of mine) {
      const p = f.policy;
      if (skippedPortal.has(p.policy_no) || !inBatch.has(p.policy_no) || p.policy_no in dadExcluded) continue;
      const work = batchWork(p, attempted.has(batchCallKey(b.id, p.policy_no)), test);
      if (!work) continue;
      if (target) {
        const previous = attempted.get(batchCallKey(b.id,p.policy_no));
        if (f.contact.call_consent !== 'yes' || (work==='retry' &&
          (!previous?.result_at || !['busy','no_answer'].includes(previous.disposition ?? '')))) {
          skip('consent_or_retry_restricted'); continue;
        }
      }
      const first = work === 'planned';
      const reason = callable(p, f.contact, f.ctx, today, s,
        { extra: first, allowPastDue: first && !p.cycle_attempts && p.to_date < createdDay });
      const blocked = portalReason(p, latest, today);
      if (!p.renewed && blocked) {
        skippedPortal.add(p.policy_no);
        skip(blocked);
        continue;
      }
      const dueNow = !!target || (first ? SLOT_ORDER[slot] >= SLOT_ORDER[bestSlot(f.contact)] : Date.parse(p.next_try_at ?? '') <= nowMs);
      if (reason) { if (dueNow) skip(reason); continue; }
      pending += 1;
      // A booked retry chose its own time; a newly planned call waits for another day, or for the evening when that is too late.
      const earlier = callsToday.get(normMobile(p.mobile)) ?? [];
      if (dueNow && !earlier.some((c) => c.waiting) && (first || target ? heldToday(earlier, p.to_date, now) : earlier.length >= MAX_CALLS_A_DAY)) { skip('contact_today'); continue; }
      if (dueNow) due.push({ f, batch: b, tryNo: p.cycle_attempts + 1, newInBatch: first });
    }
    if (!target && skippedPortal.size) {
      const ids = JSON.stringify([...skippedPortal]);
      await db.batch([
        db.prepare('UPDATE batches SET portal_skipped = ? WHERE id = ?').bind(ids, b.id),
        ...(test ? [] : [db.prepare('UPDATE policies SET next_try_at = NULL WHERE batch_id = ? AND policy_no IN (SELECT value FROM json_each(?))').bind(b.id, ids)]),
      ]);
    }
    if (!target && !pending) {
      const waiting = await db.prepare(`SELECT COUNT(*) AS n FROM calls WHERE batch_id = ? AND result_at IS NULL
          AND disposition IS NULL`).bind(b.id).first<number>('n');
      if (!waiting) (skippedPortal.size ? stale : finished).push(b.id);
    }
  }
  const mark = (ids: string[], state: string) => ids.length
    ? db.prepare(`UPDATE batches SET state = ? WHERE state IN ('approved','calling') AND id IN (SELECT value FROM json_each(?))`).bind(state, JSON.stringify(ids)).run()
    : null;
  await mark(stale, 'stale');
  await mark(finished, 'done');

  if (target && due.length !== target.policies.length) {
    skip('eligibility_changed'); return {placed:0, skipped};
  }
  const groups = new Map<string, Due[]>();
  for (const d of due) {
    const k = normMobile(d.f.policy.mobile) || d.f.policy.mobile;
    groups.set(k, [...(groups.get(k) ?? []), d]);
  }
  const ordered = [...groups.values()].sort((a, b) => {
    const da = a.map((d) => d.f.policy.to_date).sort()[0];
    const dbb = b.map((d) => d.f.policy.to_date).sort()[0];
    return da === dbb ? a[0].f.policy.name.localeCompare(b[0].f.policy.name) : da < dbb ? -1 : 1;
  });

  const inFlight = (await db.prepare(`SELECT mobile, dialled_number FROM calls
      WHERE kind = 'customer' AND result_at IS NULL AND disposition IS NULL`).all<{ mobile: string; dialled_number: string }>()).results;
  const inFlightMobiles = new Set(inFlight.map(r => normMobile(r.mobile) || r.mobile));
  // Every rehearsal rings the SAME destination, even when the selected customers differ.
  if (test && inFlight.some(r => normMobile(r.dialled_number) === normMobile(s.testNumber))) {
    return { placed: 0, skipped: { in_flight: 1 } };
  }

  let placed = 0;
  for (const planned of ordered) {
    if (placed >= (test ? 1 : MAX_PER_TICK)) { skip('paced'); continue; }
    if (reservedPaise + IN_FLIGHT_RESERVE_PAISE > budgetPaise) {
      await budgetTodo(db, now, s);
      skip('budget');
      break;
    }
    if (estBalancePaise !== null && estBalancePaise - placed * IN_FLIGHT_RESERVE_PAISE < IN_FLIGHT_RESERVE_PAISE) {
      await balanceTodo(db, now, 'Calling paused: Sarvam credit balance is too low for another call.');
      skip('insufficient_balance');
      break;
    }
    // Stop this tick if the lease was lost or the operator changed safety/settings.
    // Next tick will use the fresh configuration (notably test/live mode).
    const leaseNow = Date.now();
    const lease = await db.prepare(`UPDATE settings SET value = ? WHERE key = '_dispatch_lock'
        AND json_extract(value, '$.token') = ? AND CAST(json_extract(value, '$.until') AS INTEGER) > ?`)
      .bind(JSON.stringify({ token: lockToken, until: leaseNow + DISPATCH_LEASE_MS }), lockToken, leaseNow).run();
    if (lease.meta.changes !== 1) { skip('locked'); break; }
    if (JSON.stringify(await getSettings(db)) !== JSON.stringify(s)) { skip('settings_changed'); break; }
    // A sync can arrive between two phone calls. Never reuse a changed group payload.
    const current = (await db.prepare(`SELECT p.* FROM policies p JOIN batches b ON b.id=p.batch_id
      WHERE b.state IN ('approved','calling') AND p.policy_no IN (SELECT value FROM json_each(b.policy_nos))
        AND p.policy_no IN (SELECT value FROM json_each(?))`)
      .bind(JSON.stringify(planned.map(d => d.f.policy.policy_no))).all<PolicyRow>()).results;
    const watermark = await coverage(db);
    const changed: D1PreparedStatement[] = [];
    const group = planned.filter(d => {
      const prev = d.f.policy;
      const p = current.find(row => row.policy_no === prev.policy_no);
      if (p && p.batch_id === d.batch.id && !p.renewed && portalReason(p, watermark, today)) {
        changed.push(
          db.prepare("UPDATE batches SET portal_skipped=json_insert(portal_skipped, '$[#]', ?) WHERE id=?").bind(p.policy_no, d.batch.id),
          ...(test ? [] : [db.prepare("UPDATE policies SET next_try_at=NULL WHERE batch_id=? AND policy_no=?").bind(d.batch.id, p.policy_no)]),
        );
        skip('changed_before_call');
        return false;
      }
      if (!p || p.batch_id !== d.batch.id || p.mobile !== prev.mobile || p.renewed ||
          p.to_date !== prev.to_date || p.synced_at !== prev.synced_at || p.cycle_attempts !== prev.cycle_attempts ||
          p.next_try_at !== prev.next_try_at || p.portal_run_at !== prev.portal_run_at) {
        skip('changed_before_call');
        return false;
      }
      return true;
    });
    if (changed.length) {
      await db.batch(changed);
      // Don't dial any member of a changed group on this tick.
      continue;
    }
    if (!group.length || group.length !== planned.length) continue;
    // Recheck consent, wrong-number and advisor holds just before submission, including
    // mutations made while another contact was being dialled. Do not dial a partial group.
    const refreshed = await loadPolicyFacts(db, current.filter(p => group.some(d => d.f.policy.policy_no === p.policy_no)));
    if (refreshed.length !== group.length || refreshed.some(f => callable(f.policy, f.contact, f.ctx, today, s,
      { extra: group.find(d => d.f.policy.policy_no === f.policy.policy_no)!.newInBatch, allowPastDue: f.policy.cycle_attempts === 0 && f.policy.to_date < istDate(new Date(group.find(d => d.f.policy.policy_no === f.policy.policy_no)!.batch.created_at)) }))) {
      skip('changed_before_call');
      continue;
    }
    const mobile = group[0].f.policy.mobile;
    const mobileKey = normMobile(mobile) || mobile;
    if (inFlightMobiles.has(mobileKey)) {
      skip('in_flight');
      continue;
    }
    if (!test) {
      // Limits were judged on the calls known when this tick began. Any call since then means they must be judged again.
      const known = callsToday.get(mobileKey)?.length ?? 0;
      const placedToday = await db.prepare(`SELECT COUNT(*) AS n FROM calls c WHERE c.kind='customer' AND substr(c.mobile,-10)=? AND c.dialled_number=c.mobile
        AND c.placed_at>=? AND ${notRejectedPlacement('c')}`).bind(mobileKey, new Date(Date.parse(today+'T00:00:00+05:30')).toISOString()).first<number>('n');
      if ((placedToday ?? 0) !== known) { skip('contact_today'); continue; }
    }
    const nos = group.map((d) => d.f.policy.policy_no);
    const tryNo = Math.max(...group.map((d) => d.tryNo));
    const at = now.toISOString();
    const callId = uid();
    const batchId = group[0].batch.id;

    // The call journal and ALL policy claims are committed in one transaction.
    // If any policy changed, the insert matches zero rows and no attempts change.
    if (!await claimCustomerCall(db, {
      callId, batchId, mobile, policies: group.map(d => d.f.policy), dialled: test ? s.testNumber : mobile,
      at, slot, tryNo, test, lockToken, consentRequired: !!target || s.consentRequired,
    })) {
      skip('changed_before_call');
      continue;
    }
    inFlightMobiles.add(mobileKey);

    let attemptId: string;
    try {
      ({ attemptId } = await place(env, s, { to: mobile, agent: 'customer', variables: variables(group.map(d => ({ ...d, f: refreshed.find(f => f.policy.policy_no === d.f.policy.policy_no)! })), s, now),
        webhookUrl: webhookUrl(env.PUBLIC_URL, env.WEBHOOK_SECRET) }));
    } catch (e) {
      const err = e as Error & Partial<SarvamError>;
      console.error('placeCall failed', err.code ?? 'provider_error', err.status ?? 0);
      const code = err.code ?? 'provider_error';
      if (err.ambiguous === false && (code === 'insufficient_balance' || code === 'invalid_config' || err.status === 429)) {
        const balance = code === 'insufficient_balance';
        const rateLimited = !balance && err.status === 429;
        const detail = balance ? 'Sarvam credit balance exhausted (402)'
          : rateLimited ? 'Sarvam rate limit: call not placed' : 'Sarvam configuration error: call not placed';
        // The provider explicitly refused the submission. Restore the exact previous
        // retry state, but never resurrect a cancelled/removed/renewed policy.
        const restore = test ? [] : group.map(({ f, batch }) => {
          const p = f.policy;
          return db.prepare(`UPDATE policies SET cycle_attempts = ?, next_try_at = ?, last_slot = ?
            WHERE policy_no = ? AND batch_id = ? AND renewed = 0 AND cycle_attempts = ?
            AND last_slot = ? AND next_try_at IS NULL
            AND EXISTS (SELECT 1 FROM batches b WHERE b.id = ? AND b.state IN ('approved','calling')
              AND policies.policy_no IN (SELECT value FROM json_each(b.policy_nos))
              AND policies.policy_no NOT IN (SELECT value FROM json_each(b.portal_skipped)))`)
            .bind(p.cycle_attempts, p.next_try_at, p.last_slot, p.policy_no, batch.id, p.cycle_attempts + 1, slot, batch.id);
        });
        await db.batch([
          db.prepare("UPDATE calls SET disposition = 'result_unknown', connected = 0, result_at = ?, needs_review = 1, summary = ?, extracted = ? WHERE id = ?")
            .bind(at, detail, JSON.stringify({ placementRejected: true, placementCode: code }), callId),
          ...restore,
          balance
            ? db.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES ('_sarvam_exhausted_at', ?)").bind(JSON.stringify(at))
            : db.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES ('_sarvam_submission_pause', ?)").bind(JSON.stringify({
                until: new Date(nowMs + SUBMISSION_COOLDOWN_MS).toISOString(), config: customerConfigKey(s), reason: rateLimited ? 'rate_limit' : 'config',
              })),
        ]);
        if (balance) await balanceTodo(db, now, 'Calling paused: Sarvam credit balance exhausted (402). Top up in Sarvam Billing.');
        else {
          const task = rateLimited ? 'Sarvam rate limit: the queue will retry after a short wait.' : 'Check Voice settings: Sarvam rejected the configuration.';
          await db.prepare(`INSERT INTO todos (id, kind, detail, call_id, created_at)
             SELECT ?, 'review_result', ?, ?, ? WHERE NOT EXISTS
             (SELECT 1 FROM todos WHERE kind = 'review_result' AND detail = ? AND done_at IS NULL)`)
            .bind(uid(), task, callId, at, task).run();
        }
        skip(balance ? 'insufficient_balance' : 'error');
        break;
      }
      if (code === 'permanent_restriction' && err.ambiguous === false) {
        await db.batch([
          db.prepare("UPDATE calls SET disposition = ?, connected = 0, result_at = ?, needs_review = 1, summary = ? WHERE id = ?")
            .bind(test ? 'result_unknown' : 'do_not_call', at, test ? 'Test number rejected by the provider' : 'Permanent calling restriction', callId),
          ...(test ? [] : [db.prepare("UPDATE contacts SET do_not_call = 1, dnc_reason = 'restricted', dnc_at = COALESCE(dnc_at, ?), updated_at = ? WHERE mobile = ?")
            .bind(at, at, mobile)]),
          db.prepare("INSERT INTO todos (id, kind, mobile, policy_no, detail, call_id, created_at) VALUES (?, 'review_result', ?, ?, ?, ?, ?)")
            .bind(uid(), test ? null : mobile, !test && nos.length === 1 ? nos[0] : null, test ? 'Test number rejected: check test number settings.' : 'Call blocked by permanent restriction: check Sarvam Monitor.', callId, at),
        ]);
        skip('permanent_restriction');
        if (test) break;
        continue;
      }
      // Ambiguous timeout / 5xx / network error: never blindly redial on the next tick.
      await db.batch([
        db.prepare("UPDATE calls SET disposition = 'result_unknown', needs_review = 1, summary = ? WHERE id = ?")
          .bind(`Call placement timed out or failed (${err.message.slice(0, 140)}) — check Sarvam Monitor before retrying`, callId),
        db.prepare("INSERT INTO todos (id, kind, mobile, policy_no, detail, call_id, created_at) VALUES (?, 'review_result', ?, ?, ?, ?, ?)")
          .bind(uid(), test ? null : mobile, !test && nos.length === 1 ? nos[0] : null, `Call placement timed out — check Sarvam Monitor before retrying`, callId, at),
      ]);
      skip('error');
      continue;
    }
    await db.batch([
      db.prepare('UPDATE calls SET sarvam_attempt_id = ? WHERE id = ?').bind(attemptId, callId),
      db.prepare("UPDATE batches SET state = 'calling' WHERE state = 'approved' AND id IN (SELECT value FROM json_each(?))")
        .bind(JSON.stringify([...new Set(group.map((d) => d.batch.id))])),
    ]);
    reservedPaise += IN_FLIGHT_RESERVE_PAISE;
    placed += 1;
  }
  return { placed, skipped };
}

/** Calls with no result 2 h after placing: flag for review, never re-call automatically. */
export async function markUnknown(env: Env, now: Date): Promise<number> {
  const db = env.DB;
  const cutoff = new Date(now.getTime() - UNKNOWN_AFTER_MS).toISOString();
  const rows = (await db.prepare(`SELECT c.id, c.mobile, c.dialled_number, c.policy_nos, COALESCE(k.display_name, '') AS name FROM calls c
      LEFT JOIN contacts k ON k.mobile = c.mobile
      WHERE c.kind = 'customer' AND c.result_at IS NULL AND c.disposition IS NULL AND c.placed_at < ?`)
    .bind(cutoff).all<{ id: string; mobile: string; dialled_number: string; policy_nos: string; name: string }>()).results;
  if (!rows.length) return 0;
  const at = now.toISOString();
  await db.batch(rows.flatMap((r) => {
    const nos: string[] = JSON.parse(r.policy_nos || '[]');
    const test = isTestCall(r);
    return [
      db.prepare("UPDATE calls SET disposition = 'result_unknown', needs_review = 1 WHERE id = ? AND disposition IS NULL").bind(r.id),
      db.prepare(`INSERT INTO todos (id, kind, mobile, policy_no, detail, call_id, created_at)
          VALUES (?, 'review_result', ?, ?, ?, ?, ?)`)
        .bind(uid(), test ? null : r.mobile, !test && nos.length === 1 ? nos[0] : null,
          test ? 'No result came back for a test call: check it in Sarvam' : `No result came back for the call to ${r.name || 'a customer'}: check it in Sarvam`, r.id, at),
    ];
  }));
  return rows.length;
}

/** Transcripts are kept until 90 days after the policy's due date (any call, at most 120 days). */
export async function purgeOldTranscripts(env: Env, now: Date): Promise<void> {
  const today = istDate(now);
  const cutoff = addDays(today, -90);
  const backstop = new Date(Date.parse(`${addDays(today, -120)}T00:00:00.000+05:30`)).toISOString();
  const dadCutoff = new Date(Date.parse(`${cutoff}T00:00:00.000+05:30`)).toISOString();
  await env.DB.batch([
    env.DB.prepare(`UPDATE calls SET transcript = '' WHERE kind = 'customer' AND COALESCE(transcript, '') != ''
        AND (placed_at < ? OR NOT EXISTS (SELECT 1 FROM json_each(calls.policy_nos) j
          JOIN policies p ON p.policy_no = j.value WHERE p.to_date >= ?))`).bind(backstop, cutoff),
    env.DB.prepare(`UPDATE calls SET transcript = '' WHERE kind != 'customer' AND COALESCE(transcript, '') != ''
        AND placed_at < ?`).bind(dadCutoff),
  ]);
}

/** Every-5-minute cron: dispatch, settle and flag silent calls, clear finished notes, and purge once a day. */
export async function everyFiveMinutes(env: Env, now: Date): Promise<void> {
  // Each job stands alone: one that fails is reported on the dashboard and never stops the others.
  await runJob(env, now, 'calls', async () => {
    const r = await dispatchTick(env, now);
    if (r.placed || Object.keys(r.skipped).some((k) => k !== 'outside_window')) console.log('dispatch', JSON.stringify(r));
  });
  await runJob(env, now, 'results', async () => {
    await checkAttemptLog(env, now);
    await markUnknown(env, now);
  });
  await runJob(env, now, 'notes', () => tidyUp(env, now));
  await runJob(env, now, 'cleanup', async () => {
    const today = istDate(now);
    const done = await env.DB.prepare("SELECT value FROM settings WHERE key = '_purged_on'").first<string>('value');
    if (done === JSON.stringify(today)) return;
    await purgeOldTranscripts(env, now);
    await env.DB.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES ('_purged_on', ?)").bind(JSON.stringify(today)).run();
  });
}
