# Automation recovery and diagnostics

- Schedule PDF downloads are tried at most twice; Stop and expired login cancel
  further attempts. New files must have a PDF header and end marker before
  replacing a saved file.
- Incomplete fetches no longer appear successful. Saved results remain available.
  Retry fetch repeats the original date range without forcing replacement of
  completed PDFs. For individual certificate lookups, use the existing row action.
- Failed or incomplete operations have a local report per operation, available
  after restart. Copy diagnostics includes fixed error categories, versions,
  a date range, counts, and source locations, not arbitrary logs, credentials,
  customer records or screenshots. Raw logs and screenshots remain local and
  may contain personal information.
- A successful run of that operation or Dismiss clears its report. Dismiss
  doesn't change customer records, message status or calling eligibility.
- No automatic message resend or redial is introduced. Review sending results
  before trying any uncertain send again. Test results are labelled.
- The desktop release workflow runs recovery and navigation regression tests
  using mocks, with no real customer contact. Portal UI changes can still
  require maintenance.

## Renewed Schedules

The fetch opens the portal home page first. If login is needed, enter your
user ID, OTP and security answer in the portal screen; the run waits up to ten
minutes for authenticated navigation. It then clicks Existing Customers (if
collapsed), Renewals and Renewed. The right-side **Renewed In** chip
opens a Filters drawer. Choose a date radio (Today, Last 3/7/15/30 days,
or Custom Date) and click Apply in the drawer. The scraper verifies
the portal-generated `appliedFilter` URL and checks that the drawer
has closed. Merely highlighting a date radio is not proof that the range
was applied.
No protected Renewals URL is used to initiate the session. If automatic date
selection fails twice, select the requested period on the portal screen and
Apply. The fetch waits up to two minutes for a verified selection, then either
continues or reports failure without claiming the list was complete. Blank
unrecognized lists are not treated as successful empty lists.

The release workflow exercises this sequence in Playwright against a synthetic
portal with staged login, a sidebar plus duplicate Home shortcut, and desktop/compact
Filters drawers; no customer records
or real portal credentials are used.

### Voice: a previously approved contact was never dialled

Cycle attempts are the total across the current renewal, not the number of calls
in the new batch. A freshly approved batch queues a new attempt up to the cycle
limit. A journal entry in that batch blocks a second submission unless a retry was
explicitly scheduled. A real attempt today blocks a fresh batch call to the same
phone. Consent, portal freshness, advisor and budget holds still apply.

For a call with missing/unclear result, first verify its terminal status in Sarvam
Monitor. Missing history or a delayed webhook alone is not proof of non-dial.
If Sarvam confirms no dial occurred, remove the contact from any open batch,
and choose **Never dialled** for that call. This records
the verification, releases the unresolved-placement hold and restores only
attributable attempt counts. Legacy ambiguous counts and counts affected by newer
calls stay unchanged rather than resetting the cycle limit. Plan and approve the
contact in a new batch separately; verification does not place a call.
A contradictory late webhook creates an advisor-review task and stops further
automated calls until reviewed. Definite provider refusals continue to be handled
automatically. Never use this action for busy, no-answer or connected calls.

If Sarvam shows the customer was rung but the result is lost, choose **It was
dialled** instead. The attempt stays used and the hold ends. A result that still
arrives later is applied normally, including opt-outs. Both choices are under
**Follow-ups → Calls to verify**, which lists every unresolved call for the current
renewal, however old. A lost result from more than 30 days before the due date belongs
to an earlier renewal and does not hold the contact.

### Voice: customers who were not connected

They stay in **Plan calls → Not connected** until they are reached or renew. The remark says only what the network or Sarvam
reported; "network gave no reason" means exactly that. Nobody there is ticked automatically.

- Tries 1 to 3 are automatic. Tries 4 and 5 happen only when you tick the customer or press Call now. There is no sixth.
- A second call on the same day is possible only after a missed call, for a policy due today or tomorrow, from 5:30 pm and at
  least 3 hours later.
- After two calls that end in the greeting, the AI stops and Dad gets a note to call.
- **Cancel contact** under Upcoming tries stops every further call for that renewal, extra tries included.

Every 5 minutes, only when something is missing, the Worker reads Sarvam's attempts log to learn who ended a cut call, why a call
failed, or what happened to a call without a result. It never places a call. If Sarvam refuses the key, it waits 6 hours and
the remarks stay neutral. A call the log shows as picked up still needs you: read it in Sarvam and settle it in Follow-ups.

### Releasing the Worker and the app together

A release that adds a file in `cloud/migrations/` needs the database step first, in this order: export a backup
(`npx wrangler d1 export <database> --remote --output <file outside the repo>`; it contains customer data, so never commit it),
apply (`npx wrangler d1 migrations apply <database> --remote`), deploy the Worker, then request the desktop release.

The release workflow type-checks and tests the Worker, but does not deploy it. Deploy
the Worker first (`npx wrangler deploy` in `cloud/`), then request the desktop release.
When the dashboard needs something new from the Worker, raise `WORKER_VERSION` in
`cloud/src/api.ts` and `REQUIRED_WORKER_VERSION` in `CallsPage.tsx` together. A test keeps
them equal, and the Calls page warns when the live Worker is older than the app.

### Call now and reminder delivery

Apply this cumulative patch once to the v197-5b368dd source. Before deploying the Worker, check active batches. Eligible contacts in a previously approved open batch can start on the next scheduler tick. Do not deploy into an active live queue unless those calls are still intended. Deploy the Worker before updating the desktop. No new D1 migration is required.

In the Sarvam customer agent, add a Boolean **output** named `reminder_delivered` with default false. Use this extraction instruction:

> Return true only after the intended recipient has confirmed identity and acknowledged the renewal reminder after hearing the product and exact due date for every policy included. A relevant response about those details counts. Return false for a greeting alone, silence, a wrong number, an interruption before delivery, partial delivery or uncertainty. Keep name_confirmed independent. Never infer payment from acknowledgment.

Publish that agent version, save the matching customer version in Voice settings, and rehearse on your own number with fictional data. Check the agent outputs for a greeting hang-up, a full acknowledgment, and a two-policy conversation where only one is discussed. Test calls never contribute to live delivery counts. This field tracks conversation evidence, not payment or proof of renewal. Historical records without it remain unconfirmed.

Plan calls → Call now requires operator confirmation and skips Dad's approval link for this one contact. It uses an internal single-contact batch for history and normal retries. In an approved queue, Call now can bring forward a pending call or a busy/no-answer retry on a later eligible day. A manual call cannot bypass an opt-out, missing consent, today's prior attempt, unresolved submission, calling hours, budget or attempt limit. If a request times out, check Call history and Sarvam before trying again. A stranded approved manual batch is ignored by the scheduler. Review it and remove it before re-planning.

Not reached lists candidates and selected review or queue holds without confirmed delivery. Customers who answered about their renewal, but without `reminder_delivered`, are listed separately as **Spoke to the agent**. Review past conversations before following up. A delivery badge does not override eligibility rules.
