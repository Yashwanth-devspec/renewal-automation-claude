import { describe, expect, it } from 'vitest';
import { applyResult, bestSlot, heldToday, nextTry, sameDayReadyAt } from '../src/rules';
import { parseResult } from '../src/sarvam';
import type { CallResult, Slot } from '../src/types';
import { contactRow, policyRow } from './helpers';

const DUE = '2026-12-25';
const pol = policyRow({ policy_no: 'P/1', to_date: DUE });
const contact = contactRow({ display_name: 'Ramesh K', preferred_language: 'kn' });
const result = (o: Partial<CallResult> = {}): CallResult => ({
  attemptId: 'a1', connected: true, durationSec: 60, language: 'kn', nameConfirmed: true, disposition: 'will_pay',
  promisedDateText: null, promisedDates: {}, promisedDate: null, callbackAt: null, whatsappRequested: false, questions: [],
  summary: 'ok', dncRequested: false, explicitLanguageRequest: false, confident: true, transcript: '', ...o,
});
// 2026-12-19 10:30 IST (morning slot start)
const at = (iso = '2026-12-19T05:00:00.000Z', slot: Slot = 'morning', tryNo = 1, tried: Slot[] = []) =>
  ({ at: new Date(iso), slot, tryNo, tried });
const apply = (r: Partial<CallResult>, c = contact, call = at()) => applyResult(result(r), c, [pol], call);
const kinds = (e: ReturnType<typeof apply>) => e.todos.map((t) => t.kind);

describe('applyResult — promises', () => {
  it('different dates for different policies are kept per policy, with no vague re-call', () => {
    const p2 = policyRow({ policy_no: 'P/2', to_date: DUE, name: 'LAKSHMI R' });
    const e = applyResult(result({ disposition: 'will_pay', promisedDateText: 'Monday and 24th',
      promisedDates: { 'P/1': 'Monday', 'P/2': '2026-12-24' } }), contact, [pol, p2], at());
    expect(e.promises.map((x) => `${x.policy_no}:${x.promised_date}`)).toEqual(['P/1:2026-12-21', 'P/2:2026-12-24']);
    expect(e.nextTry).toBeNull();
  });


  it('weekday promise resolves from the call date', () => {
    const e = apply({ promisedDateText: 'Monday' });
    expect(e.promises).toEqual([{ policy_no: 'P/1', promised_date: '2026-12-21', after_expiry: 0, source: 'call',
      source_call_id: null, state: 'open' }]);
    expect(e.todos).toEqual([]);
    expect(e.nextTry).toBeNull();
  });
  it('a promise after expiry is flagged for Dad', () => {
    const e = apply({ promisedDateText: '5th' });
    expect(e.promises[0]).toMatchObject({ promised_date: '2027-01-05', after_expiry: 1 });
    expect(e.todos).toHaveLength(1);
    expect(e.todos[0].kind).toBe('call_back_dad');
    expect(e.todos[0].detail).toContain('promised after expiry');
  });
  it('a vague promise is stored without a date and re-tried 3 days later in the same slot', () => {
    const e = apply({ promisedDateText: 'after salary' });
    expect(e.promises[0].promised_date).toBeNull();
    expect(e.nextTry).toEqual({ at: '2026-12-22T05:00:00.000Z', slot: 'morning' });
  });
  it('already paid changes nothing', () => {
    const e = apply({ disposition: 'already_paid' }, contactRow({ preferred_language: 'kn' }));
    expect(e.promises).toEqual([]);
    expect(e.todos).toEqual([]);
    expect(e.contact).toEqual({ answered_morning: 1 });
  });
  it('send notice, or a WhatsApp request, makes a send_notice todo per policy', () => {
    expect(kinds(apply({ disposition: 'send_notice' }))).toEqual(['send_notice']);
    const two = applyResult(result({ disposition: 'already_paid', whatsappRequested: true }), contact,
      [pol, policyRow({ policy_no: 'P/2', to_date: DUE })], at());
    expect(two.todos.map((t) => [t.kind, t.policy_no])).toEqual([['send_notice', 'P/1'], ['send_notice', 'P/2']]);
  });
});

describe('retry schedule', () => {
  const unreached = { connected: false, disposition: 'no_answer' as const, language: null };
  it('try 1 morning → try 2 next day evening → try 3 three days later lunch → give up', () => {
    const e1 = apply(unreached, contact, at('2026-12-15T05:00:00.000Z', 'morning', 1));
    expect(e1.nextTry).toEqual({ at: '2026-12-16T12:00:00.000Z', slot: 'evening' });
    const e2 = apply(unreached, contact, at('2026-12-16T11:00:00.000Z', 'evening', 2, ['morning']));
    expect(e2.nextTry).toEqual({ at: '2026-12-19T07:00:00.000Z', slot: 'lunch' });
    const e3 = apply(unreached, contact, at('2026-12-19T07:00:00.000Z', 'lunch', 3, ['morning', 'evening']));
    expect(e3.nextTry).toBeNull();
    expect(kinds(e3)).toEqual(['send_notice', 'not_reached']);
    expect(e3.todos[1].detail).toBe("Couldn't reach Ramesh K after 3 tries");
    expect(e3.contact).toEqual({});
  });
  it('slot choice: first untried in evening → lunch → morning order, else the one tried longest ago', () => {
    const c = at('2026-12-15T05:00:00.000Z', 'evening', 1);
    expect(nextTry('no_answer', c, DUE)?.slot).toBe('lunch');
    expect(nextTry('no_answer', { ...c, tried: ['lunch'] }, DUE)?.slot).toBe('morning');
    expect(nextTry('no_answer', { ...c, tryNo: 2, tried: ['lunch', 'morning'] }, DUE)?.slot).toBe('lunch');
  });
  it('busy and switched off go to the next day, a different slot', () => {
    const c = at('2026-12-15T05:00:00.000Z', 'morning', 1);
    expect(nextTry('busy', c, DUE)).toEqual({ at: '2026-12-16T12:00:00.000Z', slot: 'evening' });
    expect(nextTry('switched_off', c, DUE)).toEqual({ at: '2026-12-16T12:00:00.000Z', slot: 'evening' });
  });
  it('dropped: same day +1 h before 18:00, else the no-answer rule', () => {
    expect(nextTry('dropped', at('2026-12-15T05:30:00.000Z', 'morning', 1), DUE))
      .toEqual({ at: '2026-12-15T06:30:00.000Z', slot: 'lunch' });
    expect(nextTry('dropped', at('2026-12-15T12:40:00.000Z', 'evening', 1), DUE))
      .toEqual({ at: '2026-12-16T07:00:00.000Z', slot: 'lunch' });
  });
  it('never after the due date: moves to the day before, or gives up', () => {
    expect(nextTry('no_answer', at('2026-12-24T13:00:00.000Z', 'evening', 1), DUE))
      .toEqual({ at: '2026-12-25T07:00:00.000Z', slot: 'lunch' });
    expect(nextTry('no_answer', at('2026-12-23T07:00:00.000Z', 'lunch', 2, ['morning']), DUE))
      .toEqual({ at: '2026-12-24T12:00:00.000Z', slot: 'evening' });
    expect(nextTry('no_answer', at('2026-12-24T13:00:00.000Z', 'evening', 2, ['morning']), DUE)).toBeNull();
    const last = apply(unreached, contact, at('2026-12-25T12:30:00.000Z', 'evening', 1));
    expect(last.nextTry).toBeNull();
    expect(kinds(last)).toEqual(['send_notice', 'not_reached']);
    expect(last.todos[1].detail).toBe("Couldn't reach Ramesh K after 1 try");
  });
});

describe('second try on the same day', () => {
  const missed = (iso: string, slot: Slot, tryNo = 1, earlierToday = 0) => ({ ...at(iso, slot, tryNo), earlierToday });
  it('due tomorrow or today: 17:30, or 3 hours later when that is later', () => {
    expect(nextTry('busy', missed('2026-12-24T05:00:00.000Z', 'morning'), DUE)).toEqual({ at: '2026-12-24T12:00:00.000Z', slot: 'evening' });
    expect(nextTry('no_answer', missed('2026-12-25T05:00:00.000Z', 'morning'), DUE)).toEqual({ at: '2026-12-25T12:00:00.000Z', slot: 'evening' });
    // 15:20 → 18:20
    expect(sameDayReadyAt(new Date('2026-12-24T09:50:00.000Z'), DUE)?.toISOString()).toBe('2026-12-24T12:50:00.000Z');
  });
  it('not when due later, already past due, or too late in the evening', () => {
    expect(sameDayReadyAt(new Date('2026-12-23T05:00:00.000Z'), DUE)).toBeNull();
    expect(sameDayReadyAt(new Date('2026-12-26T05:00:00.000Z'), DUE)).toBeNull();
    expect(sameDayReadyAt(new Date('2026-12-24T10:30:00.000Z'), DUE)).toBeNull();   // 16:00 + 3 h = 19:00
  });
  it('after it, the third try is the next day, not lost', () => {
    expect(nextTry('no_answer', { ...missed('2026-12-24T12:00:00.000Z', 'evening', 2, 1), tried: ['morning'] }, DUE))
      .toEqual({ at: '2026-12-25T07:00:00.000Z', slot: 'lunch' });
  });
  it('is held until ready, and never a third call in a day', () => {
    const first = { placed_at: '2026-12-24T05:00:00.000Z', missed: true };
    expect(heldToday([], DUE, new Date('2026-12-24T06:00:00.000Z'))).toBeNull();
    expect(heldToday([first], DUE, new Date('2026-12-24T11:59:00.000Z'))?.readyAt?.toISOString()).toBe('2026-12-24T12:00:00.000Z');
    expect(heldToday([first], DUE, new Date('2026-12-24T12:00:00.000Z'))).toBeNull();
    expect(heldToday([first], '2026-12-29', new Date('2026-12-24T12:00:00.000Z'))).toEqual({ readyAt: null });
    expect(heldToday([{ ...first, missed: false }], DUE, new Date('2026-12-24T12:30:00.000Z'))).toEqual({ readyAt: null });
    expect(heldToday([first, first], DUE, new Date('2026-12-24T13:00:00.000Z'))).toEqual({ readyAt: null });
  });
});

describe('best slot', () => {
  it('connected call counts an answer in its slot', () =>
    expect(apply({ disposition: 'already_paid' }, contact, at('2026-12-19T11:00:00.000Z', 'evening')).contact)
      .toEqual({ answered_evening: 1 }));
  it('most answers wins; none → morning; ties in morning, lunch, evening order', () => {
    expect(bestSlot(contactRow({ answered_morning: 1, answered_evening: 2 }))).toBe('evening');
    expect(bestSlot(contactRow())).toBe('morning');
    expect(bestSlot(contactRow({ answered_lunch: 2, answered_evening: 2 }))).toBe('lunch');
  });
});

describe('escalations', () => {
  it('a question goes to Dad with the question', () => {
    const e = apply({ disposition: 'question_for_advisor', questions: ['Does it cover maternity?'] });
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.todos[0].detail).toContain('Does it cover maternity?');
  });
  it('questions asked on any connected call reach Dad', () => {
    const e = apply({ disposition: 'will_pay', promisedDateText: 'Monday', questions: ['Does it cover my wife?'] });
    expect(e.promises).toHaveLength(1);
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.todos[0].detail).toContain('Does it cover my wife?');
  });
  it.each(['wants_human', 'not_renewing', 'complaint', 'needs_human'] as const)('%s → call Dad back', (d) => {
    const e = apply({ disposition: d });
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.contact.do_not_call).toBe(d === 'complaint' ? 1 : undefined);
    if (d === 'complaint') expect(e.contact.dnc_reason).toBe('complaint');
  });
  it('do not call, by disposition or by request', () => {
    for (const r of [{ disposition: 'do_not_call' as const }, { disposition: 'already_paid' as const, dncRequested: true }]) {
      const e = apply(r);
      expect(e.contact).toMatchObject({ do_not_call: 1, dnc_reason: 'customer' });
      expect(e.nextTry).toBeNull();
    }
  });
  it('wrong number', () => {
    const e = apply({ disposition: 'wrong_number' });
    expect(e.contact.wrong_number).toBe(1);
    expect(kinds(e)).toEqual(['verify_number']);
  });
  it('callback at a time, clamped into the window; without a time per the no-answer rule', () => {
    expect(apply({ disposition: 'callback_requested', callbackAt: '2026-12-20T09:00:00.000Z' }).nextTry)
      .toEqual({ at: '2026-12-20T09:00:00.000Z', slot: 'lunch' });
    expect(apply({ disposition: 'not_policyholder', callbackAt: '2026-12-20T15:00:00.000Z' }).nextTry)
      .toEqual({ at: '2026-12-21T04:30:00.000Z', slot: 'morning' });
    expect(apply({ disposition: 'callback_requested', callbackAt: '2026-12-20T02:00:00.000Z' }).nextTry)
      .toEqual({ at: '2026-12-20T04:30:00.000Z', slot: 'morning' });
    expect(apply({ disposition: 'callback_requested' }).nextTry)
      .toEqual({ at: '2026-12-20T12:00:00.000Z', slot: 'evening' });
  });
  it('a callback time without a zone is IST; a bare time is that time on the call day (I5)', () => {
    // call at 10:30 IST on 19 Dec; "5 pm today" = 11:30Z
    const cb = (callbackAt: string) => apply({ disposition: 'callback_requested', callbackAt }).nextTry;
    expect(cb('2026-12-19T17:00:00')).toEqual({ at: '2026-12-19T11:30:00.000Z', slot: 'evening' });
    expect(cb('2026-12-19 17:00')).toEqual({ at: '2026-12-19T11:30:00.000Z', slot: 'evening' });
    expect(cb('17:00')).toEqual({ at: '2026-12-19T11:30:00.000Z', slot: 'evening' });
    expect(cb('5 pm')).toEqual({ at: '2026-12-19T11:30:00.000Z', slot: 'evening' });
    expect(cb('5:30PM')).toEqual({ at: '2026-12-19T12:00:00.000Z', slot: 'evening' });
    expect(cb('2026-12-19T17:00:00+05:30')).toEqual({ at: '2026-12-19T11:30:00.000Z', slot: 'evening' });
  });

  it('a callback that cannot be honoured goes to Dad', () => {
    const e = apply({ disposition: 'callback_requested', callbackAt: '2026-12-28T06:00:00.000Z' });
    expect(e.nextTry).toBeNull();
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.todos[0].detail).toContain('asked to be called back');
  });
  it('an unsure result blocks calls on explicit opt-out and requests review', () => {
    const e = apply({ disposition: 'do_not_call', dncRequested: true, promisedDateText: 'Monday', confident: false });
    expect(e.needsReview).toBe(true);
    expect(e.promises).toEqual([]);
    expect(e.contact.do_not_call).toBe(1);
    expect(kinds(e)).toEqual(['review_result']);
    expect(e.nextTry).toBeNull();
  });
});

describe('language learning', () => {
  const lang = (c: Partial<Parameters<typeof contactRow>[0]>, r: Partial<CallResult>) =>
    apply({ disposition: 'already_paid', ...r }, contactRow(c)).contact;
  it('first language heard is saved', () =>
    expect(lang({ preferred_language: null }, { language: 'te' })).toMatchObject({ preferred_language: 'te' }));
  it('needs two calls in a row to switch', () => {
    expect(lang({ preferred_language: 'kn' }, { language: 'te' }))
      .toMatchObject({ streak_language: 'te', streak_count: 1 });
    expect(lang({ preferred_language: 'kn' }, { language: 'te' }).preferred_language).toBeUndefined();
    expect(lang({ preferred_language: 'kn', streak_language: 'te', streak_count: 1 }, { language: 'te' }))
      .toMatchObject({ preferred_language: 'te', streak_language: null, streak_count: 0 });
  });
  it('an explicit request switches at once', () =>
    expect(lang({ preferred_language: 'kn' }, { language: 'hi', explicitLanguageRequest: true }))
      .toMatchObject({ preferred_language: 'hi', streak_count: 0 }));
  it('a manual language is never changed', () =>
    expect(lang({ preferred_language: 'kn', language_source: 'manual' }, { language: 'te', explicitLanguageRequest: true }))
      .toEqual({ answered_morning: 1 }));
});

it('leaves undiscussed policies for review without inventing a shared commitment', () => {
  const e = applyResult(result({promisedDateText:'Monday', promisedDates:{'P/1':'tomorrow'},
    policyDispositions:{'P/1':'will_pay'}}), contact, [pol,policyRow({policy_no:'P/2'})], at());
  expect(e.promises).toHaveLength(1);
  expect(e.promises[0].policy_no).toBe('P/1');
  expect(e.needsReview).toBe(true);
  expect(e.nextTry).toBeNull();
});

describe('low-confidence actionable results', () => {
  it('holds the shared contact after an explicit wrong number even without identity confirmation', () => {
    const e = apply({ disposition: 'wrong_number', nameConfirmed: false, confident: false });
    expect(e.contact.wrong_number).toBe(1);
    expect(kinds(e)).toEqual(['verify_number']);
    expect(e.nextTry).toBeNull();
  });
  it('routes a confirmed identity advisor question to callback, without creating a payment promise', () => {
    const e = apply({ disposition: 'question_for_advisor', confident: false, questions: ['Why one year?'] });
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.todos[0].detail).toContain('Why one year?');
    expect(e.promises).toHaveLength(0);
    expect(e.nextTry).toBeNull();
  });
});

describe('policy outcome mapping & mixed commitments', () => {
  it('flags product name returned as policy_number for review without guessing', () => {
    const e = applyResult(
      result({
        disposition: 'will_pay',
        policyDispositions: { 'Family Health Optima': 'will_pay' },
      }),
      contact,
      [pol, policyRow({ policy_no: 'P/2', product: 'Family Health Optima' })],
      at(),
    );
    expect(e.promises).toHaveLength(0);
    expect(e.needsReview).toBe(true);
    expect(kinds(e)).toContain('review_result');
  });

  it('preserves confirmed promise for Policy A while creating advisor follow-up for Policy B', () => {
    const e = applyResult(
      result({
        disposition: 'question_for_advisor',
        promisedDateText: 'tomorrow',
        promisedDates: { 'P/1': 'tomorrow' },
        policyDispositions: { 'P/1': 'will_pay', 'P/2': 'question_for_advisor' },
        questions: ['Add-on benefit clarification on P/2'],
      }),
      contact,
      [pol, policyRow({ policy_no: 'P/2', product: 'Super Surplus' })],
      at(),
    );
    expect(e.promises.map((p) => p.policy_no)).toEqual(['P/1']);
    expect(e.todos.some((t) => t.kind === 'call_back_dad' && t.detail.includes('P/2'))).toBe(true);
    expect(e.nextTry).toBeNull();
  });

  it('routes conditional will_pay (no date + unresolved question) to advisor follow-up without false promise', () => {
    const e = apply({
      disposition: 'will_pay',
      promisedDateText: '',
      questions: ['What is the add-on bonus?'],
    });
    expect(e.promises).toHaveLength(0);
    expect(kinds(e)).toContain('call_back_dad');
  });

  it('routes conditional will_pay even WITH a mentioned date when clarification is required before paying', () => {
    const e = apply({
      disposition: 'will_pay',
      promisedDateText: 'Friday',
      questions: ['Clarify add-on benefit before paying'],
      summary: 'Will pay Friday after advisor clarifies add-on benefit',
    });
    expect(e.promises).toHaveLength(0);
    expect(kinds(e)).toContain('call_back_dad');
    expect(e.todos[0].detail).toContain('tentative date: 2026-12-25');
  });
});

describe('payment_context and real-world 25 Dec 2026 scenarios', () => {
  it('1. advisor_transfer_reported creates payment verification follow-up and pauses retries without promise', () => {
    const e = apply({
      disposition: 'already_paid',
      paymentContext: 'advisor_transfer_reported',
      summary: 'Customer transferred premium to Shiva via PhonePe',
    });
    expect(e.promises).toHaveLength(0);
    expect(e.nextTry).toBeNull();
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.todos[0].detail).toContain('Payment verification');
  });

  it('2. advisor_transfer_planned records future commitment when unambiguous date is supplied', () => {
    const e = apply({
      disposition: 'will_pay',
      paymentContext: 'advisor_transfer_planned',
      promisedDateText: 'tomorrow',
      summary: 'Will transfer to Shiva tomorrow via GPay',
    });
    expect(e.promises).toHaveLength(1);
    expect(e.promises[0].promised_date).toBe('2026-12-20');
    expect(e.todos).toHaveLength(0);
  });

  it('3. payment_help_requested creates actionable payment assistance follow-up and stops bot retries', () => {
    const e = apply({
      disposition: 'question_for_advisor',
      paymentContext: 'payment_help_requested',
      questions: ['How do I pay?'],
      summary: 'Asked for payment guidance',
    });
    expect(e.promises).toHaveLength(0);
    expect(e.nextTry).toBeNull();
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.todos[0].detail).toContain('Payment assistance');
  });

  it('4. "will speak with Shiva sir" misclassified as not_policyholder becomes advisor follow-up, not retry', () => {
    const e = apply({
      disposition: 'not_policyholder',
      summary: 'Customer said I will speak with Shiva sir directly',
    });
    expect(e.nextTry).toBeNull();
    expect(kinds(e)).toEqual(['call_back_dad']);
    expect(e.todos[0].detail).toContain('speak with advisor Shiva');
  });

  it('6. invalid extracted policy labels ("Ram Krishna policy", "other policy") never transfer commitments', () => {
    const e = applyResult(
      result({
        disposition: 'will_pay',
        policyDispositions: { 'RamKrishnapolicy': 'will_pay', 'otherpolicy': 'will_pay' },
      }),
      contact,
      [pol, policyRow({ policy_no: 'P/2', product: 'Super Surplus' })],
      at(),
    );
    expect(e.promises).toHaveLength(0);
    expect(e.needsReview).toBe(true);
    expect(e.todos.every((t) => t.kind === 'review_result')).toBe(true);
  });

  it('7. greeting-only disconnect flags incomplete conversation for review without blind redial', () => {
    const e = apply({
      disposition: 'dropped',
      confident: false,
      greetingDisconnect: true,
      summary: 'Disconnected during greeting',
    });
    expect(e.needsReview).toBe(true);
    expect(e.nextTry).toBeNull();
    expect(e.promises).toHaveLength(0);
    expect(e.todos[0].detail).toContain('Incomplete greeting-only disconnect');
  });

  it('8. customer interruption / ambiguous response goes to manual review without false promise or retry', () => {
    const e = apply({
      disposition: 'result_unknown',
      confident: false,
      summary: 'Customer interrupted and gave an unclear response',
    });
    expect(e.needsReview).toBe(true);
    expect(e.nextTry).toBeNull();
    expect(e.promises).toHaveLength(0);
    expect(kinds(e)).toEqual(['review_result']);
  });
});

it('keeps a yes with no readable day as an undated promise instead of a note to check', () => {
  const p = policyRow({ policy_no: 'P/1', to_date: '2026-12-29' });
  const r = { ...parseResult({ attempt_id: 'a', call_status: 'connected', duration: 40, final_agent_variables: { disposition: 'will_pay', confident: true, name_confirmed: true,
    policy_outcomes: [{ policy_number: 'P/1', disposition: 'will_pay', promised_date_text: 'when salary comes' }] } }, '2026-12-21') };
  const e = applyResult(r, contactRow(), [p], { at: new Date('2026-12-21T05:00:00.000Z'), slot: 'morning', tryNo: 1 });
  expect(e.promises).toMatchObject([{ policy_no: 'P/1', promised_date: null }]);
  expect(e.needsReview).toBe(false);
  expect(e.nextTry?.at.slice(0, 10)).toBe('2026-12-24');
});
