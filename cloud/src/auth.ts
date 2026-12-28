import type { Env } from './types';

function sameText(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const x = enc.encode(a);
  const y = enc.encode(b);
  if (x.length !== y.length || x.length === 0) return false;
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

/** null when the request carries the operator token, else a 401 response. */
export function requireOperator(req: Request, env: Env): Response | null {
  const header = req.headers.get('Authorization') ?? '';
  const token = header.startsWith('Bearer ') ? header.slice(7) : '';
  if (env.OPERATOR_TOKEN && sameText(token, env.OPERATOR_TOKEN)) return null;
  return Response.json({ error: 'unauthorised' }, { status: 401 });
}

/** Sarvam webhooks carry ?key=<WEBHOOK_SECRET> (replace with signature check if Sarvam signs). */
export function checkWebhook(req: Request, env: Env): boolean {
  const key = new URL(req.url).searchParams.get('key') ?? '';
  return !!env.WEBHOOK_SECRET && sameText(key, env.WEBHOOK_SECRET);
}
