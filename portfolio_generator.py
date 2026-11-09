"""
portfolio_generator.py — Generates a standalone HTML portfolio statement
for a group of customers (typically a family) selected by the advisor.
"""
from __future__ import annotations
import html
from datetime import datetime
from typing import List, Dict, Any

def _get_plan_meta(pt: str) -> dict:
    pt_norm = pt.upper().replace(" ", "").replace("_", "").replace("-", "")
    if "SUPERSURPLUS" in pt_norm or pt_norm == "SS" or "TOPUP" in pt_norm:
        return {"label": "Additional Cover (Top-Up)", "full_name": "Super Surplus Insurance (Top-Up)", "badge_class": "badge-topup", "color": "purple"}
    elif "COMPREHENSIVE" in pt_norm or pt_norm == "COMP":
        return {"label": "Primary Health Cover", "full_name": "Star Comprehensive Health Insurance", "badge_class": "badge-base", "color": "indigo"}
    elif "OPTIMA" in pt_norm or pt_norm == "FHO":
        return {"label": "Primary Health Cover", "full_name": "Family Health Optima Insurance", "badge_class": "badge-base", "color": "indigo"}
    elif "ASSURE" in pt_norm:
        return {"label": "Primary Health Cover", "full_name": "Star Health Assure Insurance", "badge_class": "badge-base", "color": "indigo"}
    elif "PREMIER" in pt_norm:
        return {"label": "Primary Health Cover", "full_name": "Star Premier Health Insurance", "badge_class": "badge-base", "color": "indigo"}
    else:
        name = pt.title() if pt else "Health Insurance Policy"
        return {"label": "Primary Health Cover", "full_name": name, "badge_class": "badge-base", "color": "indigo"}

def _fmt_currency(val) -> str:
    """Format a number as Indian currency string with commas."""
    try:
        n = int(str(val).replace(",", "").replace("₹", "").strip())
        # Indian number formatting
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
    # Skip Mr./Mrs./Ms. prefixes
    skip = {"MR.", "MRS.", "MS.", "DR.", "MR", "MRS", "MS", "DR"}
    meaningful = [p for p in parts if p.upper() not in skip]
    if len(meaningful) >= 2:
        return meaningful[0][0].upper() + meaningful[-1][0].upper()
    elif meaningful:
        return meaningful[0][:2].upper()
    return "??"

AVATAR_COLORS = [
    ("from-blue-900", "to-indigo-800", "text-white"),
    ("from-slate-800", "to-slate-900", "text-amber-300"),
    ("from-purple-800", "to-indigo-900", "text-white"),
    ("from-amber-600", "to-orange-500", "text-white"),
    ("from-teal-700", "to-cyan-800", "text-white"),
    ("from-rose-700", "to-pink-800", "text-white"),
]

def generate_portfolio_html(rows: List[Dict[str, Any]], title: str, advisor_phone: str = "9876543210") -> str:
    """
    Generate a standalone portfolio HTML for the given rows and title.
    rows: list of dicts from renewals.csv
    title: display name e.g. "P. Venkata Rao & Family"
    advisor_phone: advisor contact number from config
    """
    import re
    # Clean and format advisor phone
    digits = re.sub(r'\D', '', str(advisor_phone))
    ten = digits[-10:] if len(digits) >= 10 else "9876543210"
    adv_wa = f"91{ten}"
    adv_phone_disp = f"+91 {ten}"

    # Group by name (normalize whitespace)
    members: Dict[str, List[Dict]] = {}
    for row in rows:
        name = str(row.get("name", "")).strip().upper()
        if name not in members:
            members[name] = []
        members[name].append(row)
    
    # Compute aggregates
    total_premium = sum(_parse_premium(r.get("premium", 0)) for r in rows)
    total_cover = sum(_parse_sum(r.get("sum_insured", 0)) for r in rows)
    num_members = len(members)
    num_policies = len(rows)
    
    # Find earliest due date (most urgent)
    due_dates = []
    for r in rows:
        try:
            d = datetime.strptime(str(r.get("expiry_date", "")).strip(), "%d-%m-%Y")
            due_dates.append(d)
        except:
            pass
    due_date_str = due_dates[0].strftime("%d-%b-%Y") if due_dates else "—"
    
    # Format total cover nicely
    if total_cover >= 10000000:
        cover_display = f"₹{total_cover/10000000:.2f} Cr".rstrip('0').rstrip('.')
    elif total_cover >= 100000:
        cover_display = f"₹{total_cover/100000:.1f} L".rstrip('0').rstrip('.')
    else:
        cover_display = f"₹{_fmt_currency(total_cover)}"
    
    today_str = datetime.now().strftime("%d-%b-%Y")
    title_escaped = html.escape(title)
    
    # Build member sections HTML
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
            
            border_color = "border-purple-100 from-purple-50/30" if is_topup else "border-indigo-100 from-indigo-50/30"
            hover_color = "hover:border-purple-300" if is_topup else "hover:border-indigo-300"
            pay_color = "text-purple-700 hover:text-purple-900" if is_topup else "text-indigo-700 hover:text-indigo-900"
            sum_color = "text-purple-900" if is_topup else "text-blue-900"
            badge_class = meta["badge_class"]
            badge_label = meta["label"]
            full_name = meta["full_name"]
            
            sum_label = "Additional Cover:" if is_topup else "Sum Insured:"
            
            policy_cards_html += f"""
          <div class="rounded-xl border {border_color} bg-gradient-to-b to-white p-4 flex flex-col justify-between {hover_color} transition">
            <div>
              <div class="flex items-center justify-between">
                <span class="{badge_class} px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider">{badge_label}</span>
                <span class="text-xs font-bold text-slate-900">₹{_fmt_currency(prem)}</span>
              </div>
              <h4 class="font-bold text-slate-900 text-sm mt-2">{full_name}</h4>
              <div class="mt-2 text-xs text-slate-600 space-y-1">
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Policy Number:</span>
                  <div class="flex items-center gap-1">
                    <code class="font-mono font-semibold text-slate-900 text-xs">{policy_no}</code>
                    <button onclick="copyText('{policy_no}', this)" class="text-slate-400 hover:text-slate-600" title="Copy"><svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"/></svg></button>
                  </div>
                </div>
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">{sum_label}</span>
                  <span class="font-bold {sum_color}">₹{_fmt_currency(sum_ins)}</span>
                </div>
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Renewal Due:</span>
                  <span class="font-medium text-slate-800">{due}</span>
                </div>
              </div>
            </div>
            <div class="mt-4 pt-3 border-t border-slate-100 flex items-center justify-between">
              <span class="text-[11px] text-slate-400">{"Covers large hospital bills" if is_topup else "Cashless at network hospitals"}</span>
              <a href="https://web.starhealth.in/quick-renew" target="_blank" class="text-xs font-bold {pay_color}">Pay ₹{_fmt_currency(prem)} →</a>
            </div>
          </div>"""
            
            # Compact table row
            row_counter += 1
            bg = ' bg-slate-50/40' if idx % 2 == 1 else ''
            compact_rows_html += f"""
            <tr class="hover:bg-slate-50/80{bg}"><td class="py-3 px-4 text-center font-medium text-slate-400">{row_counter}</td><td class="font-bold text-slate-900 px-4">{html.escape(member_name.title())}</td><td class="px-4">{full_name}</td><td class="font-mono text-slate-600 px-4">{policy_no}</td><td class="text-right font-semibold text-slate-800 px-4">₹{_fmt_currency(sum_ins)}</td><td class="text-center text-slate-600 px-4">{due}</td><td class="text-right font-bold text-slate-900 px-4">₹{_fmt_currency(prem)}</td><td class="text-center no-print px-4"><a href="https://web.starhealth.in/quick-renew" target="_blank" class="text-indigo-600 font-bold hover:underline text-xs">Pay →</a></td></tr>"""
        
        member_sections_html += f"""
      <section class="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden hover:border-slate-300 transition-all">
        <div class="px-6 py-4 bg-slate-50/80 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="flex items-center gap-3.5">
            <div class="w-11 h-11 rounded-xl bg-gradient-to-tr {color[0]} {color[1]} {color[2]} font-bold flex items-center justify-center text-sm shadow-sm">{inits}</div>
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
            <div class="text-xs text-slate-500 font-medium">Total Cover: <strong class="text-slate-900 font-bold">{member_cover_disp}</strong></div>
            <div class="text-lg font-black text-slate-900">₹{_fmt_currency(member_premium)} <span class="text-xs font-normal text-slate-500">per year</span></div>
          </div>
        </div>
        <div class="p-6 grid grid-cols-1 md:grid-cols-2 gap-4">{policy_cards_html}</div>
      </section>"""
    
    html_out = f"""<!DOCTYPE html>
<html lang="en" class="h-full">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
  <title>Health Insurance Portfolio | {title_escaped}</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@300;400;500;600;700;800&display=swap" rel="stylesheet">
  <style>
    body {{ font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif; -webkit-font-smoothing: antialiased; }}
    .hero-gradient {{ background: radial-gradient(120% 120% at 50% 0%, #0F172A 0%, #090D16 100%); }}
    .glass-card {{ background: rgba(255,255,255,0.03); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px); border: 1px solid rgba(255,255,255,0.08); }}
    .badge-base {{ background: #EEF2FF; color: #3730A3; border: 1px solid #C7D2FE; }}
    .badge-topup {{ background: #FDF4FF; color: #86198F; border: 1px solid #F5D0FE; }}
    @media print {{ .no-print {{ display: none !important; }} body {{ background: white !important; color: black !important; }} }}
  </style>
</head>
<body class="bg-[#F8FAFC] text-slate-900 min-h-screen flex flex-col">

  <nav class="sticky top-0 z-50 bg-white/90 backdrop-blur-md border-b border-slate-200/80">
    <div class="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
      <div class="flex items-center gap-3">
        <div class="w-10 h-10 rounded-xl bg-gradient-to-tr from-blue-700 to-indigo-600 flex items-center justify-center shadow-md">
          <svg class="w-6 h-6 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"/></svg>
        </div>
        <div>
          <div class="flex items-center gap-2">
            <span class="text-xs font-bold tracking-tight text-slate-900">STAR HEALTH &amp; ALLIED INSURANCE</span>
            <span class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">Verified Agency</span>
          </div>
          <div class="text-[11px] text-slate-500">Advisor Services: <strong class="text-slate-800">N SHIVA</strong> &nbsp;·&nbsp; LIC &amp; Star Health</div>
        </div>
      </div>
      <div class="flex items-center gap-3 no-print">
        <a href="https://wa.me/{adv_wa}" target="_blank" class="text-xs font-medium text-slate-600 hover:text-slate-900 transition">Contact Advisor</a>
        <button onclick="window.print()" class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition shadow-sm">
          <svg class="w-4 h-4 text-slate-500" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 17h2a2 2 0 002-2v-4a2 2 0 00-2-2H5a2 2 0 00-2 2v4a2 2 0 002 2h2m2 4h6a2 2 0 002-2v-4a2 2 0 00-2-2H9a2 2 0 00-2 2v4a2 2 0 002 2zm8-12V5a2 2 0 00-2-2H9a2 2 0 00-2 2v4h10z"/></svg>
          Print Statement
        </button>
      </div>
    </div>
  </nav>

  <header class="hero-gradient text-white pt-10 pb-20 px-4 sm:px-6 relative overflow-hidden">
    <div class="absolute inset-0 bg-[linear-gradient(to_right,#1e293b12_1px,transparent_1px),linear-gradient(to_bottom,#1e293b12_1px,transparent_1px)] bg-[size:24px_24px] pointer-events-none"></div>
    <div class="max-w-6xl mx-auto relative z-10">
      <div class="flex flex-col lg:flex-row lg:items-end justify-between gap-6 pb-8 border-b border-slate-800/80">
        <div class="space-y-3">
          <div class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-blue-500/10 border border-blue-400/20 text-blue-300 text-xs font-semibold tracking-wide">
            <span class="w-2 h-2 rounded-full bg-blue-400 animate-pulse"></span>
            HEALTH INSURANCE RENEWAL STATEMENT · {datetime.now().year}–{datetime.now().year + 1}
          </div>
          <h1 class="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-white">{title_escaped}</h1>
          <p class="text-sm sm:text-base text-slate-300 max-w-2xl leading-relaxed">This statement covers all active health insurance policies for your family. All policies are due for renewal on the same date.</p>
        </div>
        <div class="glass-card rounded-2xl p-4 sm:p-5 min-w-[260px]">
          <div class="text-[11px] font-bold uppercase tracking-widest text-amber-400">Your Dedicated Advisor</div>
          <div class="text-xl font-bold text-white mt-1">N SHIVA</div>
          <div class="text-xs text-slate-300 mt-0.5">LIC of India &amp; Star Health Insurance</div>
          <div class="mt-3 pt-3 border-t border-slate-700/60">
            <a href="tel:{adv_phone_disp}" class="text-sm font-bold text-amber-300 hover:text-amber-200">{adv_phone_disp}</a>
          </div>
        </div>
      </div>

      <div class="grid grid-cols-2 lg:grid-cols-4 gap-3.5 sm:gap-4 mt-8">
        <div class="glass-card rounded-2xl p-5">
          <div class="text-xs font-medium text-slate-400">Total Health Cover</div>
          <div class="text-2xl sm:text-3xl font-extrabold text-white mt-1">{cover_display}</div>
          <div class="text-[11px] text-cyan-400 mt-1.5 flex items-center gap-1 font-medium">
            <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
            Cashless treatment at 14,000+ hospitals across India
          </div>
        </div>
        <div class="glass-card rounded-2xl p-5 border-amber-400/20 bg-amber-500/[0.04]">
          <div class="text-xs font-medium text-amber-300/90">Total Premium Due</div>
          <div class="text-2xl sm:text-3xl font-extrabold text-amber-400 mt-1">₹{_fmt_currency(total_premium)}</div>
          <div class="text-[11px] text-slate-400 mt-1.5">Annual premium for all {num_policies} policies, inclusive of GST</div>
        </div>
        <div class="glass-card rounded-2xl p-5">
          <div class="text-xs font-medium text-slate-400">Family Members Covered</div>
          <div class="text-2xl sm:text-3xl font-extrabold text-white mt-1">{num_members} {'Member' if num_members == 1 else 'Members'}</div>
          <div class="text-[11px] text-slate-400 mt-1.5">{num_members} family {'member' if num_members == 1 else 'members'} covered under active policies</div>
        </div>
        <div class="glass-card rounded-2xl p-5 border-rose-400/20 bg-rose-500/[0.04]">
          <div class="text-xs font-medium text-rose-300/90">Renewal Due Date</div>
          <div class="text-2xl sm:text-3xl font-extrabold text-rose-400 mt-1">{due_date_str}</div>
          <div class="text-[11px] text-rose-300/80 mt-1.5 font-medium">Renew before this date to keep all your benefits</div>
        </div>
      </div>
    </div>
  </header>

  <main class="max-w-6xl mx-auto px-4 sm:px-6 -mt-8 relative z-20 flex-1 pb-16 space-y-6">

    <div class="bg-white rounded-2xl p-4 shadow-sm border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div class="flex items-center gap-2">
        <button onclick="switchView('dossier')" id="tabDossier" class="px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-900 text-white shadow-sm transition">Member Details</button>
        <button onclick="switchView('compact')" id="tabCompact" class="px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition">Summary Table</button>
      </div>
      <div class="text-xs text-slate-500">{num_policies} policies active &nbsp;·&nbsp; All due {due_date_str}</div>
    </div>

    <div id="viewDossier" class="space-y-6">{member_sections_html}</div>

    <div id="viewCompact" class="hidden bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden">
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs border-collapse">
          <thead>
            <tr class="bg-slate-900 text-white font-semibold text-[11px] uppercase tracking-wider">
              <th class="py-3.5 px-4 text-center">#</th>
              <th class="py-3.5 px-4">Member</th>
              <th class="py-3.5 px-4">Plan</th>
              <th class="py-3.5 px-4">Policy Number</th>
              <th class="py-3.5 px-4 text-right">Sum Insured</th>
              <th class="py-3.5 px-4 text-center">Due Date</th>
              <th class="py-3.5 px-4 text-right text-amber-300">Premium</th>
              <th class="py-3.5 px-4 text-center no-print">Pay</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 text-slate-700">{compact_rows_html}</tbody>
          <tfoot>
            <tr class="bg-slate-900 text-white font-bold text-xs">
              <td colspan="4" class="py-4 px-4 uppercase tracking-wider text-slate-300">Total — {num_policies} Policies, {num_members} Family Members</td>
              <td class="py-4 px-4 text-right font-black text-white text-sm">₹{_fmt_currency(total_cover)}</td>
              <td class="py-4 px-4 text-center text-slate-400">{due_date_str}</td>
              <td class="py-4 px-4 text-right font-black text-amber-300 text-base">₹{_fmt_currency(total_premium)}</td>
              <td class="no-print"></td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>

    <div class="rounded-2xl bg-gradient-to-br from-slate-900 via-blue-950 to-slate-900 text-white p-6 sm:p-8 shadow-lg border border-slate-800 space-y-6">
      <div class="flex flex-col md:flex-row md:items-center justify-between gap-6 pb-6 border-b border-slate-800">
        <div class="space-y-1.5">
          <div class="text-[11px] font-bold uppercase tracking-widest text-amber-400">Your Advisor · N Shiva</div>
          <h3 class="text-xl sm:text-2xl font-bold text-white tracking-tight">Claims Support &amp; Renewal Assistance</h3>
          <p class="text-xs sm:text-sm text-slate-300 max-w-xl leading-relaxed">If you need help with your renewal payment, hospital admission support, or any claims, your advisor is just a call away.</p>
        </div>
        <div class="flex flex-col sm:flex-row items-stretch sm:items-center gap-3 no-print">
          <a href="tel:{adv_phone_disp}" class="px-5 py-2.5 rounded-xl bg-amber-400 hover:bg-amber-300 text-slate-950 font-bold text-xs text-center transition shadow-md">Call N Shiva · {adv_phone_disp}</a>
          <a href="https://web.starhealth.in/quick-renew" target="_blank" class="px-5 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white font-bold text-xs text-center transition shadow-md">Renew Online — Star Health</a>
        </div>
      </div>
      <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs text-slate-300">
        <div class="flex items-start gap-3 p-3.5 rounded-xl bg-white/[0.03] border border-white/5">
          <div class="w-8 h-8 rounded-lg bg-blue-500/10 border border-blue-400/20 flex items-center justify-center text-blue-400 shrink-0">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4"/></svg>
          </div>
          <div>
            <strong class="text-white block font-semibold">Cashless Admission Support</strong>
            <span class="text-slate-400 text-[11px] leading-relaxed">We assist with cashless approvals at any network hospital — no paperwork hassle for you.</span>
          </div>
        </div>
        <div class="flex items-start gap-3 p-3.5 rounded-xl bg-white/[0.03] border border-white/5">
          <div class="w-8 h-8 rounded-lg bg-emerald-500/10 border border-emerald-400/20 flex items-center justify-center text-emerald-400 shrink-0">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 14l6-6m-5.5.5h.01m4.99 5h.01M19 21l-7-7-7 7M5 3l7 7 7-7"/></svg>
          </div>
          <div>
            <strong class="text-white block font-semibold">Save on Your Income Tax</strong>
            <span class="text-slate-400 text-[11px] leading-relaxed">Premium paid for health insurance qualifies for income tax deduction under Section 80D.</span>
          </div>
        </div>
        <div class="flex items-start gap-3 p-3.5 rounded-xl bg-white/[0.03] border border-white/5">
          <div class="w-8 h-8 rounded-lg bg-amber-500/10 border border-amber-400/20 flex items-center justify-center text-amber-400 shrink-0">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z"/></svg>
          </div>
          <div>
            <strong class="text-white block font-semibold">Keep All Your Existing Benefits</strong>
            <span class="text-slate-400 text-[11px] leading-relaxed">Renewing on time ensures your no-claim bonus and waiting period credits are not lost.</span>
          </div>
        </div>
      </div>
    </div>

  </main>

  <div class="sticky bottom-0 z-40 bg-white/95 backdrop-blur-md border-t border-slate-200 py-3.5 px-4 sm:px-6 shadow-xl no-print">
    <div class="max-w-6xl mx-auto flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div>
        <div class="text-[11px] uppercase tracking-wider font-bold text-slate-500">Total Premium Due</div>
        <div class="flex items-baseline gap-2">
          <span class="text-2xl font-black text-slate-900">₹{_fmt_currency(total_premium)}</span>
          <span class="text-xs text-slate-500">for {num_policies} policies ({num_members} family {'member' if num_members == 1 else 'members'})</span>
        </div>
      </div>
      <div class="flex items-center gap-4">
        <a href="https://web.starhealth.in/quick-renew" target="_blank" class="px-6 py-2.5 rounded-xl bg-blue-700 hover:bg-blue-800 text-white font-bold text-xs text-center shadow-lg transition flex items-center gap-2">Pay Online — Star Health Portal</a>
        <a href="tel:{adv_phone_disp}" class="text-xs font-semibold text-slate-600 hover:text-slate-900">or call {adv_phone_disp}</a>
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
        vDossier.classList.remove('hidden'); vCompact.classList.add('hidden');
        tabDossier.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-900 text-white shadow-sm transition";
        tabCompact.className = "px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition";
      }} else {{
        vDossier.classList.add('hidden'); vCompact.classList.remove('hidden');
        tabCompact.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-900 text-white shadow-sm transition";
        tabDossier.className = "px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition";
      }}
    }}
    function copyText(text, btn) {{
      navigator.clipboard.writeText(text);
      btn.style.color = '#10b981';
      setTimeout(() => {{ btn.style.color = ''; }}, 1500);
    }}
  </script>
</body>
</html>"""
    
    return html_out
