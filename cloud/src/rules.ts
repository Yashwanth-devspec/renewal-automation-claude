import { indianMobile } from './sarvam';
import { daysBetween } from './time';
import type { ContactRow, PolicyRow, Settings } from './types';

export type Exclusion = 'renewed' | 'do_not_call' | 'wrong_number' | 'own_number' | 'invalid_mobile'
  | 'no_consent' | 'attempts' | 'dad_says_paid' | 'claims_paid' | 'open_promise' | 'past_due' | 'too_early';

export interface CallableCtx {
  /** Promised date (YYYY-MM-DD) of the policy's latest open promise. */
  openPromiseDate: string | null;
  /** When the customer last said "already paid" on a call (ISO). */
  claimsPaidAt: string | null;
  /** When the laptop last synced this policy (ISO). */
  lastSyncAt: string;
}

export const MAX_TRIES = 3;
export const FIRST_CALL_DAYS = 10;
/** A "paid" claim is believed until a sync this many days later still shows the policy unpaid. */
const CLAIM_GRACE_DAYS = 3;
const DAY_MS = 86_400_000;

/** 10-digit form of a valid Indian mobile; otherwise the bare digits, so bad numbers stay visible. */
export function normMobile(raw: string): string {
  const m = indianMobile(raw);
  return m ? m.slice(2) : (raw || '').replace(/\D/g, '');
}

/** Why this policy must not be called today, or null when it may be. Checks run in Exclusion order. */
export function callable(p: PolicyRow, c: ContactRow, ctx: CallableCtx, todayYmd: string,
  s: Settings, opts: { allowPastDue?: boolean } = {}): Exclusion | null {
  if (p.renewed) return 'renewed';
  if (c.do_not_call) return 'do_not_call';
  if (c.wrong_number) return 'wrong_number';
  const mobile = indianMobile(p.mobile);
  if (mobile && s.ownNumbers.some((n) => indianMobile(n) === mobile)) return 'own_number';
  if (!mobile) return 'invalid_mobile';
  if (s.consentRequired && c.call_consent !== 'yes') return 'no_consent';
  if (p.cycle_attempts >= MAX_TRIES) return 'attempts';
  const synced = Date.parse(ctx.lastSyncAt) || 0;
  if (c.dad_says_paid_at && !(synced > Date.parse(c.dad_says_paid_at))) return 'dad_says_paid';
  if (ctx.claimsPaidAt && synced < Date.parse(ctx.claimsPaidAt) + CLAIM_GRACE_DAYS * DAY_MS) return 'claims_paid';
  if (ctx.openPromiseDate && ctx.openPromiseDate >= todayYmd) return 'open_promise';
  const days = daysBetween(todayYmd, p.to_date);
  if (days < 0 && !opts.allowPastDue) return 'past_due';
  if (days > FIRST_CALL_DAYS) return 'too_early';
  return null;
}
