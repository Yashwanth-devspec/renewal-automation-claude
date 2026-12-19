import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { UserPlus, ExternalLink, KeyRound, Trash2, AlertTriangle } from 'lucide-react'
import { apiFetch, downloadSnapshot } from '../utils/api'
import type { Health } from '../utils/backendState'
import { describeScrapedAt } from '../utils/format'
import PhoneInput from './PhoneInput'
import BackupsCard from './BackupsCard'

interface AdvisorRow {
  id: string
  name: string
  phone: string
  running: boolean
  phase: 'scrape' | 'send' | null
  mode: string | null
  progress: { done: number, total: number }
  attention: { screen: string, reason: string } | null
  last_event: { type: string, message: string, at: string } | null
  csv: { total: number, pending: number, sent: number, run_label: string }
  safe_test_mode: boolean
  checking: boolean
  health: Health
}

interface Props {
  onOpen: (id: string) => void       // switch to this advisor's workspace
  onChanged: () => void              // advisor list changed (added / removed)
}

const label = { fontSize: '0.82rem', color: 'var(--text-muted)', marginBottom: 6, display: 'block' }

/** Admin: add advisors, watch everyone's runs, open any workspace. */
export default function AdminPage({ onOpen, onChanged }: Props) {
  const [rows, setRows] = useState<AdvisorRow[]>([])
  const [form, setForm] = useState({ id: '', name: '', phone: '', password: '' })
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [resetFor, setResetFor] = useState('')
  const [newPassword, setNewPassword] = useState('')

  const load = () => apiFetch('/api/admin/advisors').then(r => r.json()).then(d => setRows(d.advisors || [])).catch(() => {})

  useEffect(() => {
    load()
    const t = setInterval(load, 4000)   // live-ish overview of everyone's runs
    return () => clearInterval(t)
  }, [])

  const create = async () => {
    setError(''); setNote('')
    const res = await apiFetch('/api/admin/advisors', { method: 'POST', body: JSON.stringify(form) })
    const data = await res.json()
    if (!res.ok) { setError(data.detail || 'Could not add the advisor'); return }
    setNote(`Added ${form.name} — they log in as “${data.id}”.`)
    setForm({ id: '', name: '', phone: '', password: '' })
    load(); onChanged()
  }

  const resetPassword = async (id: string) => {
    setError(''); setNote('')
    const res = await apiFetch(`/api/admin/advisors/${id}/password`, { method: 'POST', body: JSON.stringify({ password: newPassword }) })
    const data = await res.json()
    if (!res.ok) { setError(data.detail || 'Could not change the password'); return }
    setNote(`Password changed for ${id}.`)
    setResetFor(''); setNewPassword('')
  }

  const remove = async (a: AdvisorRow) => {
    if (!window.confirm(`Remove ${a.name} (${a.id})?\n\nThey can no longer log in. Their customer lists and PDFs are kept in an archive folder on the server, not deleted.`)) return
    setError(''); setNote('')
    const res = await apiFetch(`/api/admin/advisors/${a.id}`, { method: 'DELETE' })
    const data = await res.json()
    if (!res.ok) { setError(data.detail || 'Could not remove the advisor'); return }
    setNote(`Removed ${a.name}. Their data was archived on the server.`)
    load(); onChanged()
  }

  const checkNow = async (a: AdvisorRow) => {
    setError(''); setNote('')
    const d = await (await apiFetch('/api/health/check', { method: 'POST', headers: { 'X-Advisor': a.id } })).json()
    if (d.status === 'started') { setNote(`Checking ${a.name}'s portal and WhatsApp — about a minute.`); load() }
    else setError(d.message || 'Could not start the check')
  }

  const healthText = (a: AdvisorRow): [string, string] => {
    const h = a.health
    const when = h?.at ? describeScrapedAt(h.at).label : ''
    if (a.checking) return ['Checking now…', 'badge-blue']
    if (!h?.overall) return ['Not checked yet', 'badge-grey']
    if (h.overall === 'ok') return [`Daily check ✓ ${when}`, 'badge-green']
    if (h.overall === 'attention') return [`${when}: a login needs renewing`, 'badge-amber']
    return [`${when}: problem found`, 'badge-red']
  }

  const broken = rows.filter(a => a.health?.overall === 'broken')

  const runText = (a: AdvisorRow) => {
    if (a.attention) return { text: `Needs them: ${a.attention.reason}`, cls: 'badge-amber' }
    if (a.running) {
      const what = a.phase === 'send' ? 'Sending on WhatsApp' : 'Scraping portal'
      const p = a.progress.total ? ` · ${a.progress.done}/${a.progress.total}` : a.progress.done ? ` · ${a.progress.done} found` : ''
      return { text: `${what}${p}`, cls: 'badge-blue' }
    }
    return { text: 'Idle', cls: 'badge-green' }
  }

  return (
    <motion.div className="stack" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}>
      {error && <div className="banner banner-err"><AlertTriangle size={18} color="#ad3340" /><div className="grow"><div className="title">{error}</div></div></div>}
      {note && <div className="banner banner-ok"><div className="grow"><div className="title">{note}</div></div></div>}
      {broken.length > 0 && (
        <div className="banner banner-err">
          <AlertTriangle size={20} color="#ad3340" />
          <div className="grow">
            <div className="title">The daily check found a problem for {broken.map(a => a.name).join(', ')} — a website may have changed</div>
            <div className="detail">Download the snapshot from their card below — it shows exactly what the page looked like. Runs may fail until it's fixed.</div>
          </div>
        </div>
      )}

      <section>
        <div className="section-head"><span className="section-title">Advisors ({rows.length})</span></div>
        {rows.length === 0 && <div className="glass-card" style={{ padding: '1.25rem', color: 'var(--text-muted)' }}>No advisors yet — add one below.</div>}
        <div className="action-grid">
          {rows.map(a => {
            const r = runText(a)
            const ev = a.last_event
            return (
              <div key={a.id} className="glass-card action-card">
                <h4 style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  {a.name} <span className="badge badge-grey">{a.id}</span>
                  {a.safe_test_mode && <span className="badge badge-amber">test mode</span>}
                </h4>
                <span className={`badge ${r.cls}`} style={{ alignSelf: 'flex-start' }}>
                  <span className={`dot ${a.running ? 'pulse' : ''}`} /> {r.text}
                </span>
                <p className="desc">
                  📞 {a.phone ? `+91 ${a.phone.slice(-10, -5)} ${a.phone.slice(-5)}` : '—'}<br />
                  {a.csv.total ? `${a.csv.run_label} list · ${a.csv.total} customers · ${a.csv.sent} sent · ${a.csv.pending} waiting` : 'No list yet'}
                  {ev && <><br /><span style={{ fontSize: '0.82rem' }}>Last: {ev.message} ({describeScrapedAt(ev.at).label})</span></>}
                </p>
                {(() => {
                  const [ht, hc] = healthText(a)
                  const parts = Object.entries(a.health?.parts || {}).filter(([, r]) => r && r.status !== 'ok' && r.status !== 'skipped')
                  return (
                    <div style={{ fontSize: '0.82rem' }}>
                      <span className={`badge ${hc}`}>{ht}</span>
                      {parts.map(([n, r]) => (
                        <div key={n} style={{ color: r!.status === 'broken' ? '#ad3340' : '#925006', marginTop: 4 }}>
                          {n === 'portal' ? 'Portal' : 'WhatsApp'}: {r!.message}
                        </div>
                      ))}
                    </div>
                  )
                })()}
                {resetFor === a.id ? (
                  <div style={{ display: 'flex', gap: 6 }}>
                    <input className="input-field" type="text" placeholder="New password (8+)" value={newPassword}
                      onChange={e => setNewPassword(e.target.value)} />
                    <button className="premium-btn btn-sm" onClick={() => resetPassword(a.id)}>Save</button>
                    <button className="outline-btn btn-sm" onClick={() => setResetFor('')}>Cancel</button>
                  </div>
                ) : (
                  <div className="btn-row">
                    <button className="premium-btn btn-sm" onClick={() => onOpen(a.id)} style={{ display: 'flex', alignItems: 'center', gap: 6 }}><ExternalLink size={15} /> Open workspace</button>
                    <button className="outline-btn btn-sm" onClick={() => checkNow(a)} disabled={a.running || a.checking}>Check now</button>
                    {!!a.health?.snapshots?.length && (
                      <button className="outline-btn btn-sm" onClick={() => downloadSnapshot(a.health.snapshots![0], a.id).catch(e => setError(e.message))}>Snapshot</button>
                    )}
                    <button className="outline-btn btn-sm" onClick={() => { setResetFor(a.id); setNewPassword('') }}><KeyRound size={15} /> Password</button>
                    <button className="outline-btn btn-sm" onClick={() => remove(a)} disabled={a.running}
                      style={{ color: '#ad3340' }}><Trash2 size={15} /> Remove</button>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </section>

      <BackupsCard />

      <section>
        <div className="section-head"><span className="section-title">Add an advisor</span></div>
        <div className="glass-card" style={{ padding: '1.25rem', display: 'grid', gap: '1rem', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))' }}>
          <label><span style={label}>Login ID (e.g. ramesh)</span>
            <input className="input-field" value={form.id} onChange={e => setForm({ ...form, id: e.target.value.toLowerCase() })} /></label>
          <label><span style={label}>Full name (shown in messages)</span>
            <input className="input-field" value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} /></label>
          <label><span style={label}>Advisor phone (in messages)</span>
            <PhoneInput value={form.phone} onChange={v => setForm({ ...form, phone: v })} /></label>
          <label><span style={label}>Password (8+ characters)</span>
            <input className="input-field" type="text" value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} /></label>
          <div style={{ gridColumn: '1 / -1', display: 'flex', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
            <button className="premium-btn" onClick={create} disabled={!form.id || !form.name || !form.password || (!!form.phone && form.phone.length !== 10)}
              style={{ display: 'flex', alignItems: 'center', gap: 8 }}><UserPlus size={17} /> Add advisor</button>
            <span style={{ color: '#54697b', fontSize: '0.82rem' }}>
              New advisors start in test mode. They then link their own WhatsApp and log in to their own Star Health portal from Connections.
            </span>
          </div>
        </div>
      </section>
    </motion.div>
  )
}
