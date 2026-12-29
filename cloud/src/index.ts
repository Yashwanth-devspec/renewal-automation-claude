import { callNow } from './manual';
import { confirmDialled, confirmNotDialled, callDetail, cancelBatch, cancelRetry, candidates, createBatch, currentBatch, getBatchById, getSettingsApi, listBatches, overview, patchContact,
  putSettingsApi, removeFromBatch, skipDad, syncPolicies, testCall, todoDone, upcoming } from './api';
import { eveningCall, eveningRetry } from './dadcalls';
import { approvalPage, approvalSubmit } from './approval';
import { everyFiveMinutes } from './dispatch';
import { runJob } from './health';
import { sarvamWebhook } from './webhook';
import { requireOperator } from './auth';
import type { Env } from './types';

type Handler = (req: Request, env: Env, params: Record<string, string>) => Promise<Response>;
interface Route { method: string; pattern: RegExp; keys: string[]; operator: boolean; handler: Handler }

const routes: Route[] = [];
function route(method: string, path: string, handler: Handler, operator = true): void {
  const keys: string[] = [];
  const pattern = new RegExp(`^${path.replace(/:(\w+)/g, (_, k) => { keys.push(k); return '([^/]+)'; })}$`);
  routes.push({ method, pattern, keys, operator, handler });
}

route('GET', '/health', async () => Response.json({ ok: true }), false);
route('POST', '/api/call-now', (req,env) => callNow(req,env));
route('POST', '/api/test-call', testCall);
route('POST', '/api/sync', syncPolicies);
route('GET', '/api/candidates', candidates);
route('GET', '/api/settings', getSettingsApi);
route('PUT', '/api/settings', putSettingsApi);
route('PATCH', '/api/contacts/:mobile', patchContact);
route('POST', '/api/batches', createBatch);
route('GET', '/api/batches', listBatches);
route('GET', '/api/batches/current', currentBatch);
route('GET', '/api/batches/:id', getBatchById);
route('POST', '/api/batches/:id/cancel', cancelBatch);
route('POST', '/api/batches/:id/skip-dad', skipDad);
route('POST', '/api/batches/:id/remove', removeFromBatch);
route('GET', '/a/:token', approvalPage, false);
route('POST', '/a/:token', approvalSubmit, false);
route('POST', '/sarvam/webhook', sarvamWebhook, false);
route('GET', '/api/overview', overview);
route('POST', '/api/todos/:id/done', todoDone);
route('GET', '/api/upcoming', upcoming);
route('GET', '/api/calls/:id', callDetail);
route('POST', '/api/calls/:id/confirm-not-dialled', confirmNotDialled);
route('POST', '/api/calls/:id/confirm-dialled', confirmDialled);
route('POST', '/api/policies/:policy_no/cancel-retry', cancelRetry);

export default {
  async fetch(req: Request, env: Env): Promise<Response> {
    const { pathname } = new URL(req.url);
    for (const r of routes) {
      const m = r.method === req.method ? r.pattern.exec(pathname) : null;
      if (!m) continue;
      if (r.operator) {
        const denied = requireOperator(req, env);
        if (denied) return denied;
      }
      let params: Record<string, string>;
      try {
        params = Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])]));
      } catch {
        return new Response('Bad request', { status: 400 });
      }
      return r.handler(req, env, params);
    }
    return new Response('Not found', { status: 404 });
  },

  async scheduled(event: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    const now = new Date(event.scheduledTime);
    if (event.cron === '*/5 * * * *') ctx.waitUntil(everyFiveMinutes(env, now));
    else if (event.cron === '0 13 * * *') ctx.waitUntil(runJob(env, now, 'evening', () => eveningCall(env, now)));
    else if (event.cron === '0 14 * * *') ctx.waitUntil(runJob(env, now, 'evening', () => eveningRetry(env, now)));
  },
} satisfies ExportedHandler<Env>;
