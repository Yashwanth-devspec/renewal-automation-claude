import { attemptSource, describeAttempt } from './history';
import { CYCLE_DAYS, notRejectedPlacement, policiesByNo, uid } from './db';
import { applyResult, isTestCall } from './rules';
import { alignSinglePolicy, parseResult } from './sarvam';
import { addDays, istDate, slotOf } from './time';
import type { CallRow, ContactRow, Env, Slot } from './types';

const CONTACT_FIELDS = new Set(['preferred_language', 'language_source', 'streak_language', 'streak_count', 'do_not_call',
  'dnc_reason', 'wrong_number', 'answered_morning', 'answered_lunch', 'answered_evening']);

export async function reviewTodo(db: D1Database, detail: string, callId: string | null = null): Promise<void> {
  await db.prepare("INSERT INTO todos (id, kind, detail, call_id, created_at) VALUES (?, 'review_result', ?, ?, ?)")
    .bind(uid(), detail, callId, new Date().toISOString()).run();
}

/**
 * Store one customer call's result and everything it changes, once. The webhook and Sarvam's attempts log both come
 * through here, so a result means the same whichever way it arrives. Returns false when another copy was first.
 */
export async function applyCallResult(env: Env, c: CallRow, payload: Record<string, unknown>, extra: Record<string, unknown> = {}): Promise<boolean> {
  const db = env.DB;
  const now = new Date().toISOString();
  const nos: string[] = JSON.parse(c.policy_nos || '[]');
  const r = alignSinglePolicy(parseResult(payload, istDate(new Date(c.placed_at))), nos);
  const policies = (await policiesByNo(db, nos)).filter((p) => !p.renewed);
  const contact = await db.prepare('SELECT * FROM contacts WHERE mobile = ?').bind(c.mobile).first<ContactRow>();
  const placedAt = new Date(c.placed_at);
  const slot: Slot = (c.slot as Slot | null) ?? slotOf(placedAt) ?? 'morning';
  const earliestDue = policies.map((p) => p.to_date).sort()[0] ?? istDate(placedAt);
  const earlier = (await db.prepare(`SELECT DISTINCT c.* FROM calls c, json_each(c.policy_nos) j
      WHERE c.kind = 'customer' AND c.dialled_number = c.mobile AND ${notRejectedPlacement('c')} AND c.id != ? AND j.value IN (SELECT value FROM json_each(?))
      AND c.placed_at < ? AND c.placed_at >= ? ORDER BY c.placed_at`)
    .bind(c.id, c.policy_nos, c.placed_at, `${addDays(earliestDue, -CYCLE_DAYS)}T00:00:00.000Z`)
    .all<CallRow>()).results;
  const today = istDate(placedAt);

  const { transcript, ...extracted } = r;
  const won = await db.prepare(`UPDATE calls SET result_at = ?, connected = ?, duration_sec = ?, disposition = ?, language = ?,
      summary = ?, extracted = ?, transcript = ?, needs_review = ? WHERE id = ? AND result_at IS NULL`)
    .bind(now, r.connected ? 1 : 0, r.durationSec, r.disposition, r.language, r.summary, JSON.stringify({ ...extracted, ...extra }),
      transcript, 0, c.id).run();
  if (won.meta.changes !== 1) return false;
  // A test-mode call rang the operator's own phone: keep the result to look at, but what was said there is
  // not the customer speaking, so nothing about them changes (no tries, retries, promises, language or opt-out).
  if (isTestCall(c)) return true;

  // Honour opt-outs even when all policies were renewed during the call.
  const optOut = r.dncRequested || r.disposition === 'do_not_call'
    || Object.values(r.policyDispositions ?? {}).includes('do_not_call');
  if (!contact || (!policies.length && !optOut)) {
    // Renewed meanwhile, or data removed: keep the result, change nothing else.
    if (!r.confident) {
      await db.prepare('UPDATE calls SET needs_review = 1 WHERE id = ?').bind(c.id).run();
      await reviewTodo(db, `Check the call result: ${r.summary}`.trim(), c.id);
    }
    return true;
  }

  const e = applyResult(r, contact, policies, { at: placedAt, slot, tryNo: c.try_no ?? 1,
    tried: earlier.flatMap((x) => x.slot ?? []),
    earlierToday: earlier.filter((x) => istDate(new Date(x.placed_at)) === today).length,
    greetingCuts: earlier.filter((x) => {
      const a = describeAttempt(attemptSource(x));
      return a.kind === 'greeting' && a.ended_by !== 'AGENT_ENDS';
    }).length });
  const stmts: D1PreparedStatement[] = [
    db.prepare("UPDATE todos SET done_at = ? WHERE call_id = ? AND kind = 'review_result' AND done_at IS NULL").bind(now, c.id),
  ];
  if (e.needsReview) stmts.push(db.prepare('UPDATE calls SET needs_review = 1 WHERE id = ?').bind(c.id));

  const fields = Object.entries(e.contact).filter(([k]) => CONTACT_FIELDS.has(k));
  if (fields.length) {
    const dnc = e.contact.do_not_call ? ', dnc_at = COALESCE(dnc_at, ?)' : '';
    stmts.push(db.prepare(`UPDATE contacts SET ${fields.map(([k]) => `${k} = ?`).join(', ')}${dnc}, updated_at = ? WHERE mobile = ?`)
      .bind(...fields.map(([, v]) => v), ...(dnc ? [now] : []), now, c.mobile));
  }
  for (const p of e.promises) {
    stmts.push(
      db.prepare("UPDATE promises SET state = 'superseded' WHERE policy_no = ? AND state = 'open'").bind(p.policy_no),
      db.prepare(`INSERT INTO promises (id, policy_no, promised_date, after_expiry, source, source_call_id, state, created_at)
          VALUES (?, ?, ?, ?, 'call', ?, 'open', ?)`).bind(uid(), p.policy_no, p.promised_date, p.after_expiry, c.id, now),
    );
  }
  // Reaching the customer answers "couldn't reach", and a newer note replaces an older one.
  if ((r.connected && !r.greetingDisconnect) || e.todos.some((t) => t.kind === 'not_reached')) {
    stmts.push(db.prepare("UPDATE todos SET done_at = ? WHERE kind = 'not_reached' AND mobile = ? AND done_at IS NULL").bind(now, c.mobile));
  }
  for (const t of e.todos) {
    // Every missed try past the third asks for the notice again: one open request per policy is enough.
    stmts.push(db.prepare(`INSERT INTO todos (id, kind, mobile, policy_no, detail, call_id, created_at)
        SELECT ?, ?, ?, ?, ?, ?, ? WHERE ? != 'send_notice' OR NOT EXISTS
          (SELECT 1 FROM todos WHERE kind = 'send_notice' AND done_at IS NULL AND mobile = ? AND policy_no IS ?)`)
      .bind(uid(), t.kind, c.mobile, t.policy_no, t.detail, c.id, now, t.kind, c.mobile, t.policy_no));
  }
  if (!e.contact.do_not_call && (r.paymentContext === 'advisor_transfer_reported' || r.paymentContext === 'payment_help_requested')) {
    stmts.push(db.prepare('UPDATE policies SET next_try_at = NULL WHERE renewed = 0 AND policy_no IN (SELECT value FROM json_each(?))')
      .bind(JSON.stringify(policies.map((p) => p.policy_no))));
  }
  if (!e.contact.do_not_call && r.policyPaymentContexts) {
    for (const p of policies) {
      const pc = r.policyPaymentContexts[p.policy_no.replace(/\s+/g, '')];
      if (pc === 'advisor_transfer_reported' || pc === 'payment_help_requested') {
        stmts.push(db.prepare('UPDATE policies SET next_try_at = NULL WHERE policy_no = ?').bind(p.policy_no));
      } else if (pc === 'insurer_payment_reported' && r.confident) {
        stmts.push(
          db.prepare("UPDATE promises SET state = 'superseded' WHERE policy_no = ? AND state = 'open'").bind(p.policy_no),
          db.prepare('UPDATE policies SET next_try_at = NULL WHERE policy_no = ?').bind(p.policy_no),
        );
      }
    }
  }
  if (r.confident && r.policyDispositions && !e.contact.do_not_call) {
    for (const p of policies) {
      if (r.policyDispositions[p.policy_no.replace(/\s+/g, '')] !== 'already_paid') continue;
      stmts.push(
        db.prepare("UPDATE promises SET state = 'superseded' WHERE policy_no = ? AND state = 'open'").bind(p.policy_no),
        db.prepare('UPDATE policies SET next_try_at = NULL WHERE policy_no = ?').bind(p.policy_no),
      );
    }
  }
  const live = JSON.stringify(policies.map((p) => p.policy_no));
  if (e.contact.do_not_call || e.contact.wrong_number) {
    stmts.push(db.prepare('UPDATE policies SET next_try_at = NULL WHERE mobile = ?').bind(c.mobile));
  } else if (e.nextTry) {
    if (c.batch_id) {
      // Never reactivate retries for a cancelled batch or a policy removed/skipped from its batch.
      stmts.push(db.prepare(`UPDATE policies SET next_try_at = ?
          WHERE renewed = 0
            AND batch_id = ?
            AND policy_no IN (SELECT value FROM json_each(?))
            AND EXISTS (SELECT 1 FROM batches b WHERE b.id = ? AND b.state IN ('approved', 'calling'))
            AND NOT EXISTS (SELECT 1 FROM batches b, json_each(COALESCE(b.portal_skipped, '[]')) s WHERE b.id = ? AND s.value = policies.policy_no)`)
        .bind(e.nextTry.at, c.batch_id, live, c.batch_id, c.batch_id));
    } else {
      stmts.push(db.prepare(`UPDATE policies SET next_try_at = ? WHERE renewed = 0 AND policy_no IN (SELECT value FROM json_each(?))`)
        .bind(e.nextTry.at, live));
    }
  }
  try {
    await db.batch(stmts);
  } catch (err) {
    // Roll back result_at so a webhook retry can re-apply effects atomically.
    await db.prepare('UPDATE calls SET result_at = NULL WHERE id = ? AND result_at = ?').bind(c.id, now).run().catch(() => {});
    throw err;
  }
  return true;
}
