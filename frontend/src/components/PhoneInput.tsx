/** An Indian mobile number: a fixed "+91" and exactly 10 digits (nothing else can be typed). */
import { toTenDigits } from '../utils/format'

interface Props {
  value: string
  onChange: (digits: string) => void
  placeholder?: string
}

export default function PhoneInput({ value, onChange, placeholder = '9876543210' }: Props) {
  const digits = toTenDigits(value)
  const incomplete = digits.length > 0 && digits.length < 10
  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'stretch' }}>
        <span style={{
          display: 'flex', alignItems: 'center', padding: '0 0.75rem', background: '#f4f7fa',
          border: '1px solid var(--card-border)', borderRight: 'none', borderRadius: '6px 0 0 6px', color: 'var(--text-muted)',
        }}>+91</span>
        <input className="input-field" style={{ borderRadius: '0 6px 6px 0', borderColor: incomplete ? '#995505' : undefined }}
          value={digits} inputMode="numeric" maxLength={10} placeholder={placeholder}
          onChange={e => onChange(e.target.value.replace(/\D/g, '').slice(0, 10))} />
      </div>
      {incomplete && <div style={{ color: '#995505', fontSize: '0.8rem', marginTop: 4 }}>{10 - digits.length} more digit{digits.length === 9 ? '' : 's'} needed</div>}
    </div>
  )
}
