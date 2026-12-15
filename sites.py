"""
sites.py — everything that depends on how the Star Health portal and WhatsApp Web
look. When either site changes its page, this is the ONE file to update.

How to fix a break:
  1. Download the failure snapshot (Advisors page → Health → snapshot): a
     screenshot + the page's HTML at the moment it failed.
  2. Find what changed (a renamed label, a new button text, a moved element).
  3. Update the matching value below — nothing else should need to change.
  4. python3 -m unittest discover tests   →   redeploy (git pull && docker compose up -d --build)
  5. Advisors page → Check now, to confirm.

Values were verified against the live sites in October 2026.
"""

# ═════════════════════════════ STAR HEALTH PORTAL ═════════════════════════════
PORTAL_URL = "https://atompro.starhealth.in"
PORTAL_RENEWAL_PATH = "/renewal"                 # the Renewals page
PORTAL_LOGIN_HINTS = ("login", "sso", "sign-in", "auth")   # words in the URL/title of the login page
PORTAL_TOKEN_COOKIE = "partner_accessToken"      # the portal's login cookie (lasts ~7 days)

# Labels printed on each customer card (the scraper finds data by these words)
CARD_POLICY_LABEL = "Policy Number"
CARD_EXPIRY_LABEL = "Expiry Date"
CARD_PREMIUM_LABEL = "Total Premium"
CARD_GRACE_LABEL = "Grace Expiry"
CARD_SUM_INSURED_LABEL = "Sum Insured"

# Tabs on the Renewals page
TAB_UPCOMING = "Upcoming"
TAB_GRACE = "Grace"
TAB_RENEWED = "Renewed"
RENEWED_DETAILS_URL = f"{PORTAL_URL}/renewal/details"
CERTIFICATES_URL = f"{PORTAL_URL}/v1/certificates-of-issuance/"
MENU_VIEW_DETAILS = "View Details"
BTN_POLICY_SCHEDULE = "Policy Schedule"

# Items in a card's ••• menu
MENU_CALL = "Call"                                # shows the customer's mobile number
MENU_DOWNLOAD_NOTICE = "Download Renewal Notice"
MENU_VIEW_INSURED = "View Insured Details"        # every insured member: name, relation, DOB
MEMBERS_RELATION_LABEL = "Relation With Proposer"  # a label only the members panel has

# Date filter drawer (used only if the filter in the URL isn't accepted)
FILTER_EXPIRY_IN = "Expiry In"
FILTER_CUSTOM_DATE = "Custom Date"

# What the remote screen sees: is the portal logged in or showing its login page?
PORTAL_STATE_JS = """(() => {
  const t = (document.body ? document.body.innerText : '').slice(0, 4000);
  if (/OTP Verification|Security Question|User ID\\*?\\s*\\n|^\\s*Login\\s*$/m.test(t) || /login|sso/i.test(location.pathname)) return 'logged_out';
  if (/Renewals|Dashboard|Policy Number/i.test(t) && location.hostname.includes('starhealth')) return 'logged_in';
  return 'unknown';
})()"""


# ═════════════════════════════════ WHATSAPP WEB ═══════════════════════════════
WHATSAPP_URL = "https://web.whatsapp.com"

WA_CHAT_LIST = "#pane-side"                                 # present once WhatsApp is linked and loaded
WA_QR = "canvas[aria-label*='QR'], canvas[aria-label*='Scan'], div[data-testid='qrcode']"
NEW_CHAT_BTN = "[aria-label='New chat']"
DRAWER = "[data-testid='new-chat-drawer']"                  # the New chat panel
DRAWER_SEARCH = f"{DRAWER} input[role='textbox']"
DRAWER_SPINNER = f"{DRAWER} [data-testid='loading-spinner']"   # "Looking outside your contacts…"
DRAWER_ROWS = f"{DRAWER} [data-testid='cell-frame-container']"
DRAWER_NO_RESULT = f"{DRAWER} [data-testid^='search-no-results'], {DRAWER} :text('No results found')"
DRAWER_NEW_GROUP = f"{DRAWER} [data-testid='new-chat-drawer-new-group-cell']"   # hidden once a search is applied
DRAWER_OUTSIDE = f"{DRAWER} [data-testid='section-header']:text('Not in your contacts')"
COMPOSE_BOX = "#main [data-testid='conversation-compose-box-input']"
ATTACH_BTN = "#main button[aria-label='Attach']"
ATTACH_DOCUMENT = "Document"                                # text of the attach-menu item
ATTACH_PHOTOS = "Photos & videos"                          # attach-menu item for an image (birthday card)
CAPTION_BOX = "[data-testid='media-caption-input-container']"
PREVIEW_DOC = "[aria-label^='Open document, {file_name}']"  # the preview tile for this customer's PDF
PREVIEW_SEND = "div[role='button'][aria-label^='Send']"
CHAT_TITLE = "#main header [data-testid='conversation-info-header-chat-title']"   # name of the open chat
# Each of your messages carries a status label: Pending (clock) → Sent → Delivered → Read
MESSAGE_ROW = "#main [data-id]"
MESSAGE_LEFT_STATUSES = ("sent", "delivered", "read")
MESSAGE_PENDING_STATUS = "pending"

# Logging this computer out of WhatsApp (Unlink WhatsApp): WhatsApp's own menu → "Log out" → confirm.
# Tried in order — the chat-list menu (⋮) or, in newer layouts, Settings in the left bar.
WA_MENU_BUTTONS = ("#side header [aria-label='Menu']", "[aria-label='Menu']", "[aria-label='Settings']")
WA_LOGOUT_TEXT = "Log out"

# Is WhatsApp linked (chats showing) or asking for a QR scan?
WHATSAPP_STATE_JS = """(() => {
  if (document.querySelector('#pane-side')) return 'linked';
  if (document.querySelector('canvas[aria-label*="Scan"], canvas[aria-label*="QR"], div[data-ref]')) return 'unlinked';
  return 'unknown';
})()"""

# Closes a WhatsApp Web announcement pop-up ("What's new", tips) with its own
# Continue / OK / close button; returns the button text, or '' if none.
WHATSAPP_DISMISS_POPUP_JS = """(() => {
  const words = ['continue', 'ok', 'got it', 'not now', 'skip', 'close', 'dismiss'];
  const visible = el => el && el.getClientRects().length > 0;   // offsetParent is null for fixed pop-ups/tooltips
  const dialogs = [...document.querySelectorAll('[role="dialog"], [data-animate-modal-popup="true"]')].filter(visible);
  for (const d of dialogs) {
    // never touch our own work: the document preview / caption editor
    if (d.querySelector('[data-testid="media-caption-input-container"]')) continue;
    const buttons = [...d.querySelectorAll('button, [role="button"]')].filter(visible);
    const btn = buttons.find(b => words.includes((b.innerText || b.getAttribute('aria-label') || '').trim().toLowerCase()));
    if (btn) { const t = (btn.innerText || btn.getAttribute('aria-label')).trim(); btn.click(); return t; }
  }
  return '';
})()"""
