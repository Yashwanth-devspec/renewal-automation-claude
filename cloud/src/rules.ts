import { indianMobile } from './sarvam';
import { addDays, daysBetween, istDate, resolveSpokenDate, slotOf, slotStart } from './time';
import type { CallResult, ContactRow, Disposition, PolicyRow, PromiseRow, Settings, Slot, TodoRow } from './types';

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

// ---------------------------------------------------------------- applying a call result

export interface Effects {
  contact: Partial<ContactRow>;
  promises: Omit<PromiseRow, 'id' | 'created_at'>[];
  todos: { kind: TodoRow['kind']; policy_no: string | null; detail: string }[];
  needsReview: boolean;
  nextTry: { at: string; slot: Slot } | null;
}

export interface CallMoment {
  at: Date;
  slot: Slot;
  tryNo: number;
  /** Slots of this cycle's earlier tries, oldest first (not counting this one). */
  tried?: Slot[];
}

export type RetryKind = 'no_answer' | 'busy' | 'switched_off' | 'dropped' | 'vague' | 'callback';

const RETRY_ORDER: readonly Slot[] = ['evening', 'lunch', 'morning'];
const BEST_ORDER: readonly Slot[] = ['morning', 'lunch', 'evening'];
const WINDOW_OPEN_MIN = 10 * 60;
const WINDOW_CLOSE_MIN = 19 * 60;
const DROPPED_CUTOFF_MIN = 18 * 60;
const MIN_MS = 60_000;

const answeredKey = (s: Slot) => `answered_${s}` as const;

export function bestSlot(c: ContactRow): Slot {
  let best: Slot = 'morning';
  for (const s of BEST_ORDER) if (c[answeredKey(s)] > c[answeredKey(best)]) best = s;
  return best;
}

/** First slot not yet tried this cycle (evening → lunch → morning); if all were, the one tried longest ago. */
function pickSlot(call: CallMoment): Slot {
  const history = [...(call.tried ?? []), call.slot];
  const untried = RETRY_ORDER.find((s) => !history.includes(s));
  if (untried) return untried;
  return [...BEST_ORDER].sort((a, b) => history.lastIndexOf(a) - history.lastIndexOf(b))[0];
}

const istMinutesOf = (d: Date): number => {
  const s = new Date(d.getTime() + 330 * MIN_MS);
  return s.getUTCHours() * 60 + s.getUTCMinutes();
};

/** A requested time moved into the calling window: early → 10:00 that day, late → 10:00 the next day. */
function clampToWindow(d: Date): Date {
  const m = istMinutesOf(d);
  const day = istDate(d);
  const opening = (ymd: string) => new Date(slotStart(ymd, 'morning').getTime() - 30 * MIN_MS);
  if (m < WINDOW_OPEN_MIN) return opening(day);
  if (m >= WINDOW_CLOSE_MIN) return opening(addDays(day, 1));
  return d;
}

/** When to try again, or null when the cycle has no try left before the due date. */
export function nextTry(kind: RetryKind, call: CallMoment, dueYmd: string,
  callbackAt?: string | null): { at: string; slot: Slot } | null {
  if (call.tryNo >= MAX_TRIES) return null;
  const today = istDate(call.at);
  let day: string;
  let slot: Slot;
  if (kind === 'callback' && callbackAt && !Number.isNaN(Date.parse(callbackAt))) {
    const when = clampToWindow(new Date(callbackAt));
    if (when.getTime() <= call.at.getTime() || istDate(when) > dueYmd) return null;
    return { at: when.toISOString(), slot: slotOf(when) ?? 'morning' };
  }
  if (kind === 'dropped' && istMinutesOf(call.at) < DROPPED_CUTOFF_MIN) {
    const when = new Date(call.at.getTime() + 60 * MIN_MS);
    return { at: when.toISOString(), slot: slotOf(when) ?? call.slot };
  }
  if (kind === 'vague') {
    day = addDays(today, 3);
    slot = call.slot;
  } else {
    // no_answer, busy, switched_off, a late drop, or a callback without a time
    day = addDays(today, call.tryNo === 1 ? 1 : 3);
    slot = pickSlot(call);
  }
  if (day > dueYmd) day = addDays(dueYmd, -1);
  const when = slotStart(day, slot);
  if (when.getTime() <= call.at.getTime()) return null;
  return { at: when.toISOString(), slot };
}

const UNREACHED: ReadonlySet<Disposition> = new Set(['no_answer', 'busy', 'switched_off', 'dropped']);
const TO_DAD: Partial<Record<Disposition, string>> = {
  wants_human: 'wants to speak to you',
  not_renewing: 'says they will not renew',
  complaint: 'has a complaint',
  needs_human: 'needs you to call',
  question_for_advisor: 'has a question',
};

function learnLanguage(r: CallResult, c: ContactRow): Partial<ContactRow> {
  const heard = r.language;
  if (!heard || c.language_source === 'manual') return {};
  const reset = { streak_language: null, streak_count: 0 };
  if (!c.preferred_language || r.explicitLanguageRequest) {
    return c.preferred_language === heard && !c.streak_count ? {} : { preferred_language: heard, ...reset };
  }
  if (heard === c.preferred_language) return c.streak_count ? reset : {};
  const count = c.streak_language === heard ? c.streak_count + 1 : 1;
  return count >= 2 ? { preferred_language: heard, ...reset } : { streak_language: heard, streak_count: count };
}

/** What one call result changes. Pure: Task 8 writes the effects to D1. */
export function applyResult(r: CallResult, contact: ContactRow, policies: PolicyRow[], call: CallMoment): Effects {
  const e: Effects = { contact: {}, promises: [], todos: [], needsReview: false, nextTry: null };
  const name = contact.display_name || policies[0]?.name || contact.mobile;
  const onePolicy = policies.length === 1 ? policies[0].policy_no : null;
  const due = policies.map((p) => p.to_date).sort()[0] ?? istDate(call.at);
  const toDad = (detail: string, policyNo: string | null = onePolicy) =>
    e.todos.push({ kind: 'call_back_dad', policy_no: policyNo, detail });
  const notices = () => {
    for (const p of policies) {
      if (!e.todos.some((t) => t.kind === 'send_notice' && t.policy_no === p.policy_no)) {
        e.todos.push({ kind: 'send_notice', policy_no: p.policy_no, detail: `Send the renewal notice to ${name}` });
      }
    }
  };

  if (!r.confident) {
    e.needsReview = true;
    e.todos.push({ kind: 'review_result', policy_no: onePolicy, detail: `Check the call with ${name}: ${r.summary}`.trim() });
    return e;
  }

  if (r.connected) {
    e.contact[answeredKey(call.slot)] = contact[answeredKey(call.slot)] + 1;
    Object.assign(e.contact, learnLanguage(r, contact));
  }

  const d = r.disposition;
  const retry = (kind: RetryKind) => {
    e.nextTry = nextTry(kind, call, due, r.callbackAt);
    if (e.nextTry) return;
    if (UNREACHED.has(d)) {
      notices();
      toDad(`Couldn't reach ${name} after ${call.tryNo} ${call.tryNo === 1 ? 'try' : 'tries'}`);
    } else if (kind === 'callback') {
      toDad(`${name} asked to be called back${r.callbackAt ? ` at ${r.callbackAt}` : ''} — no try left before the due date`);
    }
  };

  if (d === 'will_pay') {
    const callDay = istDate(call.at);
    const date = r.promisedDate ?? (r.promisedDateText ? resolveSpokenDate(r.promisedDateText, callDay) : null);
    for (const p of policies) {
      const after = date !== null && date > p.to_date ? 1 : 0;
      e.promises.push({ policy_no: p.policy_no, promised_date: date, after_expiry: after, source: 'call',
        source_call_id: null, state: 'open' });
      if (after) toDad(`${name} promised after expiry: will pay on ${date}, due ${p.to_date}`, p.policy_no);
    }
    if (date === null) retry('vague');
  } else if (d === 'send_notice') {
    notices();
  } else if (d === 'callback_requested' || d === 'not_policyholder') {
    retry('callback');
  } else if (UNREACHED.has(d)) {
    retry(d as RetryKind);
  } else if (TO_DAD[d]) {
    const qs = r.questions.length ? `: ${r.questions.join(' / ')}` : r.summary ? ` — ${r.summary}` : '';
    toDad(`${name} ${TO_DAD[d]}${qs}`);
    if (d === 'complaint') Object.assign(e.contact, { do_not_call: 1, dnc_reason: 'complaint' });
  } else if (d === 'wrong_number') {
    e.contact.wrong_number = 1;
    e.todos.push({ kind: 'verify_number', policy_no: onePolicy, detail: `Wrong number for ${name}: check the mobile` });
  }

  if (r.whatsappRequested) notices();
  if ((d === 'do_not_call' || r.dncRequested) && !e.contact.do_not_call) {
    Object.assign(e.contact, { do_not_call: 1, dnc_reason: 'customer' });
  }
  if (e.contact.do_not_call || e.contact.wrong_number) e.nextTry = null;
  return e;
}
