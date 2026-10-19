import { useState, useEffect, useRef } from 'react'
import { motion } from 'framer-motion'
import { Save, AlertCircle, CheckCircle2, FlaskConical, UserRound, MessageSquareText, Cake } from 'lucide-react'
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
}
type TemplateKey = 'WHATSAPP_MESSAGE' | 'REMINDER_MESSAGE'

const EMPTY: Config = {
  SAFE_TEST_MODE: true, TEST_NUMBER: '', ADVISOR_NAME: '', ADVISOR_TITLE: '', ADVISOR_COMPANY: '',
  ADVISOR_PHONE: '', WHATSAPP_MESSAGE: '', REMINDER_MESSAGE: '', BIRTHDAY_SENDER: false,
}

const PLACEHOLDERS = ['name', 'due_in', 'due_date', 'expiry_date', 'premium', 'sum_insured', 'product_type', 'policy_no',
                      'advisor_name', 'advisor_title', 'advisor_company', 'advisor_phone']

// A sample customer, to preview what the message will look like
// (names are sent in normal case; {due_in} is counted on the day the message is sent)
const SAMPLE = { name: 'Ravi Kumar', due_in: 'in 6 days', due_date: 'Thu, 05 Nov 2026', expiry_date: '05-11-2026',
                 premium: '17,755', sum_insured: '5,00,000', product_type: 'STAR COMPREHENSIVE', policy_no: '1099111709119575' }

const phoneShown = (d: string) => (d.length === 10 ? `+91 ${d.slice(0, 5)} ${d.slice(5)}` : '')

function preview(template: string, c: Config) {
  const values: Record<string, string> = {
    ...SAMPLE, advisor_name: c.ADVISOR_NAME, advisor_title: c.ADVISOR_TITLE,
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

export default function Settings() {
  const [config, setConfig] = useState<Config>(EMPTY)
  const [saved, setSaved] = useState<Config>(EMPTY)
  const [loaded, setLoaded] = useState(false)
  const [status, setStatus] = useState({ type: '', msg: '' })
  const refs = { WHATSAPP_MESSAGE: useRef<HTMLTextAreaElement>(null), REMINDER_MESSAGE: useRef<HTMLTextAreaElement>(null) }
  const [lastBox, setLastBox] = useState<TemplateKey>('WHATSAPP_MESSAGE')

  useEffect(() => {
    apiFetch('/api/config')
      .then(r => r.json())
      .then(d => {
        if (!d || typeof d !== 'object') return
        const c: Config = {
          SAFE_TEST_MODE: Boolean(d.SAFE_TEST_MODE),
          TEST_NUMBER: toTenDigits(d.TEST_NUMBER ?? ''),
          ADVISOR_NAME: d.ADVISOR_NAME ?? '', ADVISOR_TITLE: d.ADVISOR_TITLE ?? '', ADVISOR_COMPANY: d.ADVISOR_COMPANY ?? '',
          ADVISOR_PHONE: toTenDigits(d.ADVISOR_PHONE ?? ''),
          WHATSAPP_MESSAGE: d.WHATSAPP_MESSAGE ?? '', REMINDER_MESSAGE: d.REMINDER_MESSAGE ?? '',
          BIRTHDAY_SENDER: Boolean(d.BIRTHDAY_SENDER),
        }
        setConfig(c); setSaved(c); setLoaded(true)
      })
      .catch(() => setStatus({ type: 'error', msg: 'Could not load settings — check the connection.' }))
  }, [])

  const set = <K extends keyof Config>(k: K, v: Config[K]) => setConfig(prev => ({ ...prev, [k]: v }))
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

  const handleSave = async () => {
    setStatus({ type: '', msg: 'Saving…' })
    try {
      const res = await apiFetch('/api/config', { method: 'POST', body: JSON.stringify(config) })
      const data = await res.json()
      if (data.status === 'ok') {
        setSaved(config)
        setStatus({ type: 'success', msg: 'Settings saved successfully' })
        setTimeout(() => setStatus(s => (s.type === 'success' ? { type: '', msg: '' } : s)), 3000)
      } else {
        setStatus({ type: 'error', msg: (data.errors || []).join(' · ') })
      }
    } catch {
      setStatus({ type: 'error', msg: 'Could not save — check the connection.' })
    }
  }

  const template = (key: TemplateKey, title: string, help: string) => (
    <div style={{ display: 'grid', gap: '1rem', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', marginBottom: '1.5rem' }}>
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
            return <span style={{ color: n > 1024 ? '#ff8a8d' : '#8b929c' }}>{n} / 1024 characters{n > 1024 && ' — too long for WhatsApp'}</span>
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

      <section className="glass-card settings-section">
        <h3><FlaskConical size={18} color="#fcd34d" /> Test mode</h3>
        <p className="sub">While test mode is on, <b>every</b> WhatsApp message goes to your test number instead of the customer — use it to try things safely. Turn it off to message real customers.</p>
        <div className="form-grid" style={{ alignItems: 'start' }}>
          <div>
            <label className="field-label">Test mode</label>
            <label className="switch">
              <input type="checkbox" checked={config.SAFE_TEST_MODE} onChange={e => set('SAFE_TEST_MODE', e.target.checked)} />
              <span className="track" />
              <span style={{ fontWeight: 600, color: config.SAFE_TEST_MODE ? '#fcd34d' : '#5ed48c' }}>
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

      <section className="glass-card settings-section">
        <h3><UserRound size={18} color="#a5b0ff" /> Your details</h3>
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

      <section className="glass-card settings-section">
        <h3><MessageSquareText size={18} color="#5ed48c" /> Messages</h3>
        <p className="sub">
          Click a field to put it where your cursor is — it's filled in for each customer. <b>*text*</b> shows in bold on WhatsApp.
        </p>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: '1.25rem' }}>
          {PLACEHOLDERS.map(ph => <button key={ph} type="button" className="chip" onClick={() => insert(ph)}>{`{${ph}}`}</button>)}
        </div>
        {template('WHATSAPP_MESSAGE', 'Renewal notice', 'Sent with the renewal notice PDF.')}
        {template('REMINDER_MESSAGE', 'Reminder', 'Sent as text only, a few days before expiry.')}
      </section>

      <div className="save-bar">
        <div style={{ flex: 1, display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.9rem' }}>
          {status.type === 'success' && <><CheckCircle2 size={18} color="var(--success)" /> <span style={{ color: 'var(--success)' }}>{status.msg}</span></>}
          {status.type === 'error' && <><AlertCircle size={18} color="var(--danger)" /> <span style={{ color: '#ff8a8d' }}>{status.msg}</span></>}
          {!status.type && (dirty ? <span style={{ color: '#fcd34d' }}>● You have unsaved changes</span>
                                  : <span style={{ color: '#8b929c' }}>{status.msg || 'All changes saved'}</span>)}
        </div>
        <button className="premium-btn" onClick={handleSave} disabled={!loaded}
          style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '0.7rem 1.6rem', fontWeight: 600 }}>
          <Save size={18} /> Save Settings
        </button>
      </div>
      <section className="glass-card settings-section">
        <h3><Cake size={18} color="#f6c445" /> Birthday wishes</h3>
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
          <span className="desc" style={{ fontSize: '0.85rem', color: sampleMsg.startsWith('✓') ? '#86efac' : undefined }}>
            {sampleMsg || 'Each sample uses the next card design — see them all on your phone. Never goes to a customer.'}
          </span>
        </div>
      </section>

      <SyncCard />

      <UpdatesCard />
    </motion.div>
  )
}
