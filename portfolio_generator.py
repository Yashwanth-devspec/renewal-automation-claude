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
            "kind": "topup",
            "label": "Super Surplus (Top-Up)",
            "full_name": "Super Surplus Insurance (Top-Up)",
            "badge_class": "badge-topup",
            "color": "purple",
            "desc": "High-sum coverage for major hospitalizations at minimal cost",
            "footer": "High-sum catastrophic buffer",
            "benefits": [
                "High-sum hospitalization buffer above base limit",
                "Covers single & cumulative claims in a policy year",
                "100% cashless in 16,000+ network hospitals",
                "Sec 80D tax deduction & lifetime renewability",
            ],
        }
    elif "COMPREHENSIVE" in pt_norm or pt_norm == "COMP":
        return {
            "kind": "health",
            "label": "Primary Base Cover",
            "full_name": "Star Comprehensive Health Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Complete cashless hospitalization, pre/post care, and health checkups",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "Zero room rent capping (any room up to Sum Insured)",
                "100% automatic Sum Insured restoration",
                "Annual health check-up + air ambulance cover",
                "Cumulative Bonus, maternity & accidental shield",
            ],
        }
    elif "OPTIMA" in pt_norm or pt_norm == "FHO":
        return {
            "kind": "health",
            "label": "Primary Base Cover",
            "full_name": "Family Health Optima Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Comprehensive family floater covering medical emergencies",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "Up to 3× automatic restoration of Sum Insured",
                "Pre (60d) & Post (90d) hospitalization covered",
                "Annual preventive health check-up included",
                "Donor expenses, daycare & AYUSH treatments",
            ],
        }
    elif "ASSURE" in pt_norm:
        return {
            "kind": "health",
            "label": "Primary Base Cover",
            "full_name": "Star Health Assure Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Advanced healthcare shield with enhanced bonus protection",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "Unlimited automatic restoration of Sum Insured",
                "Zero room rent restriction (single / any room)",
                "Home care, consumables & modern treatments",
                "Annual health check-up + claim-free bonus boost",
            ],
        }
    elif "SENIOR" in pt_norm or "REDCARPET" in pt_norm or pt_norm == "SC":
        return {
            "kind": "health",
            "label": "Senior Citizen Cover",
            "full_name": "Senior Citizens Red Carpet Health Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Dedicated senior citizen protection with outpatient & inpatient cover",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "Priority senior care (inpatient & daycare procedures)",
                "Outpatient consultation benefit at network hospitals",
                "Modern treatments, cataract & knee care covered",
                "Sec 80D senior citizen tax benefit (up to ₹50,000)",
            ],
        }
    elif "WOMEN" in pt_norm or pt_norm == "WC":
        return {
            "kind": "health",
            "label": "Women & Family Cover",
            "full_name": "Star Women Care Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Specialized protection for women & family with maternity and screening",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "Zero room rent capping & automatic restoration",
                "Maternity, in-utero fetal surgery & newborn cover",
                "Preventive women wellness & cancer screening",
                "16,000+ cashless hospitals + Sec 80D tax relief",
            ],
        }
    elif "SUPERSTAR" in pt_norm or "SSTAR" in pt_norm:
        return {
            "kind": "health",
            "label": "Super Star Cover",
            "full_name": "Star Health Super Star Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Next-generation flexible health cover with Limitless Loyalty Bonus",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "Freeze-your-age premium advantage until first claim",
                "No-claim Cumulative Bonus + Limitless Loyalty options",
                "No room rent capping & modern medical procedures",
                "Consumables, daycare & preventive check-up ready",
            ],
        }
    elif "ACCIDENT" in pt_norm or pt_norm == "PA":
        return {
            "kind": "pa",
            "label": "Personal Accident Cover",
            "full_name": "Star Accident Care Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "24x7 accidental death, permanent disability & trauma protection",
            "footer": "24x7 accidental & trauma cover",
            "benefits": [
                "24×7 worldwide accidental & disability shield",
                "Weekly loss-of-income support during recovery",
                "Fracture, burn & hospitalization cash benefit",
                "Child education grant + Cumulative Bonus growth",
            ],
        }
    elif "PREMIER" in pt_norm:
        return {
            "kind": "health",
            "label": "Primary Base Cover",
            "full_name": "Star Premier Health Insurance",
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Executive healthcare shield with zero room rent capping",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "No room rent restrictions across network hospitals",
                "100% Sum Insured restoration & health check-ups",
                "Pre & post hospitalization + daycare treatments",
                "Cumulative Bonus protection & Sec 80D benefit",
            ],
        }
    else:
        name = pt.title() if pt else "Health Insurance Policy"
        return {
            "kind": "health",
            "label": "Primary Health Cover",
            "full_name": name,
            "badge_class": "badge-base",
            "color": "indigo",
            "desc": "Active cashless hospitalization health insurance policy",
            "footer": "16,000+ cashless hospital network",
            "benefits": [
                "Cashless hospitalization across 16,000+ hospitals",
                "Pre & post hospitalization medical bills covered",
                "Daycare procedures & modern treatments included",
                "Waiting period continuity & Sec 80D tax benefit",
            ],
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
        return int(float(str(val).replace(",", "").replace("₹", "").strip()))
    except Exception:
        return 0

def _parse_sum(val) -> int:
    try:
        return int(float(str(val).replace(",", "").replace("₹", "").strip()))
    except Exception:
        return 0


def _fmt_human_cover(amount: int) -> str:
    """Format rupee coverage naturally for VIP customers: e.g. '₹20 Lakhs', '₹8.5 Lakhs', '₹1.5 Cr'."""
    if amount <= 0:
        return "₹0"
    if amount >= 10000000:
        num = f"{amount / 10000000:.2f}".rstrip("0").rstrip(".")
        unit = "Crore" if num == "1" else "Cr"
        return f"₹{num} {unit}"
    if amount >= 100000:
        num = f"{amount / 100000:.2f}".rstrip("0").rstrip(".")
        unit = "Lakh" if num == "1" else "Lakhs"
        return f"₹{num} {unit}"
    return f"₹{_fmt_currency(amount)}"


def _fmt_short_cover(amount: int) -> str:
    """Compact hero KPI formatting: e.g. '₹20 L', '₹1.5 Cr'."""
    if amount >= 10000000:
        return f"₹{amount / 10000000:.2f}".rstrip("0").rstrip(".") + " Cr"
    if amount >= 100000:
        return f"₹{amount / 100000:.2f}".rstrip("0").rstrip(".") + " L"
    return f"₹{_fmt_currency(amount)}"

def _norm_phone(mobile: str) -> str:
    """Normalize Indian mobile to 10 digits for member grouping; empty if missing."""
    digits = re.sub(r"\D", "", str(mobile or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) >= 10:
        return digits[-10:]
    return digits if len(digits) >= 8 else ""

def _name_core(name: str) -> str:
    """Canonicalize name without honorifics, punctuation, or spaces so MR.ALIPASHA == ALIPASHA == ALI PASHA."""
    s = re.sub(r"[^A-Z\s]", " ", str(name or "").upper())
    s = re.sub(r"\s+", " ", s).strip()
    while True:
        stripped = re.sub(r"^(MR|MRS|MS|MISS|DR|SMT|SHRI|SRI)\b\s*", "", s)
        if stripped == s:
            break
        s = stripped
    return re.sub(r"\s+", "", s)

def _pick_display_name(raw_names: List[str]) -> str:
    """Choose the cleanest display name for a grouped member (prefers no MR./MRS. prefix when both exist)."""
    cleaned = [re.sub(r"[\s\-–,.]+$", "", str(n or "").strip()) for n in raw_names if str(n or "").strip()]
    if not cleaned:
        return "Policyholder"
    no_prefix = [n for n in cleaned if not re.match(r"^(?:MR|MRS|MS|MISS|DR|SMT|SHRI|SRI)\.?\s*", n, re.I)]
    pool = no_prefix or cleaned
    # Prefer version with spaces or mixed case, longest clean label
    best = max(pool, key=lambda n: (" " in n, len(n)))
    return best

def _group_member_rows(rows: List[Dict[str, Any]]) -> List[tuple]:
    """
    Group policy rows by (normalized_mobile, canonical_name):
      - ALIPASHA and MR.ALIPASHA on the same mobile -> 1 member card
      - Two SURESH policyholders on DIFFERENT mobiles -> 2 separate member cards
      - Family members with distinct names on a shared mobile -> separate member cards
    Rows missing a mobile attach to a unique matching canonical_name if one exists.
    Returns list of (display_name, member_rows).
    """
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    name_to_keys: Dict[str, List[tuple]] = {}
    deferred: List[Dict[str, Any]] = []

    for row in rows:
        phone = _norm_phone(row.get("mobile", ""))
        core = _name_core(row.get("name", "")) or f"ROW{len(groups) + len(deferred)}"
        if not phone:
            deferred.append(row)
            continue
        key = (phone, core)
        if key not in groups:
            groups[key] = []
            name_to_keys.setdefault(core, []).append(key)
        groups[key].append(row)

    for row in deferred:
        core = _name_core(row.get("name", "")) or f"NOPHONE{len(groups)}"
        matching = name_to_keys.get(core, [])
        key = matching[0] if len(matching) == 1 else ("", core)
        groups.setdefault(key, []).append(row)

    return [(_pick_display_name([r.get("name", "") for r in grp]), grp) for grp in groups.values()]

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
    """Capitalize properly for executive display, keeping small words lowercase and preserving acronyms like PA/LIC."""
    t = raw_title.strip()
    if not t:
        return "Health Protection Portfolio"
    small = {"and", "for", "of", "to", "in", "on", "with", "or"}
    words = t.split()
    out = []
    for idx, w in enumerate(words):
        if w.isupper() and len(w) <= 4:
            out.append(w)
        elif w.islower():
            out.append(w if (idx > 0 and w in small) else w.capitalize())
        else:
            out.append(w)
    return " ".join(out)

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
    advisor_credentials: str = "LIC Premium Point · LIC (MDRT) Agent · Star Health Specialist · Vehicle Insurance",
    portfolio_mode: str = "due",
) -> str:
    """
    Generate a standalone portfolio HTML for the given policy rows and title.
    portfolio_mode: "due" (pre-renewal statement, default) | "renewed" (post-payment active certificate with plan benefits).
    """
    is_renewed = (portfolio_mode or "due").strip().lower() == "renewed"
    # Clean phone numbers
    digits = re.sub(r"\D", "", str(advisor_phone))
    ten = digits[-10:] if len(digits) >= 10 else "9876543210"
    adv_wa = f"91{ten}"
    adv_phone_disp = f"+91 {ten}"

    # Assets
    star_logo_b64 = _load_asset_b64("star_logo.png", "image/png")
    advisor_photo_b64 = _load_asset_b64("advisor_photo.webp", "image/webp")

    # Group rows cleanly by (normalized mobile, canonical name)
    grouped_members = _group_member_rows(rows)

    total_premium = sum(_parse_premium(r.get("premium", 0)) for r in rows)
    total_cover = sum(_parse_sum(r.get("sum_insured", 0)) for r in rows)
    total_bonus = sum(_parse_sum(r.get("cumulative_bonus", 0)) for r in rows)
    total_effective = total_cover + total_bonus
    has_bonus = total_bonus > 0
    total_bonus = sum(_parse_sum(r.get("cumulative_bonus", 0)) for r in rows)
    total_effective_cover = total_cover + total_bonus
    has_bonus = total_bonus > 0
    num_members = len(grouped_members)
    num_policies = len(rows)
    # Count unique insured persons across all selected policies (deduplicating same person across Base + Top-Up)
    unique_persons = set()
    rows_without_members = []
    for r in rows:
        ms = r.get("members") or []
        if ms:
            for m in ms:
                pname = re.sub(r"[^a-z0-9]", "", str(m.get("name", "")).lower())
                pdob = str(m.get("dob", "")).strip()
                prel = str(m.get("relation", "")).strip().lower()
                unique_persons.add((pname, pdob or prel))
        else:
            rows_without_members.append(r)
    fallback_count = len(_group_member_rows(rows_without_members)) if rows_without_members else 0
    total_insured_persons = (len(unique_persons) + fallback_count) or num_members
    schemes = list(dict.fromkeys(str(r.get("scheme") or "").strip() for r in rows if str(r.get("scheme") or "").strip()))
    scheme_label = schemes[0] if len(schemes) == 1 else (f"{num_members} Families" if num_members > 1 else "")

    # Earliest due / valid date (and range label when dates span multiple days)
    due_dates = []
    for r in rows:
        raw_d = (r.get("to_date") or r.get("expiry_date") or "") if is_renewed else (r.get("expiry_date") or "")
        try:
            d = datetime.strptime(str(raw_d).strip(), "%d-%m-%Y")
            due_dates.append(d)
        except Exception:
            pass
    if due_dates:
        earliest_d = min(due_dates)
        latest_d = max(due_dates)
        due_date_str = latest_d.strftime("%d-%b-%Y") if is_renewed else earliest_d.strftime("%d-%b-%Y")
        if is_renewed:
            due_range_note = (
                f"Active & Protected till {latest_d.strftime('%d-%b-%Y')}"
                if earliest_d == latest_d
                else f"Active · Valid till {earliest_d.strftime('%d-%b')} – {latest_d.strftime('%d-%b-%Y')}"
            )
        else:
            due_range_note = (
                f"All due {earliest_d.strftime('%d-%b-%Y')}"
                if earliest_d == latest_d
                else f"Due {earliest_d.strftime('%d-%b')} – {latest_d.strftime('%d-%b-%Y')}"
            )
    else:
        due_date_str = "Active ✓" if is_renewed else "—"
        due_range_note = "Active for New Policy Term" if is_renewed else "Check individual policy dates"

    # Humanized cover display (Cr / Lakhs)
    cover_display = _fmt_short_cover(total_cover)
    bonus_display = _fmt_short_cover(total_bonus)
    effective_cover_display = _fmt_short_cover(total_effective_cover)
    effective_cover_human = _fmt_human_cover(total_effective_cover)
    bonus_human = _fmt_human_cover(total_bonus)

    formatted_title = _format_title(title)
    title_escaped = html.escape(formatted_title)
    current_year = datetime.now().year

    # Dynamic mix breakdown (Health / Top-Up / Personal Accident)
    kinds = [_get_plan_meta(str(r.get("product_type", "")))["kind"] for r in rows]
    mix_parts = []
    n_health = kinds.count("health")
    n_topup = kinds.count("topup")
    n_pa = kinds.count("pa")
    if n_health:
        mix_parts.append(f"{n_health} Health")
    if n_topup:
        mix_parts.append(f"{n_topup} Top-Up")
    if n_pa:
        mix_parts.append(f"{n_pa} Accident Care")
    mix_summary = (f"{scheme_label} · " if scheme_label else "") + (" · ".join(mix_parts) or "Active Policies")

    # 1-Click WhatsApp Link
    if is_renewed:
        wa_msg = (
            f"Hello Shiva Sir, thank you for completing our Star Health renewal portfolio for {formatted_title} "
            f"(Total Paid: ₹{_fmt_currency(total_premium)}, {num_policies} Active {'Policy' if num_policies == 1 else 'Policies'}). "
            f"Please assist if we need any claim, cashless, or Section 80D support."
        )
    else:
        wa_msg = (
            f"Hello Shiva Sir, please assist with renewing our insurance portfolio for {formatted_title}. "
            f"Total Premium: ₹{_fmt_currency(total_premium)} ({num_policies} {'policy' if num_policies == 1 else 'policies'}, Due: {due_date_str}). "
            f"Please share the payment details."
        )
    wa_renewal_url = f"https://wa.me/{adv_wa}?text={urllib.parse.quote(wa_msg)}"
    wa_services_msg = (
        f"Hello Shiva Sir, I would like information / a quote for "
        f"LIC Life Insurance / Star Health / Vehicle Insurance."
    )
    wa_services_url = f"https://wa.me/{adv_wa}?text={urllib.parse.quote(wa_services_msg)}"

    # Member Breakdown & Table Rows
    member_sections_html = ""
    compact_rows_html = ""
    row_counter = 0

    for idx, (member_name, member_rows) in enumerate(grouped_members):
        color = AVATAR_COLORS[idx % len(AVATAR_COLORS)]
        inits = _initials(member_name)
        member_premium = sum(_parse_premium(r.get("premium", 0)) for r in member_rows)
        member_cover = sum(_parse_sum(r.get("sum_insured", 0)) for r in member_rows)
        member_bonus = sum(_parse_sum(r.get("cumulative_bonus", 0)) for r in member_rows)
        member_effective = member_cover + member_bonus
        member_cover_disp = f"₹{_fmt_currency(member_cover)}"
        member_effective_disp = f"₹{_fmt_currency(member_effective)}"
        member_dob = next((str(r.get("dob", "")).strip() for r in member_rows if str(r.get("dob", "")).strip()), "")
        member_mobile = next((_norm_phone(r.get("mobile", "")) or str(r.get("mobile", "")).strip() for r in member_rows if str(r.get("mobile", "")).strip()), "")
        num_m_policies = len(member_rows)

        policy_cards_html = ""
        for row in member_rows:
            pt = str(row.get("product_type", "")).strip()
            meta = _get_plan_meta(pt)
            is_topup = meta["color"] == "purple"
            prem = _parse_premium(row.get("premium", 0))
            sum_ins = _parse_sum(row.get("sum_insured", 0))
            cum_bonus = _parse_sum(row.get("cumulative_bonus", 0))
            pol_total_cover = sum_ins + cum_bonus
            policy_no = html.escape(str(row.get("current_policy_no") or row.get("policy_no") or "").strip())
            prev_pno = html.escape(str(row.get("prev_policy_no") or "").strip())
            due = html.escape(str((row.get("to_date") or row.get("expiry_date")) if is_renewed else row.get("expiry_date") or "").strip())
            from_d = html.escape(str(row.get("from_date") or "").strip())
            ren_d = html.escape(str(row.get("renewed_date") or "").strip())
            validity_display = f"{from_d} → {due}" if (is_renewed and from_d and due and from_d != due) else (due or ren_d or "Active")

            border_color = "border-purple-200/80 from-purple-50/40" if is_topup else ("border-emerald-200/90 from-emerald-50/35" if is_renewed else "border-blue-200/80 from-blue-50/40")
            hover_color = "hover:border-purple-400" if is_topup else ("hover:border-emerald-400" if is_renewed else "hover:border-blue-400")
            pay_color = "text-purple-700 hover:text-purple-900" if is_topup else "text-blue-700 hover:text-blue-900"
            sum_color = "text-purple-950 font-black" if is_topup else "text-blue-950 font-black"

            bonus_block_html = ""
            if cum_bonus > 0:
                bonus_block_html = f"""
                <div class="flex items-center justify-between">
                  <span class="text-emerald-700 font-medium">Cumulative Bonus (No-Claim):</span>
                  <span class="font-bold text-emerald-700">+ ₹{_fmt_currency(cum_bonus)}</span>
                </div>
                <div class="flex items-center justify-between pt-1.5 mt-1 border-t border-emerald-200/70">
                  <span class="text-slate-700 font-semibold">Total Effective Coverage:</span>
                  <span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-100/90 text-emerald-900 font-black text-xs border border-emerald-200">
                    ₹{_fmt_currency(pol_total_cover)} ({_fmt_human_cover(pol_total_cover)})
                  </span>
                </div>"""

            prev_ref_html = ""
            if is_renewed and prev_pno and prev_pno != policy_no:
                prev_ref_html = f"""
                <div class="flex items-center justify-between text-[11px]">
                  <span class="text-slate-400">Renewed From:</span>
                  <code class="font-mono text-slate-500">{prev_pno}</code>
                </div>"""

            sched_meta_rows = ""
            if is_renewed:
                row_scheme = html.escape(str(row.get("scheme") or "").strip())
                row_zone = html.escape(str(row.get("zone") or "").strip())
                row_inception = html.escape(str(row.get("inception_date") or "").strip())
                row_year = html.escape(str(row.get("policy_year") or "").strip())
                row_nominee = html.escape(str(row.get("nominee") or "").strip())
                if row_scheme or row_zone:
                    val = " · ".join(x for x in (row_scheme, row_zone) if x)
                    sched_meta_rows += f"""
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Scheme &amp; Zone:</span>
                  <span class="font-semibold text-slate-800">{val}</span>
                </div>"""
                if row_year or row_inception:
                    val = " · ".join(x for x in (row_year, f"Since {row_inception}" if row_inception else "") if x)
                    sched_meta_rows += f"""
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Policy Continuity:</span>
                  <span class="font-semibold text-emerald-700">{val}</span>
                </div>"""
                if row_nominee:
                    sched_meta_rows += f"""
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Nominee:</span>
                  <span class="font-medium text-slate-700">{row_nominee}</span>
                </div>"""

            row_members = row.get("members") or []
            members_block_html = ""
            if is_renewed and row_members:
                m_chips = "".join(
                    f'<div class="flex items-center justify-between gap-2 text-[11px] py-1 border-b border-slate-100 last:border-0">'
                    f'<div><span class="font-semibold text-slate-800">{html.escape(str(m.get("name", "")))}</span> '
                    f'<span class="text-slate-500">({html.escape(str(m.get("relation", "Insured")))}'
                    f'{", " + html.escape(str(m.get("age", ""))) + "y" if m.get("age") else ""})</span></div>'
                    f'<code class="font-mono text-[10px] text-slate-600 bg-white px-1.5 py-0.5 rounded border border-slate-200">{html.escape(str(m.get("id_card") or m.get("dob") or "Covered"))}</code>'
                    f'</div>'
                    for m in row_members
                )
                members_block_html = f"""
              <div class="mt-3 p-2.5 rounded-lg bg-slate-50 border border-slate-200/80">
                <div class="flex items-center justify-between mb-1.5">
                  <span class="text-[10px] font-bold uppercase tracking-wider text-slate-700">Insured Persons Covered ({len(row_members)})</span>
                  <span class="text-[10px] font-semibold text-emerald-700">Health Card IDs</span>
                </div>
                <div>{m_chips}</div>
              </div>"""

            doc_links_html = ""
            if is_renewed and (row.get("has_schedule_pdf") or row.get("schedule_pdf_path")):
                pno_q = urllib.parse.quote(policy_no)
                btn_80d = ""
                if row.get("sec80d_page") or row.get("schedule_pdf_path"):
                    btn_80d = f"""
                  <a href="https://starrenewals.internal/80d/{pno_q}" class="flex-1 inline-flex items-center justify-center gap-1.5 px-2.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-[11px] text-center transition">
                    <svg class="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 14l6-6m-5.5.5h.01m4.99 5h.01M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16l3.5-2 3.5 2 3.5-2 3.5 2z"/></svg>
                    Sec 80D Tax Certificate
                  </a>"""
                doc_links_html = f"""
              <div class="mt-3 flex flex-wrap gap-2">
                <a href="https://starrenewals.internal/bond/{pno_q}" class="flex-1 inline-flex items-center justify-center gap-1.5 px-2.5 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white font-bold text-[11px] text-center transition">
                  <svg class="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
                  View Policy Bond
                </a>{btn_80d}
              </div>"""

            benefits_html = ""
            if is_renewed and meta.get("benefits"):
                b_items = "".join(
                    f'<li class="flex items-start gap-1.5 text-[11px] text-slate-700 leading-snug">'
                    f'<span class="text-emerald-600 font-bold shrink-0">✓</span>'
                    f'<span>{html.escape(b)}</span></li>'
                    for b in meta["benefits"]
                )
                benefits_html = f"""
              <div class="mt-3 p-2.5 rounded-lg bg-emerald-50/70 border border-emerald-200/70">
                <div class="text-[10px] font-bold uppercase tracking-wider text-emerald-800 mb-1.5">Key Benefits Included In Your Plan</div>
                <ul class="space-y-1">{b_items}</ul>
              </div>
              <div class="mt-2.5 px-2.5 py-2 rounded-lg bg-blue-50/70 border border-blue-200/70 text-[10px] text-blue-900 leading-relaxed">
                <strong>24/7 Cashless Claim Desk:</strong> Call <strong>1800-425-2255 / 1800-102-4477</strong> or N Shiva within <strong>24 hrs</strong> of admission with your Health Card ID &amp; Govt Photo ID.
              </div>"""

            prem_badge_html = (
                f'<span class="inline-flex items-center gap-1 text-xs font-bold text-emerald-800 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded-md">₹{_fmt_currency(prem)} Paid ✓</span>'
                if is_renewed else
                f'<span class="text-xs font-bold text-slate-900">₹{_fmt_currency(prem)} <span class="text-[10px] font-normal text-slate-500">/ yr</span></span>'
            )
            date_label = "Policy Validity:" if is_renewed else "Renewal Due Date:"
            date_cls = "font-semibold text-emerald-700" if is_renewed else "font-semibold text-rose-700"
            card_status_pill = "Renewed · Active ✓" if is_renewed else "Active · Protected"

            policy_cards_html += f"""
          <div class="rounded-xl border {border_color} bg-gradient-to-b to-white p-4 flex flex-col justify-between {hover_color} transition shadow-sm">
            <div>
              <div class="flex items-center justify-between gap-2">
                <span class="{meta['badge_class']} px-2.5 py-0.5 rounded text-[11px] font-bold uppercase tracking-wider">{meta['label']}</span>
                {prem_badge_html}
              </div>
              <h4 class="font-bold text-slate-900 text-sm mt-2">{meta['full_name']}</h4>
              <p class="text-[11px] text-slate-500 mt-0.5">{meta['desc']}</p>

              <div class="mt-3 text-xs text-slate-600 space-y-1.5 bg-slate-50/80 p-2.5 rounded-lg border border-slate-100">
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">{'Current Policy No:' if is_renewed else 'Policy Number:'}</span>
                  <div class="flex items-center gap-1.5">
                    <code class="font-mono font-bold text-slate-900 text-xs">{policy_no}</code>
                    <button onclick="copyText('{policy_no}', this)" class="pdf-hide text-slate-400 hover:text-blue-600 transition" title="Copy Policy Number">
                      <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"/></svg>
                    </button>
                  </div>
                </div>{prev_ref_html}
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">Sum Assured:</span>
                  <span class="{sum_color}">₹{_fmt_currency(sum_ins)}</span>
                </div>{bonus_block_html}
                <div class="flex items-center justify-between">
                  <span class="text-slate-500">{date_label}</span>
                  <span class="{date_cls}">{validity_display}</span>
                </div>{sched_meta_rows}
              </div>{members_block_html}{doc_links_html}{benefits_html}
            </div>

            <div class="mt-4 pt-3 border-t border-slate-100 flex items-center justify-between">
              <span class="text-[11px] text-slate-500 font-medium">{meta['footer']}</span>
              <span class="inline-flex items-center gap-1.5 text-[11px] font-bold text-emerald-700 bg-emerald-50 px-2.5 py-0.5 rounded-full border border-emerald-200">
                <span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span> {card_status_pill}
              </span>
            </div>
          </div>"""

            # Compact table row
            row_counter += 1
            bg = " bg-slate-50/60" if idx % 2 == 1 else ""
            bonus_td_html = ""
            if has_bonus:
                b_cell = (
                    f'<span class="font-bold text-emerald-700">+ ₹{_fmt_currency(cum_bonus)}</span>'
                    if cum_bonus > 0 else '<span class="text-slate-400">—</span>'
                )
                bonus_td_html = (
                    f'<td class="text-right px-4">{b_cell}</td>'
                    f'<td class="text-right font-black text-emerald-900 px-4">₹{_fmt_currency(pol_total_cover)}</td>'
                )
            compact_rows_html += f"""
            <tr class="hover:bg-slate-50/80{bg}">
              <td class="py-3 px-4 text-center font-medium text-slate-400">{row_counter}</td>
              <td class="font-bold text-slate-900 px-4">{html.escape(member_name.title())}</td>
              <td class="px-4 font-medium text-slate-800">{meta['full_name']}</td>
              <td class="font-mono text-slate-700 px-4 font-semibold">{policy_no}</td>
              <td class="text-right font-bold text-slate-900 px-4">₹{_fmt_currency(sum_ins)}</td>
              {bonus_td_html}
              <td class="text-center font-semibold {'text-emerald-700' if is_renewed else 'text-rose-700'} px-4">{due}</td>
              <td class="text-right font-bold text-slate-900 px-4">₹{_fmt_currency(prem)}</td>
              <td class="text-center px-4">
                <span class="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200">
                  <span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span> {'Renewed ✓' if is_renewed else 'Active'}
                </span>
              </td>
            </tr>"""

        member_cov_header_html = (
            f'<div class="text-xs text-slate-600 font-medium">'
            f'Total Coverage: <strong class="text-emerald-700 font-black">{member_effective_disp}</strong> '
            f'<span class="text-[11px] text-slate-500">(Base {member_cover_disp} + ₹{_fmt_currency(member_bonus)} Bonus)</span>'
            f'</div>'
            if member_bonus > 0
            else f'<div class="text-xs text-slate-500 font-medium">Member Sum Assured: <strong class="text-slate-900 font-bold">{member_cover_disp}</strong></div>'
        )
        member_sections_html += f"""
      <section class="member-card bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden hover:border-slate-300 transition-all">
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
            {member_cov_header_html}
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

    if has_bonus:
        hero_cover_card_html = f"""
        <div class="glass-card rounded-2xl p-5 border-emerald-400/35 bg-emerald-500/[0.06]">
          <div class="flex items-center justify-between gap-2">
            <div class="text-xs font-medium text-emerald-300">Total Coverage Value</div>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-400/20 text-emerald-300 border border-emerald-400/30">+ Bonus</span>
          </div>
          <div class="text-2xl sm:text-3xl font-black text-white mt-1">{effective_cover_display}</div>
          <div class="text-[11px] text-emerald-300 mt-1.5 font-medium">
            Base {cover_display} + {bonus_display} Cumulative Bonus
          </div>
        </div>"""
        bonus_tail = (
            "renewed &amp; 100% protected for the new policy year."
            if is_renewed else
            "renew on time to keep 100% of this bonus protected."
        )
        bonus_banner_html = f"""
    <!-- Cumulative Bonus Value Highlight Strip -->
    <div class="bg-gradient-to-r from-emerald-900 via-teal-900 to-emerald-950 rounded-2xl p-4 sm:p-5 text-white shadow-md border border-emerald-700/60">
      <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div class="flex items-start gap-3">
          <div class="w-9 h-9 rounded-xl bg-emerald-400/20 border border-emerald-300/30 flex items-center justify-center text-emerald-200 font-black text-base shrink-0 mt-0.5">★</div>
          <div>
            <div class="text-[10px] font-bold uppercase tracking-widest text-emerald-300">Earned No-Claim Cumulative Bonus</div>
            <h4 class="font-extrabold text-sm sm:text-base text-white mt-0.5">
              Total Protection Coverage: {effective_cover_human} (₹{_fmt_currency(total_effective_cover)})
            </h4>
            <p class="text-xs text-emerald-100/90 mt-0.5 leading-relaxed">
              Your claim-free years have earned <strong>{bonus_human} (₹{_fmt_currency(total_bonus)})</strong> in free extra coverage on top of your <strong>₹{_fmt_currency(total_cover)}</strong> base Sum Assured — {bonus_tail}
            </p>
          </div>
        </div>
        <div class="shrink-0 flex items-center gap-2 text-xs font-bold">
          <span class="px-3 py-1.5 rounded-xl bg-white/10 text-emerald-200 border border-emerald-300/30 whitespace-nowrap">
            Base ₹{_fmt_currency(total_cover)} + Bonus ₹{_fmt_currency(total_bonus)}
          </span>
        </div>
      </div>
    </div>"""
        compact_bonus_ths = """
              <th class="py-3.5 px-4 text-right text-emerald-300">Cumulative Bonus</th>
              <th class="py-3.5 px-4 text-right text-emerald-200">Total Coverage</th>"""
        compact_bonus_totals_tds = f"""
              <td class="py-4 px-4 text-right font-black text-emerald-300 text-sm">+ ₹{_fmt_currency(total_bonus)}</td>
              <td class="py-4 px-4 text-right font-black text-emerald-200 text-sm">₹{_fmt_currency(total_effective_cover)}</td>"""
    else:
        hero_cover_card_html = f"""
        <div class="glass-card rounded-2xl p-5 border-cyan-400/20 bg-cyan-500/[0.03]">
          <div class="text-xs font-medium text-slate-400">Total Sum Assured</div>
          <div class="text-2xl sm:text-3xl font-black text-white mt-1">{cover_display}</div>
          <div class="text-[11px] text-cyan-400 mt-1.5 flex items-center gap-1 font-medium">
            <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
            16,000+ Cashless Network Hospitals
          </div>
        </div>"""
        bonus_banner_html = ""
        compact_bonus_ths = ""
        compact_bonus_totals_tds = ""

    if is_renewed:
        hero_pill_html = (
            f'<div class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-500/15 border border-emerald-400/35 text-emerald-300 text-xs font-bold tracking-wide">'
            f'<span class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>'
            f'RENEWED &amp; ACTIVE PROTECTION PORTFOLIO · {current_year}–{current_year + 1} ✓</div>'
        )
        hero_sub_html = "Thank you for renewing! All active Star Health policies below are confirmed paid with 100% continuity of waiting periods, earned Cumulative Bonuses, and 16,000+ cashless hospital protection."
        kpi_prem_card_html = f"""
        <div class="glass-card rounded-2xl p-5 border-emerald-400/30 bg-emerald-500/[0.06]">
          <div class="text-xs font-medium text-emerald-300/90">Annual Premium Paid ✓</div>
          <div class="text-2xl sm:text-3xl font-black text-emerald-400 mt-1">₹{_fmt_currency(total_premium)}</div>
          <div class="text-[11px] text-slate-300 mt-1.5">Paid &amp; Receipted · Sec 80D Eligible</div>
        </div>"""
        kpi_date_card_html = f"""
        <div class="glass-card rounded-2xl p-5 border-cyan-400/25 bg-cyan-500/[0.05]">
          <div class="text-xs font-medium text-cyan-300/90">Policy Valid Until</div>
          <div class="text-2xl sm:text-3xl font-black text-cyan-300 mt-1">{due_date_str}</div>
          <div class="text-[11px] text-cyan-200/80 mt-1.5 font-medium">All Continuity &amp; Bonuses Protected</div>
        </div>"""
        explainer_title = "Renewal Confirmed — Your Protection &amp; Key Entitlements"
        explainer_body = (
            f"All policies in this statement are now <strong>active for the new year</strong>. Every policy card below lists your exact covered benefits. "
            f"Keep this statement for Section 80D tax filing and tap <strong>Cashless / Support Desk</strong> or call {html.escape(advisor_name)} anytime during a medical need."
        )
        table_date_hdr = "Valid Until"
        table_prem_hdr = "Premium Paid"
        table_footer_badge = '<span class="inline-flex items-center gap-1 text-[11px] font-bold text-emerald-300 bg-emerald-500/15 px-2 py-0.5 rounded border border-emerald-400/30">Renewed ✓</span>'
        sticky_prem_label = "Total Annual Premium Paid · Sec 80D Eligible"
        sticky_wa_label = "Cashless &amp; Claim Support"
    else:
        hero_pill_html = (
            f'<div class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-blue-500/10 border border-blue-400/20 text-blue-300 text-xs font-semibold tracking-wide">'
            f'<span class="w-2 h-2 rounded-full bg-blue-400 animate-pulse"></span>'
            f'ANNUAL PROTECTION PORTFOLIO · {current_year}–{current_year + 1}</div>'
        )
        hero_sub_html = "Consolidated renewal portfolio covering your active Star Health &amp; Personal Accident policies with uninterrupted continuity and cashless protection across India."
        kpi_prem_card_html = f"""
        <div class="glass-card rounded-2xl p-5 border-amber-400/25 bg-amber-500/[0.05]">
          <div class="text-xs font-medium text-amber-300/90">Total Premium Due</div>
          <div class="text-2xl sm:text-3xl font-black text-amber-400 mt-1">₹{_fmt_currency(total_premium)}</div>
          <div class="text-[11px] text-slate-400 mt-1.5">Annual Renewal Payable · All {num_policies} {'Policy' if num_policies == 1 else 'Policies'}</div>
        </div>"""
        kpi_date_card_html = f"""
        <div class="glass-card rounded-2xl p-5 border-rose-400/25 bg-rose-500/[0.05]">
          <div class="text-xs font-medium text-rose-300/90">Renewal Due Date</div>
          <div class="text-2xl sm:text-3xl font-black text-rose-400 mt-1">{due_date_str}</div>
          <div class="text-[11px] text-rose-300/80 mt-1.5 font-medium">Grace Period &amp; Bonus Protected</div>
        </div>"""
        explainer_title = "How Renewal Confirmation Works"
        explainer_body = (
            f"All active policies in this statement are consolidated below. Tap <strong>Confirm Renewal on WhatsApp</strong> or call {html.escape(advisor_name)} to complete payment smoothly, retain all cumulative bonuses, and receive instant 80D tax receipts."
        )
        table_date_hdr = "Due Date"
        table_prem_hdr = "Annual Premium"
        table_footer_badge = '<span class="inline-flex items-center gap-1 text-[11px] font-bold text-amber-300 bg-amber-400/10 px-2 py-0.5 rounded border border-amber-400/20">Due Soon</span>'
        sticky_prem_label = "Total Combined Premium Due"
        sticky_wa_label = "Confirm Renewal on WhatsApp"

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
      @page {{ size: A4; margin: 8mm 6mm; }}
      .no-print {{ display: none !important; }}
      body {{ background: white !important; color: black !important; }}
    }}
    body.pdf-export {{ -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }}
    body.pdf-export * {{ box-shadow: none !important; }}
    body.pdf-export .pdf-hide {{ display: none !important; }}
    body.pdf-export .pdf-static {{ position: static !important; }}
    body.pdf-export .member-card {{ break-inside: avoid; page-break-inside: avoid; }}
  </style>
</head>
<body class="text-slate-900 min-h-screen flex flex-col">

  <!-- Top Verified Navbar with Official Star Health Logo -->
  <nav class="sticky pdf-static top-0 z-50 bg-white/95 backdrop-blur-md border-b border-slate-200">
    <div class="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
      <div class="flex items-center gap-3">
        {logo_html}
        <div class="hidden sm:flex flex-col border-l border-slate-200 pl-3">
            <div class="flex items-center gap-2">
              <span class="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
                Verified Agency
              </span>
              <span class="text-[11px] font-medium text-slate-500">Licensed Insurance Advisory</span>
            </div>
            <div class="text-[11px] text-slate-700 font-semibold">{advisor_name} · Sindhanur Desk</div>
        </div>
      </div>

      <div class="flex items-center gap-2.5 no-print">
        <a href="{wa_renewal_url}" target="_blank" class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-emerald-300 text-xs font-bold text-emerald-800 bg-emerald-50 hover:bg-emerald-100 transition shadow-sm">
          <svg class="w-3.5 h-3.5 text-emerald-600" fill="currentColor" viewBox="0 0 24 24"><path d="M12.031 6.172c-3.181 0-5.767 2.586-5.768 5.766-.001 1.298.38 2.27 1.019 3.287l-.582 2.128 2.182-.573c.978.58 1.911.928 3.145.929 3.178 0 5.767-2.587 5.768-5.766.001-3.187-2.575-5.77-5.764-5.771zm3.392 8.244c-.144.405-.837.774-1.17.824-.299.045-.677.063-1.092-.069-.252-.08-.575-.187-.988-.365-1.739-.751-2.874-2.502-2.961-2.617-.087-.116-.708-.94-.708-1.793s.448-1.273.607-1.446c.159-.173.346-.217.462-.217l.332.006c.106.005.249-.04.39.298.144.347.491 1.2.534 1.287.043.087.072.188.014.304-.058.116-.087.188-.173.289l-.26.304c-.087.086-.177.18-.076.354.101.174.449.741.964 1.201.662.591 1.221.774 1.394.86.174.086.276.072.376-.043.101-.116.433-.506.549-.68.116-.173.231-.145.39-.086s1.011.477 1.184.564.289.13.332.202c.045.072.045.419-.099.824z"/></svg>
          WhatsApp Advisor
        </a>
        <button onclick="window.print()" class="pdf-hide inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition shadow-sm">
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
          {hero_pill_html}
          <h1 class="text-3xl sm:text-4xl lg:text-5xl font-black tracking-tight text-white">{title_escaped}</h1>
          <p class="text-sm sm:text-base text-slate-300 max-w-2xl leading-relaxed">
            {hero_sub_html}
          </p>
        </div>

        <div class="glass-card rounded-2xl p-4 sm:p-5 min-w-[280px]">
          <div class="text-[11px] font-bold uppercase tracking-widest text-amber-400">Chief Insurance Advisor</div>
          <div class="text-xl font-bold text-white mt-1">{advisor_name}</div>
          <div class="text-xs text-slate-300 mt-0.5">LIC · Star Health · Vehicle Insurance</div>
          <div class="mt-3 pt-3 border-t border-slate-700/60 flex items-center justify-between">
            <a href="tel:{adv_phone_disp}" class="text-sm font-bold text-amber-300 hover:text-amber-200">{adv_phone_disp}</a>
            <span class="text-[10px] uppercase font-bold text-slate-400">Direct Helpline</span>
          </div>
        </div>
      </div>

      <!-- 4 Key Metrics Cards -->
      <div class="grid grid-cols-2 lg:grid-cols-4 gap-3.5 sm:gap-4 mt-8">
        {hero_cover_card_html}
        {kpi_prem_card_html}

        <div class="glass-card rounded-2xl p-5">
          <div class="text-xs font-medium text-slate-400">Insured Members</div>
          <div class="text-2xl sm:text-3xl font-black text-white mt-1">{total_insured_persons} {'Member' if total_insured_persons == 1 else 'Members'}</div>
          <div class="text-[11px] text-slate-400 mt-1.5">{mix_summary}</div>
        </div>

        {kpi_date_card_html}
      </div>
    </div>
  </header>

  <!-- Main Body Content -->
  <main class="max-w-6xl mx-auto px-4 sm:px-6 -mt-8 relative z-20 flex-1 pb-16 space-y-6">
    {bonus_banner_html}

    <!-- Explainer Callout Strip for First-Time Users -->
    <div class="bg-gradient-to-r from-blue-900 to-indigo-950 rounded-2xl p-4 sm:p-5 text-white shadow-md border border-blue-800/60">
      <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div class="flex items-start gap-3">
          <div class="w-8 h-8 rounded-lg bg-blue-500/20 border border-blue-400/30 flex items-center justify-center text-blue-300 shrink-0 mt-0.5">
            <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>
          </div>
          <div>
            <h4 class="font-bold text-sm text-white">{explainer_title}</h4>
            <p class="text-xs text-blue-200 mt-0.5 leading-relaxed">
              {explainer_body}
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
    <div class="pdf-hide bg-white rounded-2xl p-4 shadow-sm border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div class="flex items-center gap-2">
        <button onclick="switchView('dossier')" id="tabDossier" class="px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-900 text-white shadow-sm transition">
          Member Details
        </button>
        <button onclick="switchView('compact')" id="tabCompact" class="px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition">
          Summary Table
        </button>
      </div>
      <div class="text-xs text-slate-500">
        {num_policies} {'policy' if num_policies == 1 else 'policies'} active &nbsp;·&nbsp; {due_range_note}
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
              <th class="py-3.5 px-4 text-right">Sum Assured</th>{compact_bonus_ths}
              <th class="py-3.5 px-4 text-center">{table_date_hdr}</th>
              <th class="py-3.5 px-4 text-right text-amber-300">{table_prem_hdr}</th>
              <th class="py-3.5 px-4 text-center">Status</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 text-slate-700">{compact_rows_html}</tbody>
          <tfoot>
            <tr class="bg-slate-900 text-white font-bold text-xs">
              <td colspan="4" class="py-4 px-4 uppercase tracking-wider text-slate-300">
                Consolidated Total — {num_policies} {'Policy' if num_policies == 1 else 'Policies'}, {num_members} Family {'Member' if num_members == 1 else 'Members'}
              </td>
              <td class="py-4 px-4 text-right font-black text-white text-sm">₹{_fmt_currency(total_cover)}</td>{compact_bonus_totals_tds}
              <td class="py-4 px-4 text-center text-slate-400">{due_date_str}</td>
              <td class="py-4 px-4 text-right font-black text-amber-300 text-base">₹{_fmt_currency(total_premium)}</td>
              <td class="text-center px-4">
                {table_footer_badge}
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>

    <!-- Dedicated Advisor Desk & Service Guarantee (Inspired by visiting card) -->
    <div class="member-card rounded-2xl bg-gradient-to-br from-slate-900 via-blue-950 to-slate-900 text-white p-6 sm:p-8 shadow-xl border border-slate-800 space-y-6">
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

      <!-- Complete Advisory & Services Showcase (LIC · Star Health · Vehicle Insurance) -->
      <div class="pt-5 border-t border-slate-800/80 space-y-3.5">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <div class="text-[10px] font-bold uppercase tracking-widest text-amber-400">One-Stop Family &amp; Business Protection</div>
            <h4 class="text-sm sm:text-base font-bold text-white mt-0.5">Our Core Insurance Advisory Services</h4>
          </div>
          <a href="{wa_services_url}" target="_blank" class="inline-flex items-center gap-1.5 text-[11px] font-bold text-emerald-300 hover:text-emerald-200 px-3 py-1.5 rounded-lg bg-emerald-500/10 border border-emerald-400/25 transition shrink-0">
            Get a Free Policy Quote on WhatsApp →
          </a>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-3.5 text-xs">
          <div class="p-4 rounded-xl bg-gradient-to-br from-blue-900/40 to-slate-900/60 border border-blue-400/20 space-y-1.5">
            <div class="flex items-center gap-2">
              <span class="w-7 h-7 rounded-lg bg-amber-400/15 border border-amber-400/30 flex items-center justify-center text-amber-300 font-black text-[11px]">LIC</span>
              <strong class="text-white text-sm font-bold">LIC Life &amp; Wealth Plans</strong>
            </div>
            <p class="text-[11px] text-slate-300 leading-relaxed">
              Term life protection, children’s education &amp; marriage plans, guaranteed retirement pensions &amp; Sec 80C savings (MDRT &amp; LIC Premium Point).
            </p>
          </div>

          <div class="p-4 rounded-xl bg-gradient-to-br from-indigo-900/40 to-slate-900/60 border border-indigo-400/20 space-y-1.5">
            <div class="flex items-center gap-2">
              <span class="w-7 h-7 rounded-lg bg-cyan-400/15 border border-cyan-400/30 flex items-center justify-center text-cyan-300 font-black text-[11px]">SH</span>
              <strong class="text-white text-sm font-bold">Star Health Insurance</strong>
            </div>
            <p class="text-[11px] text-slate-300 leading-relaxed">
              Family floaters, senior citizen policies, Super Surplus top-ups &amp; Personal Accident cover with 16,000+ cashless hospitals &amp; claim support.
            </p>
          </div>

          <div class="p-4 rounded-xl bg-gradient-to-br from-emerald-900/35 to-slate-900/60 border border-emerald-400/20 space-y-1.5">
            <div class="flex items-center gap-2">
              <span class="w-7 h-7 rounded-lg bg-emerald-400/15 border border-emerald-400/30 flex items-center justify-center text-emerald-300 font-black text-[11px]">VEH</span>
              <strong class="text-white text-sm font-bold">Vehicle &amp; Motor Insurance</strong>
            </div>
            <p class="text-[11px] text-slate-300 leading-relaxed">
              Instant Car, Two-Wheeler &amp; Commercial vehicle renewals, zero-depreciation cover, NCB protection &amp; quick cashless garage claims.
            </p>
          </div>
        </div>
      </div>
    </div>

  </main>

  <!-- Bottom Action Bar for Quick Renewal -->
  <div class="sticky pdf-static bottom-0 z-40 bg-white/95 backdrop-blur-md border-t border-slate-200 py-3.5 px-4 sm:px-6 shadow-2xl no-print">
    <div class="max-w-6xl mx-auto flex flex-col sm:flex-row sm:items-center justify-between gap-3">
      <div>
        <div class="text-[11px] uppercase tracking-wider font-bold text-slate-500">{sticky_prem_label}</div>
        <div class="flex items-baseline gap-2">
          <span class="text-2xl font-black text-slate-900">₹{_fmt_currency(total_premium)}</span>
          <span class="text-xs text-slate-500">for all {num_policies} {'policy' if num_policies == 1 else 'policies'} ({total_insured_persons} insured {'member' if total_insured_persons == 1 else 'members'}{f' · {scheme_label}' if scheme_label else ''})</span>
        </div>
      </div>

      <div class="flex items-center gap-2.5">
        <a href="{wa_renewal_url}" target="_blank" class="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs text-center transition flex items-center gap-2">
          <svg class="w-4 h-4 fill-current text-white" viewBox="0 0 24 24"><path d="M12.031 6.172c-3.181 0-5.767 2.586-5.768 5.766-.001 1.298.38 2.27 1.019 3.287l-.582 2.128 2.182-.573c.978.58 1.911.928 3.145.929 3.178 0 5.767-2.587 5.768-5.766.001-3.187-2.575-5.77-5.764-5.771zm3.392 8.244c-.144.405-.837.774-1.17.824-.299.045-.677.063-1.092-.069-.252-.08-.575-.187-.988-.365-1.739-.751-2.874-2.502-2.961-2.617-.087-.116-.708-.94-.708-1.793s.448-1.273.607-1.446c.159-.173.346-.217.462-.217l.332.006c.106.005.249-.04.39.298.144.347.491 1.2.534 1.287.043.087.072.188.014.304-.058.116-.087.188-.173.289l-.26.304c-.087.086-.177.18-.076.354.101.174.449.741.964 1.201.662.591 1.221.774 1.394.86.174.086.276.072.376-.043.101-.116.433-.506.549-.68.116-.173.231-.145.39-.086s1.011.477 1.184.564.289.13.332.202c.045.072.045.419-.099.824z"/></svg>
          <span>{sticky_wa_label}</span>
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


def _attach_schedule_pdfs_and_links(base_pdf: bytes, rows: List[Dict[str, Any]]) -> bytes:
    """
    Append each renewed policy's Schedule PDF (including its Section 80D certificate page)
    after the portfolio summary page and rewrite internal button URIs into native PDF GoTo
    page links so tapping 'View Policy Bond' or 'Sec 80D Tax Certificate' works offline in
    any mobile or desktop PDF viewer.
    """
    attachments = []
    seen_paths = set()
    for r in rows:
        spath = str(r.get("schedule_pdf_path") or "").strip()
        if not spath or not os.path.exists(spath) or spath in seen_paths:
            continue
        seen_paths.add(spath)
        pno = str(r.get("current_policy_no") or r.get("policy_no") or "").strip()
        orig_pno = str(r.get("policy_no") or "").strip()
        sec80d_page = r.get("sec80d_page")
        attachments.append((pno, orig_pno, spath, sec80d_page))
    if not attachments:
        return base_pdf

    try:
        import io
        import pypdf
        from pypdf.generic import ArrayObject, DictionaryObject, NameObject

        writer = pypdf.PdfWriter()
        base_reader = pypdf.PdfReader(io.BytesIO(base_pdf))
        for page in base_reader.pages:
            writer.add_page(page)

        targets: Dict[str, int] = {}
        for pno, orig_pno, spath, sec80d_page in attachments:
            try:
                sched_reader = pypdf.PdfReader(spath)
                if not sched_reader.pages:
                    continue
                start_idx = len(writer.pages)
                for spage in sched_reader.pages:
                    writer.add_page(spage)
                for key in {pno, orig_pno}:
                    if key:
                        targets[f"bond/{urllib.parse.quote(key)}"] = start_idx
                        if isinstance(sec80d_page, int) and 1 <= sec80d_page <= len(sched_reader.pages):
                            targets[f"80d/{urllib.parse.quote(key)}"] = start_idx + (sec80d_page - 1)
                        else:
                            targets[f"80d/{urllib.parse.quote(key)}"] = start_idx
            except Exception:
                continue

        if targets and len(writer.pages) > 0:
            first_page = writer.pages[0]
            annots = first_page.get("/Annots")
            if annots:
                for annot_ref in annots:
                    annot = annot_ref.get_object()
                    action = annot.get("/A")
                    if not action:
                        continue
                    uri = str(action.get("/URI") or "")
                    prefix = "https://starrenewals.internal/"
                    if uri.startswith(prefix):
                        key = uri[len(prefix):]
                        if key in targets:
                            target_page = writer.pages[targets[key]]
                            annot[NameObject("/Dest")] = ArrayObject([target_page.indirect_reference, NameObject("/Fit")])
                            if NameObject("/A") in annot:
                                del annot[NameObject("/A")]

        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    except Exception:
        return base_pdf


def render_portfolio_pdf(html_content: str, rows: Optional[List[Dict[str, Any]]] = None) -> bytes:
    """
    Render the VIP portfolio HTML into a seamless, continuous 1-page scrollable PDF
    (no A4 page cuts or white break lines across cards), preserving full dark-navy styling,
    logos, member cards, and clickable WhatsApp / Call links.
    When `rows` with `schedule_pdf_path` are provided (renewed mode), appends the official
    Policy Bond & Section 80D Certificate pages and wires internal GoTo links.
    """
    import math
    from playwright.sync_api import sync_playwright
    try:
        import browser as _browser
        chrome_exe = _browser.find_chrome()
    except Exception:
        chrome_exe = ""

    with sync_playwright() as p:
        launch_opts = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
        if chrome_exe:
            launch_opts["executable_path"] = chrome_exe
        browser = p.chromium.launch(**launch_opts)
        try:
            vp_width = 1160
            page = browser.new_page(viewport={"width": vp_width, "height": 900}, device_scale_factor=2)
            try:
                page.set_content(html_content, wait_until="networkidle", timeout=10_000)
            except Exception:
                page.set_content(html_content, wait_until="load", timeout=10_000)
            page.emulate_media(media="screen")
            page.evaluate("() => { document.body.classList.add('pdf-export'); }")
            page.wait_for_timeout(350)
            scroll_h = page.evaluate("() => Math.ceil(Math.max(document.body.scrollHeight, document.documentElement.scrollHeight))")
            # Keep 1 continuous page up to ~14,000px PDF height by scaling down smoothly for large lists
            scale = min(0.80, 13800.0 / max(scroll_h, 1))
            scale = max(scale, 0.45)
            pdf_w = int(round(vp_width * scale))
            pdf_h = math.ceil(scroll_h * scale) + 4
            if pdf_h <= 14200:
                pdf_bytes = page.pdf(
                    width=f"{pdf_w}px",
                    height=f"{pdf_h}px",
                    scale=scale,
                    print_background=True,
                    margin={"top": "0px", "bottom": "0px", "left": "0px", "right": "0px"},
                    prefer_css_page_size=False,
                )
            else:
                pdf_bytes = page.pdf(
                    format="A4",
                    scale=0.80,
                    print_background=True,
                    margin={"top": "8mm", "bottom": "8mm", "left": "6mm", "right": "6mm"},
                    prefer_css_page_size=False,
                )
        finally:
            browser.close()

    if rows:
        return _attach_schedule_pdfs_and_links(pdf_bytes, rows)
    return pdf_bytes


def _inject_xlsx_cached_values(xlsx_bytes: bytes, sheet_cached: Dict[str, Dict[str, int]]) -> bytes:
    """
    Populate cached <v> numeric results alongside <f> formulas so macOS QuickLook,
    Apple Numbers, and WhatsApp document previews render totals instead of 0.
    """
    import io
    import zipfile
    import xml.etree.ElementTree as ET

    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", ns)
    ET.register_namespace("r", "http://schemas.openxmlformats.org/officeDocument/2006/relationships")
    ET.register_namespace("mc", "http://schemas.openxmlformats.org/markup-compatibility/2006")
    ET.register_namespace("x14ac", "http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac")

    in_buf = io.BytesIO(xlsx_bytes)
    out_buf = io.BytesIO()
    with zipfile.ZipFile(in_buf, "r") as zin, zipfile.ZipFile(out_buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            if info.filename in sheet_cached:
                cell_vals = sheet_cached[info.filename]
                root = ET.fromstring(raw)
                for c in root.findall(f".//{{{ns}}}c"):
                    ref = c.attrib.get("r", "")
                    if ref in cell_vals:
                        v = c.find(f"{{{ns}}}v")
                        if v is None:
                            v = ET.SubElement(c, f"{{{ns}}}v")
                        v.text = str(cell_vals[ref])
                raw = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            zout.writestr(info, raw)
    return out_buf.getvalue()


def generate_portfolio_excel(
    rows: List[Dict[str, Any]],
    title: str,
    advisor_name: str = "N. SHIVA",
    advisor_phone: str = "9876543210",
    portfolio_mode: str = "due",
) -> bytes:
    """
    Generate a clean, formatted Excel workbook (.xlsx) for family/group breakdowns.
    """
    is_renewed = (portfolio_mode or "due").strip().lower() == "renewed"
    import io
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    INDIAN_RUPEE_FMT = '[$-en-IN]"₹"#,##,##0'
    digits = re.sub(r"\D", "", str(advisor_phone))
    ten = digits[-10:] if len(digits) >= 10 else "9876543210"
    formatted_title = _format_title(title)
    grouped_members = _group_member_rows(rows)
    total_premium = sum(_parse_premium(r.get("premium", 0)) for r in rows)
    total_cover = sum(_parse_sum(r.get("sum_insured", 0)) for r in rows)
    total_bonus = sum(_parse_sum(r.get("cumulative_bonus", 0)) for r in rows)
    total_effective = total_cover + total_bonus
    has_bonus = total_bonus > 0

    wb = openpyxl.Workbook()
    navy_fill = PatternFill("solid", fgColor="0F172A")
    sub_fill = PatternFill("solid", fgColor="1E293B")
    summary_fill = PatternFill("solid", fgColor="EFF6FF")
    hdr_fill = PatternFill("solid", fgColor="1E3A8A")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    white_fill = PatternFill("solid", fgColor="FFFFFF")
    total_fill = PatternFill("solid", fgColor="DBEAFE")
    thin = Side(style="thin", color="CBD5E1")
    med_navy = Side(style="medium", color="1E3A8A")
    cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)
    total_border = Border(left=thin, right=thin, top=med_navy, bottom=med_navy)

    def _style_banner(ws, max_col: int, subtitle: str):
        last_col = get_column_letter(max_col)
        ws.merge_cells(f"A1:{last_col}1")
        ws.merge_cells(f"A2:{last_col}2")
        ws.merge_cells(f"A3:{last_col}3")
        ws["A1"] = f"{formatted_title} — Star Health {'Renewed Protection Statement' if is_renewed else 'Renewal Statement'}"
        ws["A1"].font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
        ws["A1"].fill = navy_fill
        ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[1].height = 28

        ws["A2"] = f"Advisor: {advisor_name} (+91 {ten}) · {subtitle} · Generated {datetime.now():%d-%b-%Y}"
        ws["A2"].font = Font(name="Calibri", size=10, color="BFDBFE")
        ws["A2"].fill = sub_fill
        ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[2].height = 20

        cover_summary = (
            f"Base Sum Assured: ₹{_fmt_currency(total_cover)}   |   "
            f"Cumulative Bonus: ₹{_fmt_currency(total_bonus)}   |   "
            f"Total Effective Coverage: ₹{_fmt_currency(total_effective)}"
            if has_bonus
            else f"Total Sum Assured: ₹{_fmt_currency(total_cover)}"
        )
        prem_word = "Total Premium Paid" if is_renewed else "Total Annual Premium"
        ws["A3"] = (
            f"Policies: {len(rows)}   |   Members: {len(grouped_members)}   |   "
            f"{cover_summary}   |   {prem_word}: ₹{_fmt_currency(total_premium)}"
        )
        ws["A3"].font = Font(name="Calibri", size=10, bold=True, color="1E3A8A")
        ws["A3"].fill = summary_fill
        ws["A3"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[3].height = 22
        ws.row_dimensions[4].height = 8

    # ── Sheet 1: Policy Breakdown ──────────────────────────────
    ws1 = wb.active
    ws1.title = "Policy Breakdown"
    ws1.views.sheetView[0].showGridLines = True
    max_col1 = 12 if has_bonus else 10
    _style_banner(ws1, max_col1, "Detailed Policy-by-Policy Breakdown")

    headers1 = [
        "S.No", "Insured Member", "Mobile", "DOB", "Plan / Product",
        "Cover Category", "Policy Number", "Sum Assured (₹)",
    ]
    if has_bonus:
        headers1.extend(["Cumulative Bonus (₹)", "Total Coverage (₹)"])
    headers1.extend(["Premium Paid (₹)" if is_renewed else "Annual Premium (₹)", "Valid Until" if is_renewed else "Renewal Due Date"])

    currency_cols1 = (8, 9, 10, 11) if has_bonus else (8, 9)
    prem_col1 = 11 if has_bonus else 9
    due_col1 = 12 if has_bonus else 10
    ws1.row_dimensions[5].height = 24
    for col_idx, h in enumerate(headers1, 1):
        c = ws1.cell(row=5, column=col_idx, value=h)
        c.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        c.fill = hdr_fill
        c.alignment = Alignment(horizontal="center" if col_idx in (1, 3, 4, 7, due_col1) else ("right" if col_idx in currency_cols1 else "left"), vertical="center")
        c.border = cell_border

    row_num = 6
    s_no = 0
    for member_name, member_rows in grouped_members:
        disp_name = member_name.title() if member_name.isupper() else member_name
        for r in member_rows:
            s_no += 1
            fill = zebra_fill if s_no % 2 == 0 else white_fill
            meta = _get_plan_meta(str(r.get("product_type", "")).strip())
            mobile_val = _norm_phone(r.get("mobile", "")) or str(r.get("mobile", "")).strip()
            pno_val = str(r.get("current_policy_no") or r.get("policy_no") or "").strip()
            dob_val = str(r.get("dob", "")).strip()
            sum_val = _parse_sum(r.get("sum_insured", 0))
            bon_val = _parse_sum(r.get("cumulative_bonus", 0))
            prem_val = _parse_premium(r.get("premium", 0))
            due_val = str((r.get("to_date") or r.get("expiry_date")) if is_renewed else r.get("expiry_date") or "").strip()

            vals = [s_no, disp_name, mobile_val, dob_val, meta["full_name"], meta["label"], pno_val, sum_val]
            if has_bonus:
                vals.extend([bon_val, f"=H{row_num}+I{row_num}"])
            vals.extend([prem_val, due_val])

            ws1.row_dimensions[row_num].height = 20
            for col_idx, val in enumerate(vals, 1):
                c = ws1.cell(row=row_num, column=col_idx, value=val)
                c.font = Font(name="Calibri", size=10, color="0F172A", bold=(col_idx == 2))
                c.fill = fill
                c.border = cell_border
                if col_idx in (3, 7):
                    c.number_format = "@"
                    c.alignment = Alignment(horizontal="center", vertical="center")
                elif col_idx in currency_cols1:
                    c.number_format = INDIAN_RUPEE_FMT
                    c.alignment = Alignment(horizontal="right", vertical="center")
                elif col_idx in (1, 4, due_col1):
                    c.alignment = Alignment(horizontal="center", vertical="center")
                else:
                    c.alignment = Alignment(horizontal="left", vertical="center")
            row_num += 1

    last_data = row_num - 1
    ws1.row_dimensions[row_num].height = 24
    for col_idx in range(1, max_col1 + 1):
        c = ws1.cell(row=row_num, column=col_idx)
        c.fill = total_fill
        c.border = total_border
        c.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    ws1.cell(row=row_num, column=2, value=f"Total ({s_no} {'Policy' if s_no == 1 else 'Policies'})")
    sum_c = ws1.cell(row=row_num, column=8, value=f"=SUM(H6:H{last_data})" if last_data >= 6 else 0)
    sum_c.number_format = INDIAN_RUPEE_FMT
    sum_c.alignment = Alignment(horizontal="right", vertical="center")
    if has_bonus:
        bon_c = ws1.cell(row=row_num, column=9, value=f"=SUM(I6:I{last_data})" if last_data >= 6 else 0)
        bon_c.number_format = INDIAN_RUPEE_FMT
        bon_c.alignment = Alignment(horizontal="right", vertical="center")
        eff_c = ws1.cell(row=row_num, column=10, value=f"=SUM(J6:J{last_data})" if last_data >= 6 else 0)
        eff_c.number_format = INDIAN_RUPEE_FMT
        eff_c.alignment = Alignment(horizontal="right", vertical="center")
    prem_col_letter = get_column_letter(prem_col1)
    prem_c = ws1.cell(row=row_num, column=prem_col1, value=f"=SUM({prem_col_letter}6:{prem_col_letter}{last_data})" if last_data >= 6 else 0)
    prem_c.number_format = INDIAN_RUPEE_FMT
    prem_c.alignment = Alignment(horizontal="right", vertical="center")

    ws1.freeze_panes = "A6"
    last_letter1 = get_column_letter(max_col1)
    ws1.auto_filter.ref = f"A5:{last_letter1}{last_data}" if last_data >= 6 else f"A5:{last_letter1}5"

    widths1 = [6, 26, 15, 13, 32, 22, 22, 19, 21, 21, 20, 16] if has_bonus else [6, 26, 15, 13, 32, 22, 22, 19, 20, 16]
    for idx, w in enumerate(widths1, 1):
        ws1.column_dimensions[get_column_letter(idx)].width = w

    # ── Sheet 2: Member Summary ────────────────────────────────
    ws2 = wb.create_sheet("Member Summary")
    ws2.views.sheetView[0].showGridLines = True
    max_col2 = 8 if has_bonus else 6
    _style_banner(ws2, max_col2, "Member-Wise Consolidated Totals")

    headers2 = ["S.No", "Insured Member", "Mobile", "Policies", "Base Sum Assured (₹)" if has_bonus else "Total Sum Assured (₹)"]
    if has_bonus:
        headers2.extend(["Cumulative Bonus (₹)", "Total Coverage (₹)"])
    headers2.append("Total Annual Premium (₹)")

    currency_cols2 = (5, 6, 7, 8) if has_bonus else (5, 6)
    prem_col2 = 8 if has_bonus else 6
    ws2.row_dimensions[5].height = 24
    for col_idx, h in enumerate(headers2, 1):
        c = ws2.cell(row=5, column=col_idx, value=h)
        c.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        c.fill = hdr_fill
        c.alignment = Alignment(horizontal="center" if col_idx in (1, 3, 4) else ("right" if col_idx in currency_cols2 else "left"), vertical="center")
        c.border = cell_border

    r2 = 6
    sheet1_cached = {f"H{row_num}": total_cover, f"{prem_col_letter}{row_num}": total_premium}
    if has_bonus:
        sheet1_cached[f"I{row_num}"] = total_bonus
        sheet1_cached[f"J{row_num}"] = total_effective
    sheet2_cached = {}

    for idx, (member_name, member_rows) in enumerate(grouped_members, 1):
        fill = zebra_fill if idx % 2 == 0 else white_fill
        disp_name = member_name.title() if member_name.isupper() else member_name
        mob = next((_norm_phone(r.get("mobile", "")) or str(r.get("mobile", "")).strip() for r in member_rows if str(r.get("mobile", "")).strip()), "")
        m_cover = sum(_parse_sum(r.get("sum_insured", 0)) for r in member_rows)
        m_bonus = sum(_parse_sum(r.get("cumulative_bonus", 0)) for r in member_rows)
        m_prem = sum(_parse_premium(r.get("premium", 0)) for r in member_rows)
        vals = [idx, disp_name, mob, len(member_rows), m_cover]
        if has_bonus:
            vals.extend([m_bonus, f"=E{r2}+F{r2}"])
            sheet2_cached[f"G{r2}"] = m_cover + m_bonus
        vals.append(m_prem)
        ws2.row_dimensions[r2].height = 20
        for col_idx, val in enumerate(vals, 1):
            c = ws2.cell(row=r2, column=col_idx, value=val)
            c.font = Font(name="Calibri", size=10, color="0F172A", bold=(col_idx == 2))
            c.fill = fill
            c.border = cell_border
            if col_idx == 3:
                c.number_format = "@"
                c.alignment = Alignment(horizontal="center", vertical="center")
            elif col_idx in currency_cols2:
                c.number_format = INDIAN_RUPEE_FMT
                c.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx in (1, 4):
                c.alignment = Alignment(horizontal="center", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
        r2 += 1

    last2 = r2 - 1
    ws2.row_dimensions[r2].height = 24
    for col_idx in range(1, max_col2 + 1):
        c = ws2.cell(row=r2, column=col_idx)
        c.fill = total_fill
        c.border = total_border
        c.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    m_cnt = len(grouped_members)
    ws2.cell(row=r2, column=2, value=f"Total ({m_cnt} {'Member' if m_cnt == 1 else 'Members'})")
    c_pol = ws2.cell(row=r2, column=4, value=f"=SUM(D6:D{last2})" if last2 >= 6 else 0)
    c_pol.alignment = Alignment(horizontal="center", vertical="center")
    c_cov = ws2.cell(row=r2, column=5, value=f"=SUM(E6:E{last2})" if last2 >= 6 else 0)
    c_cov.number_format = INDIAN_RUPEE_FMT
    c_cov.alignment = Alignment(horizontal="right", vertical="center")
    if has_bonus:
        c_bon2 = ws2.cell(row=r2, column=6, value=f"=SUM(F6:F{last2})" if last2 >= 6 else 0)
        c_bon2.number_format = INDIAN_RUPEE_FMT
        c_bon2.alignment = Alignment(horizontal="right", vertical="center")
        c_eff2 = ws2.cell(row=r2, column=7, value=f"=SUM(G6:G{last2})" if last2 >= 6 else 0)
        c_eff2.number_format = INDIAN_RUPEE_FMT
        c_eff2.alignment = Alignment(horizontal="right", vertical="center")
    prem_col_letter2 = get_column_letter(prem_col2)
    c_prm = ws2.cell(row=r2, column=prem_col2, value=f"=SUM({prem_col_letter2}6:{prem_col_letter2}{last2})" if last2 >= 6 else 0)
    c_prm.number_format = INDIAN_RUPEE_FMT
    c_prm.alignment = Alignment(horizontal="right", vertical="center")

    ws2.freeze_panes = "A6"
    widths2 = [6, 28, 15, 11, 22, 22, 22, 24] if has_bonus else [6, 28, 15, 11, 24, 24]
    for idx, w in enumerate(widths2, 1):
        ws2.column_dimensions[get_column_letter(idx)].width = w

    # Rebuild sheet1 per-row cached values cleanly:
    for row_off, r_dict in enumerate([r for _, mrows in grouped_members for r in mrows], start=6):
        if has_bonus:
            sheet1_cached[f"J{row_off}"] = _parse_sum(r_dict.get("sum_insured", 0)) + _parse_sum(r_dict.get("cumulative_bonus", 0))

    sheet2_cached[f"D{r2}"] = s_no
    sheet2_cached[f"E{r2}"] = total_cover
    if has_bonus:
        sheet2_cached[f"F{r2}"] = total_bonus
        sheet2_cached[f"G{r2}"] = total_effective
    sheet2_cached[f"{prem_col_letter2}{r2}"] = total_premium

    out = io.BytesIO()
    wb.save(out)
    return _inject_xlsx_cached_values(
        out.getvalue(),
        {
            "xl/worksheets/sheet1.xml": sheet1_cached,
            "xl/worksheets/sheet2.xml": sheet2_cached,
        },
    )
