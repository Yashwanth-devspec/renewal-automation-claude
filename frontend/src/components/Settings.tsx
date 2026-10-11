import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import { Save, AlertCircle, CheckCircle2 } from 'lucide-react'
import { apiFetch } from '../utils/api'
import PhoneInput from './PhoneInput'
import { toTenDigits } from '../utils/format'

export default function Settings() {
  const [config, setConfig] = useState({
    SAFE_TEST_MODE: true,
    TEST_NUMBER: '',
    ADVISOR_NAME: '',
    ADVISOR_TITLE: '',
    ADVISOR_COMPANY: '',
    ADVISOR_PHONE: '',
    WHATSAPP_MESSAGE: '',
    REMINDER_MESSAGE: '',
  })

  const [status, setStatus] = useState({ type: '', msg: '' })

  useEffect(() => {
    apiFetch('/api/config')
      .then(r => r.json())
      .then(d => {
        if (d && typeof d === 'object') {
          setConfig(prev => ({
            ...prev,
            ...d,
            SAFE_TEST_MODE: Boolean(d.SAFE_TEST_MODE),
            TEST_NUMBER: toTenDigits(d.TEST_NUMBER ?? ''),
            ADVISOR_NAME: d.ADVISOR_NAME ?? '',
            ADVISOR_TITLE: d.ADVISOR_TITLE ?? '',
            ADVISOR_COMPANY: d.ADVISOR_COMPANY ?? '',
            ADVISOR_PHONE: toTenDigits(d.ADVISOR_PHONE ?? ''),
            WHATSAPP_MESSAGE: d.WHATSAPP_MESSAGE ?? '',
            REMINDER_MESSAGE: d.REMINDER_MESSAGE ?? '',
          }))
        }
      })
      .catch(err => {
        console.error('Failed to load settings:', err)
        setStatus({ type: 'error', msg: 'Failed to connect to backend' })
      })
  }, [])

  const handleChange = (k: string, v: unknown) => {
    setConfig(prev => ({ ...prev, [k]: v }))
  }

  const handleSave = async () => {
    setStatus({ type: '', msg: 'Saving...' })
    try {
      const res  = await apiFetch('/api/config', {
        method: 'POST',
        body: JSON.stringify(config),
      })
      const data = await res.json()
      if (data.status === 'ok') {
        setStatus({ type: 'success', msg: 'Settings saved successfully' })
        setTimeout(() => setStatus({ type: '', msg: '' }), 3000)
      } else {
        setStatus({ type: 'error', msg: (data.errors || []).join(' | ') })
      }
    } catch (e) {
      setStatus({ type: 'error', msg: 'Failed to connect to backend' })
    }
  }

  return (
    <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }} style={{ paddingBottom: '4rem' }}>

      {/* Section 1 */}
      <h3 style={{ fontSize: '1.2rem', marginBottom: '0.25rem' }}>🔒 Safe Testing</h3>
      <p style={{ color: 'var(--text-muted)', fontSize: '0.9rem', marginBottom: '1.5rem' }}>
        While TEST MODE is on, every WhatsApp message is redirected to your test number.
      </p>

      <div className="glass-card" style={{ padding: '1.5rem', marginBottom: '2.5rem' }}>
        <div style={{ marginBottom: '1.5rem' }}>
          <label style={{ display: 'block', fontWeight: 600, marginBottom: '0.25rem' }}>Safe Test Mode</label>
          <div style={{ color: 'var(--text-muted)', fontSize: '0.875rem', marginBottom: '0.75rem' }}>
            True = all messages go to TEST_NUMBER only.
          </div>
          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <button
              className={`premium-btn ${config.SAFE_TEST_MODE ? 'success' : ''}`}
              style={{ padding: '0.5rem 1.5rem', background: config.SAFE_TEST_MODE ? 'var(--warning)' : '#21262d', boxShadow: 'none' }}
              onClick={() => handleChange('SAFE_TEST_MODE', true)}
            >True</button>
            <button
              className={`premium-btn ${!config.SAFE_TEST_MODE ? 'danger' : ''}`}
              style={{ padding: '0.5rem 1.5rem', background: !config.SAFE_TEST_MODE ? 'var(--danger)' : '#21262d', boxShadow: 'none' }}
              onClick={() => handleChange('SAFE_TEST_MODE', false)}
            >False</button>
          </div>
        </div>

        <div>
          <label style={{ display: 'block', fontWeight: 600, marginBottom: '0.25rem' }}>Test Phone Number</label>
          <div style={{ color: 'var(--text-muted)', fontSize: '0.875rem', marginBottom: '0.75rem' }}>
            Your own WhatsApp number — while test mode is on, every message goes here instead of the customer.
          </div>
          <PhoneInput value={config.TEST_NUMBER} onChange={v => handleChange('TEST_NUMBER', v)} placeholder="9876543210" />
        </div>
      </div>

      {/* Section 3 */}
      <h3 style={{ fontSize: '1.2rem', marginBottom: '0.25rem' }}>📞 Advisor Details</h3>
      <p style={{ color: 'var(--text-muted)', fontSize: '0.9rem', marginBottom: '1.5rem' }}>
        Your signature at the end of every WhatsApp message ({'{advisor_name}'}, {'{advisor_title}'}, {'{advisor_company}'}, {'{advisor_phone}'}).
      </p>
      <div className="glass-card" style={{ padding: '1.5rem', marginBottom: '2.5rem', display: 'grid', gap: '1rem', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))' }}>
        {([
          ['ADVISOR_NAME', 'Name', 'N Shiva'],
          ['ADVISOR_TITLE', 'Title', 'Senior Insurance Advisor'],
          ['ADVISOR_COMPANY', 'Company line', 'LIC & Star Health Insurance'],
        ] as const).map(([key, label, example]) => (
          <div key={key}>
            <label style={{ display: 'block', fontWeight: 600, marginBottom: '0.25rem' }}>{label}</label>
            <input className="input-field" value={config[key]} placeholder={`e.g. ${example}`}
              onChange={e => handleChange(key, e.target.value)} />
          </div>
        ))}
        <div>
          <label style={{ display: 'block', fontWeight: 600, marginBottom: '0.25rem' }}>Phone number</label>
          <PhoneInput value={config.ADVISOR_PHONE} onChange={v => handleChange('ADVISOR_PHONE', v)} />
        </div>
      </div>

      {/* Message Templates */}
      <h3 style={{ fontSize: '1.2rem', marginBottom: '0.25rem' }}>💬 Message Templates</h3>
      <p style={{ color: 'var(--text-muted)', fontSize: '0.9rem', marginBottom: '1.5rem' }}>
        Placeholders available: {`{name}, {policy_no}, {expiry_date}, {premium}, {product_type}, {sum_insured}, {advisor_name}, {advisor_title}, {advisor_company}, {advisor_phone}`}
      </p>
      <div className="glass-card" style={{ padding: '1.5rem', marginBottom: '2.5rem' }}>
        <div style={{ marginBottom: '1.5rem' }}>
          <label style={{ display: 'block', fontWeight: 600, marginBottom: '0.25rem' }}>Renewal Notice Message</label>
          <textarea className="input-field" rows={8} value={config.WHATSAPP_MESSAGE} onChange={e => handleChange('WHATSAPP_MESSAGE', e.target.value)} style={{ fontFamily: 'monospace', opacity: 0.8 }} />
        </div>
        <div>
          <label style={{ display: 'block', fontWeight: 600, marginBottom: '0.25rem' }}>Reminder Message</label>
          <textarea className="input-field" rows={8} value={config.REMINDER_MESSAGE} onChange={e => handleChange('REMINDER_MESSAGE', e.target.value)} style={{ fontFamily: 'monospace', opacity: 0.8 }} />
        </div>
      </div>

      {/* Save row */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          {status.type === 'success' && <><CheckCircle2 color="var(--success)" /> <span style={{ color: 'var(--success)' }}>{status.msg}</span></>}
          {status.type === 'error'   && <><AlertCircle color="var(--danger)" />   <span style={{ color: 'var(--danger)' }}>{status.msg}</span></>}
        </div>
        <button className="premium-btn" onClick={handleSave} style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '1.1rem', padding: '0.8rem 2rem' }}>
          <Save size={20} /> Save Settings
        </button>
      </div>

    </motion.div>
  )
}
