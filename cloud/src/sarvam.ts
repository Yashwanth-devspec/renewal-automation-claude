/**
 * Sarvam adapter, following Sarvam's instant-outbound docs: the create-call request and the
 * webhook payload (attempt_id, status, final_agent_variables, interaction_transcript, failure_reason).
 * Confirm against a real call log — see docs/superpowers/notes/sarvam-poc.md.
 */
import { DISPOSITIONS, LANGS, type CallResult, type Disposition, type Env, type Lang, type Settings } from './types';

export interface PlaceCall {
  to: string;
  agent: 'customer' | 'dad';
  variables: Record<string, string>;
  webhookUrl: string;
}

/** 10-digit Indian mobile (6–9 start) → 91XXXXXXXXXX, else null. */
export function indianMobile(raw: string): string | null {
  const d = (raw || '').replace(/\D/g, '');
  const ten = d.length === 12 && d.startsWith('91') ? d.slice(2) : d;
  return /^[6-9]\d{9}$/.test(ten) ? `91${ten}` : null;
}

const LANGUAGE_NAME: Record<string, string> = { kn: 'Kannada', te: 'Telugu', hi: 'Hindi', en: 'English' };

/** The rented number as +91…: Sarvam's landline numbers come as 080…, 80…, 9180… or +9180…. */
function agentE164(raw: string): string {
  const d = (raw || '').replace(/\D/g, '').replace(/^0+/, '');
  if (!d) return '';
  return `+${d.length === 10 ? `91${d}` : d}`;
}

/** Sarvam's instant outbound call (docs: voice-agents/api/instant-outbound/create). */
export async function placeCall(env: Env, s: Settings, req: PlaceCall): Promise<{ attemptId: string }> {
  let to = indianMobile(req.to);
  if (s.callTestMode) {
    to = indianMobile(s.testNumber);
    if (!to) throw new Error('test number not set');
  }
  if (!to) throw new Error(`invalid number ${req.to}`);
  const dad = req.agent === 'dad';
  const appId = dad ? s.dadAgentId : s.customerAgentId;
  const version = dad ? s.dadAgentVersion : s.customerAgentVersion;
  const agentNumber = agentE164(s.agentNumber);
  const missing = [!appId && `${req.agent} agent id`, !(version > 0) && `${req.agent} agent version`,
    !s.connectionId && 'connection id', !agentNumber && 'agent phone number'].filter(Boolean);
  if (missing.length) throw new Error(`Sarvam not set up: ${missing.join(', ')}`);
  const language = LANGUAGE_NAME[req.variables.language ?? ''];
  const base = env.SARVAM_BASE_URL.replace(/\/+$/, '').replace(/\/api$/, '');
  const url = `${base}/api/outbounds/v1/orgs/${env.SARVAM_ORG_ID}/workspaces/${env.SARVAM_WORKSPACE_ID}/outbounds`;
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-API-Key': env.SARVAM_API_KEY },
    body: JSON.stringify({
      app_config: {
        app_id: appId,
        app_version: version,
        connection_config: { connection_id: s.connectionId, agent_phone_number: agentNumber },
        agent_variables: req.variables,
        ...(language ? { app_overrides: { initial_language_name: language } } : {}),
      },
      user_config: { user_phone_number: `+${to}` },
      webhook_config: { url: req.webhookUrl },
    }),
  });
  const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok) throw new Error(`sarvam ${res.status}: ${JSON.stringify(data).slice(0, 300)}`);
  const attemptId = String(data.attempt_id ?? data.attemptId ?? '');
  if (!attemptId) throw new Error('sarvam response had no attempt_id');
  return { attemptId };
}

const truthy = (v: unknown): boolean => v === true || v === 1
  || (typeof v === 'string' && ['true', 'yes', '1'].includes(v.trim().toLowerCase()));
const text = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null);

function list(v: unknown): string[] {
  if (Array.isArray(v)) return v.map(String).filter(Boolean);
  if (typeof v === 'string' && v.trim()) {
    try {
      const parsed = JSON.parse(v);
      if (Array.isArray(parsed)) return parsed.map(String).filter(Boolean);
    } catch { /* plain text */ }
    return [v.trim()];
  }
  return [];
}

/** {"policy_no": "date"} as an object, JSON text, or "policy_no: date; policy_no: date". Never throws. */
function dateMap(v: unknown): Record<string, string> {
  let o: unknown = v;
  if (typeof v === 'string' && v.trim()) {
    try { o = JSON.parse(v); } catch {
      o = Object.fromEntries(v.split(/[;\n]/).map((part) => {
        const i = part.lastIndexOf(':');
        return i > 0 ? [part.slice(0, i).trim(), part.slice(i + 1).trim()] : ['', ''];
      }).filter(([k, d]) => k && d));
    }
  }
  if (!o || typeof o !== 'object' || Array.isArray(o)) return {};
  return Object.fromEntries(Object.entries(o as Record<string, unknown>)
    .map(([k, d]) => [policyKey(k), typeof d === 'string' ? d.trim() : ''] as [string, string]).filter(([k, d]) => k && d));
}

const policyKey = (v: unknown): string => (typeof v === 'string' || typeof v === 'number' ? String(v).replace(/\s+/g, '') : '');

/** policy_outcomes: [{policy_number, disposition, promised_date}] (a list or its JSON text) → policy → date. */
function outcomeDates(v: unknown): Record<string, string> {
  let list: unknown = v;
  if (typeof v === 'string') {
    try { list = JSON.parse(v); } catch { return {}; }
  }
  if (!Array.isArray(list)) return {};
  const out: Record<string, string> = {};
  for (const o of list) {
    if (!o || typeof o !== 'object') continue;
    const r = o as Record<string, unknown>;
    const key = policyKey(r.policy_number ?? r.policy_no);
    const date = typeof r.promised_date === 'string' ? r.promised_date.trim() : '';
    if (key && date) out[key] = date;
  }
  return out;
}

function transcriptText(v: unknown): string {
  if (typeof v === 'string') return v;
  if (Array.isArray(v)) {
    return v.map((t) => {
      if (typeof t === 'string') return t;
      const o = t as Record<string, unknown>;
      return `${o.role ?? o.speaker ?? ''}: ${o.en_text ?? o.text ?? o.content ?? o.message ?? ''}`;
    }).join('\n');
  }
  return '';
}

const NOT_CONNECTED: Record<string, Disposition> = {
  no_answer: 'no_answer', 'no-answer': 'no_answer', unanswered: 'no_answer',
  busy: 'busy', rejected: 'busy', declined: 'busy',
  switched_off: 'switched_off', unreachable: 'switched_off', failed: 'switched_off',
};

/** Never throws: anything unreadable becomes result_unknown / needs_human with confident=false. */
export function parseResult(payload: unknown, _callDate: string): CallResult {
  const p = (payload && typeof payload === 'object' ? payload : {}) as Record<string, unknown>;
  const vars = (p.final_agent_variables && typeof p.final_agent_variables === 'object'
    ? p.final_agent_variables : {}) as Record<string, unknown>;
  const status = String(p.call_status ?? p.status ?? '').trim().toLowerCase();
  // The agent's outputs prove a conversation happened, whatever the status word says.
  const hasOutputs = text(vars.disposition) !== null;
  const knownMiss = Object.prototype.hasOwnProperty.call(NOT_CONNECTED, status);
  const connected = hasOutputs || (p.connected !== undefined ? truthy(p.connected) : ['connected', 'completed'].includes(status));
  const lang = text(vars.language);

  const r: CallResult = {
    attemptId: String(p.attempt_id ?? ''),
    connected,
    durationSec: Number(p.duration_seconds ?? p.duration ?? 0) || 0,
    language: lang && (LANGS as readonly string[]).includes(lang) ? (lang as Lang) : null,
    nameConfirmed: truthy(vars.name_confirmed),
    disposition: 'result_unknown',
    promisedDateText: text(vars.promised_date_text),
    promisedDates: { ...outcomeDates(vars.policy_outcomes), ...dateMap(vars.promised_dates) },
    promisedDate: null,
    callbackAt: text(vars.callback_at),
    whatsappRequested: truthy(vars.whatsapp_requested),
    questions: list(vars.questions),
    summary: text(vars.summary) ?? '',
    dncRequested: truthy(vars.dnc_requested),
    explicitLanguageRequest: truthy(vars.explicit_language_request),
    confident: truthy(vars.confident),
    transcript: transcriptText(p.interaction_transcript),
  };

  if (!connected) {
    const why = text(p.failure_reason);
    if (why && !r.summary) r.summary = `Call could not be placed: ${why}`;
    if (knownMiss || p.connected !== undefined) {
      r.disposition = knownMiss ? NOT_CONNECTED[status] : 'no_answer';
      r.confident = true;
    } else {                 // a status we don't know and no outputs: unclear, a person looks at it
      r.disposition = 'result_unknown';
      r.confident = false;
    }
    return r;
  }
  const d = text(vars.disposition);
  if (!d) {
    r.disposition = 'result_unknown';
    r.confident = false;
  } else if ((DISPOSITIONS as readonly string[]).includes(d)) {
    r.disposition = d as Disposition;
  } else {
    r.disposition = 'needs_human';
    r.confident = false;
  }
  return r;
}
