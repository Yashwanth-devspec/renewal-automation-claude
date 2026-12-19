import { env } from 'cloudflare:test';
import { beforeEach, describe, expect, it } from 'vitest';
import { reset } from './helpers';
import { getSettings, putSettings } from '../src/db';

describe('settings', () => {
  beforeEach(reset);
  it('returns safe defaults on an empty database', async () => {
    const s = await getSettings(env.DB);
    expect(s).toMatchObject({
      callTestMode: true, consentRequired: true, dadLang: 'kn', budgetInr: 3000,
      costPerMinuteInr: 4, noSundayCalls: false, ownNumbers: [], benefitLines: [],
    });
  });

  it('keeps other defaults when one value is saved', async () => {
    await putSettings(env.DB, { budgetInr: 500 });
    const s = await getSettings(env.DB);
    expect(s.budgetInr).toBe(500);
    expect(s.callTestMode).toBe(true);
    expect(s.dadLang).toBe('kn');
  });
});
