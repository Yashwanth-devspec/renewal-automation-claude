import { beforeEach, describe, expect, it } from 'vitest';
import {
  AGENT_PAISE_PER_60S,
  IN_FLIGHT_RESERVE_PAISE,
  RENTED_NUMBER_MONTHLY_INR,
  TELEPHONY_PAISE_PER_30S,
  TYPICAL_CALL_EST_PAISE,
  callCostPaise,
  estimatedSarvamBalancePaise,
  monthSpendSummary,
  paiseToInr,
} from '../src/billing';
import { DEFAULT_SETTINGS } from '../src/db';
import { reset, testEnv } from './helpers';

const DB = () => testEnv.DB;

beforeEach(reset);

describe('Sarvam Pay-as-you-go call billing (integer paise)', () => {
  it('computes exact agent + telephony charges across interval boundaries', () => {
    expect(AGENT_PAISE_PER_60S).toBe(350);
    expect(TELEPHONY_PAISE_PER_30S).toBe(20);
    expect(TYPICAL_CALL_EST_PAISE).toBe(390);
    expect(IN_FLIGHT_RESERVE_PAISE).toBe(780);
    expect(RENTED_NUMBER_MONTHLY_INR).toBe(59);

    const cases: [number, number][] = [
      [10, 370],
      [30, 370],
      [30.1, 390],
      [31, 390],
      [59, 390],
      [60, 390],
      [60.1, 760],
      [61, 760],
      [120, 780],
      [180, 1170],
    ];
    for (const [sec, expectedPaise] of cases) {
      const est = callCostPaise({
        duration_sec: sec,
        connected: 1,
        disposition: 'will_pay',
        result_at: '2026-12-20T05:00:00.000Z',
      });
      expect(est).toEqual({ paise: expectedPaise, status: 'confirmed' });
    }
    expect(paiseToInr(370)).toBe(3.7);
    expect(paiseToInr(760)).toBe(7.6);
  });

  it('charges 0 paise for confirmed unconnected calls (no_answer / busy)', () => {
    expect(callCostPaise({
      duration_sec: 0,
      connected: 0,
      disposition: 'no_answer',
      result_at: '2026-12-20T05:00:00.000Z',
    })).toEqual({ paise: 0, status: 'unconnected' });

    expect(callCostPaise({
      duration_sec: null,
      connected: 0,
      disposition: 'busy',
      result_at: '2026-12-20T05:00:00.000Z',
    })).toEqual({ paise: 0, status: 'unconnected' });
  });

  it('flags missing or invalid duration on connected/completed calls as unknown_duration instead of confirmed ₹0', () => {
    expect(callCostPaise({
      duration_sec: null,
      connected: 1,
      disposition: 'will_pay',
      result_at: '2026-12-20T05:00:00.000Z',
    })).toEqual({ paise: 0, status: 'unknown_duration' });

    expect(callCostPaise({
      duration_sec: 0,
      connected: 1,
      disposition: 'already_paid',
      result_at: '2026-12-20T05:00:00.000Z',
    })).toEqual({ paise: 0, status: 'unknown_duration' });
  });

  it('reserves IN_FLIGHT_RESERVE_PAISE for pending calls and reconciles on completion', async () => {
    const now = new Date('2026-12-20T06:00:00.000Z');
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at)
        VALUES ('c-inflight', 'customer', '9000000001', '["P1"]', '9000000001', '2026-12-20T05:00:00.000Z')`).run();
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, connected, duration_sec, disposition)
        VALUES ('c-test', 'customer', '9000000002', '["P2"]', '9000000099', '2026-12-20T05:10:00.000Z', '2026-12-20T05:11:00.000Z', 1, 61, 'will_pay')`).run();
    await DB().prepare(`INSERT INTO calls (id, kind, mobile, policy_nos, dialled_number, placed_at, result_at, connected, duration_sec, disposition)
        VALUES ('c-unknown', 'customer', '9000000003', '["P3"]', '9000000003', '2026-12-20T05:20:00.000Z', '2026-12-20T05:21:00.000Z', 1, NULL, 'will_pay')`).run();

    const spend = await monthSpendSummary(DB(), now);
    expect(spend.confirmedPaise).toBe(760);
    expect(spend.inFlightPaise).toBe(780);
    expect(spend.totalReservedPaise).toBe(2320);
    expect(spend.unknownDurationReserveInr).toBe(7.8);
    expect(spend.unknownDurationCalls).toBe(1);

    // Manual Sarvam balance deducts confirmed + 2-minute reserves for in-flight and unresolved calls since sarvamBalanceAt
    const bal = await estimatedSarvamBalancePaise(DB(), {
      ...DEFAULT_SETTINGS,
      sarvamBalanceInr: 100,
      sarvamBalanceAt: '2026-12-20T04:00:00.000Z',
    });
    expect(bal).toBe(10000 - 2320);
    // A late duration reconciles the estimate without charging the reserve twice.
    await DB().prepare("UPDATE calls SET duration_sec=30 WHERE id='c-unknown'").run();
    const corrected = await monthSpendSummary(DB(), now);
    expect(corrected.unknownDurationCalls).toBe(0);
    expect(corrected.unknownDurationReserveInr).toBe(0);
    expect(corrected.totalReservedPaise).toBe(1910);
  });
});
