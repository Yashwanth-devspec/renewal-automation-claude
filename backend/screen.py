"""
screen.py — the dashboard's remote screen.

Shows and operates the server's Chrome (portal or WhatsApp) through Chrome's
DevTools port: take a screenshot, click, type text, press a key. It is for the
steps only a person can do — the Star Health login (user ID, OTP, security
question) and scanning WhatsApp's QR code with a phone.
"""
import asyncio
import base64
import itertools
import json
import urllib.request

import websockets

_ids = itertools.count(1)
KEYS = {"Enter": (13, "\r"), "Backspace": (8, ""), "Tab": (9, "\t"), "Escape": (27, "")}


def _page_ws(port: int) -> str:
    """DevTools socket of the main page (a real site preferred over a blank tab)."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as r:
        targets = json.loads(r.read())
    pages = [t for t in targets if t.get("type") == "page" and not t.get("url", "").startswith("devtools://")]
    if not pages:
        raise LookupError("Chrome has no open page")
    pages.sort(key=lambda t: t.get("url", "").startswith(("chrome://", "about:")))
    return pages[0]["webSocketDebuggerUrl"]


async def _cdp(port: int, *calls):
    """Run DevTools calls [(method, params), …] on the main page; returns their results."""
    async with websockets.connect(_page_ws(port), max_size=50_000_000, open_timeout=5) as ws:
        results = []
        for method, params in calls:
            msg_id = next(_ids)
            await ws.send(json.dumps({"id": msg_id, "method": method, "params": params}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == msg_id:
                    if "error" in msg:
                        raise RuntimeError(msg["error"].get("message", "DevTools error"))
                    results.append(msg.get("result", {}))
                    break
        return results


async def screenshot(port: int) -> bytes:
    [shot] = await _cdp(port, ("Page.captureScreenshot", {"format": "jpeg", "quality": 70}))
    return base64.b64decode(shot["data"])


async def click(port: int, fx: float, fy: float):
    """Click at a point given as fractions (0–1) of the visible page."""
    [metrics] = await _cdp(port, ("Page.getLayoutMetrics", {}))
    vp = metrics.get("cssVisualViewport") or metrics["layoutViewport"]
    x, y = fx * vp["clientWidth"], fy * vp["clientHeight"]
    press = {"x": x, "y": y, "button": "left", "clickCount": 1}
    await _cdp(port,
               ("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y}),
               ("Input.dispatchMouseEvent", {**press, "type": "mousePressed"}),
               ("Input.dispatchMouseEvent", {**press, "type": "mouseReleased"}))


def _key_events(ch: str):
    """keyDown/keyUp for one character, like a real keyboard press."""
    if ch.isascii() and ch.isalnum():
        code = f"Digit{ch}" if ch.isdigit() else f"Key{ch.upper()}"
        vk = ord(ch.upper())
    else:
        code, vk = "", 0
    base = {"key": ch, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    return [("Input.dispatchKeyEvent", {**base, "type": "keyDown", "text": ch, "unmodifiedText": ch}),
            ("Input.dispatchKeyEvent", {**base, "type": "keyUp"})]


# Make sure keystrokes have somewhere to go: keep the focused box if there is
# one, else focus the first visible empty box (then the first visible box).
# Returns a short name for the box, or '' when the page has none.
_FOCUS_JS = """(() => {
  const editable = el => el && (el.isContentEditable ||
      (['INPUT', 'TEXTAREA'].includes(el.tagName) && !['hidden', 'checkbox', 'radio', 'button', 'submit'].includes(el.type)));
  const label = el => (el.getAttribute('aria-label') || el.placeholder || el.name || el.id || 'text box').trim();
  let el = document.activeElement;
  if (!editable(el) || el.disabled) {
    const boxes = [...document.querySelectorAll('input, textarea, [contenteditable="true"]')]
      .filter(b => editable(b) && !b.disabled && !b.readOnly && b.offsetParent !== null);
    el = boxes.find(b => !(b.value || b.textContent)) || boxes[0];
    if (!el) return '';
    el.focus();
  }
  return label(el);
})()"""


async def type_text(port: int, text: str) -> str:
    """
    Type text one key at a time. Forms that react to each keystroke — like the
    portal's OTP, six boxes that jump to the next box per digit — fill in
    correctly; inserting the whole text at once only filled the first box.
    Returns the name of the box typed into ('' if the page has no box).
    """
    target = await evaluate(port, _FOCUS_JS)
    if not target:
        return ""
    for ch in text:
        await _cdp(port, *_key_events(ch))
        await asyncio.sleep(0.08)   # give the page time to move focus to the next box
    return target


async def press_key(port: int, key: str):
    code, text = KEYS[key]
    base = {"key": key, "code": key, "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
    down = {**base, "type": "keyDown", **({"text": text} if text else {})}
    await _cdp(port, ("Input.dispatchKeyEvent", down), ("Input.dispatchKeyEvent", {**base, "type": "keyUp"}))


async def navigate(port: int, url: str):
    await _cdp(port, ("Page.navigate", {"url": url}))


async def current_url(port: int) -> str:
    [res] = await _cdp(port, ("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}))
    return res.get("result", {}).get("value", "")


async def evaluate(port: int, expression: str):
    [res] = await _cdp(port, ("Runtime.evaluate", {"expression": expression, "returnByValue": True}))
    return res.get("result", {}).get("value")


# What the page shows → connection state (checked whenever the remote screen refreshes)
WHATSAPP_STATE_JS = """(() => {
  if (document.querySelector('#pane-side')) return 'linked';
  if (document.querySelector('canvas[aria-label*="Scan"], canvas[aria-label*="QR"], div[data-ref]')) return 'unlinked';
  return 'unknown';
})()"""

PORTAL_STATE_JS = """(() => {
  const t = (document.body ? document.body.innerText : '').slice(0, 4000);
  if (/OTP Verification|Security Question|User ID\\*?\\s*\\n|^\\s*Login\\s*$/m.test(t) || /login|sso/i.test(location.pathname)) return 'logged_out';
  if (/Renewals|Dashboard|Policy Number/i.test(t) && location.hostname.includes('starhealth')) return 'logged_in';
  return 'unknown';
})()"""


async def cookie_expiry(port: int, url: str, name: str) -> str:
    """ISO time a cookie expires ('' if absent / session-only) — e.g. the portal's login token."""
    [res] = await _cdp(port, ("Network.getCookies", {"urls": [url]}))
    for c in res.get("cookies", []):
        if c.get("name") == name and c.get("expires", -1) > 0:
            from datetime import datetime
            return datetime.fromtimestamp(c["expires"]).isoformat(timespec="seconds")
    return ""
