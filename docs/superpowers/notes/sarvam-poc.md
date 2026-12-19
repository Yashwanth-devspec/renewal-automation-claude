# Sarvam proof of concept (Phase 2) — checklist and findings

Status: **first real test call worked (19 Dec 2026)** with the documented request format.
Learned: every variable sent must be declared on the agent, else 422 "Agent variables … not found"
(`language` too: the Dad agent refused it until it was declared). Webhook payload still to confirm from a call log. Agent prompts: `docs/sarvam-agent-prompt.md`.

## 0. Sarvam's documented format (voice-agents/api/instant-outbound)

- `POST https://apps.sarvam.ai/api/outbounds/v1/orgs/{org_id}/workspaces/{workspace_id}/outbounds`,
  header `X-API-Key` (a Voice Agents key).
- Body: `app_config {app_id, app_version, connection_config {connection_id, agent_phone_number},
  agent_variables, app_overrides {initial_language_name}}`, `user_config {user_phone_number}`,
  `webhook_config {url}`. Response `{attempt_id}`.
- The Worker sends `initial_language_name` (Kannada/Telugu/Hindi/English) from the `language`
  variable, so the agent starts in the customer's language.
- Webhook after every attempt: `attempt_id`, `status` (`connected` / `no_answer` / `busy` /
  `failed`), `duration` (seconds, null if not connected), `final_agent_variables`,
  `interaction_transcript` [{role, en_text}], `failure_reason` (e.g. "…registered under TRAI NDNC").
  A failed attempt is treated like a switched-off phone (retried) and its reason is kept as the summary.

## 1. Set up in Sarvam's console

- Rent the number (Vobiz). Note the caller ID customers will see.
- **Customer agent**
  - Opening: "Namaskara, I'm the assistant of Shiva sir, your insurance advisor. I'm calling on
    his behalf about your Star Health policy renewal. Is this a good time to speak?" then
    "Am I speaking with {name}?" (Dad writes the Kannada/Telugu wording.)
  - Input variables the Worker fills on every call (use these exact names in the prompt):
    `name`, `language` (kn/te/hi/en), `advisor_name`, `today` ("Mon, 21 Dec 2026"),
    `policies` (one line per policy: holder — product, policy no., renewal date, premium),
    `policy_facts` (one line per policy: holder — product: renewal date (in N days / today / N days ago),
    premium. Covers …), `total_premium` ("₹20,500", blank if any premium is unknown), `benefit_lines`,
    plus `due_date`, `last_outcome`, `family_ok` (yes/no), `try_no` for the prompt to use if wanted.
  - A number with policies under different names is only called after the operator marks it
    "Same family" in the Calls tab; then `policies` lists every policyholder on it.
  - Languages kn/te/hi/en; start in `language`; switch when the customer speaks a full sentence
    in another language or asks. Kannada with English words is not a switch.
  - Rules: max 3 minutes, aim for 1; never mention a grace period; one nudge if the promised
    date is after the due date; read promised dates back; say `policy_facts` only if asked
    (max two sentences, optionally one `benefit_lines` sentence); never give links, discounts or
    claim promises; say it is an AI assistant if asked; tell nothing to anyone but `{name}`;
    hand-off line: "That's a good question — Shiva sir will call you back about it personally."
  - Outputs: `disposition` (one of: will_pay, already_paid, send_notice, callback_requested,
    question_for_advisor, wants_human, not_renewing, complaint, needs_human, wrong_number,
    do_not_call, not_policyholder), `promised_date_text` (English or YYYY-MM-DD),
    `promised_dates` (only when different policies get different days: JSON like
    {"<policy no.>": "Monday", "<policy no.>": "2026-12-28"}),
    or `policy_outcomes` (the agent's list: [{"policy_number", "disposition", "promised_date"}] — the
    Worker reads each policy's promised_date from it),
    `callback_at` (ISO time), `whatsapp_requested`, `questions` (JSON list), `summary`
    (one sentence for Dad), `dnc_requested`, `name_confirmed`, `language` (kn/te/hi/en),
    `explicit_language_request`, `confident`.
- **Dad agent**: speaks `summary` in `language`; max 3 minutes.
- Note the org id and workspace id → `wrangler.toml` vars; both agent ids and versions, the
  connection id and the rented number → dashboard Settings. Put the API key in the Worker: `npx wrangler secret put SARVAM_API_KEY`.

## 2. Test calls (all to the test number)

Use the dashboard's test call, or:

```bash
curl -X POST "$WORKER/api/test-call" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"agent":"customer","variables":{"name":"Test","policies":"Family Health Optima, ₹12,500, due 25 Dec","language":"kn","advisor_name":"Shiva"}}'
```

1. Kannada, "I'll pay Monday".
2. Reply in Telugu after the Kannada opening (language switch).
3. "Send the notice on WhatsApp".
4. Don't answer.
5. Ask "what benefits do I get?" (policy facts only when asked).
6. Call the Sarvam number back from a phone (forwarding to Dad?).

## 3. Findings to record here

- Create-call endpoint, auth header and body that worked:
- Webhook payload shape (paste one anonymised connected and one no-answer payload into
  `cloud/test/fixtures/`); is it signed? (if yes, switch `checkWebhook` to the signature):
- Do campaigns support per-contact variables, retries and calling windows?
- Language switch quality (kn → te):
- Caller ID seen by the customer:
- Inbound: can calls to the number be forwarded to Dad? Does Sarvam report inbound calls
  (to cancel retries)?
- Real cost per minute (update the `costPerMinuteInr` setting if not ₹4):
