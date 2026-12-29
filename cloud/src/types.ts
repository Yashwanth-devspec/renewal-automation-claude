export type Lang = 'kn' | 'te' | 'hi' | 'en';
export const LANGS: readonly Lang[] = ['kn', 'te', 'hi', 'en'];

export type Slot = 'morning' | 'lunch' | 'evening';

export type Disposition =
  | 'will_pay' | 'already_paid' | 'send_notice' | 'callback_requested'
  | 'no_answer' | 'busy' | 'switched_off' | 'dropped' | 'question_for_advisor' | 'wants_human'
  | 'not_renewing' | 'complaint' | 'needs_human' | 'wrong_number' | 'do_not_call'
  | 'not_policyholder' | 'result_unknown';

export const DISPOSITIONS: readonly Disposition[] = [
  'will_pay', 'already_paid', 'send_notice', 'callback_requested', 'no_answer', 'busy',
  'switched_off', 'dropped', 'question_for_advisor', 'wants_human', 'not_renewing', 'complaint',
  'needs_human', 'wrong_number', 'do_not_call', 'not_policyholder', 'result_unknown',
];

/** Answers that show the customer talked about the renewal. They do not prove the full reminder was delivered. */
export const SPOKE_DISPOSITIONS: ReadonlySet<string> = new Set<Disposition>([
  'will_pay', 'already_paid', 'send_notice', 'question_for_advisor', 'wants_human', 'not_renewing', 'complaint',
]);

export type PaymentContext =
  | 'advisor_transfer_reported'
  | 'advisor_transfer_planned'
  | 'payment_help_requested'
  | 'insurer_payment_reported'
  | 'unspecified';

export const PAYMENT_CONTEXTS: readonly PaymentContext[] = [
  'advisor_transfer_reported',
  'advisor_transfer_planned',
  'payment_help_requested',
  'insurer_payment_reported',
  'unspecified',
];

export interface CallResult {
  attemptId: string;
  connected: boolean;
  durationSec: number | null;
  language: Lang | null;
  nameConfirmed: boolean;
  disposition: Disposition;
  promisedDateText: string | null;
  /** Per-policy dates when the customer gave different days: policy_no → spoken date. */
  promisedDates: Record<string, string>;
  policyDispositions?: Record<string, Disposition>;
  paymentContext?: PaymentContext;
  policyPaymentContexts?: Record<string, PaymentContext>;
  reminderDelivered?: boolean;
  greetingDisconnect?: boolean;
  /** Why the network could not connect the call, when Sarvam said. */
  failureReason?: string | null;
  /** From Sarvam's attempts log: USER_ENDS, AGENT_ENDS, VOICEMAIL. */
  endedBy?: string;
  promisedDate: string | null;
  callbackAt: string | null;
  whatsappRequested: boolean;
  questions: string[];
  summary: string;
  dncRequested: boolean;
  explicitLanguageRequest: boolean;
  confident: boolean;
  transcript: string;
}

export interface Settings {
  callTestMode: boolean;
  testNumber: string;
  consentRequired: boolean;
  dadPhone: string;
  dadLang: Lang;
  ownNumbers: string[];
  noSundayCalls: boolean;
  budgetInr: number;
  costPerMinuteInr: number;
  customerAgentId: string;
  dadAgentId: string;
  /** Published version numbers of the two Sarvam agents (Sarvam requires one on every call). */
  customerAgentVersion: number;
  dadAgentVersion: number;
  /** Sarvam phone connection the calls go out on, and the rented number itself. */
  connectionId: string;
  agentNumber: string;
  benefitLines: string[];
  /** Optional manually entered Sarvam wallet balance (Sarvam has no public Voice Agents balance API). */
  sarvamBalanceInr: number | null;
  sarvamBalanceAt: string | null;
  sarvamLowBalanceInr: number;
}

export interface Env {
  DB: D1Database;
  OPERATOR_TOKEN: string;
  WEBHOOK_SECRET: string;
  SARVAM_API_KEY: string;
  SARVAM_BASE_URL: string;
  SARVAM_ORG_ID: string;
  SARVAM_WORKSPACE_ID: string;
  PUBLIC_URL: string;
}

export interface ContactRow {
  mobile: string;
  display_name: string;
  preferred_language: Lang | null;
  language_source: 'manual' | 'learned';
  streak_language: Lang | null;
  streak_count: number;
  call_consent: 'unknown' | 'yes' | 'no';
  do_not_call: number;
  dnc_reason: string;
  dnc_at: string | null;
  wrong_number: number;
  family_ok: number;
  dad_says_paid_at: string | null;
  answered_morning: number;
  answered_lunch: number;
  answered_evening: number;
  updated_at: string;
}

export interface PolicyRow {
  policy_no: string;
  mobile: string;
  name: string;
  product: string;
  premium: string;
  sum_insured: string;
  cumulative_bonus: string;
  addon_premium: string;
  members: string; // JSON array of relations
  to_date: string;
  renewed: number;
  renewed_seen_at: string | null;
  cycle_attempts: number;
  next_try_at: string | null;
  last_slot: Slot | null;
  batch_id: string | null;
  /** The operator stopped calls to this policy for the rest of this renewal. */
  calls_stopped_at?: string | null;
  portal_run_at?: string | null;
  synced_at: string;
}

export interface BatchRow {
  id: string;
  created_at: string;
  state: 'awaiting_dad' | 'approved' | 'calling' | 'done' | 'cancelled' | 'expired' | 'stale';
  dad_approval: 'pending' | 'approved' | 'skipped_by_operator';
  policy_nos: string; // JSON array
  dad_excluded: string; // JSON {policy_no: reason|''}
  token: string | null;
  expires_at: string | null;
  decided_at: string | null;
  data_synced_at: string;
  portal_skipped?: string;
}

export interface CallRow {
  id: string;
  batch_id: string | null;
  kind: 'customer' | 'dad_evening';
  mobile: string;
  policy_nos: string; // JSON array
  sarvam_attempt_id: string | null;
  dialled_number: string;
  placed_at: string;
  result_at: string | null;
  connected: number | null;
  duration_sec: number | null;
  disposition: Disposition | null;
  language: Lang | null;
  summary: string | null;
  extracted: string | null;
  transcript: string | null;
  needs_review: number;
  retry_of: string | null;
  slot: Slot | null;
  try_no: number | null;
}

export interface PromiseRow {
  id: string;
  policy_no: string;
  promised_date: string | null;
  after_expiry: number;
  source: 'call' | 'dad';
  source_call_id: string | null;
  state: 'open' | 'kept' | 'broken' | 'superseded';
  created_at: string;
}

export interface TodoRow {
  id: string;
  /** not_reached: Dad is told, but calling may continue. call_back_dad: the customer is waiting for him. */
  kind: 'call_back_dad' | 'not_reached' | 'send_notice' | 'verify_number' | 'review_result';
  mobile: string | null;
  policy_no: string | null;
  detail: string;
  call_id: string | null;
  created_at: string;
  done_at: string | null;
}
