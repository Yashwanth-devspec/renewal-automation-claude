# Portal checks before customer calls

A renewal policy qualifies only when its card was seen today or yesterday in India and belongs to the latest portal run covering its expiry date known to the Worker. Consent, do-not-call, renewal, attempt, budget and calling-window rules still apply. A recent sighting cannot guarantee that a payment did not happen later.

## Daily use

1. Scrape the full renewal date range for the calls you want to plan. Notices, reminders and customer-book checks share evidence per expiry date. Checking 20–21 Dec after 20–31 Dec leaves 22–31 Dec unchanged. Missing cards from an empty or interrupted check block calls for the checked dates only. Grace uses a different tab and supplies no upcoming renewal evidence. Absence is never recorded as confirmed payment.
2. Open Calls and check Last scrape, the oldest portal date under Plan calls and Left out. If the laptop was offline, sync before approval. Cloudflare cannot know about a local change until it receives it.
3. Plan and approve as usual. The Worker checks again before dialling, including retries. If the batch shows Stale, scrape and create a new plan. Previously skipped rows stay skipped for that batch.

## Rollout

Keep customer calls paused during rollout. Check for previously approved or pending batches. Apply the D1 migrations through 0003_portal_dates.sql from the cloud directory with `npx wrangler d1 migrations apply starrenewals --remote` before deploying the updated Worker. Install the updated Python code and rebuilt frontend together on each laptop. The local SQLite table is created on opening the book. Rebuild with `npm ci && npm run build` from frontend, then restart the app. Old records are deliberately ineligible until a new scrape. Verify with test mode and a test number before enabling live calls.

The user-facing date is based on the individual card observation. Each covered expiry date records the start of the scrape, even when no cards are found. Old clients and previous unscoped runs remain global safety checks. Update both laptops, then fetch the desired range once. A recorded renewal cannot be undone by an unpaid sync for that same term. Neither upload time nor a customer's last edit counts as a portal sighting. A changed expiry date requires a fresh observation of that policy term.

## Checks without live customers

- In cloud, run `npm run typecheck && npm test`.
- From the repository root, run `python -m unittest discover tests`.
- In frontend, run `npm run lint && npm run build && python tests/dashboard_smoke.py` with Playwright Chromium installed. Set CHROMIUM to the browser executable if needed. The smoke test intercepts network requests with synthetic data.
