# Voice calling — one-time setup

Where each key goes, in one line:

| What | Where it goes | Never |
|---|---|---|
| **Sarvam API key** | Cloudflare secret: `npx wrangler secret put SARVAM_API_KEY` | in the dashboard, in git, in chat |
| `OPERATOR_TOKEN` (you make it up) | Cloudflare secret **and** dashboard Settings → Voice calling → "Worker token" | in git |
| `WEBHOOK_SECRET` (you make it up) | Cloudflare secret only | anywhere else |
| Sarvam org id, workspace id | `cloud/wrangler.toml` → `[vars]` (not secret) | — |
| Worker URL (printed by deploy) | `cloud/wrangler.toml` → `PUBLIC_URL`, and dashboard → "Cloudflare Worker URL" | — |
| Sarvam customer / Dad agent IDs and versions, connection ID, rented number | dashboard Settings → Voice calling → Connection | — |

Everything below runs on the laptop, in a terminal opened in the repo folder, on the
`claude/voice-agent` branch. Node 22 or later must be installed (`node -v`).

## 1. Cloudflare (about 15 minutes)

1. Install the Worker's tools:

   ```bash
   cd cloud
   npm install
   ```

2. Sign in (opens the browser — use the Cloudflare account you created):

   ```bash
   npx wrangler login
   ```

3. Create the database in the Asia-Pacific region:

   ```bash
   npx wrangler d1 create starrenewals --location apac
   ```

   It prints a `database_id`. Paste it into `cloud/wrangler.toml` in place of
   `00000000-0000-0000-0000-000000000000`.

4. Create the tables:

   ```bash
   npx wrangler d1 migrations apply starrenewals --remote
   ```

5. Make two long random passwords (run it twice, keep both somewhere safe, e.g. your password manager):

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

6. Store the three secrets. Each command asks you to paste the value — it is not shown on screen:

   ```bash
   npx wrangler secret put OPERATOR_TOKEN
   ```

   ```bash
   npx wrangler secret put WEBHOOK_SECRET
   ```

   ```bash
   npx wrangler secret put SARVAM_API_KEY
   ```

   (If Sarvam isn't set up yet, do the last one after step 2 below; the Worker works without it, it
   just can't place calls.)

7. Deploy:

   ```bash
   npx wrangler deploy
   ```

   It prints the Worker's address, like `https://starrenewals-voice.<you>.workers.dev`.
   Put that into `PUBLIC_URL` in `cloud/wrangler.toml`, add `SARVAM_ORG_ID` and
   `SARVAM_WORKSPACE_ID` once you have them, and deploy once more.

8. Check it is alive — this should print `{"ok":true}`:

   ```bash
   curl https://starrenewals-voice.<you>.workers.dev/health
   ```

The free Workers plan is enough: about 300 cron runs and a few hundred requests a day.

## 2. Sarvam

1. In the Sarvam console, create a **Voice Agents** API key (Settings → API key; it is not the
   same as a TTS/STT key) and store it with `npx wrangler secret put SARVAM_API_KEY` (step 1.6).
   Deploy → **Deploy with code** → "Copy prompt" shows the **org id** and **workspace id** for
   `wrangler.toml`.
2. Rent the phone number (Deploy → Phone Numbers → Add Connection → Rent from Sarvam).
3. Build the two agents with the prompts in `docs/sarvam-agent-prompt.md`, then **publish** each
   (version menu → **Commit agent**; a Draft can't be dialled).
   Sarvam refuses a call (422 "Agent variables … not found") when the Worker sends a variable the
   agent doesn't declare, so add **all** of these as input variables (empty default, "Include in
   context" on): customer agent — `name`, `advisor_name`, `today`, `policies`, `policy_facts`,
   `total_premium`, `due_date`, `last_outcome`, `benefit_lines`, `family_ok`, `try_no`
   (`language` is built in); Dad agent — `summary`.
4. Open Deploy with code → **Instant** and pick each agent and the rented number. Note:
   - each agent's **app id** and its published **version** (e.g. v9),
   - the **connection id** and the **agent phone number** (the rented number).
   These go in the dashboard (section 3). Publishing an agent again gives it a new version:
   update the version in the dashboard each time.
5. If an agent asks for a webhook / callback URL, use
   `https://starrenewals-voice.<you>.workers.dev/sarvam/webhook?key=<WEBHOOK_SECRET>`.
   (The Worker also sends this address with every call.)
6. Ask Sarvam (or check the number's settings) whether calls **to** the rented number can be
   forwarded to Dad's phone.

## 3. The dashboard

1. Settings → **Voice calling**:
   - Connection: Cloudflare Worker URL, Worker token (= your `OPERATOR_TOKEN`), the two Sarvam agent IDs
     and their versions, the Sarvam connection ID and the rented calling number.
   - Safety: leave **Call test mode ON** until the test calls below sound right. Your test number is
     the one in Settings → "Test number".
   - People: Dad's phone (blank = advisor phone), his language, your own phone.
   - Save.
2. Calls tab → **Link my WhatsApp** → scan the QR code with *your* phone. Dad's approval links
   are sent from this WhatsApp.

## 4. Test run (test mode — every call rings your test number)

Do the six test calls in `docs/superpowers/notes/sarvam-poc.md` §2, then the acceptance run in the
plan (`docs/superpowers/plans/2026-12-19-voice-agent-phase2-3.md`, "End-to-end acceptance").
Write what you find in `sarvam-poc.md` §3 — especially one real webhook payload with names and
numbers replaced — because the Worker's Sarvam request/response format is provisional until then.

## 5. Going live

Only after the test run sounds right: tick **Agreed to calls** for customers who agreed, then turn
**Call test mode** off in Settings. Turning it back on stops all real calls at the next 5-minute tick.
