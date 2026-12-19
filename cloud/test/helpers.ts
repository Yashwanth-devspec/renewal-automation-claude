import { env } from 'cloudflare:test';
import worker from '../src/index';
import type { Env } from '../src/types';

export const testEnv = env as Env;
export const AUTH = { Authorization: 'Bearer test-operator-token', 'Content-Type': 'application/json' };

export function call(path: string, init: RequestInit = {}, withAuth = true): Promise<Response> {
  const headers = withAuth ? { ...AUTH, ...(init.headers as Record<string, string> | undefined) } : init.headers;
  return worker.fetch(new Request(`https://voice.test${path}`, { ...init, headers }), testEnv);
}

const TABLES = ['settings', 'contacts', 'policies', 'batches', 'calls', 'promises', 'todos'];

/** Storage persists between tests in a file: start every test from empty tables. */
export async function reset(): Promise<void> {
  await testEnv.DB.batch(TABLES.map((t) => testEnv.DB.prepare(`DELETE FROM ${t}`)));
}
