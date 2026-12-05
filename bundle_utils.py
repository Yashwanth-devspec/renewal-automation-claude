"""
bundle_utils.py — Consolidated Print-Ready Bundle Generator

Creates a single combined PDF containing ONLY the first page (Page 1) of each
customer's renewal notice, sorted chronologically date-wise by expiry date.
Enables printing 70 renewal notices on 70 pages with a single Ctrl+P command.
"""

import os
import glob
import csv
import io
import re
from datetime import datetime
from typing import List, Dict, Tuple, Optional
import pypdf

# Default base directory is the directory containing this file
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")
CSV_PATH = os.path.join(BASE_DIR, "renewals.csv")


def clean_str(val) -> str:
    """Strip Excel formula wrappers (='...', ="..."), quotes, and whitespace."""
    if val is None:
        return ""
    s = str(val).strip()
    if s.startswith('="') and s.endswith('"'):
        return s[2:-1].strip()
    if s.startswith("='") and s.endswith("'"):
        return s[2:-1].strip()
    if s.startswith('"') and s.endswith('"'):
        return s[1:-1].strip()
    if s.startswith("'") and s.endswith("'"):
        return s[1:-1].strip()
    if s.startswith("'"):
        return s[1:].strip()
    return s


def parse_expiry_date(date_str: str) -> datetime:
    """
    Parse renewal expiry dates in common formats (e.g. 17-10-2026, 17/10/2026).
    Returns datetime.max if missing or unparseable so rows sort cleanly to the end.
    """
    cleaned = clean_str(date_str)
    if not cleaned:
        return datetime.max
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            pass
    return datetime.max


def resolve_pdf_path(row: Dict[str, str], base_dir: Optional[str] = None) -> Optional[str]:
    """
    Locate the renewal notice PDF for a customer row.
    Checks:
    1. Direct `pdf_path` column if exists on disk (absolute or relative to base_dir)
    2. Policy number search in monthly folder: downloads/<Month Year>/*<policy_no>*.pdf
    3. Global search in downloads/**/*<policy_no>*.pdf
    """
    root = base_dir or BASE_DIR
    downloads_root = os.path.join(root, "downloads")

    # 1. Direct path from row
    direct_path = clean_str(row.get("pdf_path", ""))
    if direct_path:
        if os.path.isabs(direct_path) and os.path.isfile(direct_path):
            return direct_path
        joined = os.path.join(root, direct_path)
        if os.path.isfile(joined):
            return joined

    # 2. Search by policy number
    policy_no = clean_str(row.get("policy_no", ""))
    if not policy_no or len(policy_no) < 6:
        return None

    # Try monthly folder first if expiry date is available
    exp_dt = parse_expiry_date(row.get("expiry_date", ""))
    if exp_dt != datetime.max:
        month_folder = exp_dt.strftime("%B %Y")  # e.g. "October 2026"
        month_dir = os.path.join(downloads_root, month_folder)
        if os.path.isdir(month_dir):
            matches = glob.glob(os.path.join(month_dir, f"*{policy_no}*.pdf"))
            # Filter out print bundle files themselves if any
            matches = [m for m in matches if not os.path.basename(m).lower().startswith("print_")]
            if matches:
                return sorted(matches, key=os.path.getmtime, reverse=True)[0]

    # 3. Global search across all downloads directories
    if os.path.isdir(downloads_root):
        matches = glob.glob(os.path.join(downloads_root, "**", f"*{policy_no}*.pdf"), recursive=True)
        matches = [m for m in matches if not os.path.basename(m).lower().startswith("print_")]
        if matches:
            return sorted(matches, key=os.path.getmtime, reverse=True)[0]

    return None


def get_bundle_filename(rows: List[Dict[str, str]]) -> str:
    """Generate a clean filename like Print_All_Notices_October_2026.pdf."""
    # Try finding the predominant month in rows
    months = []
    for r in rows:
        dt = parse_expiry_date(r.get("expiry_date", ""))
        if dt != datetime.max:
            months.append(dt.strftime("%B_%Y"))
    if months:
        # Most frequent month
        from collections import Counter
        most_common = Counter(months).most_common(1)[0][0]
        return f"Print_All_Notices_{most_common}.pdf"
    
    return f"Print_All_Notices_{datetime.now().strftime('%Y-%m-%d')}.pdf"


def generate_print_bundle(
    rows: Optional[List[Dict[str, str]]] = None,
    csv_path: Optional[str] = None,
    output_path: Optional[str] = None,
    base_dir: Optional[str] = None
) -> Tuple[bytes, int, List[Dict[str, str]]]:
    """
    Extracts Page 1 (index 0) from each customer's renewal notice PDF and merges
    them into a single, consolidated print-ready bundle PDF sorted chronologically
    by expiry date.

    Returns:
        (pdf_bytes, page_count, list_of_included_customer_rows)
    """
    root = base_dir or BASE_DIR

    # Load rows from CSV if not supplied
    if rows is None:
        target_csv = csv_path or os.path.join(root, "renewals.csv")
        if not os.path.isfile(target_csv):
            return b"", 0, []
        with open(target_csv, newline="", encoding="utf-8") as f:
            rows = [{k: clean_str(v) for k, v in r.items()} for r in csv.DictReader(f)]

    if not rows:
        return b"", 0, []

    # Resolve PDF path for each row and keep only those with valid PDFs
    resolved_entries = []
    for r in rows:
        p = resolve_pdf_path(r, base_dir=root)
        if p and os.path.isfile(p):
            resolved_entries.append((r, p))

    if not resolved_entries:
        return b"", 0, []

    # Sort strictly chronologically by expiry date, then alphabetically by name
    sorted_entries = sorted(
        resolved_entries,
        key=lambda pair: (
            parse_expiry_date(pair[0].get("expiry_date", "")),
            pair[0].get("name", "").strip().lower(),
            clean_str(pair[0].get("policy_no", ""))
        )
    )

    def _extract_mobile_digits(raw: str) -> str:
        import re as _re
        digits = _re.sub(r"\D", "", clean_str(raw))
        return digits[-10:] if len(digits) >= 10 else ""

    def _make_stamp_overlay(w: float, h: float, ops: str):
        page = pypdf.PageObject.create_blank_page(width=w, height=h)
        font_dict = pypdf.generic.DictionaryObject({
            pypdf.generic.NameObject("/Type"): pypdf.generic.NameObject("/Font"),
            pypdf.generic.NameObject("/Subtype"): pypdf.generic.NameObject("/Type1"),
            pypdf.generic.NameObject("/BaseFont"): pypdf.generic.NameObject("/Helvetica-Bold"),
        })
        resources = pypdf.generic.DictionaryObject({
            pypdf.generic.NameObject("/Font"): pypdf.generic.DictionaryObject({
                pypdf.generic.NameObject("/F1"): font_dict,
            })
        })
        page[pypdf.generic.NameObject("/Resources")] = resources
        stream = pypdf.generic.StreamObject()
        stream.set_data(ops.encode("latin-1", errors="replace"))
        page[pypdf.generic.NameObject("/Contents")] = stream
        return page

    def _stamp_mobile_on_page(page, mobile: str) -> None:
        import re as _re
        w = float(page.mediabox.width)
        h = float(page.mediabox.height)
        masked_matches = []
        email_matches = []

        def visitor(text, cm, tm, font_dict, font_size):
            if not text or not text.strip():
                return
            x = float(tm[4])
            y = float(tm[5])
            fs = abs(float(font_size or 6.0))
            if fs < 1.0:
                fs = 6.0
            if x <= w * 0.5 and y >= h * 0.5:
                m = _re.search(r"\d{2}[Xx*]{4,}\d{2}", text)
                if m:
                    masked_matches.append((x, y, fs, m.start(), len(m.group(0)), text))
                elif "@" in text:
                    email_matches.append((x, y, fs, text.strip()))

        page.extract_text(visitor_text=visitor)

        if masked_matches:
            x, y, fs, start_idx, n_chars, _ = masked_matches[0]
            tx = x + start_idx * (fs * 0.55)
            box_w = max(36.0, n_chars * (fs * 0.62) + 2.0)
            box_h = fs * 1.45
            stamp_fs = fs + 0.8
            ops = (
                f"q 1 1 1 rg {tx - 0.5:.2f} {y - 1.5:.2f} {box_w:.2f} {box_h:.2f} re f Q\n"
                f"BT /F1 {stamp_fs:.2f} Tf 0 0 0 rg 1 0 0 1 {tx:.2f} {y:.2f} Tm ({mobile}) Tj ET\n"
            )
        elif email_matches:
            x, y, fs, email_text = email_matches[0]
            stamp_fs = fs + 0.8
            tx = min(260.0, x + len(email_text) * (fs * 0.66) + 10.0)
            ops = f"BT /F1 {stamp_fs:.2f} Tf 0 0 0 rg 1 0 0 1 {tx:.2f} {y:.2f} Tm (Mob: {mobile}) Tj ET\n"
        else:
            tx = w - 135.0
            ty = h - 28.0
            ops = f"BT /F1 8.00 Tf 0 0 0 rg 1 0 0 1 {tx:.2f} {ty:.2f} Tm (Mob: {mobile}) Tj ET\n"

        overlay = _make_stamp_overlay(w, h, ops)
        page.merge_page(overlay)

    writer = pypdf.PdfWriter()
    included_rows = []

    for row, pdf_path in sorted_entries:
        try:
            reader = pypdf.PdfReader(pdf_path)
            if len(reader.pages) > 0:
                # Add ONLY Page 1 (index 0) of the customer notice
                writer.add_page(reader.pages[0])
                mobile = _extract_mobile_digits(row.get("mobile", ""))
                if mobile:
                    try:
                        _stamp_mobile_on_page(writer.pages[-1], mobile)
                    except Exception:
                        pass
                included_rows.append(row)
        except Exception as e:
            # Skip corrupt PDF and proceed with remaining notices
            continue

    if len(writer.pages) == 0:
        return b"", 0, []

    # Write to in-memory bytes
    out_buffer = io.BytesIO()
    writer.write(out_buffer)
    pdf_bytes = out_buffer.getvalue()

    # Atomically write to output_path if requested
    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        tmp_output = f"{output_path}.tmp"
        with open(tmp_output, "wb") as f:
            f.write(pdf_bytes)
        os.replace(tmp_output, output_path)

    return pdf_bytes, len(writer.pages), included_rows
