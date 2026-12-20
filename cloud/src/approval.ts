import { coverage, portalReason, staleAtApproval } from './portal';
import { getSettings, loadPolicyFacts, nowIso, policiesByNo, uid } from './db';
import { istDate } from './time';
import type { BatchRow, Disposition, Env } from './types';

const LABEL: Record<Disposition, string> = {
  will_pay: 'Will pay', already_paid: 'Says paid', send_notice: 'Asked for notice', callback_requested: 'Call back',
  no_answer: 'No answer', busy: 'Busy', switched_off: 'Switched off', dropped: 'Call dropped',
  question_for_advisor: 'Question for you', wants_human: 'Wants to talk to you', not_renewing: 'Not renewing',
  complaint: 'Complaint', needs_human: 'Needs you', wrong_number: 'Wrong number', do_not_call: 'Do not call',
  not_policyholder: 'Family member answered', result_unknown: 'Unclear',
};
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const YMD = /^\d{4}-\d{2}-\d{2}$/;
const REASONS = ['paid', 'later', 'dnc'] as const;

const esc = (s: string): string =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);
const day = (ymd: string): string => `${Number(ymd.slice(8, 10))} ${MONTHS[Number(ymd.slice(5, 7)) - 1] ?? ''}`;
const rupees = (v: string): string => {
  const n = Number(String(v).replace(/[,₹\s]/g, ''));
  return Number.isFinite(n) && v !== '' ? `₹${Math.round(n).toLocaleString('en-IN')}` : esc(v);
};
function istClock(iso: string): string {
  const d = new Date(Date.parse(iso) + 330 * 60_000);
  return `${day(d.toISOString().slice(0, 10))}, ${d.toISOString().slice(11, 16)}`;
}

const CSS = `*{box-sizing:border-box}body{margin:0;font:17px/1.4 system-ui,sans-serif;color:#1b1b1b;background:#f6f7f9}
header{padding:16px;background:#0b5;color:#fff}h1{font-size:20px;margin:0}.sub{margin:4px 0 0;opacity:.9;font-size:15px}
.test{background:#ffd54d;color:#000;padding:10px 16px;font-weight:600}ul{list-style:none;margin:0;padding:0}
li{background:#fff;border-bottom:1px solid #e3e5e8;padding:14px 16px;display:flex;flex-wrap:wrap;align-items:flex-start;gap:12px}
.call{width:30px;height:30px;margin:2px 0 0;flex:none;accent-color:#0b5}label.who{flex:1;display:flex;flex-direction:column}
.who span{color:#555;font-size:15px}.reasons{display:none;width:100%;padding-left:42px;gap:8px;flex-wrap:wrap;font-size:15px}
.call:not(:checked)~.reasons{display:flex}.reasons label{border:1px solid #c8ccd1;border-radius:18px;padding:6px 12px}
.reasons input[type=date]{font:inherit;margin-left:6px}.bar{position:sticky;bottom:0;padding:12px 16px;background:#fff;border-top:1px solid #e3e5e8}
button{width:100%;font:600 19px system-ui;padding:14px;border:0;border-radius:10px;background:#0b5;color:#fff}
.msg{padding:24px 16px;font-size:18px}`;
const SCRIPT = `(()=>{const f=document.forms[0];if(!f)return;const b=f.querySelector('button');
const u=()=>{const n=f.querySelectorAll('.call:checked').length;b.textContent=n?'Approve '+n+' call'+(n==1?'':'s'):'Approve — call nobody'};
f.addEventListener('change',u);u()})()`;
const HEADERS = {
  'Content-Type': 'text/html; charset=utf-8',
  'Cache-Control': 'no-store',
  'Referrer-Policy': 'no-referrer',
  'X-Robots-Tag': 'noindex',
  'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
};

function html(title: string, inner: string, status = 200, testMode = false): Response {
  const banner = testMode ? '<div class="test">TEST MODE — every call goes to the test number</div>' : '';
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>${esc(title)}</title><style>${CSS}</style></head><body>${banner}${inner}<script>${SCRIPT}</script></body></html>`,
  { status, headers: HEADERS });
}
const message = (title: string, text: string, status: number, testMode: boolean) =>
  html(title, `<header><h1>StarRenewals</h1></header><p class="msg">${esc(text)}</p>`, status, testMode);

type PageState = 'open' | 'expired' | 'replaced' | 'skipped' | 'decided';
function stateOf(b: BatchRow, now = Date.now()): PageState {
  if (b.dad_approval === 'skipped_by_operator') return 'skipped';
  if (b.dad_approval === 'approved') return 'decided';
  if (b.state === 'awaiting_dad') return b.expires_at && Date.parse(b.expires_at) > now ? 'open' : 'expired';
  if (b.state === 'expired') return 'expired';
  return 'replaced';
}

function closedPage(b: BatchRow, st: Exclude<PageState, 'open'>, forPost: boolean, testMode: boolean): Response {
  const calls = JSON.parse(b.policy_nos).length - Object.keys(JSON.parse(b.dad_excluded)).length;
  switch (st) {
    case 'expired': return message('Link expired', 'This link has expired. Nothing was changed.', 410, testMode);
    case 'replaced': return message('List replaced', 'This list was replaced by a newer one or cancelled. Nothing was changed.', 410, testMode);
    case 'skipped': return message('Already approved', 'These calls were already approved by the operator, so this list cannot be changed.', forPost ? 409 : 200, testMode);
    default: return message('Already decided', `This list was already decided: ${calls} call${calls === 1 ? '' : 's'}.`, forPost ? 409 : 200, testMode);
  }
}

async function findBatch(env: Env, token: string): Promise<BatchRow | null> {
  return env.DB.prepare('SELECT * FROM batches WHERE token = ?').bind(token).first<BatchRow>();
}

export async function approvalPage(_req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const b = await findBatch(env, params.token);
  if (!b) return new Response('Not found', { status: 404 });
  const s = await getSettings(env.DB);
  const st = stateOf(b);
  if (st !== 'open') return closedPage(b, st, false, s.callTestMode);

  const nos: string[] = JSON.parse(b.policy_nos);
  const facts = await loadPolicyFacts(env.DB, await policiesByNo(env.DB, nos));
  const latest = await coverage(env.DB);
  const today = istDate(new Date());
  const rows = nos.flatMap((no, i) => {
    const f = facts.find((x) => x.policy.policy_no === no);
    if (!f) return [];
    const p = f.policy;
    if (portalReason(p, latest, today)) {
      return [`<li><b>${esc(p.name)}</b> · Skipped: portal data old. Scrape again.</li>`];
    }
    const id = `p${i}`;
    const v = esc(no);
    const last = f.ctx.openPromiseDate ? `Will pay ${day(f.ctx.openPromiseDate)}`
      : f.last?.disposition ? `${LABEL[f.last.disposition]} (${day(istDate(new Date(f.last.at)))})` : '';
    return [`<li><input type="hidden" name="shown" value="${v}"><input class="call" type="checkbox" id="${id}" name="call" value="${v}" checked>
<label class="who" for="${id}"><b>${esc(f.contact.display_name || p.name)}</b><span>${rupees(p.premium)} · due ${day(p.to_date)}</span>${last ? `<span>${esc(last)}</span>` : ''}</label>
<div class="reasons"><span>Why? (optional)</span>
<label><input type="radio" name="reason_${v}" value="paid"> Paid</label>
<label><input type="radio" name="reason_${v}" value="later"> Will pay on <input type="date" name="date_${v}"></label>
<label><input type="radio" name="reason_${v}" value="dnc"> Don't call</label></div></li>`];
  });
  return html('Calls planned', `<header><h1>StarRenewals · Calls planned (${rows.length})</h1>
<p class="sub">Untick anyone who should not be called. Link valid until ${istClock(b.expires_at ?? nowIso())}.</p></header>
<form method="post"><ul>${rows.join('')}</ul><div class="bar"><button type="submit">Approve</button></div></form>`, 200, s.callTestMode);
}

export async function approvalSubmit(req: Request, env: Env, params: Record<string, string>): Promise<Response> {
  const db = env.DB;
  const b = await findBatch(env, params.token);
  if (!b) return new Response('Not found', { status: 404 });
  const s = await getSettings(db);
  const st = stateOf(b);
  if (st !== 'open') return closedPage(b, st, true, s.callTestMode);

  const form = await req.formData().catch(() => new FormData());
  const inBatch: string[] = JSON.parse(b.policy_nos);
  const all = (k: string) => form.getAll(k).map(String);
  const shown = all('shown');
  const ticked = new Set(all('call'));
  const excludedSet = new Set([...all('excluded'), ...shown.filter((p) => !ticked.has(p))]);
  const excluded = inBatch.filter((p) => excludedSet.has(p));
  const reasons: Record<string, string> = {};
  for (const p of excluded) {
    const r = String(form.get(`reason_${p}`) ?? '');
    reasons[p] = (REASONS as readonly string[]).includes(r) ? r : '';
  }
  const now = nowIso();
  const requested = inBatch.filter(no => !excludedSet.has(no));
  const skipped = await staleAtApproval(db, requested, istDate(new Date(now)));
  const finalState = !requested.length ? 'done' : requested.length === skipped.length ? 'stale' : 'approved';
  const won = await db.prepare(`UPDATE batches SET state = ?, portal_skipped = ?, dad_approval = 'approved', dad_excluded = ?, decided_at = ?
      WHERE id = ? AND state = 'awaiting_dad' AND expires_at > ? AND policy_nos = ?`)
    .bind(finalState, JSON.stringify(skipped), JSON.stringify(reasons), now, b.id, now, b.policy_nos).run();
  if (won.meta.changes !== 1) {
    const fresh = await findBatch(env, params.token);
    const fst = fresh ? stateOf(fresh) : 'replaced';
    return closedPage(fresh ?? b, fst === 'open' ? 'decided' : fst, true, s.callTestMode);
  }

  const mobileOf = '(SELECT mobile FROM policies WHERE policy_no = ?)';
  const effects: D1PreparedStatement[] = [];
  for (const p of excluded) {
    if (reasons[p] === 'paid') {
      effects.push(db.prepare(`UPDATE contacts SET dad_says_paid_at = ?, updated_at = ? WHERE mobile = ${mobileOf}`).bind(now, now, p));
    } else if (reasons[p] === 'dnc') {
      effects.push(db.prepare(`UPDATE contacts SET do_not_call = 1, dnc_reason = 'dad', dnc_at = ?, updated_at = ?
          WHERE mobile = ${mobileOf} AND do_not_call = 0`).bind(now, now, p));
    } else if (reasons[p] === 'later') {
      const date = String(form.get(`date_${p}`) ?? '');
      if (!YMD.test(date)) continue;
      effects.push(
        db.prepare("UPDATE promises SET state = 'superseded' WHERE policy_no = ? AND state = 'open'").bind(p),
        db.prepare(`INSERT INTO promises (id, policy_no, promised_date, after_expiry, source, state, created_at)
            SELECT ?, policy_no, ?, CASE WHEN ? > to_date THEN 1 ELSE 0 END, 'dad', 'open', ? FROM policies WHERE policy_no = ?`)
          .bind(uid(), date, date, now, p),
      );
    }
  }
  if (effects.length) await db.batch(effects);
  const calls = requested.length - skipped.length;
  if (skipped.length) return message('Scrape again', `${calls} approved. ${skipped.length} skipped because portal data is old or missing.`, 200, s.callTestMode);
  return message('Approved', calls ? `Approved — ${calls} call${calls === 1 ? '' : 's'} will be made. Thank you.`
    : 'Done — nobody will be called. Thank you.', 200, s.callTestMode);
}
