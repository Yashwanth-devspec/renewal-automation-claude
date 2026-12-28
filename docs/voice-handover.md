# Voice calling — handover (19 Dec 2026)

Branch `claude/voice-agent` (based on `feature/windows-laptop`), pushed. Not merged; no PR yet.

## Where it stands

**Working and proven with real calls**
- Cloudflare Worker `starrenewals-voice` deployed on the free plan; `/health` → `{"ok":true}`.
- Sarvam: rented number (Sarvam Vobiz connection), customer agent, evening-summary Dad agent,
  and a one-off intro agent ("Siya"/Anvi). Prompts: `docs/sarvam-agent-prompt.md`.
- Worker → Sarvam instant-outbound calls work (customer test call and Dad intro call both connected).
- Dashboard on the Mac updated: Settings → Voice calling (Connection / Safety / People) and the Calls tab.

**Built and tested, not yet used for real**
- Daily flow: operator builds the list in the Calls tab → Dad approves on a WhatsApp link sent from
  the operator's WhatsApp (or the operator skips approval, Dad gets an FYI) → the Worker calls
  10:00–19:00 IST, up to 3 tries a cycle, never after the due date → results update payments,
  call-backs and to-dos → 18:30 IST summary call to Dad (19:30 retry).
- Tests: Worker 175 (vitest), Python voice/backend/dad-link 64, dashboard builds clean.

## Where each setting lives (no secrets in git)

| Setting | Where |
|---|---|
| Sarvam API key, `OPERATOR_TOKEN`, `WEBHOOK_SECRET` | Cloudflare secrets (`npx wrangler secret put …`) |
| Sarvam org/workspace id, `PUBLIC_URL` | `cloud/wrangler.toml` on the Mac only — **never commit** (public repo) |
| Agent ids + versions, connection id, rented number, test number, Dad's phone | Dashboard Settings → Voice calling (pushed to the Worker on Save) |

## Before real customers (in order)

1. **Evening-summary Dad agent**: add the `language` variable, commit, set its new version in Settings.
   Without it the 18:30 call fails with 422 "Agent variables … not found".
2. **Customer agent greeting**: use the one that asks for the customer by name
   (`docs/sarvam-agent-prompt.md`), commit, update the version.
3. Settings → **Dad's phone** and language; **Worker token** = the current `OPERATOR_TOKEN`.
4. Calls tab → **Link my WhatsApp** (operator's own WhatsApp sends Dad's links).
5. One real batch with **test mode ON** (every call rings the test number). Check results in the
   Calls tab and Sarvam → Monitor.
6. Paste one anonymised Sarvam webhook/call-log result into `docs/superpowers/notes/sarvam-poc.md`
   §3 and compare with `cloud/src/sarvam.ts parseResult` (built from Sarvam's docs; not yet seen live).
7. Turn **test mode OFF**.

## Things to know

- **Every committed agent edit gets a new version**; Sarvam only dials a committed version that is
  set in Settings. A Draft can't be called.
- **Every variable the Worker sends must be declared on the agent** (customer: name, language,
  advisor_name, today, policies, policy_facts, total_premium, due_date, last_outcome, benefit_lines,
  family_ok, try_no; Dad: summary, language).
- `/api/test-call` always dials the **test number** (used once to ring Dad for the intro — restore
  the test number and Dad agent afterwards).
- Test calls are not stored in the Worker; see them in Sarvam → Monitor.
- Failed calls (e.g. "TRAI NDNC") are retried like a switched-off phone; the reason is kept as the summary.
- Inbound calls to the rented number: forwarding to Dad still to be set up in Sarvam; the Worker's
  inbound detection is provisional.
- Rented number renews every 30 days from Sarvam wallet credits — no grace if credits run short.
- Monthly call budget (default ₹3,000) is enforced by the Worker; see the Calls tab.

## Updating

- Worker: `git pull` → `cd cloud && npx wrangler deploy` (keep the local `wrangler.toml` edits).
- Mac dashboard: `git pull` → `cd frontend && npm ci && npm run build && cd ..` → `bash mac/install.sh`.
- New token: ``TOKEN=$(openssl rand -hex 24); echo "$TOKEN" | npx wrangler secret put OPERATOR_TOKEN``,
  then put it in Settings → Worker token.

## Reference

- Setup steps: `docs/voice-setup.md`
- Decisions, review fixes and deferred minor items: `docs/superpowers/notes/voice-agent-decisions.md`
- Sarvam format notes and findings: `docs/superpowers/notes/sarvam-poc.md`
- Spec and plan: `docs/superpowers/specs/`, `docs/superpowers/plans/`
