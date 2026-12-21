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
