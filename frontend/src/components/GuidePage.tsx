import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { CheckCircle2, Circle, Settings, MessageCircle, ShieldCheck, Send, Rocket, ChevronDown } from 'lucide-react'
import { useBackend } from '../utils/backendState'
import type { ScreenName } from '../utils/backendState'
import RemoteScreen from './RemoteScreen'

const store = {
  get: (k: string) => { try { return localStorage.getItem(k) } catch { return null } },
  set: (k: string, v: string) => { try { localStorage.setItem(k, v) } catch { /* private window */ } },
}
export const GUIDE_SEEN = 'guideSeen'

interface Props {
  onOpenSettings: () => void
  onOpenDashboard: () => void
}

/** Setup checklist + how it works + precautions + questions — everything a new user needs. */
export default function GuidePage({ onOpenSettings, onOpenDashboard }: Props) {
  const { status } = useBackend()
  const [screen, setScreen] = useState<ScreenName | null>(null)
  const [tested, setTested] = useState(store.get('testSendDone') === '1')

  useEffect(() => { store.set(GUIDE_SEEN, '1') }, [])
  // a finished send while test mode is on = the test send worked (remembered on this computer)
  useEffect(() => {
    if (status?.last_event?.type === 'send_done' && status.safe_test_mode && (status.last_event as any).sent > 0) {
      store.set('testSendDone', '1'); setTested(true)
    }
  }, [status?.last_event, status?.safe_test_mode])

  const conn = status?.connections
  const live = status ? !status.safe_test_mode : false
  const steps = [
    { done: !!status?.details_ready, icon: <Settings size={16} />, title: 'Your details',
      what: 'Settings → your name, title, phone (shown at the end of every message) and a test number — your own WhatsApp number. Keep Test mode ON for now.',
      action: 'Open Settings', go: onOpenSettings },
    { done: conn?.whatsapp?.state === 'linked', icon: <MessageCircle size={16} />, title: 'Link WhatsApp',
      what: 'A QR code appears. On the phone: WhatsApp Business → ⋮ → Linked devices → Link a device → scan it. Wait until the chats show, then press Done. Done once — it stays linked.',
      action: 'Link WhatsApp', go: () => setScreen('whatsapp') },
    { done: conn?.portal?.state === 'logged_in', icon: <ShieldCheck size={16} />, title: 'Log in to the Star Health portal',
      what: 'The portal opens. Click the User ID box, type it, Continue, then the OTP and security answer. When the portal home page shows, press Done. The login lasts about a week.',
      action: 'Log in to portal', go: () => setScreen('portal') },
    { done: tested || live, icon: <Send size={16} />, title: 'Send a test',
      what: 'Dashboard → Start a run → Renewal notices → set "Expiring from" and "to" to the same single day → Start → in the review, untick all but one customer → Confirm & Send. With Test mode on, it goes only to YOUR test number — check it arrived with the PDF.',
      action: 'Go to Dashboard', go: onOpenDashboard },
    { done: live, icon: <Rocket size={16} />, title: 'Go live',
      what: 'Only after the test message looked right: Settings → Test mode OFF → Save. From then on messages go to the real customers.',
      action: 'Open Settings', go: onOpenSettings },
  ]
  const next = steps.find(s => !s.done)

  return (
    <motion.div className="stack" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3 }}
      style={{ maxWidth: 900 }}>

      <section>
        <div className="section-head"><span className="section-title">
          Getting started — {steps.filter(s => s.done).length} of {steps.length} done
        </span></div>
        <div className="glass-card" style={{ padding: 0, overflow: 'hidden' }}>
          {steps.map((s, i) => (
            <div key={s.title} style={{ display: 'flex', gap: 14, padding: '1rem 1.2rem', alignItems: 'flex-start',
                                        borderBottom: i < steps.length - 1 ? '1px solid rgba(23, 57, 79, 0.06)' : 'none',
                                        background: s === next ? 'rgba(0, 123, 112,0.08)' : 'transparent' }}>
              {s.done ? <CheckCircle2 size={22} color="#096a49" style={{ flexShrink: 0, marginTop: 1 }} />
                      : <Circle size={22} color="#54697b" style={{ flexShrink: 0, marginTop: 1 }} />}
              <div className="grow">
                <div style={{ fontWeight: 600 }}>{i + 1}. {s.title}{s.done && <span className="badge badge-green" style={{ marginLeft: 8 }}>done</span>}</div>
                <div className="desc" style={{ fontSize: '0.88rem', marginTop: 4 }}>{s.what}</div>
              </div>
              {!s.done && (
                <button className={s === next ? 'premium-btn btn-sm' : 'outline-btn btn-sm'} onClick={s.go}
                  style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>{s.icon} {s.action}</button>
              )}
            </div>
          ))}
        </div>
      </section>

      <Section title="How it works">
        <Para title="Send Renewal Notices (about a month before the due date)">
          You pick the expiry dates. The app opens the Star Health portal, goes through every customer due in those
          dates and reads their name, plan, premium, cover and mobile number, and downloads their renewal notice PDF.
          Then it shows you the list to check — untick anyone you don't want to message. When you press
          Confirm &amp; Send, it opens WhatsApp, finds each customer by their mobile number, and sends the renewal notice
          PDF with the message, one customer at a time with a short pause in between (so WhatsApp sees normal use).
        </Para>
        <Para title="Send Reminders (about 15 days later)">
          It reads the portal list again. Star Health removes customers once they've paid, so only those who still
          haven't renewed get a short text reminder — no PDF. Paid customers are never reminded.
        </Para>
        <Para title="Family and shared numbers">
          Policies on the same mobile number (own, parents', children's, a base policy and its top-up, a shop owner's
          number on workers' policies) go together: one clear message listing every policy, numbered, then each renewal
          PDF labelled "Renewal notice 2 of 3". Scrape the whole range at once (e.g. the month) so they can go together.
        </Para>
        <Para title="Grace Period">
          Lists customers whose policy has expired but who can still renew (the portal's Grace tab). Nothing is sent —
          download the list and call them.
        </Para>
        <Para title="Customers (the customer book)">
          Keeps every customer's policies, due dates, cover and date of birth, so you can look anyone up when they call.
          "Read from portal" fills it (nothing is sent); uploading the portal's premium report links renewed policies to
          last year's. Every notice/reminder run also updates it.
        </Para>
        <Para title="Birthday wishes">
          Every insured member's date of birth is read from the portal (View Insured Details). On the day, the Dashboard
          shows "Birthdays today" — check the list, then Send wishes: a greeting card and a short wish, never any renewal
          content, once a year per person. Turn it on in Settings for <b>one computer only</b>.
        </Para>
        <Para title="Sync between computers">
          With sync on (Settings), every computer keeps the same customer book, the same "already sent" list and the same
          "already wished" list — through your Google Drive, encrypted. So a notice sent from one laptop is known on the
          other before it sends anything. Google Drive must be running on each computer. PDFs stay on the computer that
          downloaded them (Dashboard → Open PDFs folder).
        </Para>
        <Para title="Test mode">
          While Test mode is ON, every message goes only to your test number — customers receive nothing. Use it to
          check everything first. Turn it off in Settings to go live.
        </Para>
      </Section>

      <Section title="Always do / never do">
        <ul style={{ margin: 0, paddingLeft: '1.2rem', display: 'grid', gap: 8, fontSize: '0.92rem' }}>
          <li><b>Test first.</b> After any change (new laptop, new message wording, WhatsApp re-linked), send one test before going live.</li>
          <li><b>Check the review list</b> before Confirm &amp; Send — untick anyone who asked not to be messaged or has already paid.</li>
          <li><b>Don't close the Chrome windows</b> the app opens during a run. You can use other apps and minimise them.</li>
          <li><b>Keep the laptop on and charging</b> during a run (it won't sleep by itself; closing the lid would stop it).</li>
          <li><b>Keep WhatsApp and Chrome in English.</b> The app finds WhatsApp's buttons by their English names; in another language it stops without sending.</li>
          <li><b>Open WhatsApp Business on the phone at least every two weeks</b>, or WhatsApp logs out linked devices (then just link again).</li>
          <li><b>The portal login lasts about a week.</b> When it expires, a "Needs you" message appears — log in with the OTP and the run carries on.</li>
          <li><b>Customer details are private.</b> Downloaded lists and PDF zips contain customers' personal and health-policy details — don't forward them.</li>
          <li><b>Stop</b> finishes the current customer and then stops; everyone not reached stays in the list for next time.</li>
        </ul>
      </Section>

      <Section title="Questions">
        <Faq q="Can a customer get the same message twice?">
          No. The app remembers every notice and reminder it sent, per policy and due date, and skips anyone who
          already got it — even if you tick them again. (A notice and, later, a reminder are two different messages.)
        </Faq>
        <Faq q="How does it know who has paid?">
          Star Health removes a customer from the renewal list once they pay. Reminders read the list fresh, so paid
          customers simply aren't there.
        </Faq>
        <Faq q="What do the results mean?">
          <b>Sent</b> — WhatsApp shows it as sent/delivered. <b>Not on WhatsApp</b> — that number has no WhatsApp; call them.
          <b>No mobile</b> — the portal has no number for them. <b>Failed</b> — something on WhatsApp didn't go as expected;
          nothing was sent and they're ticked again next time. <b>Unconfirmed</b> — it was sent but didn't show a tick
          (usually no internet): look at that chat on the phone before sending again.
        </Faq>
        <Faq q="It says WhatsApp isn't linked / the portal needs a login">
          Use the buttons at the top of this page (Link WhatsApp / Log in to portal) — the same steps as the first time.
        </Faq>
        <Faq q="It stopped after a few customers with 'failed in a row'">
          The app stops by itself if WhatsApp misbehaves three times in a row, so nothing goes wrong. Check WhatsApp
          is linked and the internet works, then use Review &amp; send to continue with whoever is left.
        </Faq>
        <Faq q="How do I unlink WhatsApp from the automation?">
          Dashboard → the small <b>Unlink WhatsApp</b> link beside the log (not possible during a run). It logs this computer out of
          WhatsApp and forgets the session — chats and customer data stay. To send again, use <b>Link WhatsApp</b> and scan
          the QR. You can also do it from the phone: WhatsApp → ⋮ → Linked devices → tap the computer → Log out.
        </Faq>
        <Faq q="Can I change the message?">
          Yes — Settings → the message boxes, with a live preview. Send yourself a test after changing it.
        </Faq>
        <Faq q="Can I use the laptop while it runs?">
          Yes. It works in the background — just don't close its Chrome windows or the lid.
        </Faq>
        <Faq q="Where is my data kept?">
          On this computer, in the Star Renewals data folder — installing an update never touches it. With sync on, the
          customer book and the sent/wished lists are also shared (encrypted) with your other computers through Google
          Drive. Renewal PDFs: Dashboard → Open PDFs folder.
        </Faq>
      </Section>

      {screen && <RemoteScreen name={screen} onClose={() => setScreen(null)} closeBrowserOnExit={!status?.running} interactive={!status?.running} />}
    </motion.div>
  )
}

function Section({ title, children }: { title: string, children: React.ReactNode }) {
  return (
    <section>
      <div className="section-head"><span className="section-title">{title}</span></div>
      <div className="glass-card" style={{ padding: '1.1rem 1.25rem', display: 'grid', gap: '0.9rem' }}>{children}</div>
    </section>
  )
}

function Para({ title, children }: { title: string, children: React.ReactNode }) {
  return (
    <div>
      <div style={{ fontWeight: 600, marginBottom: 3 }}>{title}</div>
      <div className="desc" style={{ fontSize: '0.9rem', lineHeight: 1.55 }}>{children}</div>
    </div>
  )
}

function Faq({ q, children }: { q: string, children: React.ReactNode }) {
  return (
    <details style={{ borderBottom: '1px solid rgba(23, 57, 79, 0.06)', paddingBottom: 8 }}>
      <summary style={{ cursor: 'pointer', fontWeight: 600, listStyle: 'none', display: 'flex', alignItems: 'center', gap: 8 }}>
        <ChevronDown size={15} /> {q}
      </summary>
      <div className="desc" style={{ fontSize: '0.9rem', lineHeight: 1.55, marginTop: 6, paddingLeft: 23 }}>{children}</div>
    </details>
  )
}
