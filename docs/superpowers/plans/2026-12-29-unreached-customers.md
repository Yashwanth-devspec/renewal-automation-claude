# Unreached Customers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Keep every unreached customer visible in Plan calls with the real reason, and allow limited, deliberate extra tries.

**Architecture:** One pure module turns a stored call into a remark and a contact history. The existing `callable` rules use that
history. `/api/candidates` returns extra-try rows in a separate `call_again` list. A small reader fills gaps from Sarvam's attempts log.

**Tech Stack:** Cloudflare Worker + D1 (TypeScript, vitest), FastAPI relay (Python, unittest), React dashboard (Playwright smoke test).

**Spec:** `docs/superpowers/specs/2026-12-29-unreached-customers-design.md`

## Global Constraints

- 3 automatic tries; 5 in total; tries 4 and 5 only with `extra: true`.
- Evening retries start 17:30 IST. Second same-day call: today's only try did not connect, due today or tomorrow, 17:30 or later,
  3 hours passed. Never after the due date; calls only 10:00–19:00.
- Two calls ended in the greeting (not by the agent, not voicemail): no more AI calls this renewal.
- Remarks state only what was reported. Never "switched off" as a fact.
- An older dashboard must not be able to select or send try 4.
- No customer data in the repo. `cloud/wrangler.toml` stays uncommitted. No deploy, release or real call without the operator's yes.

## Review Focus

- One mobile with two policies, only one of them due tomorrow: the same-day call covers only that one.
- Family member answered, then a miss: still offered as not connected, not treated as the customer's answer.
- A real result arriving after the log settled the call: a repeat miss changes nothing; a real conversation is applied once.
- Sarvam reason text containing a phone number: digits are hidden in the remark.
- Dashboard on Worker 2 (no `call_again`, no `history`): the page still loads and says an update is required.

## Corrections after reading the whole codebase

- **Greeting cuts are hidden too.** A greeting cut that Sarvam labels `needs_human` leaves a review note that `loadPolicyFacts` treats as
  "advisor pending". Greeting cuts must not hold a contact; two of them do, through `greeting_cuts`, with a note for Dad.
- **An answer does not block forever.** Reminders resume today once Dad marks a follow-up Done, and "will pay" without a date books its own
  retry. So `answered` holds only while a to-do from that call is open, or once the 3 automatic tries are used. A passed promise lifts it.
- **A same-day second try must not cost the next day's try.** After it, the third try is the next day if that is not past due.
- **`batchWork` at 3+ tries is only ever an operator's choice,** because `createBatch` refuses it without `extra`. Rows stopped with the old
  "pretend 3 tries" trick must therefore be marked `calls_stopped_at` by the migration before the new Worker runs.
- **A late webhook with a real conversation** must still be applied after the log settled a call as missed (it may hold an opt-out).
- **`voice_candidates` in `backend/main.py`** adds the WhatsApp reminder label only to `candidates`; `call_again` needs it too.
- **Two laptops, one cloud:** call data is not in the Drive sync, so nothing changes there. An old app on one laptop must stay safe.
- Docs to update: `docs/run-recovery.md` (attempt limits, Never dialled), `docs/sarvam-agent-prompt.md` (exact policy number),
  `2026-12-19-voice-agent-design.md` §8.3 (points to the new design).

## Task 1: Database and rules

**Files:** Create `cloud/migrations/0004_unreached.sql`, `cloud/src/history.ts`, `cloud/test/history.test.ts`. Modify `types.ts`, `rules.ts`,
`time.ts`, `db.ts`, `test/helpers.ts`, `rules.*.test.ts`, `time.test.ts`.

**Produces:**
- `describeAttempt(c: AttemptSource): Attempt` with `kind: 'waiting'|'lost'|'not_dialled'|'no_answer'|'busy'|'failed'|'voicemail'|'greeting'|'other_person'|'callback'|'answered'|'unclear'` and `remark: string`
- `summarise(attempts: Attempt[]): History` → `{ attempts, missed, greeting_cuts, answered, remark }`
- `AUTO_TRIES = 3`, `MAX_TRIES = 5`; `callable(..., { allowPastDue?, extra? })`; new exclusions `stopped`, `answered`, `greeting_cuts`
- `sameDayReadyAt(placedAt: Date, dueYmd: string): Date | null` in `rules.ts`
- `PolicyRow.calls_stopped_at`, todo kind `not_reached`

- [ ] Tests: every row of the spec's remark table; tries 3/4/5 with and without `extra`; 17:29 vs 17:30; 2h59 vs 3h; due in 1 vs 2 days
- [ ] Implement; `npm test` passes

## Task 2: Results

**Files:** Create `cloud/src/results.ts` (`applyCallResult(env, call, payload): Promise<void>`, moved from `webhook.ts`). Modify `sarvam.ts`
(`alignSinglePolicy(r, policyNos): CallResult`, `failureReason`), `webhook.ts`, `dadcalls.ts`, `api.ts` (sync closes notes).

- [ ] Tests: single policy with a product-name label saves the promise; two policies do not; one open `not_reached` per mobile; it closes
  when reached or renewed; Dad's summary still includes it
- [ ] Implement; `npm test` passes

## Task 3: Call-again list and extra tries

**Files:** Modify `api.ts`, `manual.ts`, `dispatch.ts`, `approval.ts`; `backend/main.py`; their tests.

- [ ] Tests: third miss appears in `call_again` and in `excluded` as `attempts`; batch without `extra` is refused, with `extra` dials try 4;
  try 6 is impossible; stop stays stopped; opt-out after approval blocks; same-day rule in list, batch and dispatcher
- [ ] Implement; Worker version 3; `npm test` and `test_voice.py` pass

## Task 4: Sarvam attempts log

**Files:** Create `cloud/src/attemptlog.ts` (`checkAttemptLog(env, now, fetcher?): Promise<number>`), `cloud/test/attemptlog.test.ts`. Modify `dispatch.ts`.

- [ ] Tests: `ended_by` stored; lost no-answer applied once; connected lost call left for a person; 401, 429 with `Retry-After`, timeout,
  bad JSON and unknown values never throw; nothing requested when nothing is missing; calls older than 24 hours skipped
- [ ] Implement; `npm test` passes

## Task 5: Dashboard

**Files:** Create `frontend/src/components/NotConnected.tsx`. Modify `CallsPage.tsx`, `workspace.css`, `dashboard_smoke.py`.

- [ ] Smoke checks: three groups; nothing pre-ticked in Not connected; "Select all ready" ticks only ready rows; blockers keep their
  button; sending includes `extra: true` only when an extra try is selected; reach numbers shown
- [ ] Implement; build, lint and smoke test pass

## Task 6: Verify and review

- [ ] Run every test suite, view the page on screen, read the whole diff against the spec, fix what is found
