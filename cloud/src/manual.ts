import { loadCandidates, reserveBatch } from './api';
import { getSettings, policiesByNo } from './db';
import { dispatchTick, type Placer } from './dispatch';
import { body, json } from './http';
import { normMobile } from './rules';
import { inCallingWindow, istDate } from './time';
import type { Env } from './types';

export async function callNow(req: Request, env: Env, now = new Date(), place?: Placer): Promise<Response> {
  const input = await body(req);
  const db = env.DB;
  const s = await getSettings(db);
  const mobile = normMobile(String(input.mobile || ''));
  const nos = input.policy_nos;
  if (input.confirmed !== true || input.test !== s.callTestMode || !mobile || !Array.isArray(nos)
      || !nos.length || nos.some(n=>typeof n!=='string') || new Set(nos).size!==nos.length)
    return json({error:'Confirm the contact and current calling mode again.'},400);
  if (!inCallingWindow(now,s.noSundayCalls)) return json({error:'Outside calling hours. Nothing scheduled.'},409);
  const rows = await policiesByNo(db,nos);
  const changed = () => json({error:'Contact or eligibility changed. Refresh and review the queue.'},409);
  if (rows.length!==nos.length || rows.some(p=>normMobile(p.mobile)!==mobile || p.to_date<istDate(now))) return changed();
  let batch = typeof input.batch==='string' ? input.batch : '';
  const fresh = !batch;
  if (fresh) {
    const {candidates,call_again} = await loadCandidates(env,now,s,0);
    const eligible = [...candidates,...(input.extra===true ? call_again : [])].filter(p=>normMobile(p.mobile)===mobile);
    if (eligible.length!==nos.length || eligible.some(p=>!nos.includes(p.policy_no))) return changed();
    const reserved = await reserveBatch(new Request(req.url,{method:'POST',body:JSON.stringify({policy_nos:nos,skip_dad:true,extra:input.extra===true})}),env,true,now);
    if (!reserved.ok) return reserved;
    batch = (await reserved.json<{id:string}>()).id;
  } else {
    const assigned = await db.prepare('SELECT policy_no FROM policies WHERE batch_id=? AND substr(mobile,-10)=? AND renewed=0')
      .bind(batch,mobile).all<{policy_no:string}>();
    if (assigned.results.length!==nos.length || rows.some(p=>p.batch_id!==batch)) return changed();
  }
  try {
    const result = await dispatchTick(env,now,place,{batch,mobile,policies:nos,test:s.callTestMode});
    if (result.placed===1) return json({submitted:true,batch});
    const why = Object.keys(result.skipped).join(', ').replaceAll('_',' ') || 'already processed or excluded';
    return json({error:'Submission not confirmed ('+why+'). Check Call history before retrying.'},409);
  } finally {
    // Never leave a refused one-off in the automatic queue. Keep any genuine in-flight claim.
    if (fresh) await db.batch([
      db.prepare("UPDATE batches SET state='cancelled' WHERE id=? AND state='approved'").bind(batch),
      db.prepare("UPDATE policies SET batch_id=NULL WHERE batch_id=? AND EXISTS (SELECT 1 FROM batches WHERE id=? AND state='cancelled')").bind(batch,batch),
    ]);
  }
}
