import { istMonth } from './time';
import type { Disposition, Settings } from './types';

/**
 * Sarvam Voice Agents published Pay-as-you-go rates (https://docs.sarvam.ai/voice-agents/pricing).
 * Excludes GST and the ₹59/month rented phone number fee.
 */
export const AGENT_PAISE_PER_60S = 350;
export const TELEPHONY_PAISE_PER_30S = 20;
/** Typical 1-minute (31–60s) connected-call estimate for UI display. */
export const TYPICAL_CALL_EST_PAISE = AGENT_PAISE_PER_60S + 2 * TELEPHONY_PAISE_PER_30S; // 390 paise (₹3.90)
/** Conservative 2-minute (61–120s) reservation for in-flight calls and budget/balance gating. */
export const IN_FLIGHT_RESERVE_PAISE = 2 * AGENT_PAISE_PER_60S + 4 * TELEPHONY_PAISE_PER_30S; // 780 paise (₹7.80)
export const RENTED_NUMBER_MONTHLY_INR = 59;

const UNCONNECTED_DISPOSITIONS: ReadonlySet<string> = new Set([
  'no_answer', 'busy', 'switched_off',
]);

export interface CallCostEstimate {
  paise: number;
  status: 'confirmed' | 'unconnected' | 'in_flight' | 'unknown_duration';
}

/**
 * Compute estimated Sarvam call cost in integer paise.
 * - Confirmed unconnected calls cost 0 paise.
 * - Connected calls (or calls with valid positive duration) cost:
 *     ceil(duration / 60) * 350 + ceil(duration / 30) * 20
 * - In-flight calls (no result yet and no disposition) reserve 780 paise.
 * - Connected or ambiguous calls with missing/invalid duration are flagged `unknown_duration`
 *   rather than silently treated as confirmed zero-cost.
 */
export function callCostPaise(call: {
  duration_sec: number | null;
  connected: number | null;
  disposition: Disposition | string | null;
  result_at: string | null;
}): CallCostEstimate {
  const dur = call.duration_sec;
  const hasValidDuration = typeof dur === 'number' && Number.isFinite(dur) && dur > 0;

  if (call.connected === 0 || (call.connected !== 1 && call.disposition && UNCONNECTED_DISPOSITIONS.has(call.disposition) && !hasValidDuration)) {
    return { paise: 0, status: 'unconnected' };
  }
  if (hasValidDuration) {
    const agent = Math.ceil(dur / 60) * AGENT_PAISE_PER_60S;
    const telephony = Math.ceil(dur / 30) * TELEPHONY_PAISE_PER_30S;
    return { paise: agent + telephony, status: 'confirmed' };
  }
  if (call.result_at === null && call.disposition === null && call.connected === null) {
    return { paise: IN_FLIGHT_RESERVE_PAISE, status: 'in_flight' };
  }
  return { paise: 0, status: 'unknown_duration' };
}

export function paiseToInr(paise: number): number {
  return Math.round(paise) / 100;
}

/** IST month boundaries as UTC ISO strings. */
export function monthRange(now: Date): [string, string] {
  const m = istMonth(now);
  const start = new Date(Date.parse(`${m}-01T00:00:00.000+05:30`));
  const [y, mo] = m.split('-').map(Number);
  const next = `${mo === 12 ? y + 1 : y}-${String(mo === 12 ? 1 : mo + 1).padStart(2, '0')}`;
  return [start.toISOString(), new Date(Date.parse(`${next}-01T00:00:00.000+05:30`)).toISOString()];
}

export interface MonthSpendSummary {
  confirmedPaise: number;
  inFlightPaise: number;
  confirmedInr: number;
  inFlightInr: number;
  totalReservedPaise: number;
  unknownDurationCalls: number;
  unknownDurationReserveInr: number;
}

export async function monthSpendSummary(db: D1Database, now: Date): Promise<MonthSpendSummary> {
  const [from, to] = monthRange(now);
  const rows = (await db.prepare(`SELECT duration_sec, connected, disposition, result_at
      FROM calls WHERE placed_at >= ? AND placed_at < ?`).bind(from, to)
    .all<{ duration_sec: number | null; connected: number | null; disposition: string | null; result_at: string | null }>()).results;

  let confirmedPaise = 0;
  let inFlightPaise = 0;
  let unknownDurationCalls = 0;
  for (const r of rows) {
    const est = callCostPaise(r);
    if (est.status === 'confirmed') confirmedPaise += est.paise;
    else if (est.status === 'in_flight') inFlightPaise += est.paise;
    else if (est.status === 'unknown_duration') unknownDurationCalls += 1;
  }
  return {
    confirmedPaise,
    inFlightPaise,
    confirmedInr: paiseToInr(confirmedPaise),
    inFlightInr: paiseToInr(inFlightPaise),
    totalReservedPaise: confirmedPaise + inFlightPaise + unknownDurationCalls * IN_FLIGHT_RESERVE_PAISE,
    unknownDurationCalls,
    unknownDurationReserveInr: paiseToInr(unknownDurationCalls * IN_FLIGHT_RESERVE_PAISE),
  };
}

export async function estimatedSarvamBalancePaise(db: D1Database, s: Settings): Promise<number | null> {
  if (s.sarvamBalanceInr === null || !s.sarvamBalanceAt) return null;
  const rows = (await db.prepare(`SELECT duration_sec, connected, disposition, result_at
      FROM calls WHERE placed_at >= ?`).bind(s.sarvamBalanceAt)
    .all<{ duration_sec: number | null; connected: number | null; disposition: string | null; result_at: string | null }>()).results;
  let usedPaise = 0;
  for (const r of rows) {
    const est = callCostPaise(r);
    if (est.status === 'confirmed' || est.status === 'in_flight') usedPaise += est.paise;
    else if (est.status === 'unknown_duration') usedPaise += IN_FLIGHT_RESERVE_PAISE;
  }
  return Math.max(0, Math.round(s.sarvamBalanceInr * 100) - usedPaise);
}
