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


## Candidate-first release policy

1. Develop the smallest fix on a `fix/*` branch. Do not change the desktop
   release request or the deployed Worker just to run tests.
2. GitHub Actions must pass the browser, backend, sending guard, recovery,
   sync, updater and frontend checks on the candidate. The release workflow
   calls the same validation before allowing publication.
3. For a portal navigation/filter change, run the read-only live probe from
   the candidate working tree using the app's installed Python dependencies:
   `python tools/check_renewed_filter.py --range last15Days`.
   It opens a temporary Chrome profile and needs a manual sign-in; it does
   not download any documents or touch customer records or send messages.
   Only an automatic `LIVE_FILTER_CHECK: PASS` qualifies as filter evidence.
   Verify Today/Last 7 days and the custom-range path when practical.
4. If the live probe fails, inspect the `SR_PORTAL_EVIDENCE` lines. Reports
   include bounded visible control counts, selected state when accessible,
   and allowlisted filter periods/sort categories; never full URLs, DOM or
   customer information. Reproduce the observed failure in a fixture.
5. Review the candidate and record live acceptance before merging.
   Then intentionally change `desktop/release-request.txt` on the release
   branch to publish. Perform one real fetch (send nothing) after update.
   Keep the previous package available in case of regression.

A browser fixture is a regression test, not evidence that the live portal
works. Until a real fetch completes, the end-to-end schedule flow remains
unverified. There is no automatic repair that can safely guess changed portal
controls, nor automatic resend of uncertain WhatsApp messages or calls.
