import { checkWebhook } from './auth';
import { CYCLE_DAYS, notRejectedPlacement, policiesByNo, uid } from './db';
import { json } from './http';
import { applyResult, isTestCall, normMobile } from './rules';
import { parseResult } from './sarvam';
import { addDays, istDate, slotOf } from './time';
import type { CallRow, ContactRow, Env, Slot } from './types';

const CONTACT_FIELDS = new Set(['preferred_language', 'language_source', 'streak_language', 'streak_count', 'do_not_call',
  'dnc_reason', 'wrong_number', 'answered_morning', 'answered_lunch', 'answered_evening']);
const OK = () => json({ ok: true });

async function reviewTodo(db: D1Database, detail: string, callId: string | null = null): Promise<void> {
  await db.prepare("INSERT INTO todos (id, kind, detail, call_id, created_at) VALUES (?, 'review_result', ?, ?, ?)")
    .bind(uid(), detail, callId, new Date().toISOString()).run();
}

/** Sarvam result webhook. Always 200 once authenticated, so Sarvam never retries a payload we cannot use. */
export async function sarvamWebhook(req: Request, env: Env): Promise<Response> {
  if (!checkWebhook(req, env)) return json({ error: 'unauthorized' }, 401);
  const db = env.DB;
  let payload: Record<string, unknown>;
  try {
    const parsed: unknown = JSON.parse(await req.text());
    if (!parsed || typeof parsed !== 'object') throw new Error('not an object');
    payload = parsed as Record<string, unknown>;
  } catch {
    console.error('webhook: unreadable payload');
    await reviewTodo(db, 'Sarvam sent a call result that could not be read: check the latest calls in Sarvam');
    return OK();
  }

  // PROVISIONAL: inbound-call shape to be confirmed in the Sarvam PoC (docs/superpowers/notes/sarvam-poc.md).
  const direction = String(payload.direction ?? payload.call_direction ?? payload.call_type ?? '').toLowerCase();
  if (direction === 'inbound') return inbound(db, payload);

  const attemptId = String(payload.attempt_id ?? '');
  const c = attemptId
    ? await db.prepare('SELECT * FROM calls WHERE sarvam_attempt_id = ?').bind(attemptId).first<CallRow>()
    : null;
  if (!c) {
    console.log('webhook: unknown attempt', attemptId.slice(0, 64));
    return OK();
  }
  let verification = '';
  try { verification = JSON.parse(c.extracted || '{}')?.placementCode ?? ''; } catch { /* old row */ }
  if (c.result_at && verification === 'operator_verified_dialled') {
    // The operator only knew that the call happened. This is the real result: reopen the call and apply it below,
    // so an opt-out, a promise or a payment is never lost.
    await db.prepare(`UPDATE calls SET result_at = NULL WHERE id = ? AND result_at = ?
        AND json_extract(extracted, '$.placementCode') = 'operator_verified_dialled'`).bind(c.id, c.result_at).run();
  } else if (c.result_at) {
    // A late webhook after an explicit non-dial verification is contradictory.
    // Keep the reconciliation audit and pause future calls for advisor review.
    if (verification === 'operator_verified_not_dialled') {
      await db.prepare(`INSERT INTO todos (id,kind,mobile,detail,call_id,created_at)
        SELECT ?, 'call_back_dad', ?, 'Late Sarvam result after non-dial verification — review before any further calls', ?, ?
        WHERE NOT EXISTS (SELECT 1 FROM todos WHERE call_id=? AND kind='call_back_dad' AND detail LIKE 'Late Sarvam result%')`)
        .bind(uid(),c.mobile,c.id,new Date().toISOString(),c.id).run();
    }
    return OK();
  } // already stored: Sarvam re-sent it

  const now = new Date().toISOString();
  const r = parseResult(payload, istDate(new Date(c.placed_at)));

  if (c.kind !== 'customer') {
    await db.prepare(`UPDATE calls SET result_at = ?, connected = ?, duration_sec = ? WHERE id = ? AND result_at IS NULL`)
      .bind(now, r.connected ? 1 : 0, r.durationSec, c.id).run();
    return OK();
  }

  const nos: string[] = JSON.parse(c.policy_nos || '[]');
  const policies = (await policiesByNo(db, nos)).filter((p) => !p.renewed);
  const contact = await db.prepare('SELECT * FROM contacts WHERE mobile = ?').bind(c.mobile).first<ContactRow>();
  const placedAt = new Date(c.placed_at);
  const slot: Slot = (c.slot as Slot | null) ?? slotOf(placedAt) ?? 'morning';
  const earliestDue = policies.map((p) => p.to_date).sort()[0] ?? istDate(placedAt);
  const tried = (await db.prepare(`SELECT DISTINCT c.id, c.slot, c.placed_at FROM calls c, json_each(c.policy_nos) j
      WHERE c.kind = 'customer' AND c.dialled_number = c.mobile AND ${notRejectedPlacement('c')} AND c.id != ? AND j.value IN (SELECT value FROM json_each(?))
      AND c.placed_at < ? AND c.placed_at >= ? AND c.slot IS NOT NULL ORDER BY c.placed_at`)
    .bind(c.id, c.policy_nos, c.placed_at, `${addDays(earliestDue, -CYCLE_DAYS)}T00:00:00.000Z`)
    .all<{ slot: Slot }>()).results.map((x) => x.slot);

  const { transcript, ...extracted } = r;
  const won = await db.prepare(`UPDATE calls SET result_at = ?, connected = ?, duration_sec = ?, disposition = ?, language = ?,
      summary = ?, extracted = ?, transcript = ?, needs_review = ? WHERE id = ? AND result_at IS NULL`)
    .bind(now, r.connected ? 1 : 0, r.durationSec, r.disposition, r.language, r.summary, JSON.stringify(extracted),
      transcript, 0, c.id).run();
  if (won.meta.changes !== 1) return OK();
  // A test-mode call rang the operator's own phone: keep the result to look at, but what was said there is
  // not the customer speaking, so nothing about them changes (no tries, retries, promises, language or opt-out).
  if (isTestCall(c)) return OK();

  // Honour opt-outs even when all policies were renewed during the call.
  const optOut = r.dncRequested || r.disposition === 'do_not_call'
    || Object.values(r.policyDispositions ?? {}).includes('do_not_call');
  if (!contact || (!policies.length && !optOut)) {
    // Renewed meanwhile, or data removed: keep the result, change nothing else.
    if (!r.confident) {
      await db.prepare('UPDATE calls SET needs_review = 1 WHERE id = ?').bind(c.id).run();
      await reviewTodo(db, `Check the call result: ${r.summary}`.trim(), c.id);
    }
    return OK();
  }

  const e = applyResult(r, contact, policies, { at: placedAt, slot, tryNo: c.try_no ?? 1, tried });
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
  for (const t of e.todos) {
    stmts.push(db.prepare(`INSERT INTO todos (id, kind, mobile, policy_no, detail, call_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)`).bind(uid(), t.kind, c.mobile, t.policy_no, t.detail, c.id, now));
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
  return OK();
}

/** A customer rang the agent's number: no more automatic tries this cycle; Dad calls them back. */
async function inbound(db: D1Database, p: Record<string, unknown>): Promise<Response> {
  const mobile = normMobile(String(p.phone_number ?? p.from_number ?? p.from ?? ''));
  const contact = mobile ? await db.prepare('SELECT display_name FROM contacts WHERE mobile = ?').bind(mobile)
    .first<{ display_name: string }>() : null;
  if (!contact) {
    console.log('webhook: inbound call from an unknown number');
    return OK();
  }
  const detail = `${contact.display_name || 'A customer'} called back`;
  const now = new Date().toISOString();
  await db.batch([
    db.prepare('UPDATE policies SET next_try_at = NULL WHERE mobile = ? AND renewed = 0').bind(mobile),
    db.prepare(`INSERT INTO todos (id, kind, mobile, detail, created_at) SELECT ?, 'call_back_dad', ?, ?, ?
        WHERE NOT EXISTS (SELECT 1 FROM todos WHERE kind = 'call_back_dad' AND mobile = ? AND detail = ? AND done_at IS NULL)`)
      .bind(uid(), mobile, detail, now, mobile, detail),
  ]);
  return OK();
}
