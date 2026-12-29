import { describe, expect, it } from 'vitest';
import { type AttemptSource, describeAttempt, plainReason, summarise } from '../src/history';

const src = (o: Partial<AttemptSource> = {}): AttemptSource => ({
  placed_at: '2026-12-28T05:35:00.000Z', result_at: '2026-12-28T05:36:00.000Z', connected: 0, duration_sec: 0,
  try_no: 1, outcome: null, disposition: 'no_answer', confident: true, summary: null, extracted: {}, ...o,
});
const talk = (o: Partial<AttemptSource> = {}) => src({ connected: 1, duration_sec: 60, disposition: 'will_pay', outcome: 'will_pay', ...o });
const cut = (extracted: Record<string, unknown> = {}, o: Partial<AttemptSource> = {}) =>
  src({ connected: 1, duration_sec: 6, disposition: 'result_unknown', confident: false, extracted: { greetingDisconnect: true, ...extracted }, ...o });

describe('describeAttempt — one honest remark per call', () => {
  const rows: [string, AttemptSource, string, string][] = [
    ['no answer', src(), 'no_answer', 'Not picked up'],
    ['busy', src({ disposition: 'busy' }), 'busy', 'Line busy (on another call, or the call was cut)'],
    ['failed with a reason', src({ disposition: 'switched_off', extracted: { failureReason: 'exotel: Network congestion' } }),
      'failed', 'Could not connect: Network congestion'],
    ['failed without a reason, and old rows', src({ disposition: 'switched_off' }), 'failed',
      'Could not connect: network gave no reason (may be switched off or out of coverage)'],
    ['failed, reason kept only in the old summary', src({ disposition: 'switched_off', summary: 'Call could not be placed: exotel: Route down' }),
      'failed', 'Could not connect: Route down'],
    ['voicemail', cut({ endedBy: 'VOICEMAIL' }), 'voicemail', 'Went to voicemail'],
    ['customer cut the greeting', cut({ endedBy: 'USER_ENDS' }), 'greeting', 'Picked up, then cut the call during the greeting (6 sec)'],
    ['agent ended in the greeting', cut({ endedBy: 'AGENT_ENDS' }), 'greeting', 'Picked up, but the agent ended the call (6 sec)'],
    ['greeting, not known who', cut(), 'greeting', 'Picked up, call ended during the greeting (6 sec)'],
    ['short unclear call without the flag', cut({ greetingDisconnect: undefined }, { disposition: 'needs_human' }), 'greeting',
      'Picked up, call ended during the greeting (6 sec)'],
    ['no result yet', src({ result_at: null, connected: null, disposition: null }), 'waiting', 'Waiting for the result from Sarvam'],
    ['lost result', src({ result_at: null, connected: null, disposition: 'result_unknown' }), 'lost', 'No result came back from Sarvam'],
    ['operator confirmed it was dialled', src({ connected: null, disposition: 'result_unknown', extracted: { placementCode: 'operator_verified_dialled' } }),
      'lost', 'Dialled, but the result was lost'],
    ['refused before dialling', src({ disposition: 'result_unknown', summary: 'Sarvam rate limit: call not placed', extracted: { placementRejected: true } }),
      'not_dialled', 'Not dialled: Sarvam rate limit'],
    ['someone else answered', talk({ disposition: 'not_policyholder', outcome: 'not_policyholder' }), 'other_person', 'Someone else answered'],
    ['asked to be called later', talk({ disposition: 'callback_requested', outcome: 'callback_requested' }), 'callback', 'Asked to be called later'],
    ['clear answer', talk(), 'answered', 'Said they will pay'],
    ['talked, not clear', talk({ confident: false }), 'unclear', 'Talked, but the answer is not clear'],
    ['no outcome for this policy', talk({ outcome: null }), 'unclear', 'Talked, but the answer is not clear'],
  ];
  it.each(rows)('%s', (_n, s, kind, remark) => expect(describeAttempt(s)).toMatchObject({ kind, remark }));

  it('never says "switched off" as a fact', () =>
    expect(describeAttempt(src({ disposition: 'switched_off' })).remark).not.toMatch(/^Switched off/));
  it('hides phone numbers inside a reason and drops the provider name', () => {
    expect(plainReason('exotel: Number +91 90000 00001 is barred')).toBe('Number (number hidden) is barred');
    expect(plainReason('NO_FAILURE_REASON')).toBe('');
    expect(plainReason(null)).toBe('');
  });
});

describe('summarise', () => {
  const a = (...s: AttemptSource[]) => summarise(s.map(describeAttempt));
  it('nothing dialled', () => expect(a()).toMatchObject({ dialled: 0, remark: '', last: null }));
  it('counts repeated misses of the same kind', () =>
    expect(a(src(), src({ try_no: 2 }), src({ try_no: 3 }))).toMatchObject({ dialled: 3, missed: 3, remark: 'Not picked up (3 times)' }));
  it('mixed misses show the latest', () =>
    expect(a(src(), src({ disposition: 'busy' }))).toMatchObject({ missed: 2, remark: 'Line busy (on another call, or the call was cut)' }));
  it('greeting cuts leave out the agent and voicemail', () => {
    expect(a(cut(), cut({ endedBy: 'USER_ENDS' })).greeting_cuts).toBe(2);
    expect(a(cut({ endedBy: 'AGENT_ENDS' }), cut({ endedBy: 'VOICEMAIL' })).greeting_cuts).toBe(0);
  });
  it('an earlier answer is remembered after a miss', () =>
    expect(a(talk(), src())).toMatchObject({ answer: 'Said they will pay', remark: 'Not picked up · earlier: said they will pay' }));
  it('a family member answering is not the customer’s answer', () =>
    expect(a(talk({ disposition: 'not_policyholder', outcome: 'not_policyholder' }), src())).toMatchObject({ answer: null, missed: 1 }));
  it('a refused submission is not a try', () =>
    expect(a(src({ extracted: { placementRejected: true } }))).toMatchObject({ dialled: 0, last: null }));
});
