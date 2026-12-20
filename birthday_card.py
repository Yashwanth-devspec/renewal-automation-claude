"""
birthday_card.py — the birthday greeting: a square card image (drawn by Chrome, so it
looks the same on Windows and Mac) and the short WhatsApp caption that goes with it.

No renewal content, no PDF, no link — only the wish and the advisor's name.
"""
import html
import os

from customers import RELATION_WORDS

CARD_SIZE = 1080   # px, square: WhatsApp shows it full width without cropping


def _names(people: list) -> str:
    names = [p["name"] for p in people]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# Captions rotate so customers don't all get the same words: the choice depends on the person
# and the year — a different one every birthday, and neighbours on the same day differ.
# {name} the person, {who} "your son Arjun" (or just the name), {names} "Lakshmi and Arjun".
CAPTIONS = {
    "self": (
        "🎂 *Happy Birthday, {name}!*\n\nWishing you good health, happiness and a wonderful year ahead.",
        "🎉 *Many happy returns of the day, {name}!*\n\nMay this year bring you good health, joy and success in everything you do.",
        "🌟 *Happy Birthday, {name}!*\n\nMay your day be filled with happiness, and the year ahead with good health and peace.",
        "🎂 *Warm birthday wishes, {name}!*\n\nWishing you a healthy, happy and prosperous year ahead.",
        "🎈 *Happy Birthday, {name}!*\n\nHere's to good health, happy moments and many more celebrations with your loved ones.",
        "🌸 *Wishing you a very Happy Birthday, {name}!*\n\nMay God bless you with good health, happiness and peace always.",
        "✨ *Many happy returns, {name}!*\n\nThank you for your trust over the years. Wishing you a wonderful birthday and a healthy year ahead.",
        "🎂 *Happy Birthday, {name}!*\n\nMay this special day bring you lots of smiles, and the year ahead good health and happiness.",
    ),
    "family": (
        "🎂 *Happy Birthday to {name}!*\n\nWishing {who} good health, happiness and a wonderful year ahead. Please convey our warm wishes 🙏",
        "🎉 *Many happy returns of the day to {name}!*\n\nPlease convey our heartfelt wishes to {who} for a healthy and joyful year ahead 🙏",
        "🌟 *Birthday wishes for {name}!*\n\nWishing {who} a day full of happiness and a year full of good health. Do pass on our wishes 🙏",
        "🎈 *Happy Birthday, {name}!*\n\nOur warm wishes to {who}. May the year ahead bring good health, joy and success 🙏",
        "🌸 *Warm birthday wishes to {name}!*\n\nMay God bless {who} with good health and happiness always. Please convey our wishes 🙏",
        "✨ *Happy Birthday to {name}!*\n\nSending our best wishes to {who} for a wonderful birthday and a healthy year ahead 🙏",
    ),
    "many": (
        "🎂 *Happy Birthday!*\n\nWishing {names} good health, happiness and a wonderful year ahead 🙏",
        "🎉 *Many happy returns of the day!*\n\nWarm birthday wishes to {names}. May the year ahead bring good health and happiness 🙏",
        "🌟 *Birthday wishes for your family!*\n\nWishing {names} a wonderful birthday and a healthy, happy year ahead 🙏",
        "🎈 *Happy Birthday to {names}!*\n\nMay God bless them with good health, joy and peace always 🙏",
    ),
    "self_belated": (
        "🎂 *Belated Happy Birthday, {name}!*\n\nSorry we're a little late. Wishing you good health, happiness and a wonderful year ahead.",
        "🌟 *Belated birthday wishes, {name}!*\n\nHope you had a lovely day. Wishing you a healthy and happy year ahead.",
        "🎉 *Many happy returns, {name}!*\n\nA little late, but with warm wishes for good health and joy in the year ahead.",
    ),
    "family_belated": (
        "🎂 *Belated Happy Birthday to {name}!*\n\nHope it was a lovely day. Please convey our warm wishes to {who} for a healthy and happy year ahead 🙏",
        "🌟 *Belated birthday wishes for {name}!*\n\nA little late, but wishing {who} good health and happiness always 🙏",
    ),
    "many_belated": (
        "🎂 *Belated birthday wishes!*\n\nHope {names} had a lovely day. Wishing them good health and happiness in the year ahead 🙏",
        "🌟 *Many happy returns, a little late!*\n\nWarm wishes to {names} for a healthy and joyful year ahead 🙏",
    ),
}


def _pick(kind: str, people: list, year: int, used) -> str:
    """Start from this person's own choice for the year; if someone else today already got
    that caption, take the next one nobody has today (`used` is shared by one day's sends)."""
    import zlib
    options = CAPTIONS[kind]
    seed = "|".join(f"{p['name']}:{p.get('dob', '')}" for p in people) + f"|{year}"
    start = zlib.crc32(seed.encode()) % len(options)
    if used is None:
        return options[start]
    taken = {i for k, i in used if k == kind}
    if len(taken) >= len(options):            # everything used once today: start a new round
        used.difference_update({(k, i) for k, i in used if k == kind})
        taken = set()
    i = next((start + step) % len(options) for step in range(len(options)) if (start + step) % len(options) not in taken)
    used.add((kind, i))
    return options[i]


ROTATION = ("minimal", "botanical", "deco", "mandala", "midnight")   # every card design in turn


def pick_design(people: list, year: int = None, used: set = None) -> str:
    """The card design for this person this year — rotates like the captions, and people
    wished on the same day get different designs while there are designs left."""
    import zlib
    from datetime import date
    seed = "|".join(f"{p['name']}:{p.get('dob', '')}" for p in people) + f"|{year or date.today().year}|card"
    start = zlib.crc32(seed.encode()) % len(ROTATION)
    if used is None:
        return ROTATION[start]
    if len(used) >= len(ROTATION):
        used.clear()
    design = next(ROTATION[(start + i) % len(ROTATION)] for i in range(len(ROTATION))
                  if ROTATION[(start + i) % len(ROTATION)] not in used)
    used.add(design)
    return design


def caption(people: list, days_ago: int, advisor_name: str, advisor_company: str, year: int = None,
            used: set = None) -> str:
    """The WhatsApp caption under the card — one of several, chosen per person and year.
    'Happy Birthday, Ravi Kumar!' for the policyholder; 'Wishing your son Arjun …' for a
    family member (the card goes to the policyholder's number)."""
    from datetime import date
    year = year or date.today().year
    suffix = "_belated" if days_ago else ""
    sign = f"\n\n*{advisor_name}*"
    if not days_ago:
        return (f"🎂 *Happy Birthday, {_names(people)}!*\n\n"
                "Wishing you good health, happiness and a wonderful year ahead. 💐" + sign)
    if len(people) == 1:
        p = people[0]
        if p["relation"] in ("SELF", ""):
            return _pick("self" + suffix, people, year, used).format(name=p["name"]) + sign
        word = RELATION_WORDS.get(p["relation"])
        who = f"your {word} {p['name']}" if word else p["name"]
        return _pick("family" + suffix, people, year, used).format(name=p["name"], who=who) + sign
    return _pick("many" + suffix, people, year, used).format(names=_names(people)) + sign


FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "fonts")
_FONTS = (("CardScript", "GreatVibes.woff2", "normal"), ("CardSerif", "PlayfairDisplay.woff2", "normal"),
          ("CardItalic", "CormorantGaramond-Italic.woff2", "italic"), ("CardSans", "Montserrat.woff2", "normal"))

# Each theme: background, glow, gold foil, name colour, soft text colour
THEMES = {
    "midnight": {"bg": "#0b1424", "bg2": "#18294a", "glow": "rgba(233,196,106,.16)",
                 "name": "#fbf3e0", "soft": "#d9cdb4", "line": "#c9a24a"},
    "maroon":   {"bg": "#2a0710", "bg2": "#5a1222", "glow": "rgba(246,200,110,.18)",
                 "name": "#fff4e2", "soft": "#ecd3b8", "line": "#d4a845"},
    "emerald":  {"bg": "#062520", "bg2": "#0f4a3d", "glow": "rgba(233,196,106,.15)",
                 "name": "#f6f1e3", "soft": "#cfe0d6", "line": "#c9a24a"},
    "ivory":    {"bg": "#fbf5ea", "bg2": "#f3e2cf", "glow": "rgba(214,150,120,.18)",
                 "name": "#2f2420", "soft": "#6e5a50", "line": "#c08a5b"},
}
DEFAULT_THEME = "midnight"
GOLD = "linear-gradient(100deg,#9a6a1c 0%,#d9b24c 18%,#fff0b0 36%,#d4a437 52%,#f7df8e 70%,#a8741f 100%)"
ROSE_GOLD = "linear-gradient(100deg,#9c5b3c 0%,#d8957a 22%,#f6d1bd 40%,#c7805f 60%,#efb99c 78%,#8f5034 100%)"


def _font_faces() -> str:
    import base64
    out = []
    for family, file, style in _FONTS:
        try:
            with open(os.path.join(FONTS_DIR, file), "rb") as f:
                data = base64.b64encode(f.read()).decode()
        except FileNotFoundError:
            continue
        out.append(f"@font-face {{ font-family: '{family}'; font-style: {style}; font-weight: 100 900; "
                   f"src: url(data:font/woff2;base64,{data}) format('woff2'); }}")
    return "\n".join(out)


def _sparkle(x, y, size, opacity) -> str:
    """A small four-point gold star."""
    return (f"<svg class='sp' style='left:{x}px;top:{y}px;width:{size}px;height:{size}px;opacity:{opacity}' "
            "viewBox='0 0 24 24'><path d='M12 0 C13 8 16 11 24 12 C16 13 13 16 12 24 C11 16 8 13 0 12 "
            "C8 11 11 8 12 0Z' fill='url(#g)'/></svg>")


def _corner(rot: int, pos: str) -> str:
    """Gold flourish for one corner of the frame."""
    return (f"<svg class='corner' style='{pos};transform:rotate({rot}deg)' viewBox='0 0 120 120'>"
            "<path d='M4 116 V40 Q4 4 40 4 H116' fill='none' stroke='url(#g)' stroke-width='2.2'/>"
            "<path d='M16 116 V48 Q16 16 48 16 H116' fill='none' stroke='url(#g)' stroke-width='1' opacity='.7'/>"
            "<path d='M28 28 l7 -7 7 7 -7 7z' fill='url(#g)'/></svg>")


def card_html(people: list, days_ago: int, advisor_name: str, advisor_company: str,
              theme: str = DEFAULT_THEME) -> str:
    if theme in DESIGNS:
        return DESIGNS[theme](people, days_ago, advisor_name, advisor_company)
    t = THEMES.get(theme, THEMES[DEFAULT_THEME])
    foil = ROSE_GOLD if theme == "ivory" else GOLD
    n = len(people)
    name_size = 92 if n == 1 else 70 if n == 2 else 54
    names = "".join(f"<div class='name'>{html.escape(p['name'])}</div>" for p in people[:4])
    belated = "<div class='belated'>BELATED</div>" if days_ago else ""
    sparkles = "".join(_sparkle(*s) for s in ((150, 205, 34, .9), (905, 175, 26, .8), (880, 330, 16, .6),
                                              (190, 360, 14, .55), (120, 640, 20, .6), (930, 610, 30, .85),
                                              (845, 860, 18, .6), (230, 880, 14, .5), (540, 150, 18, .7)))
    company = f"<div class='company'>{html.escape(advisor_company)}</div>" if advisor_company else ""
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_font_faces()}
  html, body {{ margin: 0; width: {CARD_SIZE}px; height: {CARD_SIZE}px; }}
  body {{ position: relative; overflow: hidden; color: {t['name']};
         background: radial-gradient(ellipse 70% 60% at 50% 42%, {t['bg2']} 0%, {t['bg']} 100%); }}
  .glow {{ position: absolute; width: 760px; height: 760px; left: 160px; top: 110px; border-radius: 50%;
          background: radial-gradient(circle, {t['glow']} 0%, transparent 65%); }}
  .bokeh {{ position: absolute; border-radius: 50%; background: radial-gradient(circle, {t['glow']} 0%, transparent 70%); }}
  .frame {{ position: absolute; inset: 44px; border: 1.5px solid {t['line']}; opacity: .55; }}
  .corner {{ position: absolute; width: 120px; height: 120px; }}
  .sp {{ position: absolute; }}
  .content {{ position: absolute; inset: 110px 110px 250px; display: flex; flex-direction: column;
             align-items: center; justify-content: center; text-align: center; }}
  .belated {{ font-family: CardSans, sans-serif; font-size: 26px; letter-spacing: 12px; color: {t['soft']};
             margin-bottom: 4px; padding-left: 12px; }}
  .title {{ font-family: CardScript, cursive; font-size: 150px; line-height: 1.02; padding: 0 30px 14px;
           background: {foil}; -webkit-background-clip: text; background-clip: text; color: transparent;
           filter: drop-shadow(0 3px 6px rgba(0,0,0,.25)); }}
  .divider {{ display: flex; align-items: center; gap: 18px; margin: 4px 0 28px; }}
  .divider span {{ width: 150px; height: 1.5px; background: {foil}; }}
  .divider i {{ width: 12px; height: 12px; transform: rotate(45deg); background: {foil}; }}
  .name {{ font-family: CardSerif, Georgia, serif; font-weight: 600; font-size: {name_size}px; line-height: 1.18;
          letter-spacing: 1px; }}
  .wish {{ font-family: CardItalic, Georgia, serif; font-style: italic; font-size: 42px; line-height: 1.35;
          color: {t['soft']}; margin-top: 26px; }}
  .footer {{ position: absolute; left: 0; right: 0; bottom: 96px; text-align: center; }}
  .with {{ font-family: CardSans, sans-serif; font-size: 20px; letter-spacing: 7px; color: {t['soft']}; opacity: .85; }}
  .advisor {{ font-family: CardSerif, Georgia, serif; font-size: 34px; margin-top: 10px; letter-spacing: .5px;
             background: {foil}; -webkit-background-clip: text; background-clip: text; color: transparent; }}
  .company {{ font-family: CardSans, sans-serif; font-size: 18px; letter-spacing: 5px; color: {t['soft']};
             opacity: .75; margin-top: 6px; text-transform: uppercase; }}
</style></head><body>
  <svg width="0" height="0" style="position:absolute"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="{'#c7805f' if theme == 'ivory' else '#b8862b'}"/>
    <stop offset=".45" stop-color="{'#f6d1bd' if theme == 'ivory' else '#fbe9a6'}"/>
    <stop offset="1" stop-color="{'#9c5b3c' if theme == 'ivory' else '#a8741f'}"/></linearGradient></defs></svg>
  <div class="glow"></div>
  <div class="frame"></div>
  {_corner(0, "left:30px;top:30px")}{_corner(90, "right:30px;top:30px")}
  {_corner(180, "right:30px;bottom:30px")}{_corner(270, "left:30px;bottom:30px")}
  {sparkles}
  <div class="content">
    {belated}
    <div class="title">Happy Birthday</div>
    <div class="divider"><span></span><i></i><span></span></div>
    {names}
    <div class="wish">Wishing you good health, joy<br>and a wonderful year ahead</div>
  </div>
  <div class="footer">
    <div class="with">WITH WARM WISHES</div>
    <div class="advisor">{html.escape(advisor_name)}</div>
    {company}
  </div>
</body></html>"""


# ── More designs (research-led: minimal luxury, botanical watercolour, Art Deco, festive mandala) ──
import math


def _fit(name: str, base: int, width: int = 840, ratio: float = 0.56) -> int:
    """Font size so the longest name stays on one line."""
    return int(min(base, width / max(1, ratio * len(name))))


def _doc(css: str, body: str) -> str:
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{_font_faces()}"
            f"html,body{{margin:0;width:{CARD_SIZE}px;height:{CARD_SIZE}px}}body{{position:relative;overflow:hidden}}"
            f".abs{{position:absolute}}{css}</style></head><body>{body}</body></html>")


def _gold_defs(stops=("#9a6a1c", "#f3d98b", "#b8862b", "#fff0b0", "#a8741f"), gid="gd") -> str:
    st = "".join(f"<stop offset='{i / (len(stops) - 1):.2f}' stop-color='{c}'/>" for i, c in enumerate(stops))
    return (f"<svg width='0' height='0' class='abs'><defs><linearGradient id='{gid}' x1='0' y1='0' x2='1' y2='1'>"
            f"{st}</linearGradient></defs></svg>")


def _texts(people, days_ago, advisor_name, advisor_company):
    names = [html.escape(p["name"]) for p in people[:4]]
    longest = max((len(p["name"]) for p in people[:4]), default=8)
    return names, longest, ("Belated " if days_ago else ""), html.escape(advisor_name), html.escape(advisor_company or "")


def _branch(x, y, angle, length, leaves, scale, colours, flip=1) -> str:
    """A eucalyptus-style sprig: a curved stem with round leaves in pairs."""
    a = math.radians(angle)
    ex, ey = x + math.cos(a) * length, y + math.sin(a) * length
    cx, cy = (x + ex) / 2 + flip * math.sin(a) * length * .18, (y + ey) / 2 - flip * math.cos(a) * length * .18
    out = [f"<path d='M{x:.0f} {y:.0f} Q{cx:.0f} {cy:.0f} {ex:.0f} {ey:.0f}' stroke='#7d9a7a' stroke-width='{3 * scale:.1f}' fill='none'/>"]
    for i in range(1, leaves + 1):
        t = i / (leaves + 1)
        px = (1 - t) ** 2 * x + 2 * (1 - t) * t * cx + t * t * ex
        py = (1 - t) ** 2 * y + 2 * (1 - t) * t * cy + t * t * ey
        r = (26 - 12 * t) * scale
        for side in (-1, 1):
            ang = angle + side * 62
            lx, ly = px + math.cos(math.radians(ang)) * r * .9, py + math.sin(math.radians(ang)) * r * .9
            col = colours[(i + (side > 0)) % len(colours)]
            out.append(f"<ellipse cx='{lx:.0f}' cy='{ly:.0f}' rx='{r:.0f}' ry='{r * .78:.0f}' fill='{col}' "
                       f"opacity='.88' transform='rotate({ang:.0f} {lx:.0f} {ly:.0f})'/>")
    return "".join(out)


def _botanical(people, days_ago, advisor_name, advisor_company) -> str:
    names, longest, belated, adv, comp = _texts(people, days_ago, advisor_name, advisor_company)
    size = _fit(max(names, key=len), 92 if len(names) == 1 else 70)
    greens = ("#9db89a", "#7fa27f", "#b9cfb3", "#6f9472")
    # sprigs stay in the corners, clear of the words
    sprigs = (_branch(30, 40, 38, 300, 6, 1.0, greens) + _branch(20, 210, 8, 190, 4, .8, greens, -1)
              + _branch(1050, 1040, 218, 300, 6, 1.0, greens) + _branch(1060, 870, 188, 190, 4, .8, greens, -1))
    berries = "".join(f"<circle cx='{x}' cy='{y}' r='{r}' fill='#c98b7b' opacity='.9'/>"
                      for x, y, r in ((215, 120, 8), (233, 136, 6), (202, 143, 5), (865, 955, 8), (847, 940, 6), (878, 932, 5)))
    css = f"""
body{{background:#fbf7f0}}
.wash{{border-radius:50%;filter:blur(38px)}}
.paper{{inset:0;opacity:.35;mix-blend-mode:multiply}}
.content{{inset:150px 150px 240px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}}
.bel{{font-family:CardSans;font-size:24px;letter-spacing:12px;color:#a07a6a;padding-left:12px}}
.title{{font-family:CardScript;font-size:146px;line-height:1.02;padding:0 30px 12px;background:{ROSE_GOLD};
  -webkit-background-clip:text;background-clip:text;color:transparent}}
.name{{font-family:CardSerif;font-weight:600;font-size:{size}px;color:#3b2f2a;line-height:1.18;margin-top:16px}}
.wish{{font-family:CardItalic;font-style:italic;font-size:40px;color:#6f5d55;margin-top:22px;line-height:1.35}}
.foot{{left:0;right:0;bottom:84px;text-align:center}}
.with{{font-family:CardSans;font-size:19px;letter-spacing:7px;color:#9a8478}}
.adv{{font-family:CardSerif;font-size:34px;color:#8f5034;margin-top:8px}}
.co{{font-family:CardSans;font-size:17px;letter-spacing:5px;color:#a79286;margin-top:6px;text-transform:uppercase}}"""
    body = f"""
<div class='abs wash' style='left:-80px;top:-60px;width:520px;height:420px;background:#f2cfc4;opacity:.7'></div>
<div class='abs wash' style='left:620px;top:690px;width:520px;height:440px;background:#cfe0cb;opacity:.75'></div>
<div class='abs wash' style='left:700px;top:-40px;width:360px;height:300px;background:#f7e2c6;opacity:.6'></div>
<div class='abs wash' style='left:-60px;top:720px;width:360px;height:320px;background:#f6d8cf;opacity:.55'></div>
<svg class='abs paper' viewBox='0 0 1080 1080'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='2'/>
<feColorMatrix values='0 0 0 0 .55 0 0 0 0 .5 0 0 0 0 .45 0 0 0 .55 0'/></filter><rect width='1080' height='1080' filter='url(#n)'/></svg>
<svg class='abs' style='inset:0' viewBox='0 0 1080 1080'>{sprigs}{berries}</svg>
<div class='abs content'>{"<div class='bel'>BELATED</div>" if belated else ""}<div class='title'>Happy Birthday</div>
{"".join(f"<div class='name'>{n}</div>" for n in names)}
<div class='wish'>Wishing you good health, joy<br>and a wonderful year ahead</div></div>
<div class='abs foot'><div class='with'>WITH WARM WISHES</div><div class='adv'>{adv}</div>{f"<div class='co'>{comp}</div>" if comp else ""}</div>"""
    return _doc(css, body)


def _minimal(people, days_ago, advisor_name, advisor_company) -> str:
    names, longest, belated, adv, comp = _texts(people, days_ago, advisor_name, advisor_company)
    size = _fit(" ".join(names), 30, 820, 0.62)
    css = f"""
body{{background:radial-gradient(ellipse at 50% 40%,#fdfaf4 0%,#f3ece0 100%)}}
.ring{{left:250px;top:110px;width:580px;height:580px}}
.content{{left:0;right:0;top:222px;text-align:center}}
.bel{{font-family:CardSans;font-size:22px;letter-spacing:12px;color:#a38b6d;padding-left:12px;margin-bottom:6px}}
.title{{font-family:CardScript;font-size:150px;line-height:1.0;display:inline-block;padding:0 30px 16px;background:{GOLD};
  -webkit-background-clip:text;background-clip:text;color:transparent}}
.names{{font-family:CardSans;font-size:{size}px;letter-spacing:9px;color:#2d2620;margin-top:44px;text-transform:uppercase;padding-left:9px}}
.wish{{font-family:CardItalic;font-style:italic;font-size:38px;color:#7a6a5a;margin-top:150px;line-height:1.35}}
.foot{{left:0;right:0;bottom:70px;text-align:center;font-family:CardSans;font-size:18px;letter-spacing:6px;color:#9b8a76}}
.foot b{{font-family:CardSerif;font-weight:500;font-size:30px;letter-spacing:.5px;color:#8a6a2c;display:block;margin:8px 0 4px}}"""
    body = f"""{_gold_defs()}
<svg class='abs ring' viewBox='0 0 600 600'><circle cx='300' cy='300' r='290' fill='none' stroke='url(#gd)' stroke-width='2.5'/>
<circle cx='300' cy='300' r='274' fill='none' stroke='url(#gd)' stroke-width='.8' opacity='.6'/>
<path d='M300 2 l8 8 -8 8 -8 -8z' fill='url(#gd)'/><path d='M300 582 l8 8 -8 8 -8 -8z' fill='url(#gd)'/></svg>
<div class='abs content'>{"<div class='bel'>BELATED</div>" if belated else ""}<div class='title'>Happy<br>Birthday</div>
<div class='names'>{" &nbsp;·&nbsp; ".join(names)}</div>
<div class='wish'>Wishing you good health, joy<br>and a wonderful year ahead</div></div>
<div class='abs foot'>WITH WARM WISHES<b>{adv}</b>{comp.upper()}</div>"""
    return _doc(css, body)


def _deco(people, days_ago, advisor_name, advisor_company) -> str:
    names, longest, belated, adv, comp = _texts(people, days_ago, advisor_name, advisor_company)
    size = _fit(max(names, key=len), 112 if len(names) == 1 else 84, 860, 0.45)
    rays = "".join(
        f"<line x1='540' y1='360' x2='{540 + math.cos(math.radians(a)) * (300 if i % 2 else 230):.0f}' "
        f"y2='{360 - math.sin(math.radians(a)) * (300 if i % 2 else 230):.0f}' stroke='url(#gd)' stroke-width='{1.6 if i % 2 else 1}'/>"
        for i, a in enumerate(range(15, 166, 6)))
    arcs = "".join(f"<path d='M{540 - r} 360 A{r} {r} 0 0 1 {540 + r} 360' fill='none' stroke='url(#gd)' stroke-width='1.2' opacity='.8'/>"
                   for r in (110, 150))
    frame = ("<path d='M80 50 H1000 V80 H1030 V1000 H1000 V1030 H80 V1000 H50 V80 H80 Z' fill='none' stroke='url(#gd)' stroke-width='2'/>"
             "<path d='M98 68 H982 V98 H1012 V982 H982 V1012 H98 V982 H68 V98 H98 Z' fill='none' stroke='url(#gd)' stroke-width='.8' opacity='.7'/>")
    css = f"""
body{{background:radial-gradient(ellipse at 50% 35%,#1d1d22 0%,#09090b 75%)}}
.content{{left:0;right:0;top:395px;text-align:center}}
.title{{font-family:CardSerif;font-weight:600;font-size:64px;letter-spacing:16px;padding-left:16px;background:{GOLD};
  -webkit-background-clip:text;background-clip:text;color:transparent}}
.bel{{font-family:CardSans;font-size:22px;letter-spacing:12px;color:#bfa36a;margin-bottom:10px;padding-left:12px}}
.div{{display:flex;justify-content:center;align-items:center;gap:14px;margin:26px 0 8px}}
.div span{{width:120px;height:1.5px;background:{GOLD}}}.div i{{width:14px;height:14px;transform:rotate(45deg);border:1.5px solid #d4a437}}
.name{{font-family:CardScript;font-size:{size}px;line-height:1.1;padding:0 30px;background:{GOLD};
  -webkit-background-clip:text;background-clip:text;color:transparent}}
.wish{{font-family:CardItalic;font-style:italic;font-size:38px;color:#d8cdb6;margin-top:18px;line-height:1.35}}
.foot{{left:0;right:0;bottom:96px;text-align:center}}
.with{{font-family:CardSans;font-size:18px;letter-spacing:8px;color:#a8957a}}
.adv{{font-family:CardSerif;font-size:32px;letter-spacing:3px;margin-top:8px;color:#e8cf8a;text-transform:uppercase}}
.co{{font-family:CardSans;font-size:16px;letter-spacing:6px;color:#8f826e;margin-top:6px;text-transform:uppercase}}"""
    body = f"""{_gold_defs()}<svg class='abs' style='inset:0' viewBox='0 0 1080 1080'>{frame}{rays}{arcs}
<circle cx='540' cy='360' r='60' fill='#0e0e10' stroke='url(#gd)' stroke-width='2'/><path d='M540 330 l14 30 -14 30 -14 -30z' fill='url(#gd)'/></svg>
<div class='abs content'>{"<div class='bel'>BELATED</div>" if belated else ""}<div class='title'>HAPPY BIRTHDAY</div>
<div class='div'><span></span><i></i><span></span></div>
{"".join(f"<div class='name'>{n}</div>" for n in names)}
<div class='wish'>Wishing you good health, joy<br>and a wonderful year ahead</div></div>
<div class='abs foot'><div class='with'>WITH WARM WISHES</div><div class='adv'>{adv}</div>{f"<div class='co'>{comp}</div>" if comp else ""}</div>"""
    return _doc(css, body)


def _mandala(people, days_ago, advisor_name, advisor_company) -> str:
    names, longest, belated, adv, comp = _texts(people, days_ago, advisor_name, advisor_company)
    size = _fit(max(names, key=len), 90 if len(names) == 1 else 68)
    rings = []
    for count, r, rx, ry, op in ((12, 120, 26, 58, .9), (16, 205, 22, 60, .75), (24, 290, 18, 52, .6), (32, 370, 14, 40, .45)):
        for k in range(count):
            a = 360 / count * k
            x, y = 540 + math.cos(math.radians(a)) * r, 540 + math.sin(math.radians(a)) * r
            rings.append(f"<ellipse cx='{x:.0f}' cy='{y:.0f}' rx='{rx}' ry='{ry}' fill='none' stroke='url(#gd)' "
                         f"stroke-width='1.6' opacity='{op}' transform='rotate({a + 90:.0f} {x:.0f} {y:.0f})'/>")
    dots = "".join(f"<circle cx='{540 + math.cos(math.radians(a)) * 430:.0f}' cy='{540 + math.sin(math.radians(a)) * 430:.0f}' r='4' fill='url(#gd)' opacity='.5'/>"
                   for a in range(0, 360, 8))
    circles = "".join(f"<circle cx='540' cy='540' r='{r}' fill='none' stroke='url(#gd)' stroke-width='1' opacity='.5'/>" for r in (78, 165, 250, 335, 410))
    garland = "".join(
        f"<line x1='{x}' y1='0' x2='{x}' y2='{h}' stroke='#d4a437' stroke-width='1.2' opacity='.8'/>"
        f"<circle cx='{x}' cy='{h}' r='11' fill='{c}'/><path d='M{x - 7} {h + 10} L{x} {h + 30} L{x + 7} {h + 10}Z' fill='#d4a437'/>"
        for x, h, c in ((90, 70, "#f29a2e"), (180, 110, "#f6c445"), (270, 80, "#f29a2e"), (810, 80, "#f29a2e"),
                        (900, 110, "#f6c445"), (990, 70, "#f29a2e")))
    css = f"""
body{{background:radial-gradient(circle at 50% 50%,#6b1426 0%,#3a0812 60%,#24040b 100%)}}
.mandala{{inset:0;opacity:.35}}
.content{{inset:160px 120px 240px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}}
.bel{{font-family:CardSans;font-size:24px;letter-spacing:12px;color:#f0cf8f;padding-left:12px}}
.title{{font-family:CardScript;font-size:150px;line-height:1.02;padding:0 30px 12px;background:{GOLD};
  -webkit-background-clip:text;background-clip:text;color:transparent;filter:drop-shadow(0 4px 10px rgba(0,0,0,.45))}}
.name{{font-family:CardSerif;font-weight:600;font-size:{size}px;color:#fff3dc;line-height:1.18;margin-top:14px;
  text-shadow:0 3px 12px rgba(0,0,0,.5)}}
.wish{{font-family:CardItalic;font-style:italic;font-size:40px;color:#f1d9b8;margin-top:22px;line-height:1.35}}
.foot{{left:0;right:0;bottom:84px;text-align:center}}
.with{{font-family:CardSans;font-size:19px;letter-spacing:7px;color:#e6c79a}}
.adv{{font-family:CardSerif;font-size:34px;color:#f3d98b;margin-top:8px}}
.co{{font-family:CardSans;font-size:17px;letter-spacing:5px;color:#d8b896;margin-top:6px;text-transform:uppercase}}"""
    body = f"""{_gold_defs()}<svg class='abs mandala' viewBox='0 0 1080 1080'>{circles}{"".join(rings)}{dots}</svg>
<svg class='abs' style='inset:0' viewBox='0 0 1080 1080'>{garland}
<rect x='40' y='40' width='1000' height='1000' fill='none' stroke='url(#gd)' stroke-width='1.6' opacity='.7'/></svg>
<div class='abs content'>{"<div class='bel'>BELATED</div>" if belated else ""}<div class='title'>Happy Birthday</div>
{"".join(f"<div class='name'>{n}</div>" for n in names)}
<div class='wish'>Wishing you good health, joy<br>and a wonderful year ahead</div></div>
<div class='abs foot'><div class='with'>WITH WARM WISHES</div><div class='adv'>{adv}</div>{f"<div class='co'>{comp}</div>" if comp else ""}</div>"""
    return _doc(css, body)


DESIGNS = {"botanical": _botanical, "minimal": _minimal, "deco": _deco, "mandala": _mandala}


def render(html_text: str, out_path: str, chrome_path: str):
    """Draw the card into a PNG with a headless Chrome (the one the automation already uses)."""
    from playwright.sync_api import sync_playwright
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome_path, headless=True)
        try:
            page = browser.new_page(viewport={"width": CARD_SIZE, "height": CARD_SIZE})
            page.set_content(html_text, wait_until="load")
            page.evaluate("document.fonts.ready")
            page.screenshot(path=out_path, type="png")
        finally:
            browser.close()
    return out_path
