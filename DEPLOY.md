# Deploying Star Health Renewal Automation

One Linux server runs everything for **several advisors**: the backend, the
dashboard, and headless Chromium that stays logged in to each advisor's Star
Health portal and WhatsApp. Each advisor opens the dashboard address in Chrome or
Edge on their Windows laptop and signs in with their own login — nothing is
installed on their side. Advisors can run at the same time; each one only ever
sees their own customers. You, the admin, manage the advisors and can open any
advisor's workspace.

## 1. Server

Any always-on Linux machine in India. Each advisor running at the same moment needs
its own Chromium (~1–1.5 GB RAM while running):

| Advisors running at once | Server |
|---|---|
| 1–2 | 2 CPU / 4 GB RAM / 40 GB disk |
| 3–4 | 4 CPU / 8 GB RAM / 80 GB disk |

Options:

- **Oracle Cloud "Always Free"** (Ampere ARM VM, Mumbai or Hyderabad region) — free;
  capacity is sometimes unavailable and the home region can't be changed later.
- **A small paid VPS in India** — simple and reliable.

Use **Ubuntu 22.04 or 24.04**. Open ports **80** and **443** in the provider's firewall
(on Oracle: the subnet's Security List *and* the VM's iptables).

## 2. Domain

The dashboard needs an address with HTTPS, e.g. `renewals.yourname.in`. Point an
**A record** at the server's public IP. A free subdomain (e.g. DuckDNS) works too.

## 3. Install and start

```bash
# Docker
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker

# Code (the hosted branch). The repository is PRIVATE — the server reads it with
# its own read-only deploy key (never your GitHub password or a personal token):
ssh-keygen -t ed25519 -N "" -f ~/.ssh/renewals_deploy -C "renewals server"
cat ~/.ssh/renewals_deploy.pub
#   → GitHub: repo → Settings → Deploy keys → Add deploy key → paste it,
#     leave "Allow write access" OFF
printf 'Host github.com\n  IdentityFile ~/.ssh/renewals_deploy\n  IdentitiesOnly yes\n' >> ~/.ssh/config
git clone -b develop-hosted git@github.com:Yashwanth-devspec/renewal-automation-claude.git
cd renewal-automation-claude

# Settings
cp .env.example .env
nano .env        # set ADMIN_USER, ADMIN_PASSWORD (long!) and DOMAIN

docker compose up -d --build
```

Open `https://<your DOMAIN>` — HTTPS is set up automatically on first visit.

## 4. First-time setup (in the dashboard)

1. Sign in with `ADMIN_USER` / `ADMIN_PASSWORD`.
2. **Advisors → Add an advisor** for each person (login ID, full name, phone, password).
   Give each advisor their login. As admin you switch between advisors with
   **Viewing advisor** in the sidebar.

Then, for **each advisor** (they can do this themselves after logging in, or you can
from their workspace):

1. **Connections → Open WhatsApp screen** → on the phone: WhatsApp → Settings →
   Linked devices → Link a device → scan the QR code. Wait until the chats show, then **Done**.
2. **Connections → Open portal screen** → click the User ID box, type the user ID,
   Continue, then the OTP and security answer the same way. When the portal home
   page shows, **Done**. The login is remembered.
3. **Settings**: their name, title, company line and phone (the message signature),
   and the message templates. Keep
   **Safe Test Mode = True** for a first test run (all messages go to the test number),
   then switch it to **False** for real customers.

If a run later finds the portal logged out or WhatsApp unlinked, the dashboard shows
a **"Needs you"** banner with a button to the right screen; the run waits up to 10 minutes.

**Watching a run:** the running banner has a **Watch** button (WhatsApp while sending,
the portal while scraping). It is watch-only — clicks and typing are off so nothing
interferes — and closing it does not stop the run. Runs never need the screen open.

**Never copy a WhatsApp session folder** from another computer to the server: the same
linked device used in two places gets logged out. Always link the server with its own QR scan.

## When Star Health or WhatsApp change their website

- **Every morning at 08:00** (`HEALTH_CHECK_TIME`) the server checks each advisor — read-only, nothing is
  sent: the portal's Renewals page and customer cards can be read, and WhatsApp is linked and its search
  works. Problems show as a red banner on the Advisors page and the advisor's dashboard; an expired portal
  login / unlinked WhatsApp shows as "Before your next run". **Check now** runs it any time.
- When a check or a run fails, a **snapshot** (screenshot + the page) is saved — **Snapshot** button on the
  Advisors card / dashboard banner. It shows exactly what changed.
- Everything that depends on the two websites is in **`sites.py`** (labels, button texts, selectors) —
  usually a one- or two-line change there fixes a break. Then: run the tests, redeploy (below), **Check now**.
- The automation never guesses: if WhatsApp behaves unexpectedly it doesn't send (self-check, chat and PDF
  checks), so a site change causes "Failed" rows to retry later — never a message to the wrong person.

## Updating

```bash
cd renewal-automation-claude
git pull
python3 -m unittest discover tests     # backend checks — all must pass (no Chrome/portal needed)
docker compose up -d --build
```

## Data and backups

Everything lives in `./data` on the server:

- `accounts.json` — logins (passwords stored as salted hashes)
- `advisors/<id>/` — one folder per advisor: `renewals.csv`, renewal PDFs
  (`downloads/<Month Year>/`), `sent_history.csv`, `settings.json` and the
  logged-in browser sessions (`profiles/portal`, `profiles/whatsapp`)
- `removed_advisors/` — data of removed advisors (kept, not deleted)

Delete `data/advisors/<id>/profiles/whatsapp` to unlink that advisor's WhatsApp
from the server.

## Backups

Every night at `BACKUP_TIME` (02:30) the server writes an **encrypted** backup of
`./data` to `./backups` and keeps the newest `BACKUP_KEEP` (14). The Advisors page
shows the last backup, a **Back up now** button and **Download** for each file,
and turns red if there's been no backup for 36 hours.

Backups are encrypted with [age](https://age-encryption.org) using a **public key**:
the server can make them but can't open them. Only the private key — which you
keep, never on the server — can. Left out on purpose: the logged-in WhatsApp /
portal sessions (after a restore, scan the QR and log in again) and failure snapshots.

### One-time setup (on your Mac)

```bash
brew install age
age-keygen -o ~/renewals-backup-key.txt
```

It prints `Public key: age1…`. Then:

1. **Store `renewals-backup-key.txt` safely, in two places** — a password manager
   (as a secure note) and a USB stick. Without it no backup can ever be opened;
   anyone with it can open all of them. Never put it on the server or in git.
2. On the server, put the **public** key in `.env` and restart:
   ```bash
   BACKUP_AGE_RECIPIENT=age1…          # the public key line, nothing else
   ```
   ```bash
   docker compose up -d
   ```
3. Advisors page → **Back up now** → it should say "Backed up".

### Copy backups off the server (recommended)

A backup that only lives on the server is lost with the server. Either download the
newest one from the Advisors page now and then, or let the server copy each one to
Google Drive (the files are encrypted, so Google can't read them):

```bash
mkdir -p rclone
docker compose run --rm app rclone config
#   n (new remote) → name: gdrive → storage: drive → leave client id/secret empty →
#   scope: 3 (drive.file) → "Use auto config?" n → it prints a command; run that
#   command on your Mac (brew install rclone), sign in, paste the result back
```

Then in `.env`: `BACKUP_REMOTE=gdrive:renewal-backups` and `docker compose up -d`.
Copies older than `BACKUP_REMOTE_KEEP_DAYS` (60) are deleted from Drive.
`rclone/rclone.conf` holds the Drive login — it's git-ignored; keep it that way.

### Restore

On a computer with the private key:

```bash
age -d -i ~/renewals-backup-key.txt renewals_2026-11-01_023000.tar.gz.age | tar xz
```

That creates a `data/` folder. On the server:

```bash
docker compose down
mv data data.before-restore          # keep what was there, just in case
# copy the restored data/ folder here, then:
chmod 700 data
docker compose up -d
```

Then each advisor links WhatsApp (QR) and logs in to the portal again (Connections).

**Test a restore every few months** — a backup you've never opened is only a hope.

## Keeping customer data private

`./data` holds customers' names, mobile numbers, policy numbers and renewal PDFs
(personal data under India's DPDP Act), plus logged-in portal and WhatsApp sessions.

- **Never commit it.** `.gitignore` excludes every data file, and a pre-commit check
  refuses customer files, `.env` files, mobile numbers and email addresses. Turn the
  check on once in every clone: `git config core.hooksPath .githooks`
- **The GitHub repository stays private.** The server uses a read-only deploy key
  (above); people who work on the code are added as collaborators, never by making it public.
- **Backups are encrypted and kept off the server** (see Backups above). The private
  backup key lives in your password manager and on a USB stick — never on the server
  or in the repository.
- **Lock down the folder:** `chmod 700 data`, and allow SSH by key only
  (`PasswordAuthentication no` in `/etc/ssh/sshd_config`).
- **Share data only through the dashboard** (login required), not by copying files.

## Logs

```bash
docker compose logs -f app
```
