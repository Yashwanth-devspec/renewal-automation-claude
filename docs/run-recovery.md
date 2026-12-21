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
