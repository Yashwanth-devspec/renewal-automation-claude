# StarRenewals — Insurance Renewal & AI Voice Automation

**A local-first, human-supervised automation platform for an independent insurance advisor.** StarRenewals brings policy renewal tracking, document delivery, WhatsApp follow-ups, customer records and multilingual AI voice calls into a single operational dashboard.

Built by **Yashwanth** for a real family-run insurance advisory workflow in India. The project began as a portal scraper and renewal-notice sender, then evolved into a cross-platform desktop application with a cloud-scheduled calling system.

[Current application & source](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard) · [Desktop releases](https://github.com/Yashwanth-devspec/renewal-automation-claude/releases) · [Voice setup](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/voice-setup.md) · [Recovery guide](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/run-recovery.md)

> **Start here:** `main` is the repository's default branch, but **`redesign/renewal-dashboard`** is the current integrated application and desktop release branch. This README describes that integrated system across the project's development history; older branches do not necessarily contain every feature documented here. This is an independent project, not an official Star Health, WhatsApp or Sarvam product.

## The problem

Renewals require an advisor to repeatedly check the insurer's portal, identify policies coming due, download renewal notices, contact customers, track responses and send the renewed policy documents. Doing this separately for each policy is time-consuming, especially where one customer manages several policies.

StarRenewals reduces repetitive work while keeping the advisor in control of customer communication, payment verification and exceptions. It is not a payment processor, insurance underwriting system or autonomous financial advisor.

## Features at a glance

| Area | What the integrated application does |
| --- | --- |
| Renewal scraping | Reads upcoming renewal cards for an operator-selected date range; extracts policy identifiers, product, premium, expiry, sum insured and available contact data; downloads renewal notices when requested. |
| Renewal notices | Prepares WhatsApp messages with the relevant notice PDFs, with recipient review and send-status tracking. |
| Follow-up reminders | Re-checks upcoming renewals and prepares short text-only reminders for the policies still shown as pending in the selected range. |
| Renewed schedules | Finds renewed policies, links previous/current terms, downloads full policy schedule PDFs, and sends the selected documents with confirmation messages. |
| Customer book | Searchable policy/customer records, insured members, birthdays, renewal relationships, imports and manual status management. |
| Monthly register | Review policies by expiry month, export CSV and PDF bundles, print and prepare customer portfolios. |
| Portfolio statements | Consolidated individual/family policy presentations, including available coverage and premium information; output in HTML/PDF. Policy-specific statements must be reviewed against the actual policy. |
| Birthday wishes | Generates personalized cards and optional WhatsApp wishes, with yearly send history. |
| Grace-period register | Scrapes the separate Grace tab for review/export. Automated grace-period messaging/calling is not part of the current live follow-up workflow. |
| AI voice calls | Sarvam-powered outbound renewal conversations in Kannada, Telugu, Hindi and English, grouped by eligible contact, scheduled and tracked in the cloud. |
| Follow-up management | Payment promises, payment assistance, advisor callback requests, reported payments requiring verification, retries and call history. |
| Encrypted sync | Shares the customer register and send history between authorized computers through an encrypted Google Drive folder; PDFs stay local. |
| Desktop lifecycle | macOS and Windows installation, GitHub Release-based updates, local diagnostics, retries and recovery. |

## How the system works

### High-level architecture

~~~mermaid
flowchart LR
    O["Advisor or operator"] --> UI["React desktop dashboard"]
    UI --> API["Python / FastAPI backend"]
    API --> PW["Playwright + browser sessions"]
    PW --> SH["Star Health ATOM portal"]
    PW --> WA["WhatsApp Web"]
    API --> DB[("Local SQLite customer book")]
    API --> FILES["Local documents and send logs"]
    DB --> SYNC["Encrypted register sync"]
    SYNC --> OTHER["Other authorized computer"]
    API --> WORKER["Cloudflare Worker"]
    WORKER --> D1[("Cloudflare D1")]
    CRON["Cloudflare Cron"] --> WORKER
    WORKER --> SARVAM["Sarvam Voice Agents"]
    SARVAM --> PHONE["Customer phone"]
    SARVAM -->|Completion webhook| WORKER
    WORKER -->|Call history and follow-ups| API
~~~

The desktop application handles browsing, document workflows and the local customer register. The Cloudflare Worker handles the voice queue, rules, retries, provider calls and results. Once an approved call is queued and the necessary data has synced, the cloud scheduler can operate while the laptop is off; local portal refreshes, WhatsApp sends and Drive sync still require a running computer and valid sessions.

### 1. Renewal scraping and WhatsApp communication

1. Select the scope and date range in the dashboard.
2. Open the portal with the authorized advisor's browser session. Complete any user ID, OTP or security challenge manually.
3. Navigate through the renewal list, extract records and optionally download the corresponding renewal notice PDFs.
4. Preview the batch, exclude unwanted recipients and explicitly confirm sending.
5. The sender uses WhatsApp Web to open the intended chat, check the selected recipient and document/message preview, then send.
6. A send log records the result for each policy; uncertain or failed sends can be reviewed rather than blindly repeated.

The renewal-notice workflow sends PDFs with concise captions. The reminder workflow performs a fresh pending-renewal scrape and sends text only. Policies sharing an authorized destination can be grouped into one conversation while retaining per-policy records.

| Scraper mode | Behavior |
| --- | --- |
| `notice` | Upcoming renewal data and available notice PDFs. |
| `reminder` | A faster pending-renewal check, without redownloading notices. |
| `book` | Updates the customer book without preparing a send batch. |
| `grace` | Reads grace-period records for review; no automatic send. |

Use WhatsApp test mode and review selected recipients before enabling customer sends. This browser-based workflow is not the official WhatsApp Business API. Check platform terms and applicable communications rules before use.

### 2. Post-renewal documents and customer records

Renewed Schedules is separate from the upcoming-renewal pipeline. It starts from the authenticated portal, navigates to **Existing Customers → Renewals → Renewed**, applies a date filter and verifies the applied range. It captures the previous and current policy numbers, retrieves the policy schedule through the portal's document workflow, and has a certificate-search fallback.

A successful download is checked before replacing a saved PDF. Selected schedules can be reviewed and delivered by WhatsApp, with shared-number document grouping and independent send records. A missing card or failed/partial scrape is not proof of payment or a complete result.

The customer book retains policy history over time, supports premium-report imports, tracks upcoming renewals and birthdays, and links records across renewal terms. Monthly Register and Renewed Schedules can also generate consolidated portfolio statements for selected policies. Always verify that every recipient is authorized to receive any policy details or documents grouped to their number.

### 3. AI voice calling — Sarvam + Cloudflare

StarRenewals does more than send reminders: an AI office assistant calls eligible existing customers, identifies the advisor and itself as AI, confirms the recipient, discusses the product and renewal date, and records the customer's response. The live agent is configured and published in Sarvam; this repository contains its integration, sample prompts and the application-side rules.

~~~mermaid
flowchart TD
    S["Recent portal scrape + scoped policy sync"] --> E["Eligibility and contact grouping"]
    E --> P["Plan calls and review cost estimate"]
    P --> A{"Operator approval"}
    A -->|Advisor approval link| D["Mobile-friendly review"]
    A -->|Direct approval with FYI| Q["Approved call queue"]
    D --> Q
    Q --> R["Cloud dispatcher: freshness, consent, budget and retry checks"]
    R --> V["Sarvam outbound voice call"]
    V --> W["Completion webhook"]
    W --> X["Parse and validate outcome"]
    X --> F["Promises, advisor tasks, retries or review"]
    F --> H["Calls page and evening advisor summary"]
~~~

**Calling engine**
- Supports multiple approved/calling batches with contact-level holds, so pending retries need not block planning unrelated contacts. A pending approval can still limit creation of another approval request.
- Groups eligible policies by normalized mobile number, with a contact-level guard against duplicate dialing. A shared number across different holders has additional eligibility checks.
- The dispatcher checks every five minutes and paces live submissions (up to five per dispatcher pass in the current code; actual concurrency is subject to provider limits). Test mode uses the configured test recipient.
- Applies calling-window, attempt-limit, consent, do-not-call, budget, payment and recent portal evidence checks. These checks run again before dispatch and retries.
- Receives Sarvam completion webhooks, validates policy identifiers and routes structured results to per-policy or advisor follow-up records. Duplicate/late webhook handling and delayed-result review avoid treating silence as success.
- Supports an evening advisor summary agent, plus WhatsApp approval/FYI messages sent using the operator's separate Linked Devices session.

**Voice conversational design**
- Kannada, Telugu, Hindi and English; everyday, respectful language.
- Use supplied policy product names, renewal dates and premiums, rather than reading long policy numbers aloud.
- Keep routine calls short, listen to interruptions, escalate uncertain policy or payment questions and honor explicit opt-outs.
- Separate actual promises from reported payments, unclear answers and advisor requests. The authoritative payment status comes from portal/authorized reconciliation, not the AI conversation.
- Output fields include dispositions, dates, questions, summaries, language, opt-out flags and per-policy outcomes. The optional `payment_context` distinguishes the following cases:

| Customer response | Application workflow |
| --- | --- |
| Plans to transfer money to the advisor | Record a clear dated commitment or route for review. |
| Reports already transferring to the advisor | Payment verification task; not marked renewed. |
| Asks how or whom to pay | Payment assistance task. |
| Reports paying the insurer | Record the unverified report; reconcile against actual renewal evidence. |
| Requests a human, gives an unclear response or disconnects early | Advisor follow-up or review as appropriate. |

**Calls dashboard:** plan contacts, view policy counts and cost estimates, see the queue and earliest retry times, inspect call outcomes/history, and manage follow-ups. The status remains truthful when the provider has only acknowledged call submission; a missing completion webhook is surfaced as a delayed result rather than a fabricated real-time ringing/speaking state.

**Cost controls:** the dashboard has a monthly budget, manually entered Sarvam balance with usage estimates, and an in-flight cost reserve. The implementation's estimate uses agent-minute and telephony-pulse rates; provider billing, taxes and rental fees may differ. No live wallet balance API is assumed.

Read [voice setup](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/voice-setup.md), [reference prompts](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/sarvam-agent-prompt.md), [portal freshness rules](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/portal-freshness.md) and [Sarvam integration findings](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/superpowers/notes/sarvam-poc.md). The setup/handover notes were originally written on an earlier branch; use the integrated release branch and check the current published Sarvam agent's variable schema.

## Technology stack

| Layer | Technology |
| --- | --- |
| Dashboard | React, TypeScript, Vite, Lucide icons, Framer Motion |
| Local API | Python, FastAPI, Uvicorn |
| Browser automation | Playwright, Chrome/Chromium, persistent browser profiles |
| Local persistence | SQLite; CSV and local document/log storage |
| PDF/report workflows | pypdf, pandas, openpyxl, browser-rendered HTML/PDF |
| Cloud calling | Cloudflare Workers, D1 SQL database, Cron Triggers, Wrangler |
| Voice AI / telephony | Sarvam AI Voice Agents, rented/connected telephony, HTTPS webhooks |
| Cross-device sync | Google Drive folder, scrypt-derived Fernet encryption, per-device merge files |
| Distribution | macOS shell installer, Windows batch/PowerShell installer, GitHub Actions, versioned ZIP and SHA-256 checksum |
| Testing | Python unittest, Playwright browser fixtures and smoke tests, Vitest with Worker bindings, TypeScript checks, frontend lint/build |

## Repository map

These links deliberately point to the integrated branch even when viewing this README on a historical branch.

| Module | Responsibility |
| --- | --- |
| [phase1_scraper.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/phase1_scraper.py) | Portal navigation, renewal extraction and notices |
| [phase2_whatsapp.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/phase2_whatsapp.py) | WhatsApp automation, grouped messages and delivery checks |
| [phase3_birthdays.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/phase3_birthdays.py) / [birthday_card.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/birthday_card.py) | Greeting card generation and delivery |
| [phase4_schedules.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/phase4_schedules.py) | Post-renewal schedule extraction and sending |
| [phase5_dad_link.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/phase5_dad_link.py) | Advisor approval and FYI WhatsApp flow |
| [customers.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/customers.py) / [portfolio_generator.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/portfolio_generator.py) | Register, renewal history and portfolio generation |
| [sites.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/sites.py) / [browser.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/browser.py) | Portal/WhatsApp selectors and browser lifecycle |
| [sync.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/sync.py) / [backup.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/backup.py) | Encrypted synchronization and backups |
| [backend/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/backend) | Local API, workspace and run orchestration, diagnostics |
| [frontend/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/frontend) | Dashboard UI, operational views and settings |
| [voice.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/voice.py) | Policy sync and local-to-cloud voice bridge |
| [cloud/src/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/cloud/src) | Worker API, authentication, scheduler, business rules, Sarvam adapter, webhook, billing and advisor summary |
| [cloud/migrations/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/cloud/migrations) | D1 schema and migrations |
| [desktop/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/desktop), [mac/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/mac), [windows/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/windows) | Launcher and platform installers |
| [updater.py](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/updater.py) / [release workflow](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/.github/workflows/publish-desktop.yml) | Version checks and desktop update pipeline |
| [tests/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/tests) / [cloud/test/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/cloud/test) | Regression suites |
| [docs/](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard/docs) | Technical plans, setup, handover and recovery |

## Install and use

### Desktop (recommended for an advisor)

1. Obtain a reviewed StarRenewals ZIP and checksum from [GitHub Releases](https://github.com/Yashwanth-devspec/renewal-automation-claude/releases). Verify the archive before installing.
2. Extract it. On macOS run `Install.command`; on Windows run `Install.bat`. The macOS installer requires a compatible Python 3.10+ environment; internet and a supported Chrome/Chromium browser are required for portal/WhatsApp use.
3. Open **Star Renewals** from the desktop. The local dashboard normally opens at `http://localhost:8470`.
4. Complete the in-app **Guide**: details, test number, manually link WhatsApp and log in to the authorized portal.
5. Keep test mode enabled; perform a test run and verify the correct recipient, message and PDF. Only enable live communication after approval and compliance checks.

The source checkout is separate from the installed application. The default user data folders are:

- macOS: `~/Library/Application Support/StarRenewals/data`
- Windows: `%LOCALAPPDATA%/StarRenewals/data`

These folders contain real customer records and sessions. Never commit or share them.

### Developer workflow

Use the integrated branch, a clean environment, isolated test data and dummy contacts. Python 3.12 and Node 24 match the current desktop CI configuration.

~~~bash
git clone --branch redesign/renewal-dashboard https://github.com/Yashwanth-devspec/renewal-automation-claude.git
cd renewal-automation-claude
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix cloud ci
~~~

On Windows activate the virtual environment using the platform's appropriate activation script. For a local development launch with its own isolated data directory, run the launcher using the same Python environment with `STAR_RENEWALS_HOME` set to a new test directory. Do not point a development or automated test run at the installed production data.

**Voice setup for an authorized deployment:** create/configure your own D1 database and Worker, apply reviewed migrations, configure the Sarvam customer/summary agents and their published versions, connect authorized telephony, and configure the dashboard connection. Store API keys and tokens in secrets/local settings, never in Git. Do not deploy against an existing production database without inspecting active batches and migrations.

Detailed instructions: [one-time voice setup](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/voice-setup.md), [desktop installation and release](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/desktop-release.md).

### Tests

Run without real customer contact; use a temporary data root, mocked provider responses and fixtures. A few tests depend on the platform or browser installation; review any skips/failures rather than assuming live validation.

~~~bash
npm --prefix cloud run typecheck
npm --prefix cloud test
npm --prefix frontend run lint
npm --prefix frontend run build
python -m unittest discover -s tests -p test_renewed_navigation.py
python -m unittest discover -s tests -p test_run_diagnostics.py
python -m unittest discover -s tests -p test_updater.py
python frontend/tests/dashboard_smoke.py
~~~

The wider test suites cover scraping cards, sending and resend guards, customer records, sync, schedule navigation, portfolio generation, billing, rules, approvals, dispatch, webhooks, and installer/updater behavior. The browser smoke test uses mocked network data; portal UI changes and human conversations still require controlled live acceptance tests.

## Releases and maintenance

The installed desktop app checks published GitHub Releases. In **Settings → Updates → Check now**, it shows installed and available versions. When an update is offered, finish any current operation and choose **Update now** from the Dashboard. The installer replaces program files rather than the customer data directory.

For maintainers, ordinary Git commits do not publish a new installer. The tested change to `desktop/release-request.txt` on `redesign/renewal-dashboard` triggers the [release workflow](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/.github/workflows/publish-desktop.yml), which runs regression checks, builds the frontend and publishes a versioned archive and checksum. A desktop release does not deploy the Worker or publish Sarvam agents. These are independent deployment steps; when an agent version changes, update its version in the dashboard and test the complete call flow.

## Branch history

| Branch | Role in the project |
| --- | --- |
| [main](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/main) | Default repository entry point and original automation history; not the current desktop/voice release line. |
| [redesign/renewal-dashboard](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/redesign/renewal-dashboard) | Current integrated application: desktop dashboard, automation, customer records, cloud voice engine and release workflow. |
| [develop-local](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/develop-local) | Earlier local development line. |
| [feature/ui-redesign](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/feature/ui-redesign) | Historical dashboard redesign work. |
| [feature/windows-laptop](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/feature/windows-laptop) | Windows/laptop packaging and desktop workflow development. |
| [claude/voice-agent-design](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/claude/voice-agent-design) | Voice agent design and planning history. |
| [claude/voice-agent](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/claude/voice-agent) | Initial Cloudflare/Sarvam voice implementation; ancestor of the integrated branch. |
| [fix/renewed-filter-reliability](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/fix/renewed-filter-reliability) | Dedicated renewed-filter navigation and reliability work. |
| [fix/calls-contact-workflow-20261223](https://github.com/Yashwanth-devspec/renewal-automation-claude/tree/fix/calls-contact-workflow-20261223) | Dedicated call-contact workflow and fixes. |

Some branches have diverged and may include work not present in the integrated branch. Do not assume every feature or fix has been merged merely because it appears in this overview. The Docker/multi-advisor hosted prototype is also retained in the integrated source; its older deployment instructions reference a retired hosted branch and should not be used as-is.

## Security, reliability and scope

- Keep portal credentials, OTPs, WhatsApp sessions, provider tokens, operator tokens, browser profiles, customer files and logs out of Git. Use synthetic data in public examples.
- Only process records for an authorized advisor; respect customer communication preferences and applicable telephony, insurer and messaging-provider requirements. An automated call should clearly identify the AI assistant.
- Prefer verified facts over model inference. Neither a customer's verbal payment report nor absence from a portal list confirms renewal. Coverage/benefit descriptions must be checked against policy documents.
- Safe test modes, explicit review, deduplication and bounded retries reduce the risk of unwanted contact; they do not guarantee that no duplicate or incorrect contact can occur, especially during external failures or concurrent offline work.
- Local failures produce categorized diagnostics and allow a controlled retry of the original scope. No blind automatic resend/redial is introduced by recovery. Some raw logs can include personal information, so share only sanitized diagnostics.
- External portal layouts, sessions, telecom policies and API behavior can change. Check current provider requirements before real calls. An installed desktop build, a Worker deployment and a Sarvam agent publication can be out of sync.

### Roadmap / known limitations

- Inbound callback assistant and/or authorized human call transfer are potential future improvements; the current integrated workflow is focused on outbound calling.
- Grace-period automated follow-up and opt-out management need a dedicated design before enabling live use.
- Sarvam wallet balance is estimated from manual input and usage; this is not a real-time billing ledger.
- Portal payment status is a snapshot, not a per-call real-time verification. Delayed webhooks and provider failures may need manual review.
- Continue testing against portal and WhatsApp UI changes, and validate the current agent versions and live webhook payloads on the test number before production use.

## Additional documentation

- [Desktop releases and updater](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/desktop-release.md)
- [Automation recovery and diagnostics](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/run-recovery.md)
- [Portal checks before customer calls](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/portal-freshness.md)
- [Voice calling setup](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/voice-setup.md)
- [Voice agent reference prompts](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/sarvam-agent-prompt.md)
- [Voice handover (historical)](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/voice-handover.md)
- [Sarvam proof-of-concept findings](https://github.com/Yashwanth-devspec/renewal-automation-claude/blob/redesign/renewal-dashboard/docs/superpowers/notes/sarvam-poc.md)

---

**Project owner:** [Yashwanth-devspec](https://github.com/Yashwanth-devspec)

Built to reduce manual administrative effort for a family-run advisory office while preserving human review and customer trust.
