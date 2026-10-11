# Deploying Star Health Renewal Automation

One Linux server runs everything: the backend, the dashboard, and a headless
Chromium that stays logged in to the Star Health portal and WhatsApp Web. Your
dad opens the dashboard address in Chrome or Edge on any Windows laptop and
signs in — nothing is installed on his side.

## 1. Server

Any always-on Linux machine in India with **2 CPU / 4 GB RAM / 40 GB disk** or more:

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

# Code (the hosted branch)
git clone -b develop-hosted https://github.com/Yashwanth-devspec/star-renewal-automation.git
cd star-renewal-automation

# Settings
cp .env.example .env
nano .env        # set DASHBOARD_PASSWORD (long!) and DOMAIN

docker compose up -d --build
```

Open `https://<your DOMAIN>` — HTTPS is set up automatically on first visit.

## 4. First-time setup (in the dashboard)

1. Sign in with `DASHBOARD_USER` / `DASHBOARD_PASSWORD`.
2. **Connections → Open WhatsApp screen** → on the phone: WhatsApp → Settings →
   Linked devices → Link a device → scan the QR code. Wait until the chats show, then **Done**.
3. **Connections → Open portal screen** → click the User ID box, type the user ID,
   Continue, then the OTP and security answer the same way. When the portal home
   page shows, **Done**. The login is remembered.
4. **Settings**: check the message templates and advisor phone. Keep
   **Safe Test Mode = True** for a first test run (all messages go to the test number),
   then switch it to **False** for real customers.

If a run later finds the portal logged out or WhatsApp unlinked, the dashboard shows
a **"Needs you"** banner with a button to the right screen; the run waits up to 10 minutes.

**Watching a run:** the running banner has a **Watch** button (WhatsApp while sending,
the portal while scraping). It is watch-only — clicks and typing are off so nothing
interferes — and closing it does not stop the run. Runs never need the screen open.

**Never copy a WhatsApp session folder** from another computer to the server: the same
linked device used in two places gets logged out. Always link the server with its own QR scan.

## Updating

```bash
cd star-renewal-automation
git pull
docker compose up -d --build
```

## Data and backups

Everything lives in `./data` on the server: `renewals.csv`, the renewal PDFs
(`downloads/<Month Year>/`), `sent_history.csv`, saved settings (`settings.json`)
and the logged-in browser sessions (`profiles/`). Back up that folder; delete
`data/profiles/whatsapp` to unlink WhatsApp from the server.

## Logs

```bash
docker compose logs -f app
```
