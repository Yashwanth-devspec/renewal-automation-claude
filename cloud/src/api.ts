import { getSettings } from './db';
import { body, json, webhookUrl } from './http';
import { placeCall } from './sarvam';
import type { Env } from './types';

/** Proof-of-concept call: always goes to the test number, whatever the test-mode setting. */
export async function testCall(req: Request, env: Env): Promise<Response> {
  const b = await body<{ to?: string; agent?: 'customer' | 'dad'; variables?: Record<string, string> }>(req);
  const s = await getSettings(env.DB);
  try {
    const out = await placeCall(env, { ...s, callTestMode: true }, {
      to: b.to ?? '', agent: b.agent === 'dad' ? 'dad' : 'customer', variables: b.variables ?? {},
      webhookUrl: webhookUrl(env.PUBLIC_URL, env.WEBHOOK_SECRET),
    });
    return json(out);
  } catch (e) {
    return json({ error: (e as Error).message }, 400);
  }
}
