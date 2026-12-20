import { env } from 'cloudflare:test';
import worker from '../src/index';
import type { CallRow, ContactRow, Env, PolicyRow } from '../src/types';

export const testEnv = env as Env;
export const AUTH = { Authorization: 'Bearer test-operator-token', 'Content-Type': 'application/json' };

export function call(path: string, init: RequestInit = {}, withAuth = true): Promise<Response> {
  const headers = withAuth ? { ...AUTH, ...(init.headers as Record<string, string> | undefined) } : init.headers;
  return worker.fetch(new Request(`https://voice.test${path}`, { ...init, headers }), testEnv);
}

const TABLES = ['portal_dates', 'portal_snapshot', 'settings', 'contacts', 'policies', 'batches', 'calls', 'promises', 'todos'];

/** Storage persists between tests in a file: start every test from empty tables. */
export async function reset(): Promise<void> {
  await testEnv.DB.batch(TABLES.map((t) => testEnv.DB.prepare(`DELETE FROM ${t}`)));
}

/** Distinct fake mobiles built at runtime, so no literal customer-like number sits in the repo. */
export const fakeMobile = (n: number): string => `90000${String(n).padStart(5, '0')}`;

export function policyRow(o: Partial<PolicyRow> = {}): PolicyRow {
  return {
    policy_no: 'P/1', mobile: '9876543210', name: 'Test Customer', product: 'Family Health Optima',
    premium: '25000', sum_insured: '500000', cumulative_bonus: '', addon_premium: '', members: '[]',
    to_date: '2026-12-29', renewed: 0, renewed_seen_at: null, cycle_attempts: 0, next_try_at: null,
    last_slot: null, batch_id: null, synced_at: '2026-12-19T03:00:00.000Z', ...o,
  };
}

export function contactRow(o: Partial<ContactRow> = {}): ContactRow {
  return {
    mobile: '9876543210', display_name: 'Test Customer', preferred_language: null, language_source: 'learned',
    streak_language: null, streak_count: 0, call_consent: 'yes', do_not_call: 0, dnc_reason: '', dnc_at: null,
    wrong_number: 0, family_ok: 0, dad_says_paid_at: null, answered_morning: 0, answered_lunch: 0,
    answered_evening: 0, updated_at: '2026-12-19T03:00:00.000Z', ...o,
  };
}

export function callRowOf(o: Partial<CallRow> = {}): CallRow {
  return {
    id: 'c1', batch_id: 'b1', kind: 'customer', mobile: '9876543210', policy_nos: '["P/1"]', sarvam_attempt_id: 'a1',
    dialled_number: 'x', placed_at: '2026-12-21T05:00:00.000Z', result_at: '2026-12-21T05:02:00.000Z', connected: 1,
    duration_sec: 60, disposition: 'will_pay', language: 'kn', summary: '', extracted: null, transcript: '',
    needs_review: 0, retry_of: null, slot: 'morning', try_no: 1, ...o,
  };
}
