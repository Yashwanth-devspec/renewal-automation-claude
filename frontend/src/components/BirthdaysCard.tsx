import { useLiveRead } from '../utils/useLiveRead'
import { useEffect, useState } from 'react'
import { Cake, Eye, Send, X } from 'lucide-react'
import { apiFetch } from '../utils/api'
import { useBackend } from '../utils/backendState'

interface Person { name: string, relation: string, dob: string, age: number, wished: boolean }
interface Group {
  key: string, mobile: string, days_ago: number, people: Person[], wished: boolean,
  design: string, caption: string
}

const DESIGN_NAMES: Record<string, string> = {
  minimal: 'Minimal Luxury', botanical: 'Botanical', deco: 'Art Deco', mandala: 'Festive Mandala', midnight: 'Midnight',
}
const relationWord = (r: string) => (r === 'SELF' || !r) ? 'policyholder' : r[0] + r.slice(1).toLowerCase()
const phone = (m: string) => `+91 ${m.slice(0, 5)} ${m.slice(5)}`

/** WhatsApp's *bold* and _italic_ shown as they'll look on the phone. */
function Caption({ text }: { text: string }) {
  return (
    <div style={{ whiteSpace: 'pre-wrap', fontSize: '0.9rem', lineHeight: 1.45 }}>
      {text.split(/(\*[^*\n]+\*|_[^_\n]+_)/g).map((part, i) =>
        part.startsWith('*') && part.endsWith('*') ? <b key={i}>{part.slice(1, -1)}</b>
          : part.startsWith('_') && part.endsWith('_') ? <i key={i}>{part.slice(1, -1)}</i> : part)}
    </div>
  )
}

/** Dashboard: today's birthdays (and up to 2 days late), each with its card, and Send wishes. */
export default function BirthdaysCard() {
  const { status, connected, refresh } = useBackend()
  const [groups, setGroups] = useState<Group[]>([])
  const [enabled, setEnabled] = useState(false)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [preview, setPreview] = useState<Group | null>(null)
  const [image, setImage] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const running = !!status?.running
  const { failed } = useLiveRead(running || sending ? '' : '/api/birthdays', (d: { groups: Group[], enabled: boolean }) => {
    const list = d.groups || []
    setGroups(list)
    setEnabled(!!d.enabled)
    setPicked(prev => new Set(list.filter(g => !g.wished && (!groups.length || prev.has(g.key))).map(g => g.key)))
  })

  useEffect(() => {
    if (!preview) return
    let url = ''
    setImage('')
    apiFetch(`/api/birthdays/card/${encodeURIComponent(preview.key)}`)
      .then(r => r.ok ? r.blob() : Promise.reject())
      .then(b => { url = URL.createObjectURL(b); setImage(url) })
      .catch(() => setImage('error'))
    return () => { if (url) URL.revokeObjectURL(url) }
  }, [preview])

  if (failed) return <div className="banner banner-warn">Birthdays could not be refreshed. <button className="outline-btn btn-sm" onClick={refresh}>Retry</button></div>
  if (!groups.length) return null
  const toSend = groups.filter(g => !g.wished && picked.has(g.key))
  const toggle = (key: string) => setPicked(prev => {
    const next = new Set(prev)
    if (next.has(key)) next.delete(key); else next.add(key)
    return next
  })
  const send = async () => {
    setError(''); setSending(true)
    try {
      const res = await apiFetch('/api/birthdays/send', { method: 'POST', body: JSON.stringify({ keys: toSend.map(g => g.key) }) })
      if (!res.ok) setError((await res.json()).detail || 'Could not start sending')
    } catch { setError('Could not reach the app.') }
    finally { setSending(false) }
  }
  const today = groups.filter(g => g.days_ago === 0).length

  return (
    <section className="glass-card" style={{ padding: '1rem 1.25rem', marginBottom: '1rem' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
        <Cake size={20} color="#925006" />
        <b style={{ fontSize: '1.05rem' }}>Birthdays today{today ? ` (${today})` : ''}</b>
        {groups.length > today && <span className="badge badge-grey">{groups.length - today} belated</span>}
        <span style={{ flex: 1 }} />
        <button className="premium-btn btn-sm" onClick={send} disabled={!connected || !enabled || running || sending || !toSend.length}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Send size={15} /> Send wishes{toSend.length ? ` (${toSend.length})` : ''}
        </button>
      </div>
      {!enabled && (
        <div className="desc" style={{ fontSize: '0.85rem', marginBottom: 8 }}>
          Birthday wishes go from one computer only, so nobody is wished twice. To send them from this computer,
          turn on <b>Settings → Birthday wishes</b>.
        </div>
      )}
      {error && <div style={{ color: '#ad3340', fontSize: '0.88rem', marginBottom: 8 }}>{error}</div>}
      <div style={{ display: 'grid', gap: 6 }}>
        {groups.map(g => (
          <div key={g.key} style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', padding: '6px 0',
                                    borderTop: '1px solid rgba(23, 57, 79, 0.06)', opacity: g.wished ? 0.6 : 1 }}>
            {g.wished
              ? <span className="badge badge-green">✓ wished</span>
              : <input type="checkbox" checked={picked.has(g.key)} onChange={() => toggle(g.key)} disabled={!enabled}
                       aria-label={`Send to ${g.people.map(p => p.name).join(', ')}`} />}
            <div style={{ flex: '1 1 260px' }}>
              <div style={{ fontWeight: 600 }}>{g.people.map(p => p.name).join(' & ')}</div>
              <div className="desc" style={{ fontSize: '0.8rem' }}>
                {g.people.map(p => `${relationWord(p.relation)}, turns ${p.age}`).join(' · ')} · {phone(g.mobile)}
                {g.days_ago > 0 && ` · ${g.days_ago === 1 ? 'yesterday' : `${g.days_ago} days ago`} (belated)`}
              </div>
            </div>
            <span className="badge badge-grey">{DESIGN_NAMES[g.design] || g.design}</span>
            <button className="outline-btn btn-sm" onClick={() => setPreview(g)} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Eye size={14} /> Preview
            </button>
          </div>
        ))}
      </div>

      {preview && (
        <div role="dialog" aria-modal="true" onClick={() => setPreview(null)}
          style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.65)', display: 'grid', placeItems: 'center', zIndex: 50, padding: 16 }}>
          <div className="glass-card" onClick={e => e.stopPropagation()}
            style={{ width: 'min(440px, 100%)', maxHeight: '92vh', overflowY: 'auto', padding: '1rem', display: 'grid', gap: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center' }}>
              <b style={{ flex: 1 }}>What {preview.people.map(p => p.name).join(' & ')} will get</b>
              <button className="outline-btn btn-sm" onClick={() => setPreview(null)} aria-label="Close"><X size={15} /></button>
            </div>
            {image === 'error'
              ? <div className="desc">Couldn't draw the card on this computer.</div>
              : image ? <img src={image} alt="Birthday card" style={{ width: '100%', borderRadius: 8 }} />
                : <div className="desc" style={{ aspectRatio: '1', display: 'grid', placeItems: 'center' }}>Drawing the card…</div>}
            <div style={{ background: 'rgba(37,211,102,0.08)', borderRadius: 8, padding: '0.6rem 0.75rem' }}>
              <Caption text={preview.caption} />
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
