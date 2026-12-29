# StarRenewals — AI Voice Calling & Follow-up Design

Date: 2026-12-19 · Status: awaiting operator approval · Base: `feature/windows-laptop` · Covers roadmap Phases 2–4

## 1. Intent

The advisor (N Shiva, "Dad") handles 120–150 Star Health renewals a month. Phase 1 already
scrapes the portal, downloads renewal notices and sends them on WhatsApp. What is still manual
is **calling customers, remembering what each one promised, and chasing them on that date**.

This design adds a Sarvam AI voice agent to StarRenewals so that:

- customers who haven't renewed get a polite call in their own language,
- what they say ("I'll pay Monday", "send the notice", "call me later", "wrong number") is
  captured and decides the next step automatically,
- Dad stays in control of who gets called and is kept informed **by phone call**, without
  ever opening the dashboard.

The voice agent is an extension of the existing app, not a separate product.

## 2. People and roles

| Who | Role | Uses |
|---|---|---|
| **Operator** (Dad's son) | Runs scrapes, reviews lists, approves sends and call batches. Admin. | Laptop dashboard (existing) |
| **Dad** (advisor) | Knows customers personally. Vetoes calls, follows up on escalations. | His phone only: an approval link and calls from the agent |
| **Customer** | Receives renewal call. | Ordinary phone call |

Dad does not use the dashboard and should never need to.

## 3. Goals, non-goals, anti-goals

**Goals**
1. Operator reviews a "to call" list in the dashboard, like the WhatsApp review today.
2. Dad gets a link on his phone listing planned calls; he unticks anyone he knows has paid or
   shouldn't be called, then approves. Only approved customers are called.
3. Operator can **skip Dad's approval** (Dad busy / outstation). Dad is then sent an FYI
   ("the agent is calling these people now") instead of a request.
4. The agent calls customers, switches language on request (Kannada, Telugu, Hindi, English),
   states due date and premium, and captures intent, promised payment date, WhatsApp-notice
   request, callback request, and any question it couldn't answer.
5. Every call outcome is stored permanently and drives a next action (§8).
6. After each calling batch, the agent **calls Dad** with a short spoken summary of what each
   customer said.
7. On (or the day before) a customer's promised payment date, the agent **calls Dad** to tell
   him who is due.
8. The dashboard gets a **"Payments due"** section: who promised to pay on which day, what
   they said, overdue first.
9. Customer state survives scrapes: language preference, do-not-call, wrong number, promises,
   full call history.

**Non-goals (this design)**
- Policy intelligence / knowledge base answering coverage questions (Phase 5). Until then the
  agent only states the customer's own policy facts when asked (§8.2) and hands everything else
  to Dad.
- LIC support.
- Inbound calls (customers calling the Sarvam number).
- Automatic portal scraping on a schedule — scraping stays manual on a laptop.
- Reading customer WhatsApp replies.

**Anti-goals (failure even if it "works")**
- Calling anyone Dad or the operator did not approve, or anyone marked do-not-call / wrong
  number.
- The agent inventing coverage, discounts, claim eligibility or payment links.
- Discussing policy details before identity is confirmed.
- Repeated calls that annoy customers (beyond the retry limits in §8.3).
- Customer data in git, or exposed on an unauthenticated web page.
- A real customer being called while testing.

## 4. Constraints (from the existing project and the user)

- **Base code: `feature/windows-laptop`** — the version in use. It runs on Dad's Windows laptop
  and the operator's Mac (desktop launcher, per-advisor workspaces). The voice work is built on
  its own branch (`claude/voice-agent`) started from it, in a separate folder where possible.
- **The laptops are only on while someone uses them.** Scraping and WhatsApp need the logged-in
  Chrome on a laptop and stay there.
- **The customer book already exists:** `customers.db` (SQLite) keeps policies, members,
  mobile numbers, sent lists and renewal status across scrapes, and `sync.py` merges it
  between computers through encrypted files in a shared Google Drive folder. The voice work
  **reuses it** and does not change the Drive sync.
- **Payment status comes from the customer book:** a policy is renewed when the Renewed-tab
  scrape (`phase4_schedules.py`) or a report links a new term to it (`renewed_by`), or its
  `manual_status` is `renewed`. The cloud cannot see the portal.
- **WhatsApp automation sends from Dad's own account**, so it can't notify Dad — the operator's
  WhatsApp is used for that (§8.1).
- Existing safety patterns must be mirrored: review-before-send, test mode redirecting
  everything to the test number, secrets in local settings, pre-commit hook blocking data.
- Telephony via Sarvam's voice agents and its Vobiz-provisioned virtual number.
- **Cost:** the always-on helper must be free (Google Cloud billing could not be set up with
  UPI; Cloudflare's free plan needs no card).
- Before calling real customers: consent and telecom rules (§11). The design must not block
  them (consent flag, DNC, calling hours, data minimisation).

## 5. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | Everything on a laptop; expose it via Cloudflare Tunnel for Dad's link and Sarvam webhooks | Simplest, data stays local — but link, call results and promised-date calls all fail whenever a laptop is off | Rejected: laptops are off most of the day |
| **B** | **Laptops + small always-on cloud helper.** Laptops keep scraping/WhatsApp; cloud hosts the approval page, receives Sarvam results, runs the scheduler, holds CRM state | More moving parts; a minimal customer record lives in a cloud DB behind auth (same data Sarvam already receives) | **Chosen** — follow-up dates must never slip because the laptop is closed |
| C | Move everything to the cloud | Portal and WhatsApp rely on Dad's logged-in Chrome on a laptop | Ruled out for now |

## 6. Architecture

```
 Laptop (Dad's Windows / operator's Mac, when open)     Cloudflare Worker (always on, free)     Sarvam
 ──────────────────────────────────────────────────     ───────────────────────────────────     ──────
 phase1 scrape / phase4 renewed scrape → customers.db
     │  (Drive sync between laptops — unchanged)
 FastAPI backend: voice module ──push policies/renewals──►  D1 database (contacts, calls,
   • Calls tab (review batch) ──push batch─────────────►    promises, batches, tasks)
   • Payments due / Call back list ◄──pull results──────    HTTPS API (operator token)
   • sends Dad's link from operator's WhatsApp              Approval page  ◄── Dad's phone
                                                            Cron (every 5 min): dispatch ──────────► calls → customers
                                                            Webhook receiver ◄───────────────────── results + transcript
                                                            Cron 04:00/13:00 UTC (09:30/18:30 IST) ─► calls → Dad
```

**Source of truth:** `customers.db` stays the source of truth for policies and renewal status.
The Worker's D1 database owns everything about calls: contact preferences (language,
do-not-call, consent), batches, calls, promises, tasks. Laptops push the policies a batch needs
plus renewal updates, and pull call data to show in the dashboard. Call data is **not** added to
the Drive sync (each laptop reads it from the Worker), so `sync.py` is untouched.

**Dispatching calls (builder's call):** prefer Sarvam's **campaigns** (per-contact variables,
retries, calling windows, per-call result webhooks) over placing each call individually, if
they support what §8.3 needs — this keeps the Worker small. Use instant outbound calls
for Dad's calls and for one-off callbacks. Verify against Sarvam's docs before planning.

**Stack (builder's call, after Google billing failed):** Cloudflare Workers (TypeScript) +
D1 (SQLite) + Cron Triggers (3 of the 5 free: dispatch tick, 09:30 IST, 18:30 IST — crons run
in UTC) + Worker secrets for the Sarvam key and operator token. Free plan: 100k requests/day,
10 ms CPU per request (waiting on Sarvam doesn't count), D1 5 GB / 5M rows read per day —
far above this use. D1 location hint: Asia-Pacific. Laptop side: a new Python module in the
existing FastAPI backend plus a Calls tab in the React dashboard.

## 7. Data model (Worker D1)

Policies are keyed by `policy_no`; **calls are per phone number** (builder's call): a person
holding several policies gets one call covering all of their pending policies, and
do-not-call / wrong-number belong to the phone number, not the policy.

- **contact** — `mobile` (normalised), `display_name`, `preferred_language`,
  `language_source` (manual / learned), `language_streak` (new language, count),
  `answered_morning`, `answered_lunch`, `answered_evening` (answer counts per time slot),
  `call_consent` (unknown/yes/no), `do_not_call` (bool + reason + date), `wrong_number`
  (bool).

- **policy** — `policy_no`, `mobile` (→ contact), `name`, `product_type`, `premium`,
  `sum_insured`, `expiry_date`, `status` (pending / renewed / lapsed), `last_seen_in_scrape`,
  `renewed_detected_at`, `cycle_attempts` (customer calls made for this expiry date),
  `next_try_at`, `next_try_slot`.
  Only fields needed for calling are uploaded, plus `members` (relations only), `cumulative_bonus`,
  `addon_premium` for answering when asked — no DOB, no family names, no PDFs.
- **batch** — `id`, `created_at`, `created_by` (operator), `customer_ids`, `state`
  (draft → awaiting_dad → approved → calling → done | cancelled), `dad_approval`
  (pending / approved / skipped_by_operator), `dad_excluded` (policy → optional reason), `approved_at`,
  `approval_link_token`, `expires_at`.
- **call** — `id`, `batch_id` (null for Dad calls), `kind` (customer / dad_summary /
  dad_heads_up / dad_approval_request), `policy_no`, `attempt_no`, `sarvam_attempt_id`,
  `scheduled_for`, `started_at`, `ended_at`, `connected`, `disposition`, `language`,
  `transcript`, `extracted` (see §9), `summary` (one line), `raw_payload`.
- **promise** — `policy_no`, `promised_date`, `after_expiry` (bool), `source` (call / Dad),
  `source_call_id`, `state`
  (open / kept / broken / superseded), `dad_notified_at`.
- **task** — scheduled next actions: `type` (retry_call / callback / dad_heads_up /
  send_whatsapp_notice / escalate_to_dad), `policy_no`, `due_at`, `state`, `reason`.

## 8. Behaviour

### 8.1 Batch creation and approval

1. Operator runs a scrape on a laptop (existing reminder/notice mode).
2. The laptop pushes the policies in the date range from `customers.db` to the Worker
   (upsert), plus any policies now marked renewed (§8.5).
3. Dashboard **Calls** tab shows the proposed call list: pending customers in the date
   range whose due date has not passed (grace customers only if the operator adds them by hand),
   **excluding** do-not-call, wrong-number, already-renewed, customers with an open
   promise whose date hasn't passed, and anyone at the retry limit. Each row shows name,
   premium, due date, last outcome. Operator unticks as needed and presses **Send to Dad**
   (or **Approve & call now — skip Dad's approval**).
4. **Send to Dad:** the cloud creates a batch in `awaiting_dad` and returns an approval link.
   **The laptop sends the link to Dad on WhatsApp from the operator's own WhatsApp account**
   (operator's decision), using the existing Phase 2 sending code in a separate Chrome
   profile from Dad's WhatsApp session. This works because the link is always sent right
   after a scrape, when the operator is at a laptop. If Dad hasn't approved by the next
   morning call (§8.4), the agent reminds him on that call. The link opens a mobile page:

   ```
   StarRenewals · Calls planned (8)
   [✓] Ramesh K      ₹12,500  due 25 Dec  Notice sent 2 Dec
   [ ] Manjunath S   ₹21,000  due 27 Dec  "Will pay Mon" (18 Dec)
   ...
                      [ Approve 7 calls ]
   ```
   Dad unticks and approves → batch `approved` → calls dispatched (within calling hours).
   **Untick reasons are optional** (operator's decision). A plain untick skips the customer
   for this batch only. If Dad also taps a reason, it is remembered:
   - *Paid* → customer marked "Dad says paid", left out of new batches until the next scrape
     confirms renewal (if still pending after that scrape, they reappear, flagged).
   - *Will pay on…* (date picker) → creates a promise (source = Dad), same lifecycle as §8.5.
   - *Don't call* → sets `do_not_call` (reason "Dad"); operator can clear it in the dashboard.
   The dashboard shows "Waiting for Dad" until then; the operator can still switch to
   skip-approval at any time.
5. **Skip Dad's approval:** batch goes straight to `approved` with
   `dad_approval = skipped_by_operator`; Dad receives an FYI listing who is being called, sent
   the same way (operator's WhatsApp, from a laptop).
6. Nothing is ever dialled from a batch that is not `approved`.

### 8.2 The customer call (Sarvam agent behaviour)

Per-call variables passed to Sarvam: customer name (display form), policy product, premium,
expiry date, advisor name, preferred language if known, last outcome.

Script outline (the agent is conversational, not a script reader):
1. **Opening (decided by the operator):** "Namaskara, I'm the assistant of Shiva sir, your
   insurance advisor. I'm calling on his behalf about your Star Health policy renewal. Is this
   a good time to speak?" — then "Am I speaking with <name>?"
2. **Language (operator's idea, refined):** never ask "which language?" (costs time, sounds
   robotic). Open in the contact's saved `preferred_language`, else **Kannada**. If the customer
   answers in another language (Telugu, Hindi, English) or asks for one, switch immediately.
   Kannada mixed with English words is normal speech and is **not** a switch; a switch needs a
   full sentence in the other language or an explicit request. Kannada/Telugu wording of the
   opening to be written by the advisor. Mid-call switching is verified in Phase 2.
   - The language the call ended in is saved on the **contact (phone number)**, so it carries to
     later calls and next year's renewal.
   - The saved language changes only after **2 calls in a row** in a new language (so one call
     answered by a family member doesn't overwrite it) — or at once on an explicit request.
   - Dashboard has a **language column** the operator or Dad can fill in before the first
     calls; a value set by hand is never overwritten automatically.
3. **Identity:** confirmation of the name is enough — the agent must **not** ask for date of
   birth, policy number or any other verification (operator's decision: customers won't
   remember them and it feels like a scam check). If someone else answers (builder's call):
   don't state premium or due date, ask when the policyholder can be reached (→ callback) or
   note wrong number; outcome `not_policyholder`.
4. State renewal due date and premium.
5. Handle: payment commitment (capture date), "already paid", "send notice on WhatsApp",
   "busy, call later" (capture time), questions (note verbatim, promise Dad will call back —
   do not answer coverage questions), "don't call me again".
6. Close politely; never promise discounts, links or claim outcomes.

**Policy facts — only when asked (operator's decision).** The agent has each policy's verified
facts from the renewal notice in the customer book: plan name, premium, who is covered
(relations only, e.g. "you, your wife and two children" — no family names or birth dates leave
the laptop), sum insured, cumulative (no-claim) bonus, total cover (sum insured + bonus), add-on
cover. It says them **only if the customer asks** ("what do I get if I renew?"), in one or two
sentences, plus at most one of the advisor-approved lines (Settings, e.g. "Renewing on time keeps
your bonus and continuity"). Never volunteered — it would only lengthen the call. Anything beyond
these facts (what is covered for a condition, waiting periods, room rent, exclusions, claims) →
warm hand-off to Shiva sir. A plan knowledge base from Star Health's official documents is
Phase 5.

**Keep calls short (operator's decision — cost).** Target about 1 minute; hard cut-off at
3 minutes. No small talk; one nudge at most; anything the agent can't handle is handed to Dad
with a warm line: "That's a good question — Shiva sir will call you back about it personally."

**Due date and grace period (operator's decision).** The aim is payment **before the due
date** in nearly every case, because during Star Health's 30-day grace period the policy can
still be renewed but the customer is **not covered**.
- The agent must **never mention a grace period** or any extra days.
- If the customer offers a date after the due date, the agent nudges once, politely, for an
  earlier date ("your coverage continues only if renewed by <due date>; after that you won't be
  covered for hospitalisation until it's renewed"). If they still give a later date, record it
  as a promise with `after_expiry = true` and do not argue.
- Promises after expiry are escalated: top of Dad's next call ("promised after expiry — may need
  your call") and highlighted in Payments due.
- **Grace customers are never called automatically.** The operator may add them to a batch by
  hand from a grace scrape (rare). For them the agent says the renewal is overdue and the cover
  is paused until renewed — still without naming the grace period or days left.

### 8.3 Outcome → next action

| Outcome (`disposition`) | Next action |
|---|---|
| `will_pay` + date | Create promise; task `dad_heads_up` on promised date (morning) — and the day before if the date is > 2 days away (§12 Q5) |
| `will_pay` no date | Next try in 3 days (counts toward the 3) |
| `not_policyholder` | Callback at the time given, else retry once in 2 days; listed in Dad's summary |
| `already_paid` | Mark "claims paid"; confirmed/denied by the next scrape (§8.5); no more calls this cycle unless it's still pending after the next scrape |
| `send_notice` | Add to a "WhatsApp to send" list shown on the dashboard; operator's next WhatsApp run includes them (WhatsApp is laptop-only) |
| `callback_requested` + time | Schedule call at that time (within calling hours) |
| `no_answer` / `busy` / `switched_off` / `dropped` | Automatic retry — see **Retry schedule** below |
| `question_for_advisor` | Escalate: included in Dad's summary, flagged in dashboard |
| `wrong_number` | Set `wrong_number`; never call again; flag for operator to fix mobile |
| `do_not_call` | Set `do_not_call`; never auto-call again |
| `renewed` (detected by scrape) | Cancel all open tasks and promises for that policy |

Retries and callbacks generated by the system are **pre-approved by the original batch**
(they don't need Dad again) but only within that renewal cycle and only for customers still
pending. They are **automatic from the first usable version** (operator's decision).

A **cycle** is one policy's renewal for one expiry date. Limit: at most **3 customer call
attempts per cycle** (operator agreed: more risks annoying customers and the number being
flagged as spam by networks and Truecaller). A customer at the limit is left out of new
batches. System retries also stop if the last portal check is more than 7 days old.

> **Changed on 2026-12-29** by [2026-12-29-unreached-customers-design.md](2026-12-29-unreached-customers-design.md): 3 automatic
> tries stay, the operator can choose 2 more (5 at most), evening tries start at 17:30, a policy due today or tomorrow can get one
> more try the same evening, and two calls cut in the greeting go to Dad. The table below describes the original schedule.

**Retry schedule (operator's decision).**

| Try | When | Example (due 25 Dec) |
|---|---|---|
| 1 | 10 days before due, in the customer's best time slot (morning if unknown) | 15 Dec, 10:30 |
| 2 | Next day, a different slot (evening if try 1 was morning) | 16 Dec, 18:00 |
| 3 | 3 days after try 2, the remaining slot | 19 Dec, 13:00 |

Slots: morning 10:00–12:00, lunch 12:00–16:00, evening 16:00–19:00 IST.
- **Rang, no answer:** normal schedule above.
- **Busy / cut the call:** next day, a different slot from the one just tried.
- **Switched off / unreachable:** next day, same schedule otherwise.
- **Dropped mid-conversation:** one retry the same day after 1 h (if before 18:00), counts as a try.
- **Never after the due date;** if the next try would fall after it, it moves to the day before
  the due date, or is dropped if that has passed.
- **After 3 tries without reaching them:** no more calls; the customer goes on the operator's
  WhatsApp reminder list (existing automation) and Dad's evening call-back list
  ("Couldn't reach Ramesh after 3 tries").
- **Customer calls the number back** (forwarded to Dad): if Sarvam/Vobiz reports the inbound
  call, remaining tries are cancelled and "Ramesh called back" goes on Dad's list (checked in
  Phase 2; if no event is available, Dad's call-back list carries a "mark as spoken" action).
- **Best time learning:** every answered call adds one to that slot's count on the contact
  (phone number); the first try of later cycles uses the slot with the most answers.
- **Priority:** when many calls are due at once, closest due dates go first.

Calling hours: **10:00–19:00 IST every day, including Sundays and festival days** (operator's
decision: reminders matter, and people are often home then). Settings has a "No calls on
Sundays" switch, off by default. Calls due outside the hours are deferred.

### 8.4 Calls to Dad

- **Daily summary** (builder's call, replaces a per-batch call) — at 18:30 on any day with
  customer calls, call Dad once covering every call made that day, including retries.
  "No answer, retry scheduled" counts as that day's result. Spoken in his language (setting). Content: counts, then one line per
  customer ("Ramesh will pay Monday. Srinivas asked about maternity cover — please call him.
  Lakshmi didn't answer, I'll try again Thursday."). Escalations first.
- **Morning call** — one call per day (09:30) covering promises due that day (and next-day
  ones if configured), broken promises, and any batch waiting for his approval. Groups
  customers in one call.
- **At most 2 scheduled calls to Dad per day** (morning + evening); anything else waits for
  the next one. An unapproved batch's link expires after 24 h; the batch is then cancelled
  without calling anyone, and the operator sees it on the dashboard.
- If Dad misses the call: one retry after 1 h; the content stays on the dashboard either way.
- Dad's calls also respect `SAFE_TEST_MODE` (go to `TEST_NUMBER`).

### 8.5 Payment verification

The Worker cannot see the portal. Renewal comes from the **customer book**: whenever a laptop
runs the Renewed-tab scrape (`phase4_schedules.py`) or a reminder/grace scrape, the voice
module pushes every policy now marked renewed (`renewed_by` set, or `manual_status =
renewed`) to the Worker. The Worker then marks the policy renewed, marks open promises `kept`
and cancels its tasks. This is a **positive** check (the portal lists the renewal), not an
inference from a customer disappearing. A promise whose date has passed with the policy still
not renewed becomes `broken` and appears at the top of Payments due and in Dad's next morning
call, which says "according to the last portal check on <date>" so Dad knows how fresh it is.
Running the Renewed-tab scrape on promised dates is the operator's habit to build; the
dashboard reminds when promises are due and the last Renewed scrape is older than 2 days.

### 8.6 Dashboard additions (laptop app)

- **Calls** tab: build/review a batch, send to Dad or skip approval, live batch state,
  per-call result and transcript, **Call back** list for Dad.
- **Payments due** section: grouped by promised date (overdue → today → upcoming), with
  name, premium, what they said, source call.
- **Customer history**: calls, promises and preferences shown alongside the existing
  Customers page; operator can edit language, consent, do-not-call, fix mobile.
- **Settings:** operator's WhatsApp Chrome profile (separate from Dad's), Dad's WhatsApp
  number, Worker URL + token, Sarvam agent IDs, calling hours, "No calls on Sundays", Dad's phone +
  language, budget cap, call test mode toggle (same loud warning style as WhatsApp test mode).
- Voice features belong to the advisor's workspace (Dad's); other advisors see nothing new.
- When the Worker is unreachable, all existing features keep working unchanged.

## 9. Information the agent must return per call

`language`, `name_confirmed` (bool), `disposition` (enum in §8.3), `promised_date`
(ISO date, resolved from "Monday"/"next week" relative to call date), `callback_at`,
`whatsapp_requested` (bool), `questions` (list of short strings), `summary` (one sentence
for Dad), `do_not_call_requested` (bool). Sarvam's webhook provides per-attempt
`final_agent_variables` and `interaction_transcript`; the builder must confirm exact field
names and whether structured extraction is configured in the Sarvam agent or done afterwards
from the transcript (docs.sarvam.ai could not be read while writing this).

## 10. Safety and testing

- `CALL_TEST_MODE` (default on): every customer and Dad call goes to `TEST_NUMBER`; the
  approval page and summaries show a banner. Mirrors `SAFE_TEST_MODE`.
- Hard guards in the dispatcher (not just the UI): never dial a customer with
  `do_not_call`, `wrong_number`, `status=renewed`, or not in an `approved` batch.
- Approval links: unguessable token, single batch, expire after 24 h, no customer phone
  numbers shown on the page.
- Cloud API authenticated with a token stored in `local_settings.json`; webhook requests
  verified (Sarvam supports signed webhook configs).
- Data minimisation: only §7 customer fields leave a laptop. No DOB, no PDFs.
- Idempotency: webhooks may be delivered more than once; key on `sarvam_attempt_id`.
- Tests for the rules table (§8.3), exclusion rules (§8.1.3), promise lifecycle, and the
  test-mode redirect, using recorded/synthetic webhook payloads (no real calls in tests).

## 11. Before calling real customers (not built here)

Customer consent for automated calls, the Sarvam/Vobiz number's registration and TRAI
compliance (ask Sarvam/Vobiz which number series and rules apply to an individual insurance
agent's service calls — newer rules push regulated businesses' service calls onto special
series), DPDP Act notice, and a pilot with consenting customers (roadmap Phase 6). The
design supports this via `call_consent`, DNC, calling hours and India-region storage.

Recommended, not a blocker (operator's view: this is a small reminder assistant for Dad's own
customers): Dad mentions the AI reminder assistant to his Star Health sales manager in passing.

## 12. Decisions

Made by the operator:
- Approval link reaches Dad from the operator's own WhatsApp via a laptop (§8.1).
- Operator can skip Dad's approval; Dad then gets an FYI (§8.1).
- Opening line and name-only confirmation, no DOB or other checks (§8.2).
- Policy facts (cover, members, bonus, total) only when the customer asks, 1–2 sentences (§8.2).
- Payment before the due date; never mention grace; grace calls manual only (§8.2).
- Untick reasons optional (§8.1).
- No payment link during the call and no WhatsApp warning before the call: notices and links
  stay with the existing Phase 1/2 automation.
- Dad is informed by phone calls from the agent, not the dashboard (§8.4).

Builder's calls (overrule if wrong):
- Calls per phone number, not per policy (§7).
- Retries/callbacks covered by the original approval within the renewal cycle; max 3 attempts
  per cycle (§8.3).
- Dad gets at most 2 scheduled calls a day: 09:30 morning, 18:30 evening summary (§8.4).
- Unapproved batches expire after 24 h without calling anyone (§8.4).
- Default first language Kannada when unknown (setting).
- Sarvam campaigns for dispatch if they fit (§6); Cloudflare Workers + D1 (Google billing failed) (§6).
- Built on `feature/windows-laptop` on its own branch; reuses `customers.db`, Drive sync untouched (§4, §6).
- Phase 3 ships a smaller first version **with automatic retries** (operator's decision); the morning call comes in Phase 4 (§14).
- Calls every day incl. Sundays and festivals; retry schedule, best-time learning, busy vs no-answer handling, call-back cancels retries, closest due first (§8.3) — operator's decisions.
- All edge-case handling in §15, including: "likely renewed" only from complete scrapes;
  first call 10 days before due; consent gate on by default; monthly budget cap ₹3,000 and
  3-minute call limit (target ~1 minute); every transcript reviewed for the first 2 weeks; callbacks to the
  Sarvam number are forwarded to Dad (or hear his number); advisor's/operator's own numbers never called;
  Dad's spoken instructions become operator to-dos; low-confidence outcomes need review.

## 15. Edge cases (full sweep, 2026-12-19)

Everything below is a builder's call unless marked *operator*. Each is overrulable.

### 15.1 On the customer call

| # | Case | Handling |
|---|---|---|
| C1 | "I already paid" but the portal still shows pending (payment lag) | `already_paid`: no more agent calls; if still on the list in a scrape ≥ 3 days later, it goes to **Dad** ("Ramesh says paid, portal still pending") — the agent never tells a customer they haven't paid |
| C2 | Paid this morning, after approval | Opening line plus "if you've already renewed, thank you — please ignore this call"; outcome `already_paid` |
| C3 | Not renewing / moving to another insurer / unhappy | `not_renewing`: stop agent calls; goes to Dad's **evening overview call** and the dashboard **Call back** list (operator's decision) |
| C6 | Questions about premium increase, coverage, members, sum insured, plan change, tax receipt (80D), instalments — or anything sensitive | Never answered by the agent. Warm hand-off line (§8.2), noted in one line → `question_for_advisor` → evening overview + Call back list |
| C7 | "Let me talk to Shiva sir" / wants a human | Same warm hand-off → Call back list. No live transfer during the call (Dad would be interrupted all day) |
| C8 | "How do I pay?" / "send the notice" | `send_notice`: added to the operator's WhatsApp list (existing Phase 1/2 automation). The agent gives no links or account details |
| C9 | Angry, abusive, complains about robot calls | Apologise, end politely, set `do_not_call` (reason "complaint"), tell Dad |
| C10 | "Are you a robot?" | Always the truth: "Yes, I'm Shiva sir's AI assistant" |
| C11 | Vague date: "after salary", "end of month", "after Sankranti" | Ask for a day; **always read the date back** ("So 15 January, correct?"). If still vague → promise without date → retry rules |
| C12 | Wants a call back outside calling hours | Offer only times within hours; nearest allowed slot |
| C13 | "Call my other number" / "WhatsApp my son" | Saved as a **suggestion for the operator to verify**; the system never calls or messages a number that didn't come from the portal |
| C14 | Someone else answers (wife, son) | Ask when Ramesh is available → callback; no premium or due date shared (see §8.2). Dad can mark a contact "OK to discuss with family" |
| C15 | Language Sarvam can't handle, hearing difficulty, call keeps failing to understand | End politely, escalate to Dad; mark `needs_human` |
| C16 | Call drops mid-way | Counts as a try; one retry the same day after 1 h (Retry schedule, §8.3) |
| C17 | Someone asks about another customer or tries to get data | Agent only knows this contact's policies; never reads out full policy numbers, phone numbers or other customers |
| C18 | Gender unknown from name | Use the name with a neutral honorific for the language (avare / garu / ji), never guess "sir/madam" |
| C19 | Several policies, some already renewed | Only pending policies are mentioned, each with its own due date and premium |
| C20 | "Is this call recorded?" | Truthful answer (calls are transcribed). Wording checked as part of §11 |

New dispositions: `not_renewing`, `wants_human`, `complaint`,
`needs_human`, `dropped`, `result_unknown`.

**Low confidence:** if the agent isn't sure of the outcome or date, it is stored as
**"needs review"** and shown to the operator instead of triggering any automatic action.

### 15.2 Customer callbacks to the Sarvam number

Customers who miss a call will ring the number back. **Forward those calls straight to Dad's
phone** (cheapest, most personal, simplest). Whether the Sarvam/Vobiz number supports
forwarding is checked in Phase 2; if it doesn't, the number plays a short message (Kannada +
English) with Shiva sir's number. The callback is logged against the contact either way. The
agent does not answer inbound calls.

### 15.3 Data and scraping

| # | Case | Handling |
|---|---|---|
| D1 | Partial / stopped scrape | Rare (operator: ~99% of scrapes complete). One cheap check only: a scrape that didn't finish never marks anyone renewed |
| D2 | Policy's mobile is the **advisor's or operator's own number**, or a duplicate across unrelated names | Excluded from calls automatically and flagged |
| D3 | No mobile, invalid, landline, non-Indian number | Excluded, flagged (same rules as `_cannot_send`) |
| D4 | Premium changed since a call (new PDF) | Cloud updates; if a customer was told a different amount, flag to Dad |
| D5 | New policy number next year | Preferences live on the **contact** (phone number), so language, do-not-call and history carry over |
| D6 | Mobile number changed on the portal | New contact; old contact's do-not-call stays on the old number; history linked through the policy |
| D7 | Same scrape run twice | Upserts are idempotent; no duplicate customers |
| D8 | Data older than 3 days when a batch is created | Dashboard warns; dispatcher refuses an approved batch whose data is older than 3 days at call time |
| D9 | No scrape for 5+ days while promises are open | Dashboard banner, and Dad's morning call says "last portal check was 6 days ago" |
| D10 | Customer hasn't received the WhatsApp notice yet | Shown in the call list ("no notice sent"); operator decides. Normal order stays notice → reminder → call |

### 15.4 Dad's approval

| # | Case | Handling |
|---|---|---|
| A1 | Operator's WhatsApp is logged out / sending fails | Dashboard shows the failure and a **Copy link** button to send it by hand |
| A2 | Link forwarded or opened by someone else | Unguessable token, 24 h expiry, no phone numbers shown, read-only after approval |
| A3 | Dad opens the link after it expired or after the operator skipped approval | Page says so ("already approved by <operator>" / "expired") — first decision wins |
| A4 | A new batch is created while one is waiting | Only one waiting batch at a time; the new one replaces it and the old link stops working |
| A5 | Dad approves late at night | Calls wait for the next calling window |
| A6 | Dad unticks everyone | Batch closes; nobody is called |

### 15.5 Calls to Dad

| # | Case | Handling |
|---|---|---|
| B1 | Busy, declines, doesn't answer | One retry after 1 h; otherwise the content waits for the next call and stays on the dashboard |
| B2 | Long day (many customers) | Call-backs first (not renewing, questions, wants Shiva sir), then counts, then "shall I go through the rest?" — keep under ~2 minutes |
| B3 | Dad gives instructions on the call ("don't call Lakshmi") | Recorded as **to-dos for the operator**, not acted on automatically (avoids mishearing) |
| B4 | Nothing to report | No call |
| B5 | Sundays and festival days | Customer calls go out as normal (operator's decision); optional "No calls on Sundays" switch |
| B6 | Escalations during the day | Included in the evening call and the dashboard; **not** a separate call |

### 15.6 Failures and money

| # | Case | Handling |
|---|---|---|
| F1 | Sarvam down / API error | Batch stays approved; dispatch retried; operator sees the error |
| F2 | Call result never arrives | After 2 h, outcome `result_unknown`: **no automatic re-call** (avoids double calls); operator decides |
| F3 | Same result delivered twice | Ignored by `sarvam_attempt_id` |
| F4 | Cloud unreachable from a laptop | Sync queued and retried; Phase 1/2 work as today |
| F5 | Sarvam balance low | Checked before each dispatch; operator warned; calls to Dad keep priority |
| F6 | Runaway cost | **Monthly budget cap** (setting, default ₹3,000): dispatch stops at the cap. **Max call length** 3 minutes |
| F7 | Agent states a wrong amount or date | Agent reads only the provided values; during the pilot the operator reviews **every transcript** for the first 2 weeks |
| F8 | Times and dates | Everything in IST |

### 15.7 Consent and privacy

- **Consent gate:** Settings → "Only call customers marked as consented", **on by default**.
  Dad or the operator marks consent per contact (e.g. after Dad mentions the assistant to them).
  Turned off only after the §11 check.
- Indian mobile numbers only; calling hours 10:00–19:00 every day.
- Transcripts kept for the renewal cycle + 90 days, then deleted; no audio stored by us.
- Do-not-call is permanent until the operator clears it by hand.

### 15.8 Timing

The first customer call goes out **10 days before the due date** (not 7), so the 3 attempts
and any "will pay" follow-up still land before expiry.

## 13. Left to the builder

Exact cloud stack within §6's requirements; sync protocol details (push on scrape end, pull on
dashboard load); page styling; Sarvam agent prompt wording; how relative dates are resolved;
log formats; retry backoff details within §8.3 limits.

## 14. Phasing (smallest useful version first)

1. **Phase 2 — proof of concept:** Sarvam agent with the §8.2 opening; test calls to
   `TEST_NUMBER` in Kannada and Telugu; webhook payload captured as a test fixture.
2. **Phase 3 — first usable version:** cloud helper + CRM store + sync from scrapes; Calls
   tab; approval link to Dad via operator's WhatsApp (with optional untick reasons) and skip
   option; customer calls; outcomes stored; **Payments due** section; **evening summary call**
   to Dad. **Automatic retries and callbacks** (§8.3 Retry schedule).
3. **Phase 4 — automation:** morning call to Dad
   (promises due, broken promises, pending approval), promise lifecycle, customer history
   editing, call caps.
