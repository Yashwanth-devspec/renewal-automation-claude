import { env } from 'cloudflare:test';
import { describe, expect, it } from 'vitest';
import { checkWebhook, requireOperator } from '../src/auth';
import type { Env } from '../src/types';

const e: Env = env;

describe('operator token', () => {
  it('rejects a request without a token', () => {
    expect(requireOperator(new Request('https://x/api'), e)?.status).toBe(401);
  });
  it('rejects a wrong token', () => {
    const r = new Request('https://x/api', { headers: { Authorization: 'Bearer nope' } });
    expect(requireOperator(r, e)?.status).toBe(401);
  });
  it('accepts the right token', () => {
    const r = new Request('https://x/api', { headers: { Authorization: 'Bearer test-operator-token' } });
    expect(requireOperator(r, e)).toBeNull();
  });
});

describe('webhook key', () => {
  it('is true only for the exact key', () => {
    expect(checkWebhook(new Request('https://x/sarvam/webhook?key=test-webhook-secret'), e)).toBe(true);
    expect(checkWebhook(new Request('https://x/sarvam/webhook?key=test-webhook-secre'), e)).toBe(false);
    expect(checkWebhook(new Request('https://x/sarvam/webhook'), e)).toBe(false);
  });
});
