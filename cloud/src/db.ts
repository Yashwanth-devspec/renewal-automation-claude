import type { Settings } from './types';

export const DEFAULT_SETTINGS: Settings = {
  callTestMode: true,
  testNumber: '',
  consentRequired: true,
  dadPhone: '',
  dadLang: 'kn',
  ownNumbers: [],
  noSundayCalls: false,
  budgetInr: 3000,
  costPerMinuteInr: 4,
  customerAgentId: '',
  dadAgentId: '',
  benefitLines: [],
};

export async function getSettings(db: D1Database): Promise<Settings> {
  const { results } = await db.prepare('SELECT key, value FROM settings').all<{ key: string; value: string }>();
  const s: Settings = structuredClone(DEFAULT_SETTINGS);
  for (const { key, value } of results) {
    if (key in s) (s as unknown as Record<string, unknown>)[key] = JSON.parse(value);
  }
  return s;
}

export async function putSettings(db: D1Database, values: Partial<Settings>): Promise<void> {
  const stmts = Object.entries(values)
    .filter(([k, v]) => k in DEFAULT_SETTINGS && v !== undefined)
    .map(([k, v]) => db.prepare('INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value')
      .bind(k, JSON.stringify(v)));
  if (stmts.length) await db.batch(stmts);
}

export const uid = (): string => crypto.randomUUID();
export const nowIso = (now: Date = new Date()): string => now.toISOString();
