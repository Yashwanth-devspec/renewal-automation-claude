# Voice agent build — decisions and deferred items

Kept from the build ledger. Each ruling: what was decided — why — what it costs if wrong.
Note: the Task 9 evening-summary ruling was replaced by the final-review fix I2 (summary covers everything since the previous summary).

## Rulings

- Ruling: Task 1 Step 7 (deploy) and Task 2 Steps 1–3 (Sarvam console, real test calls) need the operator's Cloudflare and Sarvam accounts — code is built and tested here; deploy + PoC calls are operator steps listed in the final message — cost if wrong: none to code; parseResult may need field-name changes after the PoC.
- Ruling: Task 2 fixture is provisional, built from Sarvam's published webhook field names (attempt_id, final_agent_variables, interaction_transcript); the PoC replaces it — cost: adapter edits after real payload.
- Task 1: Ruling: compatibility_date set to 2026-08-15 (not 2026-12-01) — the local test runtime supports up to 2026-08-22 — cost: none, can be raised later.
- Task 4: Ruling: mobiles are stored as 10 digits (normMobile); invalid ones keep their bare digits so callable() reports invalid_mobile — one key per phone across contacts/policies — cost if wrong: a contact keyed differently from the laptop's raw value
- Task 4: Ruling: ctx.lastSyncAt is the policy's own synced_at; a "paid" claim is believed until a sync ≥3 days after the claim still shows it unpaid (brief's two clauses merged into one rule) — cost if wrong: a claimed-paid customer is re-called a day earlier or later than Dad expects
- Task 4: Ruling: GET /api/candidates takes an optional ?today=YYYY-MM-DD (read-only, operator-only) for tests and hides past_due from `excluded`; loadCandidates() looks back 15 days for Task 6's manual past-due adds — cost if wrong: none beyond a hidden list row
- Task 4: Ruling: sync also accepts cumulative_bonus, addon_premium and members (relations upper-cased, anything else dropped) since Global Constraints allow them and the agent needs them; added GET /api/settings — cost if wrong: none
- Task 5: Ruling: nextTry/applyResult take call.tried (earlier slots this cycle, oldest first) — the brief's signature cannot know which slots were tried; Task 7/8 must pass it from the calls table — cost if wrong: a retry repeats a slot
- Task 5: Ruling: a retry may land ON the due date; only one landing after it moves to the day before (brief wording); a clamped time not after the current call → give up — cost if wrong: one extra call on the due day
- Task 5: Ruling: confident:false → review_result todo only: no contact, language, promise, DNC or retry change — cost if wrong: an unsure call waits for the operator instead of retrying itself
- Task 5: Ruling: give-up todo reads "Couldn't reach <name> after N try/tries" with the real N (3 in the normal case); a callback that cannot be honoured (after due date / no tries) → call_back_dad; one call_back_dad per call, policy_no null when the call covered several policies — cost if wrong: wording only
- Task 6: Ruling: the page posts shown=<p> per row + call=<p> when ticked (excluded = shown − call) because unticked checkboxes are not submitted; explicit excluded=<p> from the brief is also accepted — cost if wrong: none, both paths tested
- Task 6: Ruling: added POST /api/batches/:id/skip-dad (spec §8.1 "operator can still switch to skip-approval at any time"; Review Focus 4 needs it) and approval_url/fyi_text on GET /api/batches/current (spec A1 Copy link) — cost if wrong: two extra endpoints
- Task 6: Ruling: link expiry is evaluated on read (state stays awaiting_dad until replaced); the decision UPDATE is conditional on state+expiry so first decision wins atomically; "stale" = newest policies.synced_at older than 3 days — cost if wrong: an expired batch lingers as awaiting_dad in the dashboard until the next batch
- Task 6: Ruling: an empty/nobody-callable batch is refused with 400 {error:'nobody to call', rejected}; "Will pay on" without a valid date is a plain untick — cost if wrong: none
- Task 6: Ruling: loadPolicyFacts/policiesByNo/latestSyncAt/titleCase/blankContact moved to db.ts and shared by candidates, batches and (Task 7) dispatch — cost if wrong: none
- Task 7: Ruling: dispatchTick takes an injectable placer (default placeCall) instead of module mocking — cost if wrong: none
- Task 7: Ruling: allowPastDue at dispatch only for first tries of policies already past due when the batch was created (operator added by hand); retries never after due — cost if wrong: none (matches Global Constraints)
- Task 7: Ruling: the 3-day staleness check applies to batches not yet started (state approved); started batches follow the 7-day per-policy retry rule — cost if wrong: a started batch keeps retrying on 3–7-day-old data
- Task 7: Ruling: a batch is done when no policy has callable work left AND no call of it awaits a result; policies excluded for any reason count as finished — cost if wrong: a batch closes while a transient exclusion (open promise) could later lift; a new batch is then needed
- Task 7: Ruling: spend = per-call minutes rounded up × costPerMinuteInr over all calls placed this IST month (Dad calls included); budget todo deduped by month text — cost if wrong: budget trips slightly early
- Task 7: Ruling: purge also clears any customer transcript older than 120 days (backstop for policies whose to_date moved to the next cycle); Dad-call transcripts purge 90 days after the call; daily purge tracked by settings key _purged_on — cost if wrong: none
- Task 7: Ruling: call variables are name, language, advisor_name, policies, policy_facts, due_date, last_outcome, benefit_lines, family_ok, try_no (the Sarvam agent prompt must use these names) — cost if wrong: renaming in sarvam-poc.md
- Task 8: Ruling: questions asked on any connected call (not only question_for_advisor) become a call_back_dad todo — spec "every escalation goes to Dad"; the fixture itself is a will_pay call with a question — test RED→GREEN in rules.apply — cost if wrong: an extra todo
- Task 8: Ruling: webhook handler lives in src/webhook.ts (brief said index.ts/db.ts) — cost if wrong: none
- Task 8: Ruling: idempotency by conditional UPDATE … WHERE result_at IS NULL; a call already marked result_unknown (result_at still null) still accepts a late result and closes its review todo — cost if wrong: none
- Task 8: Ruling: inbound detection is PROVISIONAL: direction|call_direction|call_type == 'inbound', number from phone_number|from_number|from; unknown numbers are only logged; the "called back" todo is deduped while open — cost if wrong: inbound callbacks are not noticed until the PoC shape is wired
- Task 8: Ruling: Dad-call results record result_at, connected and duration only; customer "tried" slots come from this cycle's earlier calls (placed within 30 days before the earliest due date) — cost if wrong: a retry slot repeats
- Task 9: Ruling: Step 5 "Deploy" not run here (no Cloudflare login in this session) — listed as an operator step, as ruled in Task 1 — cost if wrong: none
- Task 9: Ruling: the evening summary covers today's customer calls (latest per phone) and today's open call_back_dad todos; older call-backs stay on the dashboard; a summary line is the call's own summary, else its category — cost if wrong: an old call-back is not re-read to Dad
- Task 9: Ruling: Dad calls are not blocked by the monthly budget (≤2/day); a failed Dad call placement makes a review_result todo — cost if wrong: a few rupees over budget
- Task 9: Ruling: cancel-retry sets cycle_attempts to 3 so the policy is out for the rest of the cycle (brief: "counts as the operator stopping calls this cycle"); overview also returns budget_inr, test_mode, mobile/to_date/overdue per payment and todo ids — cost if wrong: none
- Task 10: Ruling: task-done runs `python3 -m unittest tests.test_voice tests.test_backend` because the full discover run has 3 known environment-only errors (test_laptop Windows-only, 2× test_schedules Playwright browser mismatch); full run 177 tests, only those 3 errors (log py10.log) — cost if wrong: none
- Task 10: Ruling: VoiceError carries the Worker's status and JSON so a 409 stale_data / 400 "nobody to call" reaches the UI unchanged; unreachable/unset → 503 — cost if wrong: none
- Task 10: Ruling: dadPhone defaults to ADVISOR_PHONE when DAD_PHONE is blank; added SARVAM_CUSTOMER_AGENT / SARVAM_DAD_AGENT config keys (sent only when set) so the operator never needs curl; added /api/voice/batch/skip-dad; quiet sync also after "book" scrapes — cost if wrong: none
- Task 10: Ruling: premium sent is customers.effective_premium (base premium when the add-on is excluded) — what the customer actually pays — cost if wrong: the agent quotes the total instead
- Task 11: Ruling: Step 5 manual check (message arrives on the test number from the operator's WhatsApp) needs the operator's phone — listed as an operator step — cost if wrong: a selector problem shows only on first real use
- Task 11: Ruling: operator_whatsapp joins SCREEN_URLS so the existing remote-screen QR flow links it (Calls tab button opens /api/screen/operator_whatsapp); a run with phase "dadlink" drives it; screen state JS chosen by name.endswith("whatsapp") — cost if wrong: the browser also appears in connections_view
- Task 11: Ruling: one message, up to 3 attempts, stops on Sent or Unconfirmed (never risk two links); the script re-applies SAFE_TEST_MODE itself and refuses blank text — cost if wrong: none
- Task 11: Ruling: send-dad-link picks the text from the current batch: awaiting_dad → link with policy count; skipped_by_operator and approved/calling → FYI with unique names; else 409 — cost if wrong: count is policies, not phones
- Task 12: Ruling: GET /api/calls/:id added (Worker + backend relay) — the brief's Recent calls needs transcripts, which overview deliberately leaves out — cost if wrong: one extra endpoint.
- Task 12: Ruling: left-out items carry mobile and a title-cased name — the "Agreed to calls"/"Number is fixed" actions need the mobile; names matched the rest of the page — cost if wrong: the mobile reaches the operator's own dashboard only.
- Task 12: Ruling: Step 3's run against a deployed Worker with real test calls is an operator step — no Cloudflare/Sarvam account here; verified locally against wrangler dev with seeded fake data (all sections, Dad's page, Worker-down view) — cost if wrong: a deploy-only bug surfaces in the operator's first test call.
- Acceptance: steps 1,2,3,4,5,7 automated in cloud/test/e2e.test.ts with Sarvam faked (152/152); Ruling: real-phone parts of steps 2,3,5,6 (WhatsApp delivery, live calls, inbound forwarding) are operator steps — need Sarvam number/Cloudflare deploy — cost if wrong: provisional Sarvam payload shapes may need adjusting after the PoC.
- Post-12: Ruling: UI polish pass on Calls/Settings at the user's request (layout only, no behaviour change except times pinned to IST) — cost if wrong: cosmetic.
- Final: Ruling: C1 per-policy checked_at = customers.policies.updated_at (also bumped by manual edits: mobile fix, manual status, schedule sent) — a scrape touches every policy it sees and Drive-synced books carry it to the other laptop; manual edits are rare and deliberate — cost if wrong: an operator edit can make one policy look freshly checked.
- Final: Ruling: checked_at added to the sync payload — a timestamp, not customer data; whitelist test updated — cost if wrong: none for privacy.
- Final: Ruling: I6 "same person" = one name's words all contained in the other's — family members with their own policy on one number are left out too (spec: excluded and flagged) — cost if wrong: such customers need a separate number in the book before they can be called.

## Final review

- Final review: fresh reviewer (general-purpose, opus) — With fixes: 1 Critical, 6 Important, 16 Minor. Re-graded: all C/I stand.

## Deferred minors

- expired awaiting_dad batch still offers Copy link / Send again (send-dad-link can send a dead link)
- /api/test-call still routed (forces test mode, token-guarded) — remove after the PoC
- malformed percent-encoding in a path (e.g. /a/%E0) gives an unhandled 500
- webhook result write and its effects are separate writes — a failure between them loses the effects
- placeCall succeeds but D1 write fails → possible second call next tick
- no test for a weekday promise near month/year end; no hostile-name (<script>) test on Dad's page
- resolveSpokenDate accepts impossible ISO dates (2026-02-30)
- a missing `confident` output sends every connected call to review — confirm the name in the PoC
- Upcoming tries lists retries of cancelled/done batches
- Calls tab and Voice settings show in every advisor's workspace (spec §8.6)
- customers who said "already paid" return ticked after 3 days (plan reading vs spec C1)
- Dad's "Paid" mark is per contact, so it holds every policy on that phone
- after createBatch the send-link banner overwrites the "N left out" message; Dad's link says "planned today" even when calls span days
- with two laptops, settings are last-writer-wins on the voice service
