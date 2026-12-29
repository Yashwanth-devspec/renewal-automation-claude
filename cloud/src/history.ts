import type { CallRow, Disposition } from './types';

/** What one stored call was, in the words every screen uses. Says only what Sarvam or the network reported. */
export type AttemptKind = 'waiting' | 'lost' | 'not_dialled' | 'no_answer' | 'busy' | 'failed' | 'voicemail' | 'greeting'
  | 'other_person' | 'callback' | 'answered' | 'unclear';

export interface AttemptSource {
  placed_at: string;
  result_at: string | null;
  connected: number | null;
  duration_sec: number | null;
  try_no: number | null;
  /** This policy's own outcome when the call covered several; null when the agent gave none for it. */
  outcome: string | null;
  /** The whole call's outcome. */
  disposition: string | null;
  confident: boolean;
  summary: string | null;
  extracted: Record<string, unknown>;
}

export interface Attempt {
  at: string;
  kind: AttemptKind;
  remark: string;
  seconds: number | null;
  try_no: number | null;
  ended_by: string | null;
}

export interface History {
  /** Oldest first. Submissions Sarvam refused are listed but are not tries. */
  attempts: Attempt[];
  dialled: number;
  missed: number;
  greeting_cuts: number;
  /** The customer's latest clear answer in this renewal, however many misses followed it. */
  answer: string | null;
  answered_at: string | null;
  last: AttemptKind | null;
  remark: string;
}

export const GREETING_SEC = 15;
const MISSED: ReadonlySet<AttemptKind> = new Set(['no_answer', 'busy', 'failed', 'voicemail']);
export const isMissed = (k: AttemptKind | null): boolean => k !== null && MISSED.has(k);

const ANSWER: Partial<Record<Disposition, string>> = {
  will_pay: 'Said they will pay', already_paid: 'Says already paid', send_notice: 'Asked for the renewal notice',
  question_for_advisor: 'Has a question for Shiva sir', wants_human: 'Wants to speak to Shiva sir',
  not_renewing: 'Said they will not renew', complaint: 'Made a complaint', wrong_number: 'Says it is a wrong number',
  do_not_call: 'Asked not to be called',
};

/** Sarvam's reason without the provider's name or any phone number. '' when there is none. */
export function plainReason(raw: unknown): string {
  if (typeof raw !== 'string') return '';
  const text = raw.trim();
  if (!text || /^no_failure_reason$/i.test(text)) return '';
  return text.replace(/^[a-z][\w-]*\s*:\s*/i, '').replace(/\+?\d[\d\s-]{6,}\d/g, '(number hidden)').replace(/\s+/g, ' ').trim().slice(0, 140);
}

function reasonOf(s: AttemptSource): string {
  const old = /^Call could not be placed: (.*)$/s.exec(s.summary ?? '')?.[1];
  return plainReason(s.extracted.failureReason) || plainReason(old);
}

function classify(s: AttemptSource): [AttemptKind, string] {
  const ex = s.extracted;
  if (ex.placementRejected === true) {
    const why = ex.placementCode === 'operator_verified_not_dialled' ? 'checked in Sarvam'
      : (s.summary ?? '').replace(/\s*:\s*call not placed$/i, '').trim();
    return ['not_dialled', `Not dialled${why ? `: ${why}` : ''}`];
  }
  if (!s.result_at && ex.logStatus === 'connected') return ['lost', 'Picked up, but the result did not reach us: check it in Sarvam'];
  if (!s.result_at && (!s.disposition || s.disposition === 'result_unknown')) {
    return s.disposition ? ['lost', 'No result came back from Sarvam'] : ['waiting', 'Waiting for the result from Sarvam'];
  }
  if (ex.placementCode === 'operator_verified_dialled') return ['lost', 'Dialled, but the result was lost'];
  if (ex.endedBy === 'VOICEMAIL') return ['voicemail', 'Went to voicemail'];
  if (s.connected !== 1) {
    if (s.disposition === 'no_answer') return ['no_answer', 'Not picked up'];
    if (s.disposition === 'busy') return ['busy', 'Line busy (on another call, or the call was cut)'];
    if (s.disposition === 'dropped') return ['unclear', 'The call dropped'];
    const why = reasonOf(s);
    return ['failed', `Could not connect: ${why || 'network gave no reason (may be switched off or out of coverage)'}`];
  }
  const sec = s.duration_sec;
  const unclear = ['result_unknown', 'dropped', 'needs_human'].includes(s.disposition ?? '');
  if (ex.greetingDisconnect === true || (unclear && sec !== null && sec > 0 && sec <= GREETING_SEC)) {
    const how = ex.endedBy === 'USER_ENDS' ? 'then cut the call during the greeting'
      : ex.endedBy === 'AGENT_ENDS' ? 'but the agent ended the call' : 'call ended during the greeting';
    return ['greeting', `Picked up, ${how}${sec ? ` (${Math.round(sec)} sec)` : ''}`];
  }
  if (!s.confident || !s.outcome) return ['unclear', 'Talked, but the answer is not clear'];
  if (s.outcome === 'not_policyholder') return ['other_person', 'Someone else answered'];
  if (s.outcome === 'callback_requested') return ['callback', 'Asked to be called later'];
  if (s.outcome === 'dropped') return ['unclear', 'The call dropped before an answer'];
  const answer = ANSWER[s.outcome as Disposition];
  return answer ? ['answered', answer] : ['unclear', 'Talked, but the answer is not clear'];
}

export function describeAttempt(s: AttemptSource): Attempt {
  const [kind, remark] = classify(s);
  return { at: s.placed_at, kind, remark, seconds: s.duration_sec, try_no: s.try_no,
    ended_by: typeof s.extracted.endedBy === 'string' ? s.extracted.endedBy : null };
}

export function parseExtracted(raw: unknown): Record<string, unknown> {
  if (typeof raw !== 'string' || !raw.trim()) return {};
  try {
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed as Record<string, unknown> : {};
  } catch {
    return {};
  }
}

type StoredCall = Pick<CallRow, 'placed_at' | 'result_at' | 'connected' | 'duration_sec' | 'try_no' | 'summary'>
  & { disposition: string | null; extracted: string | null; policy_nos: string };

/** A stored call as seen by one policy, or by the whole call when no policy is named. */
export function attemptSource(c: StoredCall, policyNo?: string): AttemptSource {
  const extracted = parseExtracted(c.extracted);
  const per = extracted.policyDispositions as Record<string, string> | undefined;
  const nos = JSON.parse(c.policy_nos || '[]') as string[];
  const own = policyNo && per ? per[policyNo.replace(/\s+/g, '')] ?? null : null;
  // A call about one policy has one answer, whatever label the agent put on it.
  const outcome = own ?? (!policyNo || !per || !Object.keys(per).length || nos.length === 1 ? c.disposition : null);
  return { placed_at: c.placed_at, result_at: c.result_at, connected: c.connected, duration_sec: c.duration_sec, try_no: c.try_no,
    summary: c.summary, disposition: c.disposition, outcome, confident: extracted.confident !== false, extracted };
}

/** One contact's story for this renewal. `attempts` must be oldest first. */
export function summarise(attempts: Attempt[]): History {
  const tries = attempts.filter((a) => a.kind !== 'not_dialled');
  const last = tries[tries.length - 1] ?? null;
  const answered = [...tries].reverse().find((a) => a.kind === 'answered') ?? null;
  let remark = last?.remark ?? '';
  if (last && isMissed(last.kind) && tries.length > 1 && tries.every((a) => a.kind === last.kind)) remark += ` (${tries.length} times)`;
  else if (last && last.kind === 'greeting' && tries.filter((a) => a.kind === 'greeting').length > 1) {
    remark = `Call ended during the greeting, ${tries.filter((a) => a.kind === 'greeting').length} times`;
  }
  if (last && answered && answered !== last) remark += ` · earlier: ${answered.remark.charAt(0).toLowerCase()}${answered.remark.slice(1)}`;
  return {
    attempts, dialled: tries.length,
    missed: tries.filter((a) => isMissed(a.kind)).length,
    greeting_cuts: tries.filter((a) => a.kind === 'greeting' && a.ended_by !== 'AGENT_ENDS').length,
    answer: answered?.remark ?? null, answered_at: answered?.at ?? null,
    last: last?.kind ?? null, remark,
  };
}
