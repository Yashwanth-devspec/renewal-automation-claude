import { afterEach, describe, expect, it, vi } from 'vitest';
import { parseResult, placeCall } from '../src/sarvam';
import { DEFAULT_SETTINGS } from '../src/db';
import type { Env, Settings } from '../src/types';
import connected from './fixtures/sarvam-webhook.json';
import noAnswer from './fixtures/sarvam-webhook-noanswer.json';

const env = { SARVAM_API_KEY: 'k', SARVAM_BASE_URL: 'https://sarvam.test', SARVAM_ORG_ID: 'org',
  SARVAM_WORKSPACE_ID: 'ws' } as unknown as Env;
const settings = (o: Partial<Settings> = {}): Settings => ({ ...DEFAULT_SETTINGS, customerAgentId: 'agent-c', dadAgentId: 'agent-d', ...o });

describe('parseResult', () => {
  it('reads a connected call', () => {
    const r = parseResult(connected, '2026-12-19');
    expect(r.attemptId).toBe('att_test_0001');
    expect(r.connected).toBe(true);
    expect(r.durationSec).toBe(65);
    expect(r.disposition).toBe('will_pay');
    expect(r.promisedDateText).toBe('Monday');
    expect(r.promisedDate).toBeNull();
    expect(r.questions).toEqual(['Does it cover my wife?']);
    expect(r.whatsappRequested).toBe(true);
    expect(r.language).toBe('kn');
    expect(r.confident).toBe(true);
    expect(r.transcript).toContain('I will pay on Monday.');
  });

  it('reads an unanswered call', () => {
    const r = parseResult(noAnswer, '2026-12-19');
    expect(r.connected).toBe(false);
    expect(r.disposition).toBe('no_answer');
  });

  it('marks a payload without outputs as unknown, without throwing', () => {
    const r = parseResult({ attempt_id: 'a1', connected: true, duration_seconds: 30 }, '2026-12-19');
    expect(r.disposition).toBe('result_unknown');
    expect(r.confident).toBe(false);
  });

  it('agent outputs mean the call connected, whatever the status word (I4)', () => {
    const { connected: _c, ...rest } = connected;
    const r = parseResult({ ...rest, call_status: 'ended' }, '2026-12-19');
    expect(r.connected).toBe(true);
    expect(r.disposition).toBe('will_pay');
  });

  it('reads True/YES in any letter case (I4)', () => {
    const r = parseResult({ ...connected, connected: 'True',
      final_agent_variables: { ...connected.final_agent_variables, whatsapp_requested: 'YES', confident: 'True' } }, '2026-12-19');
    expect(r.connected).toBe(true);
    expect(r.whatsappRequested).toBe(true);
    expect(r.confident).toBe(true);
  });

  it('an unrecognised status with no outputs is unclear and reviewed, not a confident no-answer (I4)', () => {
    const r = parseResult({ attempt_id: 'a3', call_status: 'call_completed' }, '2026-12-19');
    expect(r.disposition).toBe('result_unknown');
    expect(r.confident).toBe(false);
  });

  it('a recognised not-connected status is a confident busy / no answer', () => {
    expect(parseResult({ attempt_id: 'a4', call_status: 'busy' }, '2026-12-19')).toMatchObject(
      { connected: false, disposition: 'busy', confident: true });
  });

  it('reads per-policy promised dates as JSON or "policy: date" text', () => {
    const v = connected.final_agent_variables;
    expect(parseResult({ ...connected, final_agent_variables: { ...v, promised_dates: '{"P/1":"Monday","P/2":"28 Dec"}' } },
      '2026-12-19').promisedDates).toEqual({ 'P/1': 'Monday', 'P/2': '28 Dec' });
    expect(parseResult({ ...connected, final_agent_variables: { ...v, promised_dates: 'P/1: Monday; P/2: 28 Dec' } },
      '2026-12-19').promisedDates).toEqual({ 'P/1': 'Monday', 'P/2': '28 Dec' });
    expect(parseResult(connected, '2026-12-19').promisedDates).toEqual({});
  });

  it('reads per-policy dates from the agent\'s policy_outcomes list', () => {
    const v = connected.final_agent_variables;
    const outcomes = [{ policy_number: '1111 0000 0000 0001', disposition: 'will_pay', promised_date: 'Monday' },
      { policy_number: '1111000000000002', disposition: 'will_pay', promised_date: '28 Dec' },
      { policy_number: '1111000000000003', disposition: 'not_renewing', promised_date: '' }];
    for (const form of [outcomes, JSON.stringify(outcomes)]) {
      expect(parseResult({ ...connected, final_agent_variables: { ...v, policy_outcomes: form } }, '2026-12-19').promisedDates)
        .toEqual({ '1111000000000001': 'Monday', '1111000000000002': '28 Dec' });
    }
    expect(parseResult({ ...connected, final_agent_variables: { ...v, policy_outcomes: 'not json' } }, '2026-12-19').promisedDates)
      .toEqual({});
  });

  it('turns an unknown disposition into needs_human', () => {
    const r = parseResult({ attempt_id: 'a2', connected: true,
      final_agent_variables: { disposition: 'wants_to_chat', confident: 'true' } }, '2026-12-19');
    expect(r.disposition).toBe('needs_human');
    expect(r.confident).toBe(false);
  });
});

describe('placeCall', () => {
  afterEach(() => vi.restoreAllMocks());

  it('redirects to the test number in test mode', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'att_1' }));
    const out = await placeCall(env, settings({ callTestMode: true, testNumber: '9876543210' }),
      { to: '9999999999', agent: 'customer', variables: { name: 'Ramesh K' }, webhookUrl: 'https://w/h' });
    expect(out.attemptId).toBe('att_1');
    const body = JSON.parse(spy.mock.calls[0][1]!.body as string);
    expect(JSON.stringify(body)).toContain('919876543210');
    expect(JSON.stringify(body)).not.toContain('9999999999');
  });

  it('refuses in test mode without a valid test number', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'x' }));
    await expect(placeCall(env, settings({ callTestMode: true, testNumber: '' }),
      { to: '9999999999', agent: 'customer', variables: {}, webhookUrl: 'https://w/h' })).rejects.toThrow('test number not set');
  });

  it('dials the real number with test mode off', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'att_2' }));
    await placeCall(env, settings({ callTestMode: false }),
      { to: '9999999999', agent: 'customer', variables: {}, webhookUrl: 'https://w/h' });
    expect(spy.mock.calls[0][1]!.body as string).toContain('919999999999');
  });
});
