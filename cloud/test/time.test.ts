import { describe, expect, it } from 'vitest';
import { addDays, daysBetween, inCallingWindow, istDate, istMonth, nextCallCheck, resolveSpokenDate, slotOf, slotStart } from '../src/time';

const at = (iso: string) => new Date(iso);

describe('IST dates', () => {
  it('rolls to the next day after 18:30 UTC', () => {
    expect(istDate(at('2026-12-19T19:00:00Z'))).toBe('2026-12-20');
  });
  it('gives the IST month', () => {
    expect(istMonth(at('2026-12-31T19:00:00Z'))).toBe('2027-01');
  });
  it('counts and adds days', () => {
    expect(daysBetween('2026-12-19', '2026-12-29')).toBe(10);
    expect(addDays('2026-12-30', 3)).toBe('2027-01-02');
  });
});

describe('calling window', () => {
  it('opens at 10:00 and closes at 19:00 IST', () => {
    expect(inCallingWindow(at('2026-12-21T04:30:00Z'), false)).toBe(true);
    expect(inCallingWindow(at('2026-12-21T04:29:00Z'), false)).toBe(false);
    expect(inCallingWindow(at('2026-12-21T13:29:00Z'), false)).toBe(true);
    expect(inCallingWindow(at('2026-12-21T13:30:00Z'), false)).toBe(false);
  });
  it('calls on Sundays unless switched off', () => {
    expect(inCallingWindow(at('2026-12-20T05:00:00Z'), false)).toBe(true);
    expect(inCallingWindow(at('2026-12-20T05:00:00Z'), true)).toBe(false);
  });
});

describe('slots', () => {
  it('names the slot of an IST time', () => {
    expect(slotOf(at('2026-12-21T04:30:00Z'))).toBe('morning'); // 10:00
    expect(slotOf(at('2026-12-21T06:29:00Z'))).toBe('morning'); // 11:59
    expect(slotOf(at('2026-12-21T06:30:00Z'))).toBe('lunch'); // 12:00
    expect(slotOf(at('2026-12-21T10:30:00Z'))).toBe('evening'); // 16:00
    expect(slotOf(at('2026-12-21T13:30:00Z'))).toBeNull(); // 19:00
    expect(slotOf(at('2026-12-21T04:29:00Z'))).toBeNull(); // 09:59
  });
  it('starts a slot 30 minutes in', () => {
    expect(slotStart('2026-12-16', 'evening').toISOString()).toBe('2026-12-16T12:00:00.000Z');
    expect(slotStart('2026-12-16', 'morning').toISOString()).toBe('2026-12-16T05:00:00.000Z');
    expect(slotStart('2026-12-16', 'lunch').toISOString()).toBe('2026-12-16T07:00:00.000Z');
  });
});

describe('resolveSpokenDate (call on Saturday 2026-12-19)', () => {
  const r = (t: string) => resolveSpokenDate(t, '2026-12-19');
  it.each([
    ['Monday', '2026-12-21'],
    ['monday', '2026-12-21'],
    ['Saturday', '2026-12-26'],
    ['today', '2026-12-19'],
    ['tomorrow', '2026-12-20'],
    ['day after tomorrow', '2026-12-21'],
    ['25th', '2026-12-25'],
    ['5th', '2027-01-05'],
    ['2027-01-03', '2027-01-03'],
    ['15 January', '2027-01-15'],
    ['January 15', '2027-01-15'],
    ['20 December', '2026-12-20'],
    ['today or tomorrow', '2026-12-20'],
    ['30 or 31', '2026-12-31'],
    ['by tomorrow evening', '2026-12-20'],
    ['31st of December', '2026-12-31'],
    ['31 December 2026', '2026-12-31'],
    ['రేపు', '2026-12-20'],
    ['రేపు ఎల్లుండి', '2026-12-21'],
    ['ನಾಳೆ', '2026-12-20'],
  ])('%s → %s', (text, want) => expect(r(text)).toBe(want));
  it.each(['29 and 30', 'tomorrow or next week', 'next week', 'after salary', 'end of month', '', '2026-02-30', '2026-04-31'])('%s → null', (text) => expect(r(text)).toBeNull());
});

it('estimates the next five-minute check in IST including Sunday, preferred slots and retries', () => {
  const now = at('2026-12-20T12:39:00+05:30');
  expect(nextCallCheck(now, false, 'morning', null)).toEqual(at('2026-12-20T12:40:00+05:30'));
  expect(nextCallCheck(now, true, 'morning', null)).toEqual(at('2026-12-21T10:00:00+05:30'));
  expect(nextCallCheck(now, false, 'evening', null)).toEqual(at('2026-12-20T16:00:00+05:30'));
  expect(nextCallCheck(now, false, 'evening', '2026-12-20T13:01:00+05:30')).toEqual(at('2026-12-20T13:05:00+05:30'));
  expect(nextCallCheck(at('2026-12-20T18:59:00+05:30'), false, 'lunch', null)).toEqual(at('2026-12-21T12:00:00+05:30'));
});
