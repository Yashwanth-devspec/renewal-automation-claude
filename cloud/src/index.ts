import { candidates, getSettingsApi, patchContact, putSettingsApi, syncPolicies, testCall } from './api';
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
route('POST', '/api/test-call', testCall);
route('POST', '/api/sync', syncPolicies);
route('GET', '/api/candidates', candidates);
route('GET', '/api/settings', getSettingsApi);
route('PUT', '/api/settings', putSettingsApi);
route('PATCH', '/api/contacts/:mobile', patchContact);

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
      const params = Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])]));
      return r.handler(req, env, params);
    }
    return new Response('Not found', { status: 404 });
  },
} satisfies ExportedHandler<Env>;
