import { useEffect, useRef, useState } from 'react'
import { X, Monitor, CornerDownLeft, Delete, ArrowRightToLine, Send } from 'lucide-react'
import { apiFetch } from '../utils/api'
import { useBackend, type ScreenName } from '../utils/backendState'

const TITLES: Record<ScreenName, string> = {
  portal: 'Star Health portal',
  whatsapp: 'WhatsApp',
  operator_whatsapp: 'Your WhatsApp (sends Dad the call list)',
}
const HINTS: Record<ScreenName, string> = {
  portal: '① Type your User ID in the box at the bottom and press Type it, then Enter (Continue).  ② Type the OTP from your mail or phone the same way, then Enter.  ③ Answer the security question the same way. Text goes into the empty box on the page — to type somewhere else, click that box in the picture first.',
  whatsapp: 'On your phone: WhatsApp → Settings → Linked devices → Link a device, then point the camera at the QR code below. When your chats appear, WhatsApp is linked.',
  operator_whatsapp: 'On YOUR phone (not Dad\'s): WhatsApp → Settings → Linked devices → Link a device, then scan the QR code below. Dad\'s call list is sent from this WhatsApp.',
}

interface Props {
  name: ScreenName
  onClose: () => void
  closeBrowserOnExit: boolean   // close the server browser when done (not while a run uses it)
  interactive: boolean          // false = watch only (a run is driving this browser)
}

/**
 * Shows the server's Chrome (portal or WhatsApp) and passes clicks and typing
 * to it — for the steps only a person can do: the portal login (user ID, OTP,
 * security question) and scanning WhatsApp's QR code.
 */
export default function RemoteScreen({ name, onClose, closeBrowserOnExit, interactive }: Props) {
  const [src, setSrc] = useState('')
  const [error, setError] = useState('')
  const [opening, setOpening] = useState(true)
  const [text, setText] = useState('')
  const [typed, setTyped] = useState<{ ok: boolean, msg: string } | null>(null)   // feedback after "Type it"
  const imgRef = useRef<HTMLImageElement>(null)
  // Server notices when the chats appear / the portal home page loads
  const { status } = useBackend()
  const state = status?.connections?.[name]?.state
  const filterHelp = name === 'portal' && status?.attention?.screen === 'portal' && status.attention.reason.startsWith('Select the requested Renewed date range')
  const done = state === 'linked' || state === 'logged_in'

  // Open the browser (no-op if a run already has it), then refresh the picture ~1×/s
  useEffect(() => {
    let stopped = false
    let current = ''
    const run = async () => {
      try {
        const res = await apiFetch(`/api/screen/${name}/open`, { method: 'POST' })
        if (!res.ok) throw new Error((await res.json()).detail || 'Could not open the browser.')
      } catch (e: any) {
        setError(e.message || 'Could not reach the server.')
        setOpening(false)
        return
      }
      setOpening(false)
      while (!stopped) {
        try {
          const res = await apiFetch(`/api/screen/${name}/shot`)
          if (res.ok) {
            const url = URL.createObjectURL(await res.blob())
            if (current) URL.revokeObjectURL(current)
            current = url
            setSrc(url)
            setError('')
          } else {
            setError(res.status === 409 ? 'The browser was closed.' : 'Waiting for the page…')
          }
        } catch {
          setError('Lost connection to the server — retrying…')
        }
        await new Promise(r => setTimeout(r, 900))
      }
      if (current) URL.revokeObjectURL(current)
    }
    run()
    return () => { stopped = true }
  }, [name])

  const post = (path: string, body: object) =>
    apiFetch(`/api/screen/${name}/${path}`, { method: 'POST', body: JSON.stringify(body) }).catch(() => {})

  const handleClick = (e: React.MouseEvent<HTMLImageElement>) => {
    if (!interactive) return
    const r = imgRef.current?.getBoundingClientRect()
    if (!r) return
    post('click', { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height })
  }

  const sendText = async () => {
    if (!text) return
    try {
      const res = await apiFetch(`/api/screen/${name}/type`, { method: 'POST', body: JSON.stringify({ text }) })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || 'Could not type that')
      setTyped({ ok: true, msg: `Typed into “${data.typed_into}” — check the picture, then press Enter or click the button on the page.` })
      setText('')
    } catch (e: any) {
      setTyped({ ok: false, msg: e.message || 'Could not reach the server' })
    }
  }

  const close = async () => {
    if (closeBrowserOnExit) await apiFetch(`/api/screen/${name}/close`, { method: 'POST' }).catch(() => {})
    onClose()
  }

  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 1100, background: 'rgba(0,0,0,0.8)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '1rem',
    }}>
      <div style={{
        background: '#ffffff', border: '1px solid #dfe6ec', borderRadius: '12px',
        width: '100%', maxWidth: '1000px', maxHeight: '96vh', display: 'flex', flexDirection: 'column', overflow: 'hidden',
      }}>
        <div style={{ padding: '1rem 1.25rem', borderBottom: '1px solid #dfe6ec', background: '#f4f7fa', display: 'flex', alignItems: 'flex-start', gap: '0.75rem' }}>
          <Monitor size={20} color="#005e56" style={{ marginTop: 2 }} />
          <div style={{ flex: 1 }}>
            <div style={{ fontWeight: 700, color: '#152d3b' }}>{TITLES[name]} — remote screen</div>
            <div style={{ color: interactive ? '#54697b' : '#005e56', fontSize: '0.85rem', marginTop: 4, lineHeight: 1.5 }}>
              {interactive ? (filterHelp ? status?.attention?.reason : HINTS[name])
                : 'Watching live — the automation is using this screen, so clicking and typing are turned off. Closing this window does not stop the run.'}
            </div>
          </div>
          <button aria-label="Close remote screen" onClick={close} style={{ background: 'none', border: 'none', color: '#54697b', cursor: 'pointer' }}><X size={22} /></button>
        </div>

        {done && !filterHelp && (
          <div className="banner banner-ok" style={{ borderRadius: 0, borderLeft: 0, borderRight: 0 }}>
            <div className="grow"><div className="title">
              {name === 'whatsapp' ? '✅ WhatsApp is linked — this is remembered. You can press Done.'
                                   : '✅ Logged in to Star Health — saved for about a week. You can press Done.'}
            </div></div>
          </div>
        )}

        <div style={{ flex: 1, overflow: 'auto', background: '#102c3a', display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: 300 }}>
          {src ? (
            <img ref={imgRef} src={src} onClick={handleClick} alt={`${TITLES[name]} screen`}
              style={{ maxWidth: '100%', maxHeight: '62vh', cursor: interactive ? 'pointer' : 'default', display: 'block' }} />
          ) : (
            <div style={{ color: '#54697b', padding: '3rem', display: 'flex', alignItems: 'center', gap: 10 }}>
              {!error && <div className="spinner" />} {opening ? 'Opening the browser on the server…' : error || 'Loading…'}
            </div>
          )}
        </div>

        <div style={{ padding: '0.9rem 1.25rem', borderTop: '1px solid #dfe6ec', background: '#f4f7fa', display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'center' }}>
          {interactive ? (
            <>
              <input className="input-field" style={{ flex: '1 1 220px' }} value={text} autoFocus
                placeholder={name === 'portal' && !filterHelp ? 'Type your User ID / OTP / answer here, then Type it' : 'Type here, then Type it'}
                onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') sendText() }} />
              <button className="premium-btn btn-sm" onClick={sendText} disabled={!text} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <Send size={15} /> Type it
              </button>
              <button className="outline-btn btn-sm" onClick={() => post('key', { key: 'Enter' })}><CornerDownLeft size={15} /> Enter</button>
              <button className="outline-btn btn-sm" onClick={() => post('key', { key: 'Backspace' })}><Delete size={15} /> Backspace</button>
              <button className="outline-btn btn-sm" onClick={() => post('key', { key: 'Tab' })}><ArrowRightToLine size={15} /> Tab</button>
            </>
          ) : (
            <span className="badge badge-blue"><span className="dot pulse" /> Watching live · watch only</span>
          )}
          {error && src && <span style={{ color: '#995505', fontSize: '0.82rem' }}>{error}</span>}
          {interactive && typed && (
            <div style={{ flexBasis: '100%', fontSize: '0.84rem', color: typed.ok ? '#096a49' : '#ad3340' }}>
              {typed.ok ? '✓ ' : '⚠ '}{typed.msg}
            </div>
          )}
          <button className="outline-btn btn-sm" style={{ marginLeft: 'auto' }} onClick={close}>Done</button>
        </div>
      </div>
    </div>
  )
}
