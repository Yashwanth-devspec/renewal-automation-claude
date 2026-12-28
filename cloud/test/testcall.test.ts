import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { putSettings } from '../src/db';
import { call, reset, testEnv } from './helpers';

describe('POST /api/test-call', () => {
  beforeEach(reset);
  afterEach(() => vi.restoreAllMocks());

  it('needs the operator token', async () => {
    const res = await call('/api/test-call', { method: 'POST', body: '{}' }, false);
    expect(res.status).toBe(401);
  });

  it('always calls the test number, even with test mode off', async () => {
    const saved = await call('/api/settings', { method: 'PUT', body: JSON.stringify({ callTestMode: false, testNumber: '9876543210',
      customerAgentId: 'agent-c', customerAgentVersion: 4, connectionId: 'conn-1', agentNumber: '08000000123' }) });
    expect(await saved.json()).toMatchObject({ customerAgentVersion: 4, connectionId: 'conn-1', agentNumber: '08000000123' });
    const spy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ attempt_id: 'att_t' }));
    const res = await call('/api/test-call', {
      method: 'POST', body: JSON.stringify({ to: '9999999999', agent: 'customer', variables: { name: 'Test' } }),
    });
    expect(await res.json()).toEqual({ attemptId: 'att_t' });
    const body = spy.mock.calls[0][1]!.body as string;
    expect(body).toContain('919876543210');
    expect(body).not.toContain('9999999999');
    expect(body).toContain('https://voice.test/sarvam/webhook?key=test-webhook-secret');
  });

  it('says which Sarvam details are missing', async () => {
    await putSettings(testEnv.DB, { testNumber: '9876543210', customerAgentId: 'agent-c' });
    const spy = vi.spyOn(globalThis, 'fetch');
    const res = await call('/api/test-call', { method: 'POST', body: JSON.stringify({ agent: 'customer', variables: {} }) });
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: 'Sarvam not set up: customer agent version, connection id, agent phone number' });
    expect(spy).not.toHaveBeenCalled();
  });

  it('explains when no test number is set', async () => {
    const res = await call('/api/test-call', { method: 'POST', body: JSON.stringify({ agent: 'customer', variables: {} }) });
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: 'test number not set' });
  });
});
