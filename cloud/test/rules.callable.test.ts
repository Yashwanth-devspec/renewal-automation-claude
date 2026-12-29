import { describe, expect, it } from 'vitest';
import { DEFAULT_SETTINGS } from '../src/db';
import { callable, type CallableCtx } from '../src/rules';
import { contactRow, policyRow } from './helpers';

const TODAY = '2026-12-19';
const ctx = (o: Partial<CallableCtx> = {}): CallableCtx =>
  ({ openPromiseDate: null, claimsPaidAt: null, lastSyncAt: '2026-12-19T03:00:00.000Z', ...o });
const run = (p = {}, c = {}, x = {}, s = {}, opts?: { allowPastDue?: boolean; extra?: boolean }) =>
  callable(policyRow(p), contactRow(c), ctx(x), TODAY, { ...DEFAULT_SETTINGS, ...s }, opts);

describe('callable — due-date window', () => {
  it('allows 10 days before due', () => expect(run({ to_date: '2026-12-29' })).toBeNull());
  it('11 days before is too early', () => expect(run({ to_date: '2026-12-30' })).toBe('too_early'));
  it('allows the due date itself', () => expect(run({ to_date: '2026-12-19' })).toBeNull());
  it('past due is excluded unless allowed', () => {
    expect(run({ to_date: '2026-12-18' })).toBe('past_due');
    expect(run({ to_date: '2026-12-18' }, {}, {}, {}, { allowPastDue: true })).toBeNull();
  });
});

describe('callable — hard exclusions', () => {
  it('renewed', () => expect(run({ renewed: 1 })).toBe('renewed'));
  it('do not call', () => expect(run({}, { do_not_call: 1 })).toBe('do_not_call'));
  it('wrong number', () => expect(run({}, { wrong_number: 1 })).toBe('wrong_number'));
  it('own number, whatever the format', () =>
    expect(run({}, {}, {}, { ownNumbers: ['+91 98765 43210'] })).toBe('own_number'));
  it('invalid mobiles', () => {
    expect(run({ mobile: '12345' }, { mobile: '12345' })).toBe('invalid_mobile');
    expect(run({ mobile: '02212345678' }, { mobile: '02212345678' })).toBe('invalid_mobile');
  });
  it('consent gate', () => {
    expect(run({}, { call_consent: 'unknown' })).toBe('no_consent');
    expect(run({}, { call_consent: 'unknown' }, {}, { consentRequired: false })).toBeNull();
  });
  it('three automatic tries; two more only when the operator chooses them', () => {
    const extra = { extra: true };
    expect(run({ cycle_attempts: 2 })).toBeNull();
    expect(run({ cycle_attempts: 3 })).toBe('attempts');
    expect(run({ cycle_attempts: 3 }, {}, {}, {}, extra)).toBeNull();
    expect(run({ cycle_attempts: 4 }, {}, {}, {}, extra)).toBeNull();
    expect(run({ cycle_attempts: 5 }, {}, {}, {}, extra)).toBe('attempts');
  });
  it('an extra try is never made after the due date', () =>
    expect(run({ cycle_attempts: 3, to_date: '2026-12-18' }, {}, {}, {}, { extra: true, allowPastDue: true })).toBe('past_due'));
  it('stopped by the operator stays stopped', () =>
    expect(run({ calls_stopped_at: '2026-12-18T05:00:00.000Z' }, {}, {}, {}, { extra: true })).toBe('stopped'));
  it('two cut greetings end the AI calls', () => {
    expect(run({}, {}, { greetingCuts: 1 })).toBeNull();
    expect(run({}, {}, { greetingCuts: 2 }, {}, { extra: true })).toBe('greeting_cuts');
  });
  it('a clear answer is not called again while open, nor given extra tries', () => {
    expect(run({}, {}, { answered: true, answerOpen: true })).toBe('answered');
    expect(run({}, {}, { answered: true })).toBeNull();
    expect(run({ cycle_attempts: 3 }, {}, { answered: true }, {}, { extra: true })).toBe('answered');
    expect(run({ cycle_attempts: 3 }, {}, { answered: true, openPromiseDate: '2026-12-18' }, {}, { extra: true })).toBeNull();
  });
  it('first matching reason wins', () =>
    expect(run({ renewed: 1, cycle_attempts: 3, to_date: '2027-02-01' }, { do_not_call: 1 })).toBe('renewed'));
});

describe('callable — paid claims and promises', () => {
  it('Dad says paid until a later sync still shows it unpaid', () => {
    const c = { dad_says_paid_at: '2026-12-19T05:00:00.000Z' };
    expect(run({}, c, { lastSyncAt: '2026-12-19T03:00:00.000Z' })).toBe('dad_says_paid');
    expect(run({}, c, { lastSyncAt: '2026-12-19T05:00:00.000Z' })).toBe('dad_says_paid');
    expect(run({}, c, { lastSyncAt: '2026-12-19T09:00:00.000Z' })).toBeNull();
  });
  it('customer claims paid: excluded until a sync 3+ days later still shows it unpaid', () => {
    const claim = { claimsPaidAt: '2026-12-15T05:00:00.000Z' };
    expect(run({}, {}, { ...claim, lastSyncAt: '2026-12-16T05:00:00.000Z' })).toBe('claims_paid');
    expect(run({}, {}, { claimsPaidAt: '2026-12-18T05:00:00.000Z' })).toBe('claims_paid');
    expect(run({}, {}, { ...claim, lastSyncAt: '2026-12-18T05:00:00.000Z' })).toBeNull();
  });
  it('open promise in the future excludes; a passed one does not', () => {
    expect(run({}, {}, { openPromiseDate: '2026-12-22' })).toBe('open_promise');
    expect(run({}, {}, { openPromiseDate: '2026-12-18' })).toBeNull();
  });
});
