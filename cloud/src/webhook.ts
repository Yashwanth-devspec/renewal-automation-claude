import { checkWebhook } from './auth';
import { uid } from './db';
import { json } from './http';
import { applyCallResult, reviewTodo } from './results';
import { normMobile } from './rules';
import { parseResult } from './sarvam';
import { istDate } from './time';
import type { CallRow, Env } from './types';

const OK = () => json({ ok: true });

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
  } else if (c.result_at && verification === 'attempts_log' && parseResult(payload, '').connected) {
    // The log said the call was missed, but here is a real conversation: it may hold an opt-out or a promise.
    await db.batch([
      db.prepare(`UPDATE calls SET result_at = NULL WHERE id = ? AND result_at = ?
          AND json_extract(extracted, '$.placementCode') = 'attempts_log'`).bind(c.id, c.result_at),
      db.prepare('UPDATE policies SET next_try_at = NULL WHERE renewed = 0 AND policy_no IN (SELECT value FROM json_each(?))').bind(c.policy_nos),
    ]);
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

  if (c.kind !== 'customer') {
    const r = parseResult(payload, istDate(new Date(c.placed_at)));
    await db.prepare(`UPDATE calls SET result_at = ?, connected = ?, duration_sec = ? WHERE id = ? AND result_at IS NULL`)
      .bind(new Date().toISOString(), r.connected ? 1 : 0, r.durationSec, c.id).run();
    return OK();
  }

  await applyCallResult(env, c, payload);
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
