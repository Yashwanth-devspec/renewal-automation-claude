# Unreached customers: always visible, with the real reason

Status: waiting for approval. Changes the 3-try rule in `2026-12-19-voice-agent-design.md` §8.3.
All names below are made up. This repository is public: never put customer data here.

## Why

Most reminder calls do not become a conversation. Of 42 customer calls (23–29 Dec, 25 customers):

| Result | Calls |
|---|---|
| Not picked up | 11 |
| Busy | 10 |
| Could not connect ("failed") | 3 |
| Picked up, ended during the greeting (13 s or less) | 9 |
| Real conversation | 9 |

Two of seven third tries ended in "will pay", so trying again is worthwhile. But today an unreached customer
drops out of the list the operator works from, and the reason shown is often wrong.

## What is wrong today

1. **Customers disappear.** After 3 missed tries the "Couldn't reach" note for Dad counts as a pending advisor
   follow-up, so the customer moves to "Advisor follow-up pending" with no way to call again.
2. **"3 tries used … without a result" is untrue** for customers who answered on the third try.
3. **Reasons are vague or guessed.** Sarvam reports only `no_answer`, `busy` or `failed`. The app shows every `failed`
   as "Switched off", which Sarvam never said. A call cut in the greeting shows as "Unclear".
4. **Answers are lost.** When the agent returns the product name instead of the policy number, a clear "will pay" goes
   to review and no promise is saved.
5. **Evenings are never tried.** Evening retries run at 16:30. No call has gone out after 16:40.
6. **Lost results wait for a person,** although Sarvam's attempts log can answer most of them.

## Goals

- Every unrenewed customer in the calling period is visible in Plan calls, with what happened and what can be done next.
- Remarks say only what the phone network or Sarvam reported. Where the cause is unknown, they say so.
- The operator can call an unreached customer again in one or two clicks, within firm limits.
- A real answer is never lost, and never treated as "not reached".

**Not in scope:** calls after the due date, new calling numbers, WhatsApp API work, automatic calls beyond 3 tries.

**Must never happen:** calling someone who opted out, a wrong number, or someone who already answered; an old dashboard
pre-selecting extra tries; a customer rung over and over.

## What the operator sees

Plan calls has three groups. A customer is always in exactly one.

```
NOT CONNECTED (4)                                              [Select all ready]
     Customer      Due      Premium   Tries   Remarks                              Next step
 [ ] Ramesh K      30 Dec   ₹12,400   1 of 5  Line busy · today 11:05 am           Ready after 5:30 pm
 [ ] Lakshmi P     2 Jan    ₹ 9,800   3 of 5  Not picked up (3 times)              Ready · extra try
                                              last: yesterday 12:25 pm  > all tries
 [ ] Suresh B      3 Jan    ₹21,000   2 of 5  Could not connect: network gave      Scrape first
                                              no reason (may be switched off)
  –  Anita R       4 Jan    ₹ 7,250   2 of 5  Call ended in the greeting, 2 times  Dad should call

NEW TO CALL (6)          customers not called yet for this renewal, as today
NOT CALLING NOW (9)      said they will pay, says paid, waiting for Dad, wrong number, do not call …
```

- Nobody in Not connected is ticked by default. **Select all ready** ticks only rows that can be called now.
- "All tries" opens each attempt: date, time, reason and seconds.
- A row that cannot be called now stays visible with the blocker and its button (for example **Scrape first**).
- The same remark appears in batch details, Call history and Dad's approval page ("Try 4 of 5 · not picked up 3 times").

## Remarks

One function in the Worker produces the remark, so every screen says the same thing.

| What Sarvam reported | Remark |
|---|---|
| `no_answer` | Not picked up |
| `busy` | Line busy (on another call, or the call was cut) |
| `failed` with a reason | Could not connect: *reason in plain words* |
| `failed`, no reason | Could not connect: network gave no reason (may be switched off or out of coverage) |
| `failed`, number invalid / on do-not-disturb | Existing wrong-number and do-not-call handling |
| connected, ended by voicemail | Went to voicemail |
| ended in the greeting, customer ended it | Picked up, then cut the call during the greeting (6 sec) |
| ended in the greeting, agent ended it | Picked up, but the agent ended the call (6 sec) |
| ended in the greeting, not known who | Picked up, call ended during the greeting (6 sec) |
| no result yet | Waiting for the result from Sarvam |
| refused before dialling | Not dialled: *reason*. Does not count as a try |

Old `switched_off` rows show the "network gave no reason" text. The stored value is unchanged.

**Who ended the call** comes from Sarvam's attempts log (`ended_by`: `USER_ENDS`, `AGENT_ENDS`, `VOICEMAIL`), not from
the result message sent after a call. If the log cannot be read, the remark falls back to the neutral wording.

## Calling rules

| Rule | Today | New |
|---|---|---|
| Automatic tries per renewal | 3 | 3 |
| Extra tries chosen by the operator | 0 | 2, so at most 5 |
| Evening tries start | 16:30 | 17:30 |
| Second call on the same day | No | Only if today's try did not connect, the policy is due today or tomorrow, it is 17:30 or later, and 3 hours have passed. At most 2 a day |
| Two calls ended in the greeting | Can be called again | No more AI calls this renewal; Dad should call |
| Gave a clear answer | Can appear as "3 tries used" | Not calling now, showing the answer |
| Promise date passed, still unpaid | Can be called | Same, with remark "Promised 29 Dec, not renewed yet" |

Unchanged: consent, do not call, wrong number, calling hours 10:00–19:00, fresh portal check, monthly budget, never after the
due date, Dad's approval (or approve without Dad), and one call per mobile number covering all its policies.

17:30 also lets most results arrive before Dad's 18:30 summary call.

## How it works

**Couldn't-reach notes.** They get their own to-do kind, `not_reached`. Dad still sees and hears them, but they do not block
calls. At most one is open per mobile. It closes when the customer is reached or renews. A migration converts existing notes.

**Stopping calls.** "Cancel retry" currently pretends 3 tries were used. With 5 allowed that would let a stopped customer back
in. A new `calls_stopped_at` on the policy records the operator's stop and clears on the next renewal term. The migration
marks existing rows whose try count is higher than their recorded calls.

**Extra tries are a separate, explicit path.** `/api/candidates` returns them in a new `call_again` list, because older
dashboards tick everything in `candidates` on opening. Creating a batch or using Call now for try 4 or 5 needs `extra: true`;
without it the Worker refuses as it does today. The dispatcher checks the limits again just before dialling.

**Saving answers.** If a call covered one policy and the agent returned exactly one outcome, it belongs to that policy whatever
label the agent used. With several policies, unmatched labels still go to review: never guess. The agent prompt is also
tightened to return the exact policy number (the operator pastes and publishes it in Sarvam).

**Sarvam attempts log.** On the 5-minute tick, only when needed, the Worker reads the log once for:
- calls that ended in the greeting and have no `ended_by` yet;
- calls with no result after 10 minutes.

A lost call that the log shows as not connected goes through the same code as a normal result. A lost call that did connect stays
in "Calls to verify", because the customer's answer must be read by a person. The Worker honours `Retry-After`, gives up on a
call after 24 hours, and never lets a log failure stop calling. The log contains full phone numbers: store only the status,
reason and who ended it, and never write the response to logs.

**Measuring.** Calls shows, for the last 30 days: dialled, picked up, real conversations, and each by time of day and try
number. With fewer than 20 calls in a time band it says "too few calls to judge".

## Approaches considered

1. **Raise the limit from 3 to 5.** Smallest change, but the couldn't-reach note still hides customers, reasons stay wrong and an
   old dashboard would pre-tick extra tries.
2. **Fix visibility, reasons and rules in the current Worker (chosen).** Keeps the existing safety checks and approval flow.
3. **Move to Sarvam campaigns,** which have their own retries. Loses the just-before-dialling checks for renewal, consent and
   Dad's exclusions, and rebuilds what already works.

## Next, after this is live

Change one at a time and compare the numbers above:
1. A WhatsApp shortly before the call: "Shiva sir's office will call you from this number about your renewal."
2. A shorter greeting that says the customer's name and Shiva sir first, and still says it is an AI assistant.
3. Check the calling number's health in Sarvam → Monitor → Connectivity, and how it appears on Truecaller.

## Testing

- Rules: every row of the remark and calling-rule tables, including the 3-hour, 17:30, due-date and fifth-try edges.
- Worker: a missed third try stays visible and can be re-planned; an old dashboard cannot send try 4; a stopped customer
  stays stopped; opt-out or renewal between approval and dialling still blocks; the same lost result applied twice changes
  nothing the second time.
- Answers: single-policy wrong label is saved; multi-policy wrong label goes to review.
- Log reader: normal, empty, 401, 429, timeout and unknown `ended_by` values.
- Dashboard browser test: three groups, nothing pre-ticked in Not connected, blockers keep their button.
- One test-mode call that is cut in the greeting, to confirm the real `ended_by` value before release.

## Release order

1. Back up the call database, then apply the migration (adds and converts; removes nothing).
2. Deploy the Worker as version 3. The current dashboard keeps working.
3. Check the attempts log works with the existing Sarvam key. If refused, remarks use the neutral wording.
4. Release the dashboard, which requires Worker version 3.

`cloud/wrangler.toml` has local account ids and stays uncommitted.

## Calls made on the operator's behalf

- 5 tries in total, and only the operator can choose tries 4 and 5.
- A same-day second call only when due today or tomorrow.
- Two greeting cut-offs means Dad calls instead.
- Nobody in Not connected is ticked by default.
