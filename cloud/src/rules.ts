import { indianMobile } from './sarvam';
import { addDays, daysBetween, istDate, parseCallbackAt, resolveSpokenDate, slotOf, slotStart, weekdayLabel } from './time';
import type { CallResult, CallRow, ContactRow, Disposition, PaymentContext, PolicyRow, PromiseRow, Settings, Slot, TodoRow } from './types';

export type Exclusion = 'renewed' | 'do_not_call' | 'wrong_number' | 'own_number' | 'invalid_mobile'
  | 'advisor_pending' | 'call_status_unknown' | 'shared_mobile' | 'no_consent' | 'stopped' | 'dad_says_paid' | 'claims_paid' | 'open_promise'
  | 'past_due' | 'too_early' | 'answered' | 'greeting_cuts' | 'attempts';

export interface CallableCtx {
  /** Promised date (YYYY-MM-DD) of the policy's latest open promise. */
  openPromiseDate: string | null;
  /** When the customer last said "already paid" on a call (ISO). */
  claimsPaidAt: string | null;
  /** When the portal last showed this policy (ISO). */
  lastSyncAt: string;
  /** Policies on this mobile belong to different people (a broker's or office number): never call it. */
  sharedMobile?: boolean;
  advisorPending?: boolean;
  unresolvedCall?: boolean;
  wrongNumberPending?: boolean;
  /** The customer gave a clear answer in this renewal. */
  answered?: boolean;
  /** Something from that answer is still open: a review, or a notice to send. */
  answerOpen?: boolean;
  /** Calls picked up but ended during the greeting, not counting the agent ending it or voicemail. */
  greetingCuts?: number;
}

const nameWords = (n: string): Set<string> => new Set(n.toUpperCase().replace(/[^A-Z ]/g, ' ').split(/\s+/).filter(Boolean));

/** True when the names can't be one person: neither name's words are all contained in the other's. */
export function differentPeople(names: string[]): boolean {
  const sets = names.map(nameWords).filter((w) => w.size);
  const within = (a: Set<string>, b: Set<string>) => [...a].every((w) => b.has(w));
  return sets.some((a, i) => sets.slice(i + 1).some((b) => !within(a, b) && !within(b, a)));
}

/** Tries the system makes by itself in one renewal. */
export const AUTO_TRIES = 3;
/** With the extra tries only the operator can choose. */
export const MAX_TRIES = 5;
/** After this many cut greetings another AI call only annoys: Dad calls instead. */
export const MAX_GREETING_CUTS = 2;
export const MAX_CALLS_A_DAY = 2;
const SAME_DAY_GAP_MS = 3 * 3600_000;
export const FIRST_CALL_DAYS = 10;
/** A "paid" claim is believed until a sync this many days later still shows the policy unpaid. */
const CLAIM_GRACE_DAYS = 3;
const DAY_MS = 86_400_000;

/** 10-digit form of a valid Indian mobile; otherwise the bare digits, so bad numbers stay visible. */
export function normMobile(raw: string): string {
  const m = indianMobile(raw);
  return m ? m.slice(2) : (raw || '').replace(/\D/g, '');
}

/** Work authorised by this batch, independent of the renewal-cycle attempt counter.
 * A new approved batch can request another attempt without resetting the lifetime
 * cycle count. A completed/current submission still needs an explicit booked retry.
 * Planned work past AUTO_TRIES is always an extra try the operator chose: createBatch refuses it otherwise. */
export function batchWork(p: PolicyRow, attemptedInBatch: boolean, test: boolean): 'planned' | 'retry' | null {
  if (test) return attemptedInBatch ? null : 'planned';
  if (p.calls_stopped_at || p.cycle_attempts >= MAX_TRIES) return null;
  if (p.next_try_at) return 'retry';
  return attemptedInBatch ? null : 'planned';
}

/** Why this policy must not be called today, or null when it may be. Checks run in Exclusion order. */
export function callable(p: PolicyRow, c: ContactRow, ctx: CallableCtx, todayYmd: string,
  s: Settings, opts: { allowPastDue?: boolean; extra?: boolean } = {}): Exclusion | null {
  if (p.renewed) return 'renewed';
  if (c.do_not_call) return 'do_not_call';
  if (c.wrong_number || ctx.wrongNumberPending) return 'wrong_number';
  if (ctx.unresolvedCall) return 'call_status_unknown';
  if (ctx.advisorPending) return 'advisor_pending';
  const mobile = indianMobile(p.mobile);
  if (mobile && s.ownNumbers.some((n) => indianMobile(n) === mobile)) return 'own_number';
  if (!mobile) return 'invalid_mobile';
  if (ctx.sharedMobile && !c.family_ok) return 'shared_mobile';   // unless marked "same family"
  if (s.consentRequired && c.call_consent !== 'yes') return 'no_consent';
  if (p.calls_stopped_at) return 'stopped';
  const synced = Date.parse(ctx.lastSyncAt) || 0;
  if (c.dad_says_paid_at && !(synced > Date.parse(c.dad_says_paid_at))) return 'dad_says_paid';
  if (ctx.claimsPaidAt && synced < Date.parse(ctx.claimsPaidAt) + CLAIM_GRACE_DAYS * DAY_MS) return 'claims_paid';
  if (ctx.openPromiseDate && ctx.openPromiseDate >= todayYmd) return 'open_promise';
  const days = daysBetween(todayYmd, p.to_date);
  const usedAuto = p.cycle_attempts >= AUTO_TRIES;
  if (days < 0 && (!opts.allowPastDue || usedAuto)) return 'past_due';
  if (days > FIRST_CALL_DAYS) return 'too_early';
  // An answer is followed up, not repeated. A promise whose day has passed reopens the conversation.
  const promisePassed = ctx.openPromiseDate !== null && ctx.openPromiseDate < todayYmd;
  if (ctx.answered && !promisePassed && (ctx.answerOpen || usedAuto)) return 'answered';
  if ((ctx.greetingCuts ?? 0) >= MAX_GREETING_CUTS) return 'greeting_cuts';
  if (p.cycle_attempts >= (opts.extra ? MAX_TRIES : AUTO_TRIES)) return 'attempts';
  return null;
}

/** When a customer missed earlier today may be called once more, or null when it must wait for another day.
 * Only for a policy due today or tomorrow: there is no other day left. */
export function sameDayReadyAt(placedAt: Date, dueYmd: string): Date | null {
  const day = istDate(placedAt);
  if (dueYmd !== day && dueYmd !== addDays(day, 1)) return null;
  const ready = new Date(Math.max(slotStart(day, 'evening').getTime(), placedAt.getTime() + SAME_DAY_GAP_MS));
  return istDate(ready) === day && istMinutesOf(ready) < WINDOW_CLOSE_MIN ? ready : null;
}

/** Today's calls to one mobile, oldest first. */
export interface TodayCall { placed_at: string; missed: boolean; waiting?: boolean }

/** Whether today's earlier calls stop another one now; `readyAt` is when a second call is allowed, if at all today. */
export function heldToday(today: TodayCall[], dueYmd: string, now: Date): { readyAt: Date | null } | null {
  if (!today.length) return null;
  const readyAt = today.length < MAX_CALLS_A_DAY && today[0].missed ? sameDayReadyAt(new Date(today[0].placed_at), dueYmd) : null;
  return readyAt && readyAt.getTime() <= now.getTime() ? null : { readyAt };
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
  /** Earlier calls to this mobile on the same day. */
  earlierToday?: number;
  /** Earlier calls this cycle that ended during the greeting. */
  greetingCuts?: number;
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
  if (call.tryNo >= AUTO_TRIES) return null;
  const today = istDate(call.at);
  let day: string;
  let slot: Slot;
  const asked = kind === 'callback' && callbackAt ? parseCallbackAt(callbackAt, call.at) : null;
  if (asked) {
    const when = clampToWindow(asked);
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
    const missed = kind === 'no_answer' || kind === 'busy' || kind === 'switched_off';
    const again = missed && !call.earlierToday ? sameDayReadyAt(call.at, dueYmd) : null;
    if (again) return { at: again.toISOString(), slot: 'evening' };
    // A second call on the same day must not cost the next day's try.
    day = addDays(today, call.tryNo === 1 || call.earlierToday ? 1 : 3);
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

const CONDITIONAL_COMMITMENT_RE = /\b(after|once|before paying|subject to|depends? on|depending on|clarif\w*|confirm\w*\s+(?:the\s+)?(?:benefit|add[- ]?on|coverage|premium|bonus|duration|detail)|will decide|might pay|may pay|want(?:s)? to\s+(?:check|ask|clarify|confirm)\b.*\b(?:before|first)|if\b.*\b(?:clarif|confirm|check|reduce|discount|cover))\b/i;
const ADVISOR_PREFERENCE_RE = /\b(?:speak|talk|call|discuss|check)\s+(?:with|to)\s+(?:shiva|advisor|agent|sir|dad)\b|\b(?:shiva\s+sir|advisor)\b.*\b(?:speak|talk|call|handle|personally)\b/i;

function isConditionalCommitment(r: CallResult): boolean {
  const advisorDisp = ['question_for_advisor', 'wants_human', 'needs_human'].includes(r.disposition);
  if (!r.questions.length && !advisorDisp) return false;
  return advisorDisp || CONDITIONAL_COMMITMENT_RE.test(`${r.summary} ${r.questions.join(' ')}`);
}

function isAdvisorCallbackPreference(r: CallResult): boolean {
  return ADVISOR_PREFERENCE_RE.test(`${r.summary} ${r.questions.join(' ')}`);
}

function paymentCtxFor(r: CallResult, key?: string): PaymentContext {
  if (key && r.policyPaymentContexts?.[key]) return r.policyPaymentContexts[key];
  return r.paymentContext ?? 'unspecified';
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

  const optedOut = r.dncRequested || r.disposition === 'do_not_call'
    || Object.values(r.policyDispositions ?? {}).includes('do_not_call');
  if (optedOut) Object.assign(e.contact, { do_not_call: 1, dnc_reason: r.connected ? 'customer' : 'restricted' });
  // A definite wrong-number outcome must prevent further calls even when identity was not confirmed.
  if (!optedOut && r.disposition === 'wrong_number') {
    e.contact.wrong_number = 1;
    e.todos.push({ kind: 'verify_number', policy_no: onePolicy, detail: `Wrong number for ${name}: check the mobile` });
    return e;
  }
  const hasPerPolicy = Boolean(r.policyDispositions && Object.keys(r.policyDispositions).length > 0);
  // A clear request for human help is actionable without assuming a payment commitment,
  // unless per-policy outcomes also carry an independent confirmed commitment.
  if (r.greetingDisconnect && !optedOut && r.disposition !== 'wrong_number') {
    e.needsReview = true;
    e.todos.push({
      kind: 'review_result',
      policy_no: onePolicy,
      detail: `Incomplete greeting-only disconnect for ${name}: ${r.summary || 'Disconnected during greeting before reminder completed'}`.trim(),
    });
    const cuts = (call.greetingCuts ?? 0) + 1;
    if (cuts >= MAX_GREETING_CUTS) {
      e.todos.push({ kind: 'not_reached', policy_no: onePolicy,
        detail: `${name} picked up ${cuts} times but the call ended during the greeting. Please call them yourself` });
    }
    return e;
  }
  const callPayCtx = paymentCtxFor(r);
  if (!optedOut && !hasPerPolicy && r.connected && r.disposition === 'not_policyholder' && isAdvisorCallbackPreference(r)) {
    toDad(`${name} wants to speak with advisor Shiva: ${r.summary || r.questions.join(' / ') || 'Advisor follow-up requested'}`);
    return e;
  }
  if (!optedOut && !hasPerPolicy && r.connected && (callPayCtx === 'advisor_transfer_reported' || callPayCtx === 'payment_help_requested')) {
    const label = callPayCtx === 'advisor_transfer_reported' ? 'Payment verification' : 'Payment assistance';
    const fallback = callPayCtx === 'advisor_transfer_reported'
      ? 'Customer reported transferring premium to advisor. Policy remains unrenewed until portal-confirmed.'
      : 'Customer requested help with how to pay.';
    toDad(`${label} — ${name}: ${[r.questions.join(' / '), r.summary].filter(Boolean).join(' — ') || fallback}`);
    return e;
  }
  if (!optedOut && !hasPerPolicy && r.connected && r.nameConfirmed && ['question_for_advisor', 'wants_human', 'needs_human'].includes(r.disposition)) {
    toDad(`${name}: ${[r.questions.join(' / '), r.summary].filter(Boolean).join(' — ') || 'Needs clarification from the advisor'}`);
    return e;
  }
  if (!r.confident) {
    e.needsReview = true;
    e.todos.push({ kind: 'review_result', policy_no: onePolicy, detail: `Check the call with ${name}: ${r.summary || 'No usable conversation result; inspect the transcript'}`.trim() });
    return e;
  }

  if (optedOut) return e;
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
      e.todos.push({ kind: 'not_reached', policy_no: onePolicy,
        detail: `Couldn't reach ${name} after ${call.tryNo} ${call.tryNo === 1 ? 'try' : 'tries'}` });
    } else if (kind === 'callback') {
      toDad(`${name} asked to be called back${r.callbackAt ? ` at ${r.callbackAt}` : ''} — no try left before the due date`);
    }
  };

  const perPolicy = r.policyDispositions;
  if (perPolicy && (d === 'will_pay' || d === 'already_paid' || policies.length > 1 || Object.keys(perPolicy).length > 0)
      && !UNREACHED.has(d) && !['complaint', 'wrong_number', 'not_policyholder'].includes(d)) {
    // A mixed call cannot safely use a single date or retry for every policy.
    // Validate policy identifiers strictly against the policies in this call; never guess by product name.
    const validKeys = new Set(policies.map((p) => p.policy_no.replace(/\s+/g, '')));
    const unrecognized = Object.keys(perPolicy).filter((k) => !validKeys.has(k));
    const callDay = istDate(call.at);
    const allPromised = policies.every(p => perPolicy[p.policy_no.replace(/\s+/g, '')] === 'will_pay');
    const otherPolicyNeedsAdvisor = Object.values(perPolicy).some((out) => out && Boolean(TO_DAD[out]))
      || Object.values(r.policyPaymentContexts ?? {}).some((pc) => pc === 'advisor_transfer_reported' || pc === 'payment_help_requested');
    const conditionalCall = !otherPolicyNeedsAdvisor && isConditionalCommitment(r);
    let addedPerPolicyDadTodo = false;
    for (const p of policies) {
      const key = p.policy_no.replace(/\s+/g, '');
      const outcome = perPolicy[key];
      const pCtx = paymentCtxFor(r, key);
      if (pCtx === 'advisor_transfer_reported') {
        toDad(`Payment verification — ${name} (${p.product || p.policy_no}): ${r.summary || 'Customer reported transfer to advisor; verify receipt and wait for portal renewal.'}`, p.policy_no);
        addedPerPolicyDadTodo = true;
        continue;
      }
      if (pCtx === 'payment_help_requested') {
        toDad(`Payment assistance — ${name} (${p.product || p.policy_no}): ${r.questions.join(' / ') || r.summary || 'Customer asked how to pay.'}`, p.policy_no);
        addedPerPolicyDadTodo = true;
        continue;
      }
      if (outcome === 'already_paid' || pCtx === 'insurer_payment_reported') continue; // loadPolicyFacts tracks this claim separately from verified renewals
      if (outcome === 'send_notice') {
        e.todos.push({ kind: 'send_notice', policy_no: p.policy_no, detail: 'Send renewal notice to ' + name });
        continue;
      }
      if (outcome === 'will_pay') {
        const spoken = r.promisedDates[key] || (allPromised ? r.promisedDateText : null);
        const date = spoken ? resolveSpokenDate(spoken, callDay) : null;
        if (date && !conditionalCall) {
          const after = date > p.to_date ? 1 : 0;
          e.promises.push({ policy_no: p.policy_no, promised_date: date, after_expiry: after,
            source: 'call', source_call_id: null, state: 'open' });
          if (after) toDad(name + ' promised after expiry: ' + date, p.policy_no);
          continue;
        }
        if (conditionalCall || r.questions.length || pCtx === 'advisor_transfer_planned') {
          const note = date ? ` (tentative date: ${date})` : '';
          const prefix = pCtx === 'advisor_transfer_planned' ? 'Transfer planned — ' : '';
          toDad(`${prefix}${name} (${p.product || p.policy_no})${note}: ${r.questions.join(' / ') || r.summary || 'Needs clarification before paying'}`, p.policy_no);
          addedPerPolicyDadTodo = true;
          continue;
        }
        // They said yes but gave no day we can read: keep the promise and show it as undated, with what they said.
        e.promises.push({ policy_no: p.policy_no, promised_date: null, after_expiry: 0, source: 'call', source_call_id: null, state: 'open' });
        continue;
      }
      if (outcome && TO_DAD[outcome]) {
        const detail = r.questions.length ? r.questions.join(' / ') : (r.summary || TO_DAD[outcome]!);
        toDad(`${name} (${p.product || p.policy_no}): ${detail}`, p.policy_no);
        addedPerPolicyDadTodo = true;
        if (outcome === 'complaint') Object.assign(e.contact, { do_not_call: 1, dnc_reason: 'complaint' });
        continue;
      }
      if (outcome === 'wrong_number') {
        e.contact.wrong_number = 1;
        e.todos.push({ kind: 'verify_number', policy_no: p.policy_no, detail: `Wrong number for ${name}: check the mobile` });
        continue;
      }
      e.needsReview = true;
      const badRef = !outcome && unrecognized.length ? ` (unrecognized ref: ${unrecognized.join(', ')})` : '';
      e.todos.push({ kind: 'review_result', policy_no: p.policy_no,
        detail: `Check ${outcome || 'missing outcome'} for ${p.policy_no}${badRef}: ${r.summary}`.trim() });
    }
    // Asked for a day once more only when that is all this call left open.
    if (e.promises.length === policies.length && e.promises.every((p) => !p.promised_date)) retry('vague');
    if (!addedPerPolicyDadTodo && (r.questions.length || d === 'callback_requested' || TO_DAD[d])) {
      toDad(r.questions.join(' / ') || r.summary || `${name} needs advisor follow-up`);
    }
    if (r.whatsappRequested && !Object.values(perPolicy).includes('send_notice')) notices();
    return e;
  }
  if (callPayCtx === 'insurer_payment_reported') {
    if (r.questions.length) toDad(`${name} asked: ${r.questions.join(' / ')}`);
    if (r.whatsappRequested) notices();
    return e;
  }
  if (d === 'will_pay') {
    const callDay = istDate(call.at);
    const common = r.promisedDate ?? (r.promisedDateText ? resolveSpokenDate(r.promisedDateText, callDay) : null);
    let anyDate = false;
    const pendingPromises: Omit<PromiseRow, 'id' | 'created_at'>[] = [];
    for (const p of policies) {
      const own = r.promisedDates?.[p.policy_no.replace(/\s+/g, '')];
      const date = (own ? resolveSpokenDate(own, callDay) : null) ?? common;
      if (date) anyDate = true;
      const after = date !== null && date > p.to_date ? 1 : 0;
      pendingPromises.push({ policy_no: p.policy_no, promised_date: date, after_expiry: after, source: 'call',
        source_call_id: null, state: 'open' });
      if (after) toDad(`${name} promised after expiry: will pay on ${date}, due ${p.to_date}`, p.policy_no);
    }
    if (isConditionalCommitment(r) || (!anyDate && (r.questions.length || callPayCtx === 'advisor_transfer_planned'))) {
      // Conditional payment intention requiring advisor clarification: create follow-up, NOT a false promise.
      const mentioned = pendingPromises.map((p) => p.promised_date).find(Boolean);
      const note = mentioned ? ` (tentative date: ${mentioned})` : '';
      const prefix = callPayCtx === 'advisor_transfer_planned' ? 'Transfer planned — ' : '';
      toDad(`${prefix}${name}${note}: ${r.questions.join(' / ') || r.summary || 'Needs clarification before paying'}`);
      if (r.whatsappRequested) notices();
      return e;
    }
    e.promises.push(...pendingPromises);
    if (!anyDate) retry('vague');
  } else if (d === 'send_notice') {
    notices();
  } else if (d === 'callback_requested' && isAdvisorCallbackPreference(r)) {
    toDad(`${name} wants to speak with advisor Shiva: ${r.summary || r.questions.join(' / ') || 'Advisor follow-up requested'}`);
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

  if (r.questions.length && !TO_DAD[d]) toDad(`${name} asked: ${r.questions.join(' / ')}`);
  if (r.whatsappRequested) notices();
  if (e.contact.do_not_call || e.contact.wrong_number) e.nextTry = null;
  return e;
}

// ---------------------------------------------------------------- what the agent may say when asked

/** Whole rupees with Indian digit grouping: 500000 → '₹5,00,000'. Non-numbers → ''. */
export function inr(v: string | number): string {
  const n = typeof v === 'number' ? v : Number(String(v).replace(/[,₹\s]/g, ''));
  if (String(v).trim() === '' || !Number.isFinite(n)) return '';
  const digits = String(Math.round(Math.abs(n)));
  const last3 = digits.slice(-3);
  const rest = digits.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',');
  return `${n < 0 ? '-' : ''}₹${rest ? `${rest},` : ''}${last3}`;
}

const RELATION: Record<string, string> = {
  SPOUSE: 'spouse', WIFE: 'wife', HUSBAND: 'husband', SON: 'son', DAUGHTER: 'daughter', FATHER: 'father',
  MOTHER: 'mother', 'FATHER IN LAW': 'father-in-law', 'MOTHER IN LAW': 'mother-in-law', BROTHER: 'brother', SISTER: 'sister',
};
const joinAnd = (xs: string[]): string => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`);
const amount = (v: string): number => Number(String(v).replace(/[,₹\s]/g, '')) || 0;

const productName = (p: PolicyRow): string => (p.product.trim()
  ? p.product.trim().toLowerCase().replace(/(^|\s)(\p{L})/gu, (_, a: string, b: string) => a + b.toUpperCase()) : 'Health Insurance Policy');

/** Who is covered and for how much: "covers you and your spouse; sum insured ₹5,00,000". `self` = the
 * policyholder is the person on the phone; otherwise no "you"/"your" and no relationship to the caller is implied. */
function coverage(p: PolicyRow, self: boolean): string {
  let rels: string[] = [];
  try { rels = (JSON.parse(p.members) as unknown[]).map((r) => String(r).toUpperCase().replace(/_/g, ' ')); } catch { /* none */ }
  const holder = rels.includes('SELF');
  const counts = new Map<string, number>();
  for (const r of rels.filter((x) => x !== 'SELF')) counts.set(r, (counts.get(r) ?? 0) + 1);
  const others = [...counts].map(([r, n]) => {
    const word = RELATION[r] ?? r.toLowerCase();
    return n > 1 ? `${n} ${word}s` : word;
  });
  if (others.length && self) others[0] = `your ${others[0]}`;
  else if (others.length && !holder) others[0] = `the policyholder's ${others[0]}`;
  const who = [...(holder ? [self ? 'you' : 'the policyholder'] : []), ...others];
  const parts: string[] = [];
  if (who.length) parts.push(`covers ${joinAnd(who)}`);
  const si = amount(p.sum_insured);
  const bonus = amount(p.cumulative_bonus);
  if (si) parts.push(bonus ? `sum insured ${inr(si)} + no-claim bonus ${inr(bonus)} = total cover ${inr(si + bonus)}`
    : `sum insured ${inr(si)}`);
  let text = parts.join('; ');
  if (amount(p.addon_premium) > 0) text += `${text ? '. ' : ''}Includes add-on cover`;
  return text;
}

/** One or two sentences of policy facts, spoken only when the customer asks. */
export function policyFacts(p: PolicyRow, self = true): string {
  const c = coverage(p, self);
  return c ? `${productName(p)}: ${c}.` : `${productName(p)}.`;
}

const relativeDay = (todayYmd: string, ymd: string): string => {
  const d = daysBetween(todayYmd, ymd);
  return d === 0 ? 'today' : d === 1 ? 'tomorrow' : d === -1 ? 'yesterday' : d > 1 ? `in ${d} days` : `${-d} days ago`;
};

/** {{policies}} line: holder, product, number, renewal date and premium. */
export function policyLine(p: PolicyRow): string {
  return `${holderName(p)} — ${productName(p)}, policy no. ${p.policy_no}, renewal date ${weekdayLabel(p.to_date)}, `
    + `premium ${inr(p.premium) || p.premium}`;
}

/** {{policy_facts}} line: the verified renewal facts, then what the policy covers. */
export function factLine(p: PolicyRow, self: boolean, todayYmd: string): string {
  const c = coverage(p, self);
  const facts = `${holderName(p)} — ${productName(p)}: renewal date ${weekdayLabel(p.to_date)} (${relativeDay(todayYmd, p.to_date)}), `
    + `premium ${inr(p.premium) || p.premium}.`;
  return c ? `${facts} ${c.charAt(0).toUpperCase()}${c.slice(1)}.` : facts;
}

/** Sum of the premiums, or '' when any premium is not a number (never guessed). */
export function totalPremium(ps: PolicyRow[]): string {
  const nums = ps.map((p) => Number(String(p.premium).replace(/[,₹\s]/g, '')));
  return ps.length && nums.every((n) => String(n) !== '' && Number.isFinite(n) && n > 0) ? inr(nums.reduce((a, b) => a + b, 0)) : '';
}

const holderName = (p: PolicyRow): string => p.name.toLowerCase().replace(/(^|[\s.])(\p{L})/gu, (_, a: string, b: string) => a + b.toUpperCase());

/** A customer call placed in test mode: it rang the test number, not the customer. */
export const isTestCall = (c: Pick<CallRow, 'mobile' | 'dialled_number'>): boolean =>
  normMobile(c.dialled_number ?? '') !== normMobile(c.mobile);
