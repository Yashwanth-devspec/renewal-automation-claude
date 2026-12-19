# Voice Calling (Phases 2–3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Sarvam voice agent calls Dad's customers from batches the operator reviews and Dad approves, stores every outcome, shows Payments due and a Call back list in the dashboard, and calls Dad every evening with a summary.

**Architecture:** A Cloudflare Worker (TypeScript, D1, Cron Triggers) in a new `cloud/` folder is the always-on part: it holds call data, serves Dad's approval page, places calls through Sarvam, receives results, and calls Dad. The existing FastAPI laptop app gets a `voice.py` module that syncs policies from `customers.db` to the Worker and a Calls tab; a `phase5_dad_link.py` script sends Dad's approval link from the operator's WhatsApp, reusing `phase2_whatsapp`.

**Tech Stack:** Cloudflare Workers + D1 + Cron Triggers, TypeScript, Vitest with `@cloudflare/vitest-pool-workers`, Wrangler; Python 3 stdlib `urllib` client, FastAPI, `unittest`; React + TypeScript (existing frontend); Sarvam voice agents (outbound calls + result webhooks).

**Spec:** `docs/superpowers/specs/2026-12-19-voice-agent-design.md` (read it with this plan). Phase 4 (morning call to Dad, history editing beyond language/consent/DNC) is a later plan. Automatic retries are in this plan.

## Global Constraints

- Branch `claude/voice-agent`, based on `feature/windows-laptop`. Do not modify `sync.py`, `customers.py` schema, `phase1_scraper.py`, `phase4_schedules.py` logic.
- Python tests: `python3 -m unittest discover tests` (unittest style, like `tests/test_birthdays.py`). Install `httpx` in the test environment (`pip install httpx`) — `tests/test_backend.py` needs it.
- Worker tests: `cd cloud && npx vitest run`.
- All times stored as ISO-8601 UTC; all rules evaluated in IST (UTC+05:30). Cron Triggers run in UTC.
- Calling window: 10:00–19:00 IST **every day** (Sundays and festivals included); optional `noSundayCalls` setting, default off.
- Time slots (IST): morning 10:00–12:00, lunch 12:00–16:00, evening 16:00–19:00.
- Retry schedule: try 1 = 10 days before due in the contact's best slot (morning if unknown); try 2 = next day, a different slot; try 3 = 3 days after try 2, the remaining slot. Busy/declined → next day, different slot; switched off → next day; dropped → same day +1 h if before 18:00. Never after the due date (move to the day before due, or drop). After 3 tries unreached → `send_notice` + `call_back_dad` "Couldn't reach <name> after 3 tries".
- Customer calls: target ~1 minute, hard cut-off 3 minutes (Sarvam agent setting).
- Opening line (English source, Dad writes Kannada/Telugu): "Namaskara, I'm the assistant of Shiva sir, your insurance advisor. I'm calling on his behalf about your Star Health policy renewal. Is this a good time to speak?" then "Am I speaking with <name>?" No DOB or other verification.
- Hand-off line: "That's a good question — Shiva sir will call you back about it personally."
- Never mention a grace period. One nudge if a promised date is after the due date.
- Default first language Kannada (`kn`); languages `kn`, `te`, `hi`, `en`.
- First customer call no earlier than 10 days before the due date; never after the due date unless the operator adds the policy by hand.
- At most 3 customer call attempts per policy per expiry date (the cycle).
- At most one batch waiting for Dad; approval link expires after 24 h; first decision wins.
- Dad gets at most 2 scheduled calls per day (this plan: evening only, 18:30 IST = 13:00 UTC); retry a missed call once after 1 h.
- Test mode (`CALL_TEST_MODE`, default on): every customer and Dad call goes to the test number. Mirrors `SAFE_TEST_MODE`.
- Consent gate (`CONSENT_REQUIRED`, default on): only contacts with `call_consent = 'yes'` are callable.
- Budget cap `BUDGET_INR` default 3000 per calendar month (IST); cost estimate `COST_PER_MINUTE_INR` default 4.
- Hard guards in the dispatcher, not only the UI: never dial do-not-call, wrong-number, renewed, non-consented (when gate on), advisor/operator own numbers, or anything outside an `approved` batch.
- Only these policy fields leave the laptop: `policy_no, mobile, proposer_name, product, premium, sum_insured, cumulative_bonus, addon_premium, members (relations only, e.g. ["SELF","SPOUSE","SON"]), to_date, renewed (bool)`. No DOB, no family names, no PDFs.
- Policy facts are spoken **only when the customer asks**, in 1–2 sentences, plus at most one advisor-approved line; everything else about coverage → hand-off.
- Secrets never in git: Worker secrets via `wrangler secret put`; laptop values in the workspace `settings.json`.

## Review Focus

1. **A customer who renewed after approval but before the call** — dispatcher must re-check `renewed` at dispatch time, not batch time. Test in Task 7.
2. **The same phone number on several policies in one batch** — exactly one call, all pending policies in its variables, attempts counted on every policy. Test in Task 7.
3. **Sarvam delivers the same webhook twice, or a webhook for an unknown attempt** — stored once; unknown attempt returns 200 and is logged, never crashes. Test in Task 8.
4. **Dad opens an expired link, or the operator skipped approval while Dad's page is open** — page shows the state, POST is rejected, nothing changes. Test in Task 6.
5. **Promised date said as a weekday ("Monday") near a month/year end** — resolved relative to the call date in IST and stored as `YYYY-MM-DD`; after-expiry flag set when later than `to_date`. Test in Task 5.

---

## File Structure

```
cloud/                               Cloudflare Worker (new)
  wrangler.toml                      bindings: D1 "DB", crons, vars
  package.json, tsconfig.json, vitest.config.ts
  migrations/0001_init.sql           D1 schema
  src/index.ts                       fetch + scheduled entry; routes
  src/types.ts                       shared types (Lang, Disposition, CallResult, Settings, rows)
  src/db.ts                          typed D1 queries
  src/auth.ts                        operator token + webhook secret checks
  src/time.ts                        IST helpers, calling window, date resolution
  src/rules.ts                       callable(), applyResult(), language learning
  src/sarvam.ts                      Sarvam adapter: placeCall(), parseResult()
  src/api.ts                         operator API handlers
  src/approval.ts                    Dad's approval page (GET/POST /a/:token)
  src/dispatch.ts                    cron: dispatch approved batches, result_unknown, retention
  src/dadcalls.ts                    cron: evening summary call to Dad
  test/*.test.ts                     one file per src module
  test/fixtures/sarvam-webhook.json  real payload from Task 2 (anonymised)
voice.py                             laptop: Worker client + payload building from customers.db
phase5_dad_link.py                   laptop: send Dad's link / FYI from operator's WhatsApp
backend/main.py                      + /api/voice/* endpoints, sync after renewed scrape
browser.py                           + "operator_whatsapp" browser
config.py                            + voice settings keys
frontend/src/components/CallsPage.tsx  Calls tab
frontend/src/App.tsx                 + Calls tab
frontend/src/components/Settings.tsx + voice settings
tests/test_voice.py                  laptop module tests
tests/test_dad_link.py               dad-link job building tests
docs/superpowers/notes/sarvam-poc.md findings from Task 2
```

---

### Task 1: Worker skeleton, schema, deploy

**Files:**
- Create: `cloud/wrangler.toml`, `cloud/package.json`, `cloud/tsconfig.json`, `cloud/vitest.config.ts`, `cloud/migrations/0001_init.sql`, `cloud/src/index.ts`, `cloud/src/types.ts`, `cloud/src/db.ts`, `cloud/src/auth.ts`
- Test: `cloud/test/db.test.ts`, `cloud/test/auth.test.ts`

**Interfaces:**
- Produces (`types.ts`):
  ```ts
  export type Lang = 'kn' | 'te' | 'hi' | 'en';
  export type Disposition = 'will_pay' | 'already_paid' | 'send_notice' | 'callback_requested'
    | 'no_answer' | 'busy' | 'switched_off' | 'dropped' | 'question_for_advisor' | 'wants_human'
    | 'not_renewing' | 'complaint' | 'needs_human' | 'wrong_number' | 'do_not_call'
    | 'not_policyholder' | 'result_unknown';
  export interface CallResult { attemptId: string; connected: boolean; durationSec: number;
    language: Lang | null; nameConfirmed: boolean; disposition: Disposition;
    promisedDateText: string | null; promisedDate: string | null; callbackAt: string | null;
    whatsappRequested: boolean; questions: string[]; summary: string; dncRequested: boolean;
    explicitLanguageRequest: boolean; confident: boolean; transcript: string; }
  export interface Settings { callTestMode: boolean; testNumber: string; consentRequired: boolean;
    dadPhone: string; dadLang: Lang; ownNumbers: string[]; noSundayCalls: boolean;
    budgetInr: number; costPerMinuteInr: number; customerAgentId: string; dadAgentId: string;
    benefitLines: string[]; }
  export interface Env { DB: D1Database; OPERATOR_TOKEN: string; WEBHOOK_SECRET: string;
    SARVAM_API_KEY: string; SARVAM_BASE_URL: string; PUBLIC_URL: string; }
  ```
  Row interfaces `ContactRow, PolicyRow, BatchRow, CallRow, PromiseRow, TodoRow` mirror the SQL below (snake_case columns, same names).
- Produces (`auth.ts`): `requireOperator(req: Request, env: Env): Response | null` (401 unless `Authorization: Bearer <OPERATOR_TOKEN>`), `checkWebhook(req: Request, env: Env): boolean` (`?key=<WEBHOOK_SECRET>` query param, constant-time compare; replaced by Sarvam signature check if Task 2 confirms signing).
- Produces (`db.ts`): `getSettings(db): Promise<Settings>`, `putSettings(db, s: Partial<Settings>)`, plus one function per query later tasks name; each later task adds the queries it needs here.

- [ ] **Step 1: Scaffold.** `cloud/package.json` with dev deps `wrangler`, `typescript`, `vitest`, `@cloudflare/vitest-pool-workers`, `@cloudflare/workers-types` at current versions (record the exact versions written). `wrangler.toml`: `name = "starrenewals-voice"`, `main = "src/index.ts"`, D1 binding `DB` (database `starrenewals`, location hint `apac`), `[triggers] crons = ["*/5 * * * *", "0 13 * * *", "0 14 * * *"]` (dispatch tick; 18:30 IST evening call; 19:30 IST evening retry), `[vars] SARVAM_BASE_URL`, `PUBLIC_URL`. `vitest.config.ts` uses `defineWorkersConfig` with `wrangler.configPath` and applies migrations in tests.

- [ ] **Step 2: Write the schema** `migrations/0001_init.sql`:
  ```sql
  CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
  CREATE TABLE contacts (mobile TEXT PRIMARY KEY, display_name TEXT NOT NULL DEFAULT '',
    preferred_language TEXT, language_source TEXT NOT NULL DEFAULT 'learned',
    streak_language TEXT, streak_count INTEGER NOT NULL DEFAULT 0,
    call_consent TEXT NOT NULL DEFAULT 'unknown', do_not_call INTEGER NOT NULL DEFAULT 0,
    dnc_reason TEXT NOT NULL DEFAULT '', dnc_at TEXT, wrong_number INTEGER NOT NULL DEFAULT 0,
    family_ok INTEGER NOT NULL DEFAULT 0, dad_says_paid_at TEXT,
    answered_morning INTEGER NOT NULL DEFAULT 0, answered_lunch INTEGER NOT NULL DEFAULT 0,
    answered_evening INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL);
  CREATE TABLE policies (policy_no TEXT PRIMARY KEY, mobile TEXT NOT NULL, name TEXT NOT NULL,
    product TEXT NOT NULL DEFAULT '', premium TEXT NOT NULL DEFAULT '', sum_insured TEXT NOT NULL DEFAULT '',
    cumulative_bonus TEXT NOT NULL DEFAULT '', addon_premium TEXT NOT NULL DEFAULT '',
    members TEXT NOT NULL DEFAULT '[]',
    to_date TEXT NOT NULL, renewed INTEGER NOT NULL DEFAULT 0, renewed_seen_at TEXT,
    cycle_attempts INTEGER NOT NULL DEFAULT 0, next_try_at TEXT, last_slot TEXT,
    batch_id TEXT, synced_at TEXT NOT NULL);
  CREATE INDEX policies_mobile ON policies(mobile);
  CREATE TABLE batches (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, state TEXT NOT NULL,
    dad_approval TEXT NOT NULL, policy_nos TEXT NOT NULL, dad_excluded TEXT NOT NULL DEFAULT '{}',
    token TEXT UNIQUE, expires_at TEXT, decided_at TEXT, data_synced_at TEXT NOT NULL);
  CREATE TABLE calls (id TEXT PRIMARY KEY, batch_id TEXT, kind TEXT NOT NULL, mobile TEXT NOT NULL,
    policy_nos TEXT NOT NULL DEFAULT '[]', sarvam_attempt_id TEXT UNIQUE, dialled_number TEXT NOT NULL,
    placed_at TEXT NOT NULL, result_at TEXT, connected INTEGER, duration_sec INTEGER,
    disposition TEXT, language TEXT, summary TEXT, extracted TEXT, transcript TEXT,
    needs_review INTEGER NOT NULL DEFAULT 0, retry_of TEXT, slot TEXT, try_no INTEGER);
  CREATE TABLE promises (id TEXT PRIMARY KEY, policy_no TEXT NOT NULL, promised_date TEXT,
    after_expiry INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, source_call_id TEXT,
    state TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL);
  CREATE TABLE todos (id TEXT PRIMARY KEY, kind TEXT NOT NULL, mobile TEXT, policy_no TEXT,
    detail TEXT NOT NULL, call_id TEXT, created_at TEXT NOT NULL, done_at TEXT);
  ```
  `todos.kind` ∈ `call_back_dad` (Dad should call), `send_notice`, `verify_number`, `review_result`. Retries and callbacks are scheduled on `policies.next_try_at`, not as to-dos.

- [ ] **Step 3: Write failing tests.** `db.test.ts`: `getSettings` on an empty DB returns defaults `{callTestMode: true, consentRequired: true, dadLang: 'kn', budgetInr: 3000, costPerMinuteInr: 4, noSundayCalls: false, ownNumbers: []}`; `putSettings({budgetInr: 500})` then `getSettings` returns 500 and other defaults unchanged. `auth.test.ts`: request without header → 401; wrong token → 401; right token → `null`; `checkWebhook` true only for the exact key.

- [ ] **Step 4: Run** `cd cloud && npx vitest run` — Expected: FAIL (functions not defined).

- [ ] **Step 5: Implement** `types.ts`, `db.ts` (`getSettings`, `putSettings`, settings stored as JSON values per key), `auth.ts`, and `index.ts` with `GET /health` → `200 {"ok":true}` and a 404 fallback.

- [ ] **Step 6: Run** `npx vitest run` — Expected: PASS.

- [ ] **Step 7: Deploy (operator runs on their laptop; Claude cannot log in to Cloudflare).**
  ```bash
  cd cloud && npm install && npx wrangler login
  ```
  ```bash
  npx wrangler d1 create starrenewals --location apac
  ```
  (copy the printed `database_id` into `wrangler.toml`)
  ```bash
  npx wrangler d1 migrations apply starrenewals --remote
  ```
  ```bash
  npx wrangler secret put OPERATOR_TOKEN
  ```
  ```bash
  npx wrangler secret put WEBHOOK_SECRET
  ```
  ```bash
  npx wrangler deploy
  ```
  Expected: `curl https://starrenewals-voice.<account>.workers.dev/health` returns `{"ok":true}`. Set `PUBLIC_URL` to that address and redeploy.

- [ ] **Step 8: Commit** `cloud/` (no `.dev.vars`, no `node_modules` — add `cloud/.gitignore` with both).

---

### Task 2: Sarvam proof of concept and adapter

Phase 2 of the roadmap. Sarvam's docs could not be read while writing the spec, so this task fixes the real field names.

**Files:**
- Create: `cloud/src/sarvam.ts`, `cloud/test/sarvam.test.ts`, `cloud/test/fixtures/sarvam-webhook.json`, `docs/superpowers/notes/sarvam-poc.md`
- Modify: `cloud/src/index.ts` (`POST /api/test-call`, `POST /sarvam/webhook` storing raw payloads into `calls.extracted` for now)

**Interfaces:**
- Consumes: `Env`, `Settings`, `CallResult`, `requireOperator`, `checkWebhook` (Task 1).
- Produces:
  ```ts
  export interface PlaceCall { to: string; agent: 'customer' | 'dad';
    variables: Record<string, string>; webhookUrl: string; }
  export async function placeCall(env: Env, s: Settings, req: PlaceCall): Promise<{ attemptId: string }>;
  export function parseResult(payload: unknown, callDate: string): CallResult; // callDate = YYYY-MM-DD IST
  ```
  `placeCall` applies test mode itself: when `s.callTestMode`, `to` is replaced by `s.testNumber` (and throws if the test number is not a valid Indian mobile).

- [ ] **Step 1: Configure Sarvam (operator, in Sarvam's console).** Create the **customer agent**: opening line and hand-off line from Global Constraints; variables `name`, `policies` (one line per policy: plan, premium in ₹, due date), `policy_facts` (one line per policy, see Task 7), `benefit_lines`, `language`, `advisor_name`; instruction: say `policy_facts` only if the customer asks about benefits/cover, in at most two sentences, optionally adding one `benefit_lines` sentence, never volunteer them; languages kn/te/hi/en with switching on the customer's language; max duration 3 minutes; instructions: never mention grace period, one nudge for dates after due date, read promised dates back, never give links/discounts/claim promises, say it is an AI assistant if asked, no details to anyone but the named person. Output variables: `disposition` (values from `Disposition`), `promised_date_text`, `callback_at`, `whatsapp_requested`, `questions`, `summary`, `dnc_requested`, `name_confirmed`, `language`, `explicit_language_request`, `confident`. Create the **Dad agent**: speaks `summary` in `language`, max 3 minutes, no outputs except `connected`. Rent the number.

- [ ] **Step 2: Place test calls.** Implement a throwaway `POST /api/test-call {to, agent, variables}` (operator-auth) that calls Sarvam's create-outbound endpoint with `webhookUrl = ${PUBLIC_URL}/sarvam/webhook?key=${WEBHOOK_SECRET}`, and a `/sarvam/webhook` that stores the raw body. Make 4 calls to the test number: Kannada "will pay Monday"; Telugu reply after a Kannada opening (switch); "send notice on WhatsApp"; no answer. Also call the Sarvam number back from a phone.

- [ ] **Step 3: Record findings** in `docs/superpowers/notes/sarvam-poc.md`: create-call endpoint, auth header, request body; webhook payload shape and whether it is signed (if signed, replace `checkWebhook` key check with signature verification); whether campaigns support per-contact variables, retries and calling windows; mid-call language switch quality; caller ID seen; inbound forwarding to Dad's number possible (configure it if yes, else a recorded message with his number); real cost per minute (update `costPerMinuteInr` default if different). Save one connected-call payload, names and numbers replaced, as `test/fixtures/sarvam-webhook.json`, and a no-answer payload as `sarvam-webhook-noanswer.json`.

- [ ] **Step 4: Write failing tests** `sarvam.test.ts`: `parseResult(fixture, '2026-12-19')` returns `connected: true`, the fixture's disposition, `promisedDateText` as spoken, `questions` as an array, `transcript` non-empty; no-answer fixture → `connected: false, disposition: 'no_answer'`; a payload missing the outputs object → `disposition: 'result_unknown', confident: false` (no throw); unknown disposition string → `needs_human`, `confident: false`. `placeCall` with `callTestMode: true` sends to the test number (mock `fetch`), and throws `"test number not set"` when it is empty.

- [ ] **Step 5: Run** `npx vitest run test/sarvam.test.ts` — Expected: FAIL.

- [ ] **Step 6: Implement** `placeCall` and `parseResult` against the recorded shapes. `parseResult` leaves `promisedDate` null — Task 5 resolves it. Remove `/api/test-call` (keep a test-call button for later via the batch flow).

- [ ] **Step 7: Run** — Expected: PASS. **Step 8: Commit.**

---

### Task 3: Time and calling-window helpers

**Files:** Create `cloud/src/time.ts`; Test `cloud/test/time.test.ts`

**Interfaces:**
- Produces: `istDate(now: Date): string` (YYYY-MM-DD in IST), `inCallingWindow(now: Date, noSundayCalls: boolean): boolean`, `slotOf(now: Date): Slot | null` (`type Slot = 'morning' | 'lunch' | 'evening'`), `slotStart(ymd: string, slot: Slot): Date` (UTC instant of the slot's first minute + 30 min, e.g. morning → 10:30 IST), `daysBetween(fromYmd: string, toYmd: string): number`, `addDays(ymd: string, n: number): string`, `istMonth(now: Date): string` (YYYY-MM), `resolveSpokenDate(text: string, callYmd: string): string | null`.

- [ ] **Step 1: Failing tests.**
  - `istDate(new Date('2026-12-19T19:00:00Z'))` → `'2026-12-20'`.
  - `inCallingWindow`: `2026-12-21T04:30:00Z` (Mon 10:00 IST) → true; `2026-12-21T04:29:00Z` → false; `2026-12-21T13:29:00Z` (18:59 IST) → true; `2026-12-21T13:30:00Z` → false; `2026-12-20T05:00:00Z` (Sunday 10:30 IST) → true, and false with `noSundayCalls: true`.
  - `slotOf`: 10:00 → `'morning'`, 11:59 → `'morning'`, 12:00 → `'lunch'`, 16:00 → `'evening'`, 19:00 → null, 09:59 → null (IST). `slotStart('2026-12-16', 'evening')` → `2026-12-16T11:00:00.000Z` (16:30 IST).
  - `resolveSpokenDate`: callYmd `'2026-12-19'` (Saturday): `'Monday'` → `'2026-12-21'`; `'tomorrow'` → `'2026-12-20'`; `'25th'` → `'2026-12-25'`; `'5th'` → `'2027-01-05'` (day already passed this month → next month); `'next week'` → `null`; `'2027-01-03'` → `'2027-01-03'`; `'15 January'` → `'2027-01-15'`; `'after salary'` → `null`.

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** IST = UTC + 330 minutes. `resolveSpokenDate` handles: ISO date; `today`/`tomorrow`/`day after tomorrow`; weekday names (next occurrence strictly after the call date); `<n>th`/`<n>` day of month (this month if still ahead, else next); `<n> <month name>` (this year if ahead, else next year); anything else → null. English only — the Sarvam agent is instructed to return `promised_date_text` in English or ISO. **Step 4: Run** — PASS. **Step 5: Commit.**

---

### Task 4: Policy sync and candidate rules

**Files:** Create `cloud/src/rules.ts` (part 1), `cloud/src/api.ts` (part 1); Modify `cloud/src/db.ts`, `cloud/src/index.ts`; Test `cloud/test/rules.callable.test.ts`, `cloud/test/api.sync.test.ts`

**Interfaces:**
- Consumes: `time.ts`, `db.ts`, `requireOperator`.
- Produces:
  ```ts
  export type Exclusion = 'renewed' | 'do_not_call' | 'wrong_number' | 'own_number' | 'invalid_mobile'
    | 'no_consent' | 'attempts' | 'dad_says_paid' | 'claims_paid' | 'open_promise' | 'past_due' | 'too_early';
  export interface CallableCtx { openPromiseDate: string | null; claimsPaidAt: string | null;
    lastSyncAt: string; }
  export function callable(p: PolicyRow, c: ContactRow, ctx: CallableCtx, todayYmd: string,
    s: Settings, opts?: { allowPastDue?: boolean }): Exclusion | null;
  ```
  API: `POST /api/sync {synced_at, policies: [{policy_no, mobile, name, product, premium, sum_insured, to_date, renewed}]}` → `{upserted, renewed_now}`; `GET /api/candidates` → `{candidates: [...policy + contact + last outcome], excluded: [{policy_no, name, reason}]}`; `PUT /api/settings` (partial `Settings`); `PATCH /api/contacts/:mobile {preferred_language?, call_consent?, do_not_call?, family_ok?, wrong_number?}` (manual language sets `language_source = 'manual'`; clearing DNC clears `dnc_reason`).

- [ ] **Step 1: Failing tests** for `callable` (today `'2026-12-19'`, default settings, consent `yes`, mobile `'9876543210'`, empty ctx unless stated). Checks run in the order of the `Exclusion` type; the first match is returned.
  - Due `'2026-12-29'` (10 days) → null; `'2026-12-30'` → `'too_early'`; `'2026-12-19'` (today) → null; `'2026-12-18'` → `'past_due'`, and null with `{allowPastDue: true}`.
  - `renewed = 1` → `'renewed'`; DNC → `'do_not_call'`; `wrong_number = 1` → `'wrong_number'`.
  - Mobile in `ownNumbers` → `'own_number'`; `'12345'` or `'02212345678'` → `'invalid_mobile'`.
  - Consent `'unknown'` → `'no_consent'`; null when `consentRequired: false`.
  - `cycle_attempts = 3` → `'attempts'`.
  - `dad_says_paid_at` set and `ctx.lastSyncAt` not later than it → `'dad_says_paid'`; a later sync with the policy still not renewed → null (callable again).
  - `ctx.claimsPaidAt` (latest `already_paid` call) within the last 3 days, or with no sync since → `'claims_paid'`; a sync ≥ 3 days after it with the policy still not renewed → null and the candidate is returned with flag `claimed_paid_but_pending: true` (the dashboard shows it for Dad; the agent never contradicts the customer).
  - `ctx.openPromiseDate = '2026-12-22'` → `'open_promise'`; `'2026-12-18'` (passed) → null.
- [ ] **Step 2: Failing tests** for `/api/sync`: upserting a policy twice keeps one row; a new `to_date` for the same policy resets `cycle_attempts` to 0; `renewed: true` on a policy with an open promise marks the promise `kept` and clears `next_try_at`; returns `renewed_now: 1`; creates a contact row per new mobile with `display_name` = proposer name in title case; never overwrites `preferred_language`/DNC/consent.
- [ ] **Step 3: Run** — FAIL. **Step 4: Implement.** `/api/candidates` returns policies with `to_date` within the next 10 days plus their exclusion reason; candidates ordered by `to_date` then name. **Step 5: Run** — PASS. **Step 6: Commit.**

---

### Task 5: Applying a call result

**Files:** Modify `cloud/src/rules.ts` (part 2); Test `cloud/test/rules.apply.test.ts`

**Interfaces:**
- Consumes: `CallResult`, `resolveSpokenDate`, rows.
- Produces:
  ```ts
  export interface Effects { contact: Partial<ContactRow>; promises: Omit<PromiseRow, 'id' | 'created_at'>[];
    todos: { kind: TodoRow['kind']; policy_no: string | null; detail: string }[]; needsReview: boolean;
    nextTry: { at: string; slot: Slot } | null; }
  export function applyResult(r: CallResult, contact: ContactRow, policies: PolicyRow[],
    call: { at: Date; slot: Slot; tryNo: number }): Effects;
  export function bestSlot(c: ContactRow): Slot;   // most answers; ties → morning, lunch, evening order
  export function nextTry(kind: 'no_answer' | 'busy' | 'switched_off' | 'dropped' | 'vague' | 'callback',
    call: { at: Date; slot: Slot; tryNo: number }, dueYmd: string, callbackAt?: string | null): { at: string; slot: Slot } | null;
  ```
  Pure function; Task 8 writes `Effects` to D1.

- [ ] **Step 1: Failing tests** (call date `'2026-12-19'`, one policy due `'2026-12-25'`):
  - `will_pay`, text `'Monday'` → promise `{promised_date: '2026-12-21', after_expiry: 0, source: 'call', state: 'open'}`, no todos.
  - `will_pay`, text `'5th'` → promise `'2027-01-05'`, `after_expiry: 1`, todo `call_back_dad` with detail containing `"promised after expiry"`.
  - `will_pay`, text `'after salary'` → promise with `promised_date: null`; `nextTry` 3 days later, same slot.
  - `already_paid` → no promise, no todo, no contact change (the stored call's disposition drives Task 4's `'claims_paid'` exclusion).
  - `send_notice` / `whatsappRequested` → todo `send_notice` per pending policy.
  - **Retry schedule** (due `'2026-12-25'`, try 1 on `2026-12-15` morning): `no_answer` → try 2 `2026-12-16` evening (`slotStart` 16:30 IST); try 2 evening `no_answer` → try 3 `2026-12-19` lunch; try 3 `no_answer` → `nextTry: null`, todos `send_notice` and `call_back_dad` "Couldn't reach Ramesh K after 3 tries".
  - Slot choice for every retry: the first slot not yet tried this cycle, in the order evening → lunch → morning; if all were tried, the one tried longest ago. `busy` on try 1 morning → next day `evening`.
  - `switched_off` on try 1 morning → next day `evening`.
  - `dropped` at 11:00 IST → same day 12:00 IST (`slot 'lunch'`); `dropped` at 18:10 IST → next day per `no_answer` rule.
  - A next try that would land after `'2026-12-25'` moves to `'2026-12-24'` in the same slot; if that is before the call date → `null` and the 3-tries-reached todos.
  - Connected call in `evening` → contact `answered_evening` + 1; `bestSlot` of `{answered_morning: 1, answered_evening: 2}` → `'evening'`; all zero → `'morning'`.
  - `question_for_advisor` with questions `['Does it cover maternity?']` → todo `call_back_dad`, detail includes the question.
  - `wants_human`, `not_renewing`, `complaint`, `needs_human` → todo `call_back_dad`; `complaint` also sets `do_not_call: 1, dnc_reason: 'complaint'`.
  - `do_not_call` or `dncRequested` → `do_not_call: 1, dnc_reason: 'customer'`.
  - `wrong_number` → `wrong_number: 1`, todo `verify_number`.
  - `callback_requested` / `not_policyholder` with `callbackAt` → `nextTry` at that time (clamped into the calling window); without a time → `nextTry` per `no_answer` rule.
  - `confident: false` → `needsReview: true`, and **no** promises or DNC changes are produced (todo `review_result` only).
  - Language learning: contact `preferred_language: null` + result `te` → `preferred_language: 'te'`; contact `kn` (learned) + result `te` once → stays `kn`, `streak_language: 'te', streak_count: 1`; second `te` → `te`, streak reset; `explicitLanguageRequest` → switches at once; `language_source: 'manual'` → never changed.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS. **Step 5: Commit.**

---

### Task 6: Batches and Dad's approval page

**Files:** Create `cloud/src/approval.ts`; Modify `cloud/src/api.ts`, `cloud/src/db.ts`, `cloud/src/index.ts`; Test `cloud/test/approval.test.ts`

**Interfaces:**
- API: `POST /api/batches {policy_nos: string[], skip_dad: boolean}` → `{id, state, approval_url | null, fyi_text | null, rejected: [{policy_no, reason}]}`; `GET /api/batches/current` → latest batch with per-policy status; `POST /api/batches/:id/cancel`.
- Page: `GET /a/:token` → HTML; `POST /a/:token` (form) `excluded=<policy_no>` repeated, `reason_<policy_no>=paid|later|dnc`, `date_<policy_no>=YYYY-MM-DD` → confirmation HTML.

- [ ] **Step 1: Failing tests.**
  - Creating a batch validates each policy with `callable(..., {allowPastDue: true})` and returns rejected ones; batch with `skip_dad: false` → `state 'awaiting_dad'`, `dad_approval 'pending'`, 32-byte URL-safe random token, `expires_at` = created + 24 h, `approval_url` = `${PUBLIC_URL}/a/<token>`; `skip_dad: true` → `state 'approved'`, `dad_approval 'skipped_by_operator'`, no token, `fyi_text` listing names ("The assistant is now calling: Ramesh K, Lakshmi P").
  - Creating a new batch while one is `awaiting_dad` cancels the old one; its token then returns the "replaced" page.
  - Refuse creation (`409 stale_data`) if the latest sync is older than 3 days.
  - `GET /a/<token>` lists name, premium, due date, last outcome per policy; **no phone numbers** in the HTML; test mode banner when on.
  - POST with two exclusions (one without reason, one `reason=later&date=2026-12-24`) → batch `approved`, `dad_excluded` holds both, a promise `{source: 'dad', promised_date: '2026-12-24'}` is created; `reason=paid` sets contact `dad_says_paid_at`; `reason=dnc` sets `do_not_call: 1, dnc_reason: 'dad'`.
  - POST after expiry → 410 page "expired", batch unchanged; POST after operator skipped → 409 page "already approved"; second POST → 409 "already decided".
  - Excluding everyone → batch `done`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** Plain server-rendered HTML, mobile-first, large tick boxes, optional reason chips under each unticked row, one "Approve" button; no external assets. **Step 4: Run** — PASS. **Step 5: Commit.**

---

### Task 7: Dispatcher cron

**Files:** Create `cloud/src/dispatch.ts`; Modify `cloud/src/index.ts` (`scheduled` handler routes by `event.cron`), `cloud/src/db.ts`; Test `cloud/test/dispatch.test.ts`

**Interfaces:**
- Consumes: `placeCall`, `callable`, `inCallingWindow`, `istMonth`.
- Produces: `dispatchTick(env: Env, now: Date): Promise<{placed: number, skipped: Record<string, number>}>`, `markUnknown(env, now)`, `purgeOldTranscripts(env, now)`.
- Due work each tick = (a) first tries: policies of `approved` batches with `cycle_attempts = 0`, called only when the current slot is the contact's `bestSlot` or that slot has already passed today; (b) retries: policies with `next_try_at <= now`, `cycle_attempts < 3`, not renewed, belonging to an approved batch of this cycle. Ordered by `to_date` ascending, then name.

- [ ] **Step 1: Failing tests** (mock `placeCall`):
  - Outside the calling window → places nothing.
  - Approved batch with policies A and B on the same mobile and C on another → exactly 2 calls; the A+B call's `policies` variable has two lines; `cycle_attempts` incremented on A, B and C; `calls.policy_nos` stores both.
  - Policy renewed (via sync) after approval → not called, counted in `skipped.renewed`.
  - DNC set after approval → not called.
  - A policy already called in this batch is not called again on the next tick.
  - Max 5 calls per tick (pacing); with 7 due, the 5 with the closest `to_date` go first.
  - First try for a contact whose `bestSlot` is `evening` is not placed at 10:30 IST, and is placed at 16:30 IST.
  - A retry with `next_try_at` in the past is placed; the call row has `try_no = cycle_attempts + 1` and the current `slot`; `next_try_at` is cleared when placed.
  - Retries on a Sunday are placed unless `noSundayCalls`.
  - Policies whose last portal check (`synced_at`) is more than 7 days old get no retries.
  - Month spend (sum of `duration_sec`/60 × `costPerMinuteInr` for calls placed this IST month) ≥ `budgetInr` → places nothing, adds a todo `review_result` "budget reached" once per month.
  - Batch approved but data synced > 3 days ago at dispatch time → nothing placed, batch `state 'stale'`.
  - All policies of a batch handled → batch `done`.
  - Call variables: `name` = contact display name, `language` = preferred or `kn`, `advisor_name` = `Shiva`, `benefit_lines` = settings lines joined by newline.
  - `policy_facts` for a policy with plan `FAMILY HEALTH OPTIMA`, members `["SELF","SPOUSE","SON","DAUGHTER"]`, sum insured `500000`, bonus `100000`, add-on `''` == `"Family Health Optima: covers you, your spouse, son and daughter; sum insured ₹5,00,000 + no-claim bonus ₹1,00,000 = total cover ₹6,00,000."`; missing bonus → no bonus/total part; add-on present → `" Includes add-on cover."` appended. Built by `policyFacts(p: PolicyRow): string` in `rules.ts` (Indian digit grouping).
  - `markUnknown`: a call placed > 2 h ago with no result → `disposition 'result_unknown'`, `needs_review 1`, todo `review_result`; no re-call.
  - `purgeOldTranscripts`: transcripts of calls whose policies' `to_date` + 90 days < today are set to `''`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** Every-5-minute cron runs `dispatchTick`, `markUnknown`, then `purgeOldTranscripts` once a day (first tick after 00:00 IST). **Step 4: Run** — PASS. **Step 5: Commit.**

---

### Task 8: Webhook receiver

**Files:** Modify `cloud/src/index.ts`, `cloud/src/db.ts`; Test `cloud/test/webhook.test.ts`

**Interfaces:**
- Consumes: `checkWebhook`, `parseResult`, `applyResult`.
- Produces: `POST /sarvam/webhook` → always `200 {"ok":true}` once authenticated (so Sarvam stops retrying); 401 otherwise.

- [ ] **Step 1: Failing tests** with the Task 2 fixture: stored on the matching call (by `sarvam_attempt_id`) with disposition, language, summary, transcript, `result_at`; `Effects` applied (promise, todos, contact changes); the same payload again changes nothing (no second promise); a payload for an unknown attempt id → 200, nothing stored except a log line; a Dad-call payload (kind `dad_evening`) only records `connected`/duration; an **inbound call** payload from a customer's number (if Task 2 found Sarvam reports them) clears `next_try_at` on all that contact's pending policies and adds todo `call_back_dad` "<name> called back"; wrong key → 401; malformed JSON → 200 and a `review_result` todo.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS. **Step 5: Commit.**

---

### Task 9: Evening call to Dad and the overview API

**Files:** Create `cloud/src/dadcalls.ts`; Modify `cloud/src/api.ts`, `cloud/src/index.ts`; Test `cloud/test/dadcalls.test.ts`, `cloud/test/api.overview.test.ts`

**Interfaces:**
- Produces: `buildEveningSummary(calls: CallRow[], todos: TodoRow[], names: Record<string, string>): string | null`; `eveningCall(env, now)`; `eveningRetry(env, now)`; `GET /api/overview` → `{payments_due: [{policy_no, name, premium, promised_date, after_expiry, source, said}], call_back: [{mobile, name, detail, created_at}], todos: [...open todos], recent_calls: [...last 50 with disposition, summary, language, needs_review], month_spend_inr, last_sync_at}`; `POST /api/todos/:id/done`; `GET /api/upcoming` → policies with `next_try_at` set (name, try number, time, slot); `POST /api/policies/:policy_no/cancel-retry` clears `next_try_at` (counts as the operator stopping calls this cycle).

- [ ] **Step 1: Failing tests.**
  - No customer calls today (IST) → `buildEveningSummary` returns null and no call is placed.
  - Summary order: call-back items first (each "Name — what they want"), then counts ("I called 6 customers: 3 will pay, 1 asked for you, 2 didn't answer"), then one line per remaining customer; English text (the Dad agent speaks it in `dadLang`).
  - `eveningCall` places a `dad` call to `dadPhone` (test number in test mode) with variables `{summary, language}`; stores `kind 'dad_evening'`.
  - `eveningRetry` re-places it once if the evening call has `connected = 0` or no result; never a third time.
  - Overview: payments due sorted overdue (promised_date < today, open) → today → upcoming; promises with null date listed last; `month_spend_inr` matches Task 7's formula.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** Cron `0 13 * * *` → `eveningCall`; `0 14 * * *` → `eveningRetry`. **Step 4: Run** — PASS. **Step 5: Deploy** (`npx wrangler deploy`) and **Commit**.

---

### Task 10: Laptop voice module and backend endpoints

**Files:** Create `voice.py`, `tests/test_voice.py`; Modify `config.py`, `backend/main.py`, `tests/test_backend.py`

**Interfaces:**
- Consumes: Worker API (Tasks 4, 6, 9), `customers.connect`, workspace `settings(ws)`.
- Produces (`voice.py`):
  ```python
  class VoiceError(Exception): ...
  def policies_payload(conn, today: date, horizon_days: int = 30) -> list[dict]
  def is_renewed(row) -> bool        # renewed_by != '' or manual_status == 'renewed'
  def worker_call(s: dict, method: str, path: str, body: dict | None = None) -> dict
  def sync(s: dict, conn, today: date) -> dict
  def settings_payload(s: dict) -> dict
  ```
  `config.EDITABLE_SETTINGS` gains: `VOICE_WORKER_URL` (default `""`), `VOICE_TOKEN` (`""`), `CALL_TEST_MODE` (`True`), `CONSENT_REQUIRED` (`True`), `DAD_PHONE` (`""`), `DAD_LANG` (`"kn"`), `OPERATOR_PHONE` (`""`), `NO_SUNDAY_CALLS` (`False`), `CALL_BUDGET_INR` (`3000`), `CALL_BENEFIT_LINES` (`""`, one line per approved sentence, max 3).
  Backend endpoints (workspace-scoped, same auth as existing ones): `POST /api/voice/sync`, `GET /api/voice/candidates`, `POST /api/voice/batches`, `GET /api/voice/batch`, `POST /api/voice/batch/cancel`, `GET /api/voice/overview`, `PATCH /api/voice/contacts/{mobile}`, `POST /api/voice/todos/{id}/done`, `GET /api/voice/upcoming`, `POST /api/voice/policies/{policy_no}/cancel-retry`, `POST /api/voice/send-dad-link` (Task 11). Each returns `{"error": "..."}` with 503 when `VOICE_WORKER_URL` is empty or the Worker is unreachable; existing endpoints are unaffected.

- [ ] **Step 1: Failing tests** `tests/test_voice.py` (temp `customers.db` via `customers._upsert`, as in `test_birthdays.py`):
  - `policies_payload` includes only policies with `to_date` from 30 days ago to `horizon_days` ahead and a 10-digit mobile; keys exactly `policy_no, mobile, name, product, premium, sum_insured, cumulative_bonus, addon_premium, members, to_date, renewed`; `members` = relations from the `members` table in portal order (e.g. `["SELF","SPOUSE"]`), **no** member names or `dob`; `addon_premium` empty when `exclude_addon == '1'`; `renewed` true when `renewed_by` set or `manual_status == 'renewed'`.
  - `worker_call` sends `Authorization: Bearer <VOICE_TOKEN>` (patch `urllib.request.urlopen`), raises `VoiceError` on non-2xx and on connection errors, times out after 15 s.
  - `settings_payload` maps the config keys to Worker `Settings` names; `ownNumbers` = `[ADVISOR_PHONE, OPERATOR_PHONE]` non-empty; `noSundayCalls` from `NO_SUNDAY_CALLS`; `testNumber` from `TEST_NUMBER`.
  - `sync` calls `PUT /api/settings` then `POST /api/sync`.
  - `tests/test_backend.py`: `/api/voice/candidates` with no Worker URL → 503 `{"error": "Voice calling is not set up"}`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_voice -v` — FAIL. **Step 3: Implement**; also call `voice.sync` quietly (log, never raise) at the end of a successful Renewed-schedule fetch run and a reminder/grace scrape, when the Worker URL is set. **Step 4: Run** `python3 -m unittest discover tests` — PASS (apart from the known environment-only errors). **Step 5: Commit.**

---

### Task 11: Dad's link from the operator's WhatsApp

**Files:** Create `phase5_dad_link.py`, `tests/test_dad_link.py`; Modify `browser.py`, `backend/main.py`

**Interfaces:**
- Consumes: `phase2_whatsapp` (`_connect_with_retry`, `_wait_for_whatsapp_ready`, `_preflight_check`, `_self_check`, `_send_whatsapp_message`, `_normalise_phone`, `_valid_phone`), `browser.launch/stop/cdp_url`.
- Produces: `browser.DEFAULT_PORTS["operator_whatsapp"] = 9224`; workspace port for it = `BASE_PORT + 100 + slot` (outside the existing `2 * slot` range); profile `profiles/operator_whatsapp`. `phase5_dad_link.py` reads env `DAD_LINK_JOB` (JSON file `{"to": "...", "text": "..."}`) and sends one text message. `dad_link_text(approval_url: str, count: int) -> str` and `fyi_text(names: list[str]) -> str` in `voice.py`.

- [ ] **Step 1: Failing tests** `tests/test_dad_link.py`: `dad_link_text('https://x/a/T', 8)` == `"📞 8 calls planned today. Tap to review and approve:\nhttps://x/a/T"`; `fyi_text(['Ramesh K', 'Lakshmi P'])` == `"FYI — the assistant is now calling: Ramesh K, Lakshmi P"`; job file building redirects `to` to `TEST_NUMBER` when `SAFE_TEST_MODE` is on; the script refuses (`exit 1`) when the destination is not a valid Indian mobile.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement** the script (one message, same self-check as birthdays, 3 attempts max) and `POST /api/voice/send-dad-link` (runs the script via `run_script` with `phase = "dadlink"`; a one-time "Link operator's WhatsApp" step uses the existing remote-screen QR flow with the `operator_whatsapp` browser). **Step 4: Run** — PASS. **Step 5: Manual check:** in test mode, create a batch and confirm the message arrives on the test number from the operator's WhatsApp. **Step 6: Commit.**

---

### Task 12: Calls tab and settings in the dashboard

**Files:** Create `frontend/src/components/CallsPage.tsx`; Modify `frontend/src/App.tsx` (tab `{ id: 'calls', label: 'Calls', icon: PhoneCall }` after Monthly Register), `frontend/src/components/Settings.tsx`, `frontend/src/utils/api.ts`

**Interfaces:**
- Consumes: Task 10 endpoints only.

- [ ] **Step 1: Build the page** with these sections, top to bottom:
  1. Status strip: test-mode banner (same style as WhatsApp test mode), last sync time, month spend vs budget, Worker unreachable notice.
  2. **Plan calls:** on open calls `POST /api/voice/sync` then lists candidates (tick box, name, premium, due date, days left, language select, consent toggle, last outcome) and an "Excluded" fold with reasons; buttons **Send to Dad** and **Approve & call now (skip Dad)**.
  3. **Current batch:** state (waiting for Dad / approved / calling / done / expired / stale), approval link with **Copy link** and **Send again on WhatsApp**, per-policy result as results arrive.
  4. **Payments due:** overdue (red) → today → upcoming; "after expiry" badge; source (call / Dad).
  5. **Call back (for Dad):** items with **Done** buttons.
  6. **To-dos:** send notice, verify number, review result — each with **Done**. **Upcoming tries:** next try time per customer with a **Cancel** button.
  7. **Recent calls:** name, time, language, outcome, summary; transcript in an expandable row; "needs review" badge.
- [ ] **Step 2: Settings:** fields for every Task 10 key; `VOICE_TOKEN` as a password input; `CALL_TEST_MODE` toggle with the same warning as `SAFE_TEST_MODE`.
- [ ] **Step 3: Verify:** `cd frontend && npm run build` — Expected: build succeeds with no type errors. Run the app, open Calls with the Worker URL empty (shows "Voice calling is not set up" and nothing else breaks), then with the deployed Worker in test mode: plan → Send to Dad → approve on a phone → test call arrives → result appears → evening summary call arrives on the test number.
- [ ] **Step 4: Commit.**

---

## End-to-end acceptance (test mode, before any real customer)

1. Operator scrapes, opens Calls, sends a batch of 3 test policies to Dad (test number).
2. Link arrives on WhatsApp from the operator's account; unticking one with "Will pay on…" creates a Dad promise.
3. Two calls arrive on the test number within the calling window; one answered in Telugu after a Kannada opening, one not answered.
4. Results show in Recent calls; Payments due shows the promise; the unanswered customer gets try 2 the next day in a different slot.
5. At 18:30 IST the evening summary call arrives on the test number.
6. Calling the Sarvam number back is forwarded (or plays Dad's number).
7. A Renewed-schedule fetch that includes one of the policies marks its promise kept.
