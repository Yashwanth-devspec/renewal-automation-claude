import { useState, useEffect, useRef } from 'react'
import { motion } from 'framer-motion'
import { Save, AlertCircle, CheckCircle2, FlaskConical, UserRound, MessageSquareText, Cake, PhoneCall } from 'lucide-react'
import { apiFetch } from '../utils/api'
import PhoneInput from './PhoneInput'
import UpdatesCard from './UpdatesCard'
import SyncCard from './SyncCard'
import { toTenDigits } from '../utils/format'

type Config = {
  SAFE_TEST_MODE: boolean
  TEST_NUMBER: string
  ADVISOR_NAME: string
  ADVISOR_TITLE: string
  ADVISOR_COMPANY: string
  ADVISOR_PHONE: string
  WHATSAPP_MESSAGE: string
  REMINDER_MESSAGE: string
  BIRTHDAY_SENDER: boolean
  VOICE_WORKER_URL: string
  VOICE_TOKEN: string
  CALL_TEST_MODE: boolean
  CONSENT_REQUIRED: boolean
  DAD_PHONE: string
  DAD_LANG: string
  OPERATOR_PHONE: string
  NO_SUNDAY_CALLS: boolean
  CALL_BUDGET_INR: number
  CALL_BENEFIT_LINES: string
  SARVAM_CUSTOMER_AGENT: string
  SARVAM_DAD_AGENT: string
  SARVAM_CUSTOMER_VERSION: string
  SARVAM_DAD_VERSION: string
  SARVAM_CONNECTION_ID: string
  SARVAM_AGENT_NUMBER: string
}
type TemplateKey = 'WHATSAPP_MESSAGE' | 'REMINDER_MESSAGE'

const EMPTY: Config = {
  SAFE_TEST_MODE: true, TEST_NUMBER: '', ADVISOR_NAME: '', ADVISOR_TITLE: '', ADVISOR_COMPANY: '',
  ADVISOR_PHONE: '', WHATSAPP_MESSAGE: '', REMINDER_MESSAGE: '', BIRTHDAY_SENDER: false,
  VOICE_WORKER_URL: '', VOICE_TOKEN: '', CALL_TEST_MODE: true, CONSENT_REQUIRED: true, DAD_PHONE: '', DAD_LANG: 'kn',
  OPERATOR_PHONE: '', NO_SUNDAY_CALLS: false, CALL_BUDGET_INR: 3000, CALL_BENEFIT_LINES: '',
  SARVAM_CUSTOMER_AGENT: '', SARVAM_DAD_AGENT: '',
  SARVAM_CUSTOMER_VERSION: '', SARVAM_DAD_VERSION: '', SARVAM_CONNECTION_ID: '', SARVAM_AGENT_NUMBER: '',
}

const PLACEHOLDERS = ['name', 'due_in', 'due_date', 'expiry_date', 'premium', 'sum_insured', 'product_type', 'policy_no',
                      'advisor_name', 'advisor_title', 'advisor_company', 'advisor_phone']

// A sample customer, to preview what the message will look like
// (names are sent in normal case; {due_in} is counted on the day the message is sent)
function sampleCustomer() {
  const due = new Date(Date.now() + 6 * 86400000)
  const options = { timeZone: 'Asia/Kolkata' }
  return { name: 'Ravi Kumar', due_in: 'in 6 days',
    due_date: due.toLocaleDateString('en-GB', { ...options, weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' }),
    expiry_date: due.toLocaleDateString('en-GB', options).replaceAll('/', '-'),
                 premium: '17,755', sum_insured: '5,00,000', product_type: 'STAR COMPREHENSIVE', policy_no: '1099111709119575' }
}

const phoneShown = (d: string) => (d.length === 10 ? `+91 ${d.slice(0, 5)} ${d.slice(5)}` : '')

function preview(template: string, c: Config) {
  const values: Record<string, string> = {
    ...sampleCustomer(), advisor_name: c.ADVISOR_NAME, advisor_title: c.ADVISOR_TITLE,
    advisor_company: c.ADVISOR_COMPANY, advisor_phone: phoneShown(c.ADVISOR_PHONE),
  }
  return template.replace(/\{(\w+)\}/g, (m, k) => (k in values ? values[k] : m))
}

// WhatsApp-style formatting for the preview: *bold*, _italic_, and "> " highlighted lines
function inline(line: string, key: string) {
  return line.split(/(\*[^*\n]+\*|_[^_\n]+_)/g).map((part, i) =>
    /^\*[^*\n]+\*$/.test(part) ? <strong key={`${key}-${i}`}>{part.slice(1, -1)}</strong>
      : /^_[^_\n]+_$/.test(part) ? <em key={`${key}-${i}`}>{part.slice(1, -1)}</em>
      : <span key={`${key}-${i}`}>{part}</span>)
}

function WhatsAppText({ text }: { text: string }) {
  return (
    <>
      {text.split('\n').map((line, i) => line.startsWith('> ')
        ? <span key={i} style={{ display: 'block', borderLeft: '3px solid #25d36688', paddingLeft: 8 }}>{inline(line.slice(2), String(i))}</span>
        : <span key={i}>{inline(line, String(i))}{'\n'}</span>)}
    </>
  )
}

export default function Settings({ voiceJump = false }: { voiceJump?: boolean }) {
  useEffect(() => {
    if (!voiceJump) return
    const frame = requestAnimationFrame(() => document.getElementById('voice-settings')?.scrollIntoView())
    return () => cancelAnimationFrame(frame)
  }, [voiceJump])
  const [config, setConfig] = useState<Config>(EMPTY)
  const [saved, setSaved] = useState<Config>(EMPTY)
  const [loaded, setLoaded] = useState(false)
  const [status, setStatus] = useState({ type: '', msg: '' })
  const [workerState, setWorkerState] = useState<{
    checked: boolean
    reachable: boolean
    error?: string
    customerAgentVersion?: number
    dadAgentVersion?: number
    customerAgentId?: string
    dadAgentId?: string
    connectionId?: string
    agentNumber?: string
    missing?: string[]
    lastTestCall?: { placed_at: string; connected: number | null; disposition: string | null; summary: string | null } | null
  }>({ checked: false, reachable: false })
  const refs = { WHATSAPP_MESSAGE: useRef<HTMLTextAreaElement>(null), REMINDER_MESSAGE: useRef<HTMLTextAreaElement>(null) }
  const [lastBox, setLastBox] = useState<TemplateKey>('WHATSAPP_MESSAGE')

  const loadWorkerState = () => {
    apiFetch('/api/voice/overview')
      .then(async r => {
        const d = await r.json().catch(() => ({}))
        if (!r.ok) {
          setWorkerState({ checked: true, reachable: false, error: d.error || 'Voice service unreachable' })
          return
        }
        setWorkerState({
          checked: true,
          reachable: true,
          customerAgentVersion: d.customer_agent_version,
          dadAgentVersion: d.dad_agent_version,
          customerAgentId: d.customer_agent_id,
          dadAgentId: d.dad_agent_id,
          connectionId: d.connection_id,
          agentNumber: d.agent_number,
          missing: d.missing_voice_config || [],
          lastTestCall: d.last_test_call ?? null,
        })
      })
      .catch(() => setWorkerState({ checked: true, reachable: false, error: 'Could not reach voice service' }))
  }

  useEffect(() => {
    apiFetch('/api/config')
      .then(r => {
        if (!r.ok) throw new Error()
        return r.json()
      })
      .then(d => {
        if (!d || typeof d !== 'object' || !('SAFE_TEST_MODE' in d)) throw new Error()
        const c: Config = {
          SAFE_TEST_MODE: Boolean(d.SAFE_TEST_MODE),
          TEST_NUMBER: toTenDigits(d.TEST_NUMBER ?? ''),
          ADVISOR_NAME: d.ADVISOR_NAME ?? '', ADVISOR_TITLE: d.ADVISOR_TITLE ?? '', ADVISOR_COMPANY: d.ADVISOR_COMPANY ?? '',
          ADVISOR_PHONE: toTenDigits(d.ADVISOR_PHONE ?? ''),
          WHATSAPP_MESSAGE: d.WHATSAPP_MESSAGE ?? '', REMINDER_MESSAGE: d.REMINDER_MESSAGE ?? '',
          BIRTHDAY_SENDER: Boolean(d.BIRTHDAY_SENDER),
          VOICE_WORKER_URL: d.VOICE_WORKER_URL ?? '', VOICE_TOKEN: d.VOICE_TOKEN ?? '',
          CALL_TEST_MODE: d.CALL_TEST_MODE !== false, CONSENT_REQUIRED: d.CONSENT_REQUIRED !== false,
          DAD_PHONE: toTenDigits(d.DAD_PHONE ?? ''), DAD_LANG: d.DAD_LANG || 'kn', OPERATOR_PHONE: toTenDigits(d.OPERATOR_PHONE ?? ''),
          NO_SUNDAY_CALLS: Boolean(d.NO_SUNDAY_CALLS), CALL_BUDGET_INR: Number(d.CALL_BUDGET_INR ?? 3000) || 0,
          CALL_BENEFIT_LINES: d.CALL_BENEFIT_LINES ?? '',
          SARVAM_CUSTOMER_AGENT: d.SARVAM_CUSTOMER_AGENT ?? '', SARVAM_DAD_AGENT: d.SARVAM_DAD_AGENT ?? '',
          SARVAM_CUSTOMER_VERSION: String(d.SARVAM_CUSTOMER_VERSION ?? ''), SARVAM_DAD_VERSION: String(d.SARVAM_DAD_VERSION ?? ''),
          SARVAM_CONNECTION_ID: d.SARVAM_CONNECTION_ID ?? '', SARVAM_AGENT_NUMBER: d.SARVAM_AGENT_NUMBER ?? '',
        }
        setConfig(c); setSaved(c); setLoaded(true)
        if (c.VOICE_WORKER_URL) loadWorkerState()
      })
      .catch(() => setStatus({ type: 'error', msg: 'Could not load settings — check the connection.' }))
  }, [])

  const set = <K extends keyof Config>(k: K, v: Config[K]) => { setStatus({ type: '', msg: '' }); setConfig(prev => ({ ...prev, [k]: v })) }
  const [sampleBusy, setSampleBusy] = useState(false)
  const [sampleMsg, setSampleMsg] = useState('')
  const sendSample = async () => {
    setSampleBusy(true); setSampleMsg('')
    try {
      const res = await apiFetch('/api/birthdays/sample', { method: 'POST' })
      setSampleMsg(res.ok ? '✓ Sending — WhatsApp opens; the card arrives on your test number in a minute.'
        : (await res.json()).detail || 'Could not send the sample')
    } catch { setSampleMsg('Could not reach the app.') }
    finally { setSampleBusy(false) }
  }
  const dirty = loaded && JSON.stringify(config) !== JSON.stringify(saved)

  // Put {placeholder} where the cursor is in the message box last used
  const insert = (ph: string) => {
    const box = refs[lastBox].current
    const token = `{${ph}}`
    const text = config[lastBox]
    const at = box ? box.selectionStart : text.length
    set(lastBox, text.slice(0, at) + token + text.slice(box ? box.selectionEnd : at))
    requestAnimationFrame(() => { box?.focus(); box?.setSelectionRange(at + token.length, at + token.length) })
  }

  const [saving, setSaving] = useState(false)
  const handleSave = async () => {
    if (!loaded || saving) return
    const live = [saved.SAFE_TEST_MODE && !config.SAFE_TEST_MODE && 'WhatsApp messages',
      saved.CALL_TEST_MODE && !config.CALL_TEST_MODE && 'voice calls'].filter(Boolean)
    if (live.length && !window.confirm('Switch to real recipients for ' + live.join(' and ') + '?')) return
    setSaving(true)
    setStatus({ type: '', msg: 'Saving…' })
    try {
      const res = await apiFetch('/api/config', { method: 'POST', body: JSON.stringify(config) })
      const data = await res.json()
      if (!res.ok) throw new Error()
      if (data.status === 'ok' && data.warning) {
        setSaved(config)
        setStatus({ type: 'error', msg: data.warning })
        if (config.VOICE_WORKER_URL) loadWorkerState()
      } else if (data.status === 'ok') {
        setSaved(config)
        setStatus({ type: 'success', msg: 'Settings saved and synced with Voice Worker' })
        if (config.VOICE_WORKER_URL) loadWorkerState()
        setTimeout(() => setStatus(s => (s.type === 'success' ? { type: '', msg: '' } : s)), 3000)
      } else {
        setStatus({ type: 'error', msg: (data.errors || []).join(' · ') || data.detail || 'Could not save settings.' })
      }
    } catch {
      setStatus({ type: 'error', msg: 'Could not save — check the connection.' })
    } finally { setSaving(false) }
  }

  const template = (key: TemplateKey, title: string, help: string) => (
    <div style={{ display: 'grid', gap: '1rem', gridTemplateColumns: 'repeat(auto-fit, minmax(min(300px, 100%), 1fr))', marginBottom: '1.5rem' }}>
      <div>
        <label className="field-label" style={{ color: 'var(--text-main)', fontWeight: 600 }}>{title}</label>
        <div className="field-help" style={{ marginTop: 0, marginBottom: '0.5rem' }}>{help}</div>
        <textarea ref={refs[key]} className="input-field" rows={14} value={config[key]}
          onFocus={() => setLastBox(key)} onChange={e => set(key, e.target.value)} />
      </div>
      <div>
        <label className="field-label" style={{ display: 'flex', justifyContent: 'space-between' }}>
          <span>Preview (sample customer)</span>
          {key === 'WHATSAPP_MESSAGE' && (() => {
            const n = preview(config[key], config).length
            return <span style={{ color: n > 1024 ? '#ad3340' : '#54697b' }}>{n} / 1024 characters{n > 1024 && ' — too long for WhatsApp'}</span>
          })()}
        </label>
        <div style={{ background: '#0b141a', borderRadius: 10, padding: '1rem', height: 'calc(100% - 1.9rem)', minHeight: 200 }}>
          <div style={{
            background: '#005c4b', color: '#e9edef', borderRadius: '8px 0 8px 8px', padding: '0.6rem 0.75rem',
            fontSize: '0.86rem', lineHeight: 1.45, whiteSpace: 'pre-wrap', marginLeft: 'auto', maxWidth: '92%', width: 'fit-content',
          }}>
            <WhatsAppText text={preview(config[key], config)} />
          </div>
        </div>
      </div>
    </div>
  )

  return (
    <motion.div className="stack" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}
      style={{ gap: '1.25rem' }}>

      <nav className="task-links" aria-label="Settings sections">
        {Object.entries({'wa-test':'WhatsApp test', profile:'Your details', messages:'Templates', 'voice-settings':'Voice calling',
          birthday:'Birthdays', maintenance:'Sync & updates'}).map(([id, label]) =>
          <button key={id} onClick={() => document.getElementById(id)?.scrollIntoView()}>{label}</button>)}
      </nav>
      <section id="wa-test" className="glass-card settings-section">
        <h3><FlaskConical size={18} color="#925006" /> WhatsApp test mode</h3>
        <p className="sub">While test mode is on, <b>every</b> WhatsApp message goes to your test number instead of the customer — use it to try things safely. Turn it off to message real customers.</p>
        <div className="form-grid" style={{ alignItems: 'start' }}>
          <div>
            <label className="field-label">Test mode</label>
            <label className="switch">
              <input type="checkbox" checked={config.SAFE_TEST_MODE} onChange={e => set('SAFE_TEST_MODE', e.target.checked)} />
              <span className="track" />
              <span style={{ fontWeight: 600, color: config.SAFE_TEST_MODE ? '#925006' : '#096a49' }}>
                {config.SAFE_TEST_MODE ? 'On — messages go to the test number' : 'Off — messages go to customers'}
              </span>
            </label>
          </div>
          <div>
            <label className="field-label">Test number (your own WhatsApp)</label>
            <PhoneInput value={config.TEST_NUMBER} onChange={v => set('TEST_NUMBER', v)} placeholder="9876543210" />
          </div>
        </div>
      </section>

      <section id="profile" className="glass-card settings-section">
        <h3><UserRound size={18} color="#005e56" /> Your details</h3>
        <p className="sub">Shown as your signature at the end of every message.</p>
        <div className="form-grid">
          {([
            ['ADVISOR_NAME', 'Name', 'N Shiva'],
            ['ADVISOR_TITLE', 'Title', 'Senior Insurance Advisor'],
            ['ADVISOR_COMPANY', 'Company line', 'LIC & Star Health Insurance'],
          ] as const).map(([key, label, example]) => (
            <div key={key}>
              <label className="field-label">{label}</label>
              <input className="input-field" value={config[key]} placeholder={`e.g. ${example}`} onChange={e => set(key, e.target.value)} />
            </div>
          ))}
          <div>
            <label className="field-label">Phone number</label>
            <PhoneInput value={config.ADVISOR_PHONE} onChange={v => set('ADVISOR_PHONE', v)} />
          </div>
        </div>
      </section>

      <section id="messages" className="glass-card settings-section">
        <h3><MessageSquareText size={18} color="#096a49" /> Messages</h3>
        <p className="sub">
          Click a field to put it where your cursor is — it's filled in for each customer. <b>*text*</b> shows in bold on WhatsApp.
        </p>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: '1.25rem' }}>
          {PLACEHOLDERS.map(ph => <button key={ph} type="button" className="chip" onClick={() => insert(ph)}>{`{${ph}}`}</button>)}
        </div>
        {template('WHATSAPP_MESSAGE', 'Renewal notice', 'Sent with the renewal notice PDF.')}
        {template('REMINDER_MESSAGE', 'Reminder', 'Text only. The standard reminder automatically changes for tomorrow and today. Custom text stays as written.')}
      </section>

      <section id="voice-settings" className="glass-card settings-section">
        <h3><PhoneCall size={18} color="#005e56" /> Voice calling</h3>
        <p className="sub">
          The AI assistant calls customers about their renewal from the batches you and Dad approve (see the Calls tab).
          While <b>call test mode</b> is on, <b>every</b> call — customers and Dad's evening summary — goes to your test number.
        </p>
        <h4 className="subhead">Safety</h4>
        <div className="form-grid" style={{ alignItems: 'start' }}>
          <div>
            <label className="field-label">Call test mode</label>
            <label className="switch">
              <input type="checkbox" checked={config.CALL_TEST_MODE} onChange={e => set('CALL_TEST_MODE', e.target.checked)} />
              <span className="track" />
              <span style={{ fontWeight: 600, color: config.CALL_TEST_MODE ? '#925006' : '#096a49' }}>
                {config.CALL_TEST_MODE ? 'On — test number only' : 'Off — real customers'}
              </span>
            </label>
          </div>
          <div>
            <label className="field-label">Only call customers who agreed</label>
            <label className="switch">
              <input type="checkbox" checked={config.CONSENT_REQUIRED} onChange={e => set('CONSENT_REQUIRED', e.target.checked)} />
              <span className="track" />
              <span>{config.CONSENT_REQUIRED ? 'On' : 'Off — anyone due'}</span>
            </label>
          </div>
          <div>
            <label className="field-label">No calls on Sundays</label>
            <label className="switch">
              <input type="checkbox" checked={config.NO_SUNDAY_CALLS} onChange={e => set('NO_SUNDAY_CALLS', e.target.checked)} />
              <span className="track" />
              <span>{config.NO_SUNDAY_CALLS ? 'On' : 'Off — calls every day'}</span>
            </label>
          </div>
          <div>
            <label className="field-label">Monthly call budget (₹)</label>
            <input className="input-field" type="number" min={0} value={config.CALL_BUDGET_INR}
              onChange={e => set('CALL_BUDGET_INR', Math.max(0, Number(e.target.value) || 0))} />
          </div>
        </div>

        <h4 className="subhead">People</h4>
        <div className="form-grid" style={{ alignItems: 'start' }}>
          <div>
            <label className="field-label">Dad's phone (blank: advisor phone above)</label>
            <PhoneInput value={config.DAD_PHONE} onChange={v => set('DAD_PHONE', v)} />
          </div>
          <div>
            <label className="field-label">Dad's language for the evening call</label>
            <select className="input-field" value={config.DAD_LANG} onChange={e => set('DAD_LANG', e.target.value)}>
              <option value="kn">Kannada</option><option value="te">Telugu</option><option value="hi">Hindi</option><option value="en">English</option>
            </select>
          </div>
          <div>
            <label className="field-label">Your own phone (never called)</label>
            <PhoneInput value={config.OPERATOR_PHONE} onChange={v => set('OPERATOR_PHONE', v)} />
          </div>
        </div>
        <div style={{ marginTop: '1.25rem' }}>
          <label className="field-label">Benefit lines Dad approved (up to 3, one per line — said only if a customer asks)</label>
          <textarea className="input-field" rows={3} value={config.CALL_BENEFIT_LINES}
            placeholder={'Cashless treatment at network hospitals\nTax benefit under section 80D'}
            onChange={e => set('CALL_BENEFIT_LINES', e.target.value)} />
        </div>
        <h4 className="subhead">Connection</h4>
        <p className="hint">
          Paste these from your Cloudflare Worker and your Sarvam dashboard. The Sarvam API key itself is never typed here —
          it is stored as a secret in Cloudflare (<code>wrangler secret put SARVAM_API_KEY</code>).
        </p>
        <div className="form-grid" style={{ alignItems: 'start' }}>
          <div>
            <label className="field-label">Cloudflare Worker URL</label>
            <input className="input-field" value={config.VOICE_WORKER_URL} placeholder="https://starrenewals-voice.<you>.workers.dev"
              onChange={e => set('VOICE_WORKER_URL', e.target.value.trim())} />
          </div>
          <div>
            <label className="field-label">Worker token (OPERATOR_TOKEN)</label>
            <input className="input-field" type="password" autoComplete="off" value={config.VOICE_TOKEN}
              onChange={e => set('VOICE_TOKEN', e.target.value.trim())} />
          </div>
          <div>
            <label className="field-label">Sarvam customer agent ID</label>
            <input className="input-field" value={config.SARVAM_CUSTOMER_AGENT} placeholder="from Sarvam → Agents"
              onChange={e => set('SARVAM_CUSTOMER_AGENT', e.target.value.trim())} />
          </div>
          <div>
            <label className="field-label">Sarvam Dad agent ID</label>
            <input className="input-field" value={config.SARVAM_DAD_AGENT} placeholder="from Sarvam → Agents"
              onChange={e => set('SARVAM_DAD_AGENT', e.target.value.trim())} />
          </div>
          <div>
            <label className="field-label">Customer agent version</label>
            <input className="input-field" value={config.SARVAM_CUSTOMER_VERSION} placeholder="e.g. v9 — the published version"
              onChange={e => set('SARVAM_CUSTOMER_VERSION', e.target.value.trim())} />
          </div>
          <div>
            <label className="field-label">Dad agent version</label>
            <input className="input-field" value={config.SARVAM_DAD_VERSION} placeholder="e.g. v2 — the published version"
              onChange={e => set('SARVAM_DAD_VERSION', e.target.value.trim())} />
          </div>
          <div>
            <label className="field-label">Sarvam connection ID</label>
            <input className="input-field" value={config.SARVAM_CONNECTION_ID} placeholder="from Sarvam → Deploy → Phone Numbers"
              onChange={e => set('SARVAM_CONNECTION_ID', e.target.value.trim())} />
          </div>
          <div>
            <label className="field-label">Rented calling number</label>
            <input className="input-field" value={config.SARVAM_AGENT_NUMBER} placeholder="the number calls come from, e.g. 080…"
              onChange={e => set('SARVAM_AGENT_NUMBER', e.target.value.trim())} />
          </div>
        </div>
        <p className="hint">Publishing an agent again in Sarvam gives it a new version — update the version here when you do.</p>
        {workerState.checked && (
          <div style={{ marginTop: '0.75rem', padding: '0.75rem 1rem', borderRadius: 8, background: 'rgba(0, 94, 86, 0.06)', fontSize: '0.88rem', display: 'grid', gap: 4 }}>
            {!workerState.reachable ? (
              <div style={{ color: '#ad3340' }}>
                <b>Worker sync:</b> Saved locally, not synced ({workerState.error}).
              </div>
            ) : (
              <>
                <div>
                  <b>Effective Worker versions:</b>{' '}
                  Customer {workerState.customerAgentVersion ? `v${workerState.customerAgentVersion}` : 'not set'}
                  {' · '}
                  Dad {workerState.dadAgentVersion ? `v${workerState.dadAgentVersion}` : 'not set'}
                  {(String(workerState.customerAgentVersion || '') !== config.SARVAM_CUSTOMER_VERSION.replace(/^v/i, '').trim() ||
                    String(workerState.dadAgentVersion || '') !== config.SARVAM_DAD_VERSION.replace(/^v/i, '').trim()) && (
                    <span className="badge badge-amber" style={{ marginLeft: 8 }}>local edit not yet synced</span>
                  )}
                </div>
                {workerState.missing && workerState.missing.length > 0 && (
                  <div style={{ color: '#925006' }}>
                    <b>Missing required Sarvam fields:</b> {workerState.missing.join(', ')}
                  </div>
                )}
                {workerState.lastTestCall && (
                  <div className="desc">
                    <b>Last test call:</b> {new Date(workerState.lastTestCall.placed_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}
                    {' · '}
                    {workerState.lastTestCall.disposition || (workerState.lastTestCall.connected ? 'Connected' : 'Waiting / Not answered')}
                  </div>
                )}
              </>
            )}
          </div>
        )}

      </section>

      <section id="birthday" className="glass-card settings-section">
        <h3><Cake size={18} color="#925006" /> Birthday wishes</h3>
        <p className="sub">
          The Dashboard lists customers and family members with a birthday today, each with a greeting card and a short
          wish. Turn this on for <b>one computer only</b> (usually dad's laptop) — each computer keeps its own list of who
          was already wished, so two computers could wish the same person twice.
        </p>
        <label className="switch">
          <input type="checkbox" checked={config.BIRTHDAY_SENDER} onChange={e => set('BIRTHDAY_SENDER', e.target.checked)} />
          <span className="track" />
          <span style={{ fontWeight: 600 }}>
            {config.BIRTHDAY_SENDER ? 'On — this computer sends birthday wishes' : 'Off — birthday wishes go from another computer'}
          </span>
        </label>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginTop: '1rem' }}>
          <button className="outline-btn btn-sm" onClick={sendSample} disabled={sampleBusy}>
            Send a sample card to my test number
          </button>
          <span className="desc" style={{ fontSize: '0.85rem', color: sampleMsg.startsWith('✓') ? '#096a49' : undefined }}>
            {sampleMsg || 'Each sample uses the next card design — see them all on your phone. Never goes to a customer.'}
          </span>
        </div>
      </section>

      <div id="maintenance"><SyncCard /></div>

      <UpdatesCard />
      <div className="save-bar">
        <div style={{ flex: 1, display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.9rem' }}>
          {status.type === 'success' && <><CheckCircle2 size={18} color="var(--success)" /> <span style={{ color: 'var(--success)' }}>{status.msg}</span></>}
          {status.type === 'error' && <><AlertCircle size={18} color="var(--danger)" /> <span style={{ color: '#ad3340' }}>{status.msg}</span></>}
          {!status.type && (dirty ? <span style={{ color: '#925006' }}>● You have unsaved changes</span>
                                  : <span style={{ color: '#54697b' }}>{status.msg || 'All changes saved'}</span>)}
        </div>
        <button className="premium-btn" onClick={handleSave} disabled={!loaded || saving}
          style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '0.7rem 1.6rem', fontWeight: 600 }}>
          <Save size={18} /> Save Settings
        </button>
      </div>

    </motion.div>
  )
}
