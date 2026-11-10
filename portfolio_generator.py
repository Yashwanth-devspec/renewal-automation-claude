"""
portfolio_generator.py — Generates a standalone, executive customer health insurance
portfolio statement for VIP clients and families. Designed for first-time customer
clarity, authentic Star Health branding, and trusted advisor advisory backing.
"""
from __future__ import annotations
import os
import re
import html
import base64
import urllib.parse
from datetime import datetime
from typing import List, Dict, Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def _get_plan_meta(pt: str) -> dict:
    pt_norm = pt.upper().replace(" ", "").replace("_", "").replace("-", "")
    if "SUPERSURPLUS" in pt_norm or pt_norm == "SS" or "TOPUP" in pt_norm:
        return {
            "label": "Super Surplus (Top-Up)",
            "full_name": "Super Surplus Insurance (Top-Up)",
            "badge_class": "badge-topup",
            "color": "purple",
            "desc": "High-sum coverage for major hospitalizations at minimal cost",
        }
    elif "COMPREHENSIVE" in pt_norm or pt_norm == "COMP":
        return {
            "label": "Primary Base Cover",
            "full_name": "Star Comprehensive Health Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Complete cashless hospitalization, pre/post care, and health checkups",
        }
    elif "OPTIMA" in pt_norm or pt_norm == "FHO":
        return {
            "label": "Primary Base Cover",
            "full_name": "Family Health Optima Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Comprehensive family floater covering medical emergencies",
        }
    elif "ASSURE" in pt_norm:
        return {
            "label": "Primary Base Cover",
            "full_name": "Star Health Assure Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Advanced healthcare shield with enhanced bonus protection",
        }
    elif "PREMIER" in pt_norm:
        return {
            "label": "Primary Base Cover",
            "full_name": "Star Premier Health Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Executive healthcare shield with zero room rent capping",
        }
    else:
        name = pt.title() if pt else "Health Insurance Policy"
        return {
            "label": "Primary Health Cover",
            "full_name": name,
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Active cashless hospitalization health insurance policy",
        }

def _fmt_currency(val) -> str:
    """Format a number as Indian currency string with commas."""
    try:
        n = int(str(val).replace(",", "").replace("₹", "").strip())
        s = str(n)
        if len(s) <= 3:
            return s
        result = s[-3:]
        s = s[:-3]
        while s:
            result = s[-2:] + "," + result if len(s) > 2 else s + "," + result
            s = s[:-2]
        return result
    except:
        return str(val)

def _parse_premium(val) -> int:
    try:
        return int(str(val).replace(",", "").replace("₹", "").strip())
    except:
        return 0

def _parse_sum(val) -> int:
    try:
        return int(str(val).replace(",", "").replace("₹", "").strip())
    except:
        return 0

def _initials(name: str) -> str:
    parts = name.split()
    skip = {"MR.", "MRS.", "MS.", "DR.", "MR", "MRS", "MS", "DR"}
    meaningful = [p for p in parts if p.upper() not in skip]
    if len(meaningful) >= 2:
        return meaningful[0][0].upper() + meaningful[-1][0].upper()
    elif meaningful:
        return meaningful[0][:2].upper()
    return "??"

def _format_title(raw_title: str) -> str:
    """Capitalize properly for professional executive display."""
    t = raw_title.strip()
    if not t:
        return "Family Health Protection Portfolio"
    if t.islower():
        # Title case small words sensibly
        return re.sub(r"[A-Za-z]+('[A-Za-z]+)?", lambda mo: mo.group(0).capitalize(), t)
    return t

def _load_asset_b64(filename: str, mime: str) -> str:
    path = os.path.join(BASE_DIR, filename)
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                data = base64.b64encode(f.read()).decode("ascii")
                return f"data:{mime};base64,{data}"
        except Exception:
            pass
    return ""

AVATAR_COLORS = [
    ("from-blue-700", "to-indigo-800", "text-white"),
    ("from-slate-700", "to-slate-900", "text-amber-300"),
    ("from-purple-700", "to-indigo-900", "text-white"),
    ("from-amber-600", "to-orange-600", "text-white"),
    ("from-teal-700", "to-cyan-800", "text-white"),
    ("from-rose-700", "to-pink-800", "text-white"),
]

def generate_portfolio_html(
    rows: List[Dict[str, Any]],
    title: str,
    advisor_name: str = "N. SHIVA",
    advisor_phone: str = "9876543210",
    advisor_email: str = "advisor@example.com",
    advisor_office: str = "\"LAXMI NILAYAM\", Behind Karnataka Bank Gvt Road, SINDHANUR, Dist. Raichur",
    advisor_credentials: str = "LIC Premium Point · LIC (MDRT) Agent · Star Health Insurance Specialist"
) -> str:
    """
    Generate a standalone portfolio HTML for the given policy rows and title.
    All styles, scripts, and branding elements are fully self-contained.
    """
    # Clean phone numbers
    digits = re.sub(r"\D", "", str(advisor_phone))
    ten = digits[-10:] if len(digits) >= 10 else "9876543210"
    adv_wa = f"91{ten}"
    adv_phone_disp = f"+91 {ten}"

    # Assets
    star_logo_b64 = _load_asset_b64("star_logo.png", "image/png")
    advisor_photo_b64 = _load_asset_b64("advisor_photo.webp", "image/webp")

    # Group rows by insured member name
    members: Dict[str, List[Dict]] = {}
    for row in rows:
        name = str(row.get("name", "")).strip().upper()
        if name not in members:
            members[name] = []
        members[name].append(row)

    total_premium = sum(_parse_premium(r.get("premium", 0)) for r in rows)
    total_cover = sum(_parse_sum(r.get("sum_insured", 0)) for r in rows)
    num_members = len(members)
    num_policies = len(rows)

    # Earliest due date
    due_dates = []
    for r in rows:
        try:
            d = datetime.strptime(str(r.get("expiry_date", "")).strip(), "%d-%m-%Y")
            due_dates.append(d)
        except:
            pass
    due_date_str = due_dates[0].strftime("%d-%b-%Y") if due_dates else "—"

    # Humanized cover display (Cr / Lakhs)
    if total_cover >= 10000000:
        cover_display = f"₹{total_cover/10000000:.2f} Cr".rstrip("0").rstrip(".")
    elif total_cover >= 100000:
        cover_display = f"₹{total_cover/100000:.1f} L".rstrip("0").rstrip(".")
    else:
        cover_display = f"₹{_fmt_currency(total_cover)}"

    formatted_title = _format_title(title)
    title_escaped = html.escape(formatted_title)
    current_year = datetime.now().year

    # 1-Click WhatsApp Renewal Link with personalized prefilled message
    wa_msg = (
        f"Hello Shiva Sir, please assist with renewing our family health insurance portfolio for {formatted_title}. "
        f"Total Premium: ₹{_fmt_currency(total_premium)} ({num_policies} {'policy' if num_policies == 1 else 'policies'}, Due: {due_date_str}). "
        f"Please share the payment link / QR code."
    )
    wa_renewal_url = f"https://wa.me/{adv_wa}?text={urllib.parse.quote(wa_msg)}"

    # Member Breakdown & Table Rows
    member_sections_html = ""
    compact_rows_html = ""
    row_counter = 0

    for idx, (member_name, member_rows) in enumerate(members.items()):
        color = AVATAR_COLORS[idx % len(AVATAR_COLORS)]
        inits = _initials(member_name)
        member_premium = sum(_parse_premium(r.get("premium", 0)) for r in member_rows)
        member_cover = sum(_parse_sum(r.get("sum_insured", 0)) for r in member_rows)
        member_cover_disp = f"₹{_fmt_currency(member_cover)}"
        member_dob = str(member_rows[0].get("dob", "")).strip()
        member_mobile = str(member_rows[0].get("mobile", "")).strip()
        num_m_policies = len(member_rows)

        policy_cards_html = ""
        for row in member_rows:
            pt = str(row.get("product_type", "")).strip()
            meta = _get_plan_meta(pt)
            is_topup = meta["color"] == "purple"
            prem = _parse_premium(row.get("premium", 0))
            sum_ins = _parse_sum(row.get("sum_insured", 0))
            policy_no = html.escape(str(row.get("policy_no", "")).strip())
            due = html.escape(str(row.get("expiry_date", "")).strip())

            border_color = "border-purple-200/80 from-purple-50/40" if is_topup else "border-blue-200/80 from-blue-50/40"
            hover_color = "hover:border-purple-400" if is_topup else "hover:border-blue-400"
            pay_color = "text-purple-700 hover:text-purple-900" if is_topup else "text-blue-700 hover:text-blue-900"
            sum_color = "text-purple-950 font-black" if is_topup else "text-blue-950 font-black"

            policy_cards_html += f"""
          <div class="rounded-xl border {border_color} bg-gradient-to-b to-white p-4 flex flex-col justify-between {hover_color} transition shadow-sm">
            <div>
              <div class="flex items-center justify-between">
                <span class="{meta['badge_class']} px-2.5 py-0.5 rounded text-[11px] font-bold uppercase tracking-wider">{meta['label']}</span>
                <span class="text-xs font-bold text-slate-900">₹{_fmt_currency(prem)} <span class="text-[10px] font-normal text-slate-500">/ yr</span></span>
              </div>
              <h4 class="font-bold text-slate-900 text-sm mt-2">{meta['full_name']}</h4>
              <p class="text-[11px] text-slate-500 mt-0.5">{meta['desc']}</p>

              <div class="mt-3 text-xs text-slate-600 space-y-1.5 bg-slate-50/80 p-2.5 rounded-lg border border-slate-100">
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Policy Number:</span>
                  <div class="flex items-center gap-1.5">
                    <code class="font-mono font-bold text-slate-900 text-xs">{policy_no}</code>
                    <button onclick="copyText('{policy_no}', this)" class="text-slate-400 hover:text-blue-600 transition" title="Copy Policy Number">
                      <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"/></svg>
                    </button>
                  </div>
                </div>
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Sum Insured:</span>
                  <span class="{sum_color}">₹{_fmt_currency(sum_ins)}</span>
                </div>
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Renewal Due Date:</span>
                  <span class="font-semibold text-rose-700">{due}</span>
                </div>
              </div>
            </div>

            <div class="mt-4 pt-3 border-t border-slate-100 flex items-center justify-between">
              <span class="text-[11px] text-slate-500 font-medium">{'High-sum catastrophic buffer' if is_topup else 'Cashless network cover'}</span>
              <span class="inline-flex items-center gap-1.5 text-[11px] font-bold text-emerald-700 bg-emerald-50 px-2.5 py-0.5 rounded-full border border-emerald-200">
                <span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span> Active · Protected
              </span>
            </div>
          </div>"""

            # Compact table row
            row_counter += 1
            bg = " bg-slate-50/60" if idx % 2 == 1 else ""
            compact_rows_html += f"""
            <tr class="hover:bg-slate-50/80{bg}">
              <td class="py-3 px-4 text-center font-medium text-slate-400">{row_counter}</td>
              <td class="font-bold text-slate-900 px-4">{html.escape(member_name.title())}</td>
              <td class="px-4 font-medium text-slate-800">{meta['full_name']}</td>
              <td class="font-mono text-slate-700 px-4 font-semibold">{policy_no}</td>
              <td class="text-right font-black text-slate-900 px-4">₹{_fmt_currency(sum_ins)}</td>
              <td class="text-center font-semibold text-rose-700 px-4">{due}</td>
              <td class="text-right font-bold text-slate-900 px-4">₹{_fmt_currency(prem)}</td>
              <td class="text-center px-4">
                <span class="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200">
                  <span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span> Active
                </span>
              </td>
            </tr>"""

        member_sections_html += f"""
      <section class="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden hover:border-slate-300 transition-all">
        <div class="px-6 py-4 bg-slate-50/90 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="flex items-center gap-3.5">
            <div class="w-11 h-11 rounded-xl bg-gradient-to-tr {color[0]} {color[1]} {color[2]} font-black flex items-center justify-center text-sm shadow-sm">{inits}</div>
            <div>
              <div class="flex items-center gap-2">
                <h3 class="text-base font-bold text-slate-900">{html.escape(member_name.title())}</h3>
                <span class="px-2 py-0.5 rounded text-[11px] font-semibold bg-blue-50 text-blue-700 border border-blue-200">{num_m_policies} {'Policy' if num_m_policies==1 else 'Policies'}</span>
              </div>
              <div class="text-xs text-slate-500 flex items-center gap-3 mt-0.5">
                {'<span>DOB: <strong class="text-slate-700 font-medium">' + html.escape(member_dob) + '</strong></span><span>•</span>' if member_dob else ''}
                <span>Mobile: <strong class="text-slate-700 font-medium">+91 {html.escape(member_mobile)}</strong></span>
              </div>
            </div>
          </div>
          <div class="text-left sm:text-right">
            <div class="text-xs text-slate-500 font-medium">Individual Protection: <strong class="text-slate-900 font-bold">{member_cover_disp}</strong></div>
            <div class="text-lg font-black text-slate-900">₹{_fmt_currency(member_premium)} <span class="text-xs font-normal text-slate-500">per year</span></div>
          </div>
        </div>
        <div class="p-6 grid grid-cols-1 md:grid-cols-2 gap-4">{policy_cards_html}</div>
      </section>"""

    # Logo HTML
    if star_logo_b64:
        logo_html = f'<img src="{star_logo_b64}" alt="Star Health Insurance" class="h-9 w-auto object-contain" />'
    else:
        logo_html = """
        <div class="flex items-center gap-2.5">
          <svg class="h-8 w-8 text-blue-700" viewBox="0 0 24 24" fill="currentColor">
            <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"/>
          </svg>
          <div class="flex flex-col">
            <span class="font-black text-sm tracking-tight text-blue-900">STAR HEALTH</span>
            <span class="text-[9px] font-bold text-slate-500 tracking-wider uppercase">Health Insurance Specialist</span>
          </div>
        </div>"""

    # Advisor Photo HTML
    if advisor_photo_b64:
        photo_html = f"""
        <div class="relative shrink-0">
          <img src="{advisor_photo_b64}" alt="{advisor_name}" class="w-24 h-28 sm:w-28 sm:h-32 rounded-xl object-cover shadow-md border-2 border-white/20" />
          <span class="absolute -bottom-2 -right-2 px-2 py-0.5 rounded-full bg-emerald-500 text-slate-950 font-bold text-[10px] shadow">Verified</span>
        </div>"""
    else:
        photo_html = f"""
        <div class="w-20 h-24 rounded-xl bg-gradient-to-tr from-amber-500 to-amber-300 font-black flex items-center justify-center text-slate-950 text-2xl shadow-md border-2 border-white/20 shrink-0">
          NS
        </div>"""

    html_out = f"""<!DOCTYPE html>
<html lang="en" class="h-full">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
  <title>Health Insurance Statement | {title_escaped}</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800;900&display=swap" rel="stylesheet">
  <style>
    body {{
      font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif;
      -webkit-font-smoothing: antialiased;
      background-color: #F8FAFC;
    }}
    .hero-gradient {{
      background: radial-gradient(130% 130% at 50% 0%, #0c1427 0%, #060913 100%);
    }}
    .glass-card {{
      background: rgba(255, 255, 255, 0.04);
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      border: 1px solid rgba(255, 255, 255, 0.09);
    }}
    .badge-base {{ background: #EEF2FF; color: #3730A3; border: 1px solid #C7D2FE; }}
    .badge-topup {{ background: #FDF4FF; color: #86198F; border: 1px solid #F5D0FE; }}
    @media print {{
      .no-print {{ display: none !important; }}
      body {{ background: white !important; color: black !important; }}
    }}
  </style>
</head>
<body class="text-slate-900 min-h-screen flex flex-col">

  <!-- Top Verified Navbar with Official Star Health Logo -->
  <nav class="sticky top-0 z-50 bg-white/95 backdrop-blur-md border-b border-slate-200">
    <div class="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
      <div class="flex items-center gap-3">
        {logo_html}
        <div class="hidden sm:flex flex-col border-l border-slate-200 pl-3">
          <div class="flex items-center gap-2">
            <span class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
              Verified Agency
            </span>
            <span class="text-[11px] font-medium text-slate-500">Licenced Insurance Advisory</span>
          </div>
          <div class="text-[11px] text-slate-700 font-semibold">{advisor_name} · Sindhanur Desk</div>
        </div>
      </div>

      <div class="flex items-center gap-2.5 no-print">
        <a href="{wa_renewal_url}" target="_blank" class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-emerald-300 text-xs font-bold text-emerald-800 bg-emerald-50 hover:bg-emerald-100 transition shadow-sm">
          <svg class="w-3.5 h-3.5 text-emerald-600" fill="currentColor" viewBox="0 0 24 24"><path d="M12.031 6.172c-3.181 0-5.767 2.586-5.768 5.766-.001 1.298.38 2.27 1.019 3.287l-.582 2.128 2.182-.573c.978.58 1.911.928 3.145.929 3.178 0 5.767-2.587 5.768-5.766.001-3.187-2.575-5.77-5.764-5.771zm3.392 8.244c-.144.405-.837.774-1.17.824-.299.045-.677.063-1.092-.069-.252-.08-.575-.187-.988-.365-1.739-.751-2.874-2.502-2.961-2.617-.087-.116-.708-.94-.708-1.793s.448-1.273.607-1.446c.159-.173.346-.217.462-.217l.332.006c.106.005.249-.04.39.298.144.347.491 1.2.534 1.287.043.087.072.188.014.304-.058.116-.087.188-.173.289l-.26.304c-.087.086-.177.18-.076.354.101.174.449.741.964 1.201.662.591 1.221.774 1.394.86.174.086.276.072.376-.043.101-.116.433-.506.549-.68.116-.173.231-.145.39-.086s1.011.477 1.184.564.289.13.332.202c.045.072.045.419-.099.824z"/></svg>
          WhatsApp Advisor
        </a>
        <button onclick="window.print()" class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition shadow-sm">
          <svg class="w-3.5 h-3.5 text-slate-500" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 17h2a2 2 0 002-2v-4a2 2 0 00-2-2H5a2 2 0 00-2 2v4a2 2 0 002 2h2m2 4h6a2 2 0 002-2v-4a2 2 0 00-2-2H9a2 2 0 00-2 2v4a2 2 0 002 2zm8-12V5a2 2 0 00-2-2H9a2 2 0 00-2 2v4h10z"/></svg>
          Print PDF
        </button>
      </div>
    </div>
  </nav>

  <!-- Executive Hero Header -->
  <header class="hero-gradient text-white pt-10 pb-20 px-4 sm:px-6 relative overflow-hidden">
    <div class="absolute inset-0 bg-[linear-gradient(to_right,#1e293b12_1px,transparent_1px),linear-gradient(to_bottom,#1e293b12_1px,transparent_1px)] bg-[size:24px_24px] pointer-events-none"></div>

    <div class="max-w-6xl mx-auto relative z-10">
      <div class="flex flex-col lg:flex-row lg:items-end justify-between gap-6 pb-8 border-b border-slate-800/80">
        <div class="space-y-3">
          <div class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-blue-500/10 border border-blue-400/20 text-blue-300 text-xs font-semibold tracking-wide">
            <span class="w-2 h-2 rounded-full bg-blue-400 animate-pulse"></span>
            ANNUAL HEALTH PROTECTION PORTFOLIO · {current_year}–{current_year + 1}
          </div>
          <h1 class="text-3xl sm:text-4xl lg:text-5xl font-black tracking-tight text-white capitalize">{title_escaped}</h1>
          <p class="text-sm sm:text-base text-slate-300 max-w-2xl leading-relaxed">
            Consolidated family health insurance portfolio covering all active policies with complete cashless hospitalisation protection across India.
          </p>
        </div>

        <div class="glass-card rounded-2xl p-4 sm:p-5 min-w-[280px]">
          <div class="text-[11px] font-bold uppercase tracking-widest text-amber-400">Chief Insurance Advisor</div>
          <div class="text-xl font-bold text-white mt-1">{advisor_name}</div>
          <div class="text-xs text-slate-300 mt-0.5">LIC &amp; Star Health Senior Advisory</div>
          <div class="mt-3 pt-3 border-t border-slate-700/60 flex items-center justify-between">
            <a href="tel:{adv_phone_disp}" class="text-sm font-bold text-amber-300 hover:text-amber-200">{adv_phone_disp}</a>
            <span class="text-[10px] uppercase font-bold text-slate-400">Direct Helpline</span>
          </div>
        </div>
      </div>

      <!-- 4 Key Metrics Cards -->
      <div class="grid grid-cols-2 lg:grid-cols-4 gap-3.5 sm:gap-4 mt-8">
        <div class="glass-card rounded-2xl p-5 border-cyan-400/20 bg-cyan-500/[0.03]">
          <div class="text-xs font-medium text-slate-400">Total Family Health Cover</div>
          <div class="text-2xl sm:text-3xl font-black text-white mt-1">{cover_display}</div>
          <div class="text-[11px] text-cyan-400 mt-1.5 flex items-center gap-1 font-medium">
            <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
            14,000+ Cashless Network Hospitals
          </div>
        </div>

        <div class="glass-card rounded-2xl p-5 border-amber-400/25 bg-amber-500/[0.05]">
          <div class="text-xs font-medium text-amber-300/90">Total Premium Due</div>
          <div class="text-2xl sm:text-3xl font-black text-amber-400 mt-1">₹{_fmt_currency(total_premium)}</div>
          <div class="text-[11px] text-slate-400 mt-1.5">Includes 18% GST · All {num_policies} Policies</div>
        </div>

        <div class="glass-card rounded-2xl p-5">
          <div class="text-xs font-medium text-slate-400">Insured Family Members</div>
          <div class="text-2xl sm:text-3xl font-black text-white mt-1">{num_members} {'Member' if num_members == 1 else 'Members'}</div>
          <div class="text-[11px] text-slate-400 mt-1.5">Primary Comprehensive + Top-Ups</div>
        </div>

        <div class="glass-card rounded-2xl p-5 border-rose-400/25 bg-rose-500/[0.05]">
          <div class="text-xs font-medium text-rose-300/90">Renewal Due Date</div>
          <div class="text-2xl sm:text-3xl font-black text-rose-400 mt-1">{due_date_str}</div>
          <div class="text-[11px] text-rose-300/80 mt-1.5 font-medium">Grace Period &amp; Bonus Protected</div>
        </div>
      </div>
    </div>
  </header>

  <!-- Main Body Content -->
  <main class="max-w-6xl mx-auto px-4 sm:px-6 -mt-8 relative z-20 flex-1 pb-16 space-y-6">

    <!-- Explainer Callout Strip for First-Time Users -->
    <div class="bg-gradient-to-r from-blue-900 to-indigo-950 rounded-2xl p-4 sm:p-5 text-white shadow-md border border-blue-800/60">
      <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div class="flex items-start gap-3">
          <div class="w-8 h-8 rounded-lg bg-blue-500/20 border border-blue-400/30 flex items-center justify-center text-blue-300 shrink-0 mt-0.5">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
          </div>
          <div>
            <h4 class="font-bold text-sm text-white">How Family Renewal Works</h4>
            <p class="text-xs text-blue-200 mt-0.5 leading-relaxed">
              All active health policies for your family are consolidated below. Tap <strong>Confirm Renewal on WhatsApp</strong> or call your advisor N. Shiva to complete payment, retain all cumulative bonuses, and receive instant Star Health 80D tax receipts.
            </p>
          </div>
        </div>

        <div class="flex items-center gap-2 text-xs font-semibold shrink-0">
          <span class="px-2.5 py-1 rounded-lg bg-emerald-500/20 text-emerald-300 border border-emerald-400/30">
            ✓ Continuity Guaranteed
          </span>
          <span class="px-2.5 py-1 rounded-lg bg-blue-500/20 text-blue-300 border border-blue-400/30">
            ✓ Tax Benefit Sec 80D
          </span>
        </div>
      </div>
    </div>

    <!-- View Switcher -->
    <div class="bg-white rounded-2xl p-4 shadow-sm border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div class="flex items-center gap-2">
        <button onclick="switchView('dossier')" id="tabDossier" class="px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-900 text-white shadow-sm transition">
          Member Details
        </button>
        <button onclick="switchView('compact')" id="tabCompact" class="px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition">
          Summary Table
        </button>
      </div>
      <div class="text-xs text-slate-500">
        {num_policies} policies active &nbsp;·&nbsp; All due {due_date_str}
      </div>
    </div>

    <!-- View 1: Member-by-Member Breakdown -->
    <div id="viewDossier" class="space-y-6">{member_sections_html}</div>

    <!-- View 2: Compact Summary Table -->
    <div id="viewCompact" class="hidden bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs border-collapse">
          <thead>
            <tr class="bg-slate-900 text-white font-semibold text-[11px] uppercase tracking-wider">
              <th class="py-3.5 px-4 text-center">#</th>
              <th class="py-3.5 px-4">Insured Member</th>
              <th class="py-3.5 px-4">Plan Name</th>
              <th class="py-3.5 px-4">Policy Number</th>
              <th class="py-3.5 px-4 text-right">Sum Insured</th>
              <th class="py-3.5 px-4 text-center">Due Date</th>
              <th class="py-3.5 px-4 text-right text-amber-300">Annual Premium</th>
              <th class="py-3.5 px-4 text-center">Status</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 text-slate-700">{compact_rows_html}</tbody>
          <tfoot>
            <tr class="bg-slate-900 text-white font-bold text-xs">
              <td colspan="4" class="py-4 px-4 uppercase tracking-wider text-slate-300">
                Consolidated Total — {num_policies} Policies, {num_members} Family {'Member' if num_members == 1 else 'Members'}
              </td>
              <td class="py-4 px-4 text-right font-black text-white text-sm">₹{_fmt_currency(total_cover)}</td>
              <td class="py-4 px-4 text-center text-slate-400">{due_date_str}</td>
              <td class="py-4 px-4 text-right font-black text-amber-300 text-base">₹{_fmt_currency(total_premium)}</td>
              <td class="text-center px-4">
                <span class="inline-flex items-center gap-1 text-[11px] font-bold text-amber-300 bg-amber-400/10 px-2 py-0.5 rounded border border-amber-400/20">Due Soon</span>
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>

    <!-- Dedicated Advisor Desk & Service Guarantee (Inspired by visiting card) -->
    <div class="rounded-2xl bg-gradient-to-br from-slate-900 via-blue-950 to-slate-900 text-white p-6 sm:p-8 shadow-xl border border-slate-800 space-y-6">
      <div class="flex flex-col md:flex-row md:items-center justify-between gap-6 pb-6 border-b border-slate-800/80">
        <div class="flex items-start gap-4 sm:gap-6">
          {photo_html}
          <div class="space-y-1">
            <span class="text-[10px] font-bold uppercase tracking-widest text-amber-400 bg-amber-400/10 px-2 py-0.5 rounded border border-amber-400/20">
              Senior Insurance Advisory
            </span>
            <h3 class="text-xl sm:text-2xl font-black text-white tracking-tight">{advisor_name}</h3>
            <div class="text-xs text-amber-300 font-semibold">{advisor_credentials}</div>
            <div class="text-xs text-slate-300 leading-relaxed pt-1">
              Office: {advisor_office}
            </div>
          </div>
        </div>

        <div class="flex flex-col sm:flex-row items-stretch sm:items-center gap-2.5 no-print shrink-0">
          <a href="{wa_renewal_url}" target="_blank" class="inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-bold text-xs text-center transition shadow-md">
            <svg class="w-4 h-4 fill-current text-slate-950" viewBox="0 0 24 24"><path d="M12.031 6.172c-3.181 0-5.767 2.586-5.768 5.766-.001 1.298.38 2.27 1.019 3.287l-.582 2.128 2.182-.573c.978.58 1.911.928 3.145.929 3.178 0 5.767-2.587 5.768-5.766.001-3.187-2.575-5.77-5.764-5.771zm3.392 8.244c-.144.405-.837.774-1.17.824-.299.045-.677.063-1.092-.069-.252-.08-.575-.187-.988-.365-1.739-.751-2.874-2.502-2.961-2.617-.087-.116-.708-.94-.708-1.793s.448-1.273.607-1.446c.159-.173.346-.217.462-.217l.332.006c.106.005.249-.04.39.298.144.347.491 1.2.534 1.287.043.087.072.188.014.304-.058.116-.087.188-.173.289l-.26.304c-.087.086-.177.18-.076.354.101.174.449.741.964 1.201.662.591 1.221.774 1.394.86.174.086.276.072.376-.043.101-.116.433-.506.549-.68.116-.173.231-.145.39-.086s1.011.477 1.184.564.289.13.332.202c.045.072.045.419-.099.824z"/></svg>
            Confirm on WhatsApp
          </a>
          <a href="tel:{adv_phone_disp}" class="inline-flex items-center justify-center gap-1.5 px-5 py-2.5 rounded-xl bg-amber-400 hover:bg-amber-300 text-slate-950 font-bold text-xs text-center transition shadow-md">
            <svg class="w-3.5 h-3.5 text-slate-950" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 5a2 2 0 012-2h3.28a1 1 0 01.948.684l1.498 4.493a1 1 0 01-.502 1.21l-2.257 1.13a11.042 11.042 0 005.516 5.516l1.13-2.257a1 1 0 011.21-.502l4.493 1.498a1 1 0 01.684.949V19a2 2 0 01-2 2h-1C9.716 21 3 14.284 3 6V5z"/></svg>
            Call {adv_phone_disp}
          </a>
        </div>
      </div>

      <!-- 4 Core Service Commitments -->
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs text-slate-300">
        <div class="flex items-start gap-3 p-3.5 rounded-xl bg-white/[0.03] border border-white/5">
          <div class="w-8 h-8 rounded-lg bg-blue-500/10 border border-blue-400/20 flex items-center justify-center text-blue-400 shrink-0">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4"/></svg>
          </div>
          <div>
            <strong class="text-white block font-semibold">100% Cashless Assistance</strong>
            <span class="text-slate-400 text-[11px] leading-relaxed">Direct hospital coordination and cashless approval assistance during admissions.</span>
          </div>
        </div>

        <div class="flex items-start gap-3 p-3.5 rounded-xl bg-white/[0.03] border border-white/5">
          <div class="w-8 h-8 rounded-lg bg-amber-500/10 border border-amber-400/20 flex items-center justify-center text-amber-400 shrink-0">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"/></svg>
          </div>
          <div>
            <strong class="text-white block font-semibold">Bonus &amp; Waiting Credit</strong>
            <span class="text-slate-400 text-[11px] leading-relaxed">Timely renewal ensures no-claim cumulative bonuses and waiting period credits are protected.</span>
          </div>
        </div>

        <div class="flex items-start gap-3 p-3.5 rounded-xl bg-white/[0.03] border border-white/5">
          <div class="w-8 h-8 rounded-lg bg-emerald-500/10 border border-emerald-400/20 flex items-center justify-center text-emerald-400 shrink-0">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 14l6-6m-5.5.5h.01m4.99 5h.01M19 21l-7-7-7 7M5 3l7 7 7-7"/></svg>
          </div>
          <div>
            <strong class="text-white block font-semibold">Section 80D Tax Benefit</strong>
            <span class="text-slate-400 text-[11px] leading-relaxed">Annual premium qualifies for income tax deduction up to ₹25,000 to ₹1,00,000 under Section 80D.</span>
          </div>
        </div>

        <div class="flex items-start gap-3 p-3.5 rounded-xl bg-white/[0.03] border border-white/5">
          <div class="w-8 h-8 rounded-lg bg-purple-500/10 border border-purple-400/20 flex items-center justify-center text-purple-400 shrink-0">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z"/></svg>
          </div>
          <div>
            <strong class="text-white block font-semibold">Dedicated Local Desk</strong>
            <span class="text-slate-400 text-[11px] leading-relaxed">Decades of trusted service across Sindhanur, Raichur, and Karnataka.</span>
          </div>
        </div>
      </div>
    </div>

  </main>

  <!-- Sticky Bottom Action Bar for Quick Renewal -->
  <div class="sticky bottom-0 z-40 bg-white/95 backdrop-blur-md border-t border-slate-200 py-3.5 px-4 sm:px-6 shadow-2xl no-print">
    <div class="max-w-6xl mx-auto flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div>
        <div class="text-[11px] uppercase tracking-wider font-bold text-slate-500">Total Combined Premium Due</div>
        <div class="flex items-baseline gap-2">
          <span class="text-2xl font-black text-slate-900">₹{_fmt_currency(total_premium)}</span>
          <span class="text-xs text-slate-500">for all {num_policies} policies ({num_members} family {'member' if num_members == 1 else 'members'})</span>
        </div>
      </div>

      <div class="flex items-center gap-2.5">
        <a href="{wa_renewal_url}" target="_blank" class="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs text-center shadow-lg shadow-emerald-600/20 transition flex items-center gap-2">
          <svg class="w-4 h-4 fill-current text-white" viewBox="0 0 24 24"><path d="M12.031 6.172c-3.181 0-5.767 2.586-5.768 5.766-.001 1.298.38 2.27 1.019 3.287l-.582 2.128 2.182-.573c.978.58 1.911.928 3.145.929 3.178 0 5.767-2.587 5.768-5.766.001-3.187-2.575-5.77-5.764-5.771zm3.392 8.244c-.144.405-.837.774-1.17.824-.299.045-.677.063-1.092-.069-.252-.08-.575-.187-.988-.365-1.739-.751-2.874-2.502-2.961-2.617-.087-.116-.708-.94-.708-1.793s.448-1.273.607-1.446c.159-.173.346-.217.462-.217l.332.006c.106.005.249-.04.39.298.144.347.491 1.2.534 1.287.043.087.072.188.014.304-.058.116-.087.188-.173.289l-.26.304c-.087.086-.177.18-.076.354.101.174.449.741.964 1.201.662.591 1.221.774 1.394.86.174.086.276.072.376-.043.101-.116.433-.506.549-.68.116-.173.231-.145.39-.086s1.011.477 1.184.564.289.13.332.202c.045.072.045.419-.099.824z"/></svg>
          <span>Confirm Renewal on WhatsApp</span>
        </a>
        <a href="tel:{adv_phone_disp}" class="px-4 py-2.5 rounded-xl bg-slate-900 hover:bg-slate-800 text-white font-bold text-xs text-center transition flex items-center gap-1.5">
          <svg class="w-3.5 h-3.5 text-slate-300" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 5a2 2 0 012-2h3.28a1 1 0 01.948.684l1.498 4.493a1 1 0 01-.502 1.21l-2.257 1.13a11.042 11.042 0 005.516 5.516l1.13-2.257a1 1 0 011.21-.502l4.493 1.498a1 1 0 01.684.949V19a2 2 0 01-2 2h-1C9.716 21 3 14.284 3 6V5z"/></svg>
          <span>Call {advisor_name}</span>
        </a>
      </div>
    </div>
  </div>

  <script>
    function switchView(view) {{
      const vDossier = document.getElementById('viewDossier');
      const vCompact = document.getElementById('viewCompact');
      const tabDossier = document.getElementById('tabDossier');
      const tabCompact = document.getElementById('tabCompact');
      if (view === 'dossier') {{
        vDossier.classList.remove('hidden');
        vCompact.classList.add('hidden');
        tabDossier.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-900 text-white shadow-sm transition";
        tabCompact.className = "px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition";
      }} else {{
        vDossier.classList.add('hidden');
        vCompact.classList.remove('hidden');
        tabCompact.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-900 text-white shadow-sm transition";
        tabDossier.className = "px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition";
      }}
    }}
    function copyText(text, btn) {{
      navigator.clipboard.writeText(text);
      const original = btn.innerHTML;
      btn.innerHTML = '<span class="text-[10px] text-emerald-600 font-bold">✓ Copied</span>';
      setTimeout(() => {{ btn.innerHTML = original; }}, 1500);
    }}
  </script>
</body>
</html>"""

    return html_out
