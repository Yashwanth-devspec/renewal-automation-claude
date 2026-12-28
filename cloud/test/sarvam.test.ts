import { afterEach, describe, expect, it, vi } from 'vitest';
import { parseResult, placeCall } from '../src/sarvam';
import { DEFAULT_SETTINGS } from '../src/db';
import type { Env, Settings } from '../src/types';
import connected from './fixtures/sarvam-webhook.json';
import noAnswer from './fixtures/sarvam-webhook-noanswer.json';

const env = { SARVAM_API_KEY: 'k', SARVAM_BASE_URL: 'https://sarvam.test', SARVAM_ORG_ID: 'org',
  SARVAM_WORKSPACE_ID: 'ws' } as unknown as Env;
const settings = (o: Partial<Settings> = {}): Settings => ({ ...DEFAULT_SETTINGS, customerAgentId: 'agent-c', dadAgentId: 'agent-d',
  customerAgentVersion: 3, dadAgentVersion: 2, connectionId: 'conn-1', agentNumber: '080 0000 0123', ...o });

// Sarvam's documented instant-outbound webhook examples (docs: voice-agents/api/instant-outbound/webhook-payload).
const documentedConnected = {
  attempt_id: '44b4f89d-252b-4585-ad2e-0ed5842cc6c5', status: 'connected',
  channel_info: { channel_type: 'v2v', channel_provider: 'exotel', agent_phone_number: '+91804XXXXXXX' },
  app_id: 'agent-c', app_version: 3, duration: 16.83, interaction_id: '20250920/1ae056a30013510b66a6a0',
  failure_reason: null,
  final_agent_variables: { name: 'Ramesh', disposition: 'already_paid', summary: 'Already renewed.', confident: 'true' },
  webhook_config: { url: 'https://w/h', metadata: null },
  interaction_transcript: [
    { role: 'agent', en_text: 'Hello, am I speaking with Ramesh?' },
    { role: 'user', en_text: 'Yes, I already renewed it.' },
  ],
};
const documentedFailed = {
  attempt_id: '951e49d8-d9a5-45a9-aed4-c42366d29129', status: 'failed',
  channel_info: { channel_type: 'v2v', channel_provider: 'exotel', agent_phone_number: '+91804XXXXXXX' },
  app_id: 'agent-c', app_version: 3, duration: null, interaction_id: null,
  failure_reason: 'exotel: Phone number is registered under TRAI NDNC',
  final_agent_variables: null, webhook_config: { url: 'https://w/h', metadata: null }, interaction_transcript: null,
};

describe('parseResult', () => {
  it('reads Sarvam\'s documented connected payload (status "connected", en_text turns)', () => {
    const r = parseResult(documentedConnected, '2026-12-19');
    expect(r.attemptId).toBe('44b4f89d-252b-4585-ad2e-0ed5842cc6c5');
    expect(r.connected).toBe(true);
    expect(r.durationSec).toBeCloseTo(16.83);
    expect(r.disposition).toBe('already_paid');
    expect(r.transcript).toBe('agent: Hello, am I speaking with Ramesh?\nuser: Yes, I already renewed it.');
  });

  it('a "connected" status without the agent\'s outputs is unclear, not a miss', () => {
    const r = parseResult({ ...documentedConnected, final_agent_variables: {} }, '2026-12-19');
    expect(r.connected).toBe(true);
    expect(r.disposition).toBe('result_unknown');
    expect(r.confident).toBe(false);
  });

  it('a failed attempt with TRAI NDNC is treated as permanent do_not_call and keeps Sarvam\'s reason', () => {
    const r = parseResult(documentedFailed, '2026-12-19');
    expect(r.connected).toBe(false);
    expect(r.disposition).toBe('do_not_call');
    expect(r.dncRequested).toBe(true);
    expect(r.summary).toBe('Call could not be placed: exotel: Phone number is registered under TRAI NDNC');
  });

  it.each(['invalid app_version', 'invalid connection_id', 'API key blocked', 'agent_phone_number invalid'])('does not mark a customer restricted for provider failure %s', (failure_reason) => {
    const r = parseResult({ ...documentedFailed, failure_reason }, '2026-12-19');
    expect(r.disposition).toBe('result_unknown');
    expect(r.confident).toBe(false);
    expect(r.dncRequested).toBe(false);
  });

  it('recognises a confirmed invalid recipient number', () => {
    const r = parseResult({ ...documentedFailed, failure_reason: 'invalid user_phone_number' }, '2026-12-19');
    expect(r.disposition).toBe('wrong_number');
    expect(r.confident).toBe(true);
  });

  it('handles empty or malformed transcript turns', () => {
    expect(parseResult({ ...documentedConnected, interaction_transcript: [null, 42, { role: 'user', text: 'Yes' }] }, '2026-12-19').transcript).toContain('user: Yes');
  });

  it('a transient failed attempt is treated as switched_off for retry', () => {
    const r = parseResult({ ...documentedFailed, failure_reason: 'carrier temporary timeout' }, '2026-12-19');
    expect(r.connected).toBe(false);
    expect(r.disposition).toBe('switched_off');
    expect(r.dncRequested).toBe(false);
  });

  it('missing confident keeps confident false so uncertain commitments are reviewed', () => {
    const { confident: _, ...varsWithoutConfident } = documentedConnected.final_agent_variables;
    const r = parseResult({ ...documentedConnected, final_agent_variables: varsWithoutConfident }, '2026-12-19');
    expect(r.disposition).toBe('already_paid');
    expect(r.confident).toBe(false);
  });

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

  it('parses optional payment_context (top-level and per-policy) and defaults legacy payloads to unspecified', () => {
    const legacy = parseResult({ attempt_id: 'a-leg', connected: true, duration_seconds: 40,
      final_agent_variables: { disposition: 'will_pay', confident: true } }, '2026-12-25');
    expect(legacy.paymentContext).toBe('unspecified');
    expect(legacy.policyPaymentContexts).toBeUndefined();

    const modern = parseResult({ attempt_id: 'a-mod', connected: true, duration_seconds: 48,
      final_agent_variables: {
        disposition: 'already_paid',
        confident: true,
        payment_context: 'advisor_transfer_reported',
        policy_outcomes: [
          { policy_number: '1111000000000001', disposition: 'already_paid', payment_context: 'advisor_transfer_reported' },
          { policy_number: '1111000000000002', disposition: 'will_pay', promised_date: 'tomorrow', payment_context: 'advisor_transfer_planned' },
        ],
      } }, '2026-12-25');
    expect(modern.paymentContext).toBe('advisor_transfer_reported');
    expect(modern.policyPaymentContexts).toEqual({
      '1111000000000001': 'advisor_transfer_reported',
      '1111000000000002': 'advisor_transfer_planned',
    });
  });

  it('marks short greeting-only disconnects separately from completed reminders', () => {
    const r = parseResult({
      attempt_id: 'a-greet',
      connected: true,
      duration_seconds: 8,
      interaction_transcript: [{ role: 'agent', text: 'Hello, calling regarding renewal...' }],
      final_agent_variables: { disposition: 'dropped', confident: false, summary: 'Disconnected during greeting' },
    }, '2026-12-25');
    expect(r.greetingDisconnect).toBe(true);
    expect(r.confident).toBe(false);

    // Fast genuine wrong_number is NOT misclassified as a greeting disconnect
    const wn = parseResult({
      attempt_id: 'a-wn',
      connected: true,
      duration_seconds: 7,
      interaction_transcript: [{ role: 'user', text: 'Wrong number' }],
      final_agent_variables: { disposition: 'wrong_number', confident: true },
    }, '2026-12-25');
    expect(wn.greetingDisconnect).toBeUndefined();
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

  it('sends the documented instant-outbound request', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'att_3' }));
    await placeCall(env, settings({ callTestMode: false }),
      { to: '9876543210', agent: 'customer', variables: { name: 'Ramesh', language: 'te' }, webhookUrl: 'https://w/h?key=s' });
    const [url, init] = spy.mock.calls[0];
    expect(url).toBe('https://sarvam.test/api/outbounds/v1/orgs/org/workspaces/ws/outbounds');
    expect((init!.headers as Record<string, string>)['X-API-Key']).toBe('k');
    expect(JSON.parse(init!.body as string)).toEqual({
      app_config: {
        app_id: 'agent-c', app_version: 3,
        connection_config: { connection_id: 'conn-1', agent_phone_number: '+918000000123' },
        agent_variables: { name: 'Ramesh', language: 'te' },
        app_overrides: { initial_language_name: 'Telugu' },
      },
      user_config: { user_phone_number: '+919876543210' },
      webhook_config: { url: 'https://w/h?key=s' },
    });
  });

  it('uses the Dad agent\'s own id and version, and no language override without a known language', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'att_4' }));
    await placeCall(env, settings({ callTestMode: false }),
      { to: '9876543210', agent: 'dad', variables: { summary: 'x' }, webhookUrl: 'https://w/h' });
    const b = JSON.parse(spy.mock.calls[0][1]!.body as string);
    expect(b.app_config.app_id).toBe('agent-d');
    expect(b.app_config.app_version).toBe(2);
    expect(b.app_config.app_overrides).toBeUndefined();
  });

  it('accepts the base URL with or without /api', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'att_5' }));
    await placeCall({ ...env, SARVAM_BASE_URL: 'https://sarvam.test/api/' }, settings({ callTestMode: false }),
      { to: '9876543210', agent: 'customer', variables: {}, webhookUrl: 'https://w/h' });
    expect(spy.mock.calls[0][0]).toBe('https://sarvam.test/api/outbounds/v1/orgs/org/workspaces/ws/outbounds');
  });

  it('refuses before dialling when the Sarvam connection is not set up', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'x' }));
    for (const missing of [{ connectionId: '' }, { agentNumber: '' }, { customerAgentVersion: 0 }, { customerAgentId: '' }]) {
      await expect(placeCall(env, settings({ callTestMode: false, ...missing }),
        { to: '9876543210', agent: 'customer', variables: {}, webhookUrl: 'https://w/h' })).rejects.toThrow('Sarvam not set up');
    }
    expect(spy).not.toHaveBeenCalled();
  });

  it.each(['invalid app_version', 'invalid connection_id', 'API key blocked'])('classifies %s as a configuration issue', async (detail) => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ detail }, { status: 422 }));
    await expect(placeCall(env, settings({ callTestMode: false }),
      { to: '9999999999', agent: 'customer', variables: {}, webhookUrl: 'https://w/h' }))
      .rejects.toMatchObject({ code: 'invalid_config', ambiguous: false });
  });

  it('classifies explicit recipient DND as a permanent restriction', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ detail: 'Phone number registered under TRAI NDNC' }, { status: 403 }));
    await expect(placeCall(env, settings({ callTestMode: false }),
      { to: '9999999999', agent: 'customer', variables: {}, webhookUrl: 'https://w/h' }))
      .rejects.toMatchObject({ code: 'permanent_restriction', ambiguous: false });
  });

  it('dials the real number with test mode off', async () => {
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'att_2' }));
    await placeCall(env, settings({ callTestMode: false }),
      { to: '9999999999', agent: 'customer', variables: {}, webhookUrl: 'https://w/h' });
    expect(spy.mock.calls[0][1]!.body as string).toContain('919999999999');
  });
});
