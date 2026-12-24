"""
customers.py — one advisor's customer book: a small SQLite database in their own folder.

Two sources, merged by POLICY NUMBER:
  • renewal scrapes  → the people: mobile, date of birth, plan, cover, premium,
                       due date, renewal-notice PDF
  • premium report   → the history: when a policy renews it gets a NEW policy
                       number whose previous_policy_number is the old one. The
                       new policy inherits the old one's mobile and date of birth,
                       and the old one is marked renewed.
Endorsement rows of the report (changes to a policy, often ₹0) are kept as notes
on the policy — never as extra policies or extra premium.

Customers are grouped by MOBILE NUMBER (that's how WhatsApp knows them too).
Same number + different names = family members: shown together, never merged
into one person. A number that looks wrong (the advisor's own, or many unrelated
surnames) is flagged for the advisor to check.
"""
import os
import re
import sqlite3
from datetime import date, timedelta, datetime

import pandas as pd

SCHEMA = """
-- Separate from mutable customer data. Empty policy_no marks even an empty run.
CREATE TABLE IF NOT EXISTS portal_dates (
    expiry TEXT PRIMARY KEY, run_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_checks (
    policy_no TEXT NOT NULL, to_date TEXT NOT NULL, run_at TEXT NOT NULL, seen_at TEXT NOT NULL,
    PRIMARY KEY (policy_no, to_date)
);

CREATE TABLE IF NOT EXISTS policies (
    policy_no          TEXT PRIMARY KEY,
    previous_policy_no TEXT DEFAULT '',
    renewed_by         TEXT DEFAULT '',   -- next term's policy number, once it renewed
    product            TEXT DEFAULT '',
    proposer_name      TEXT DEFAULT '',
    category           TEXT DEFAULT '',   -- FRESH / SAME BRANCH RENEWAL …
    premium            TEXT DEFAULT '',
    sum_insured        TEXT DEFAULT '',
    issue_date         TEXT DEFAULT '',   -- dates as YYYY-MM-DD
    from_date          TEXT DEFAULT '',
    to_date            TEXT DEFAULT '',   -- the due (expiry) date
    grace_expiry       TEXT DEFAULT '',
    payment_term       TEXT DEFAULT '',
    payment_mode       TEXT DEFAULT '',
    claims_paid        TEXT DEFAULT '',
    mobile             TEXT DEFAULT '',   -- 10 digits
    mobile_source      TEXT DEFAULT '',   -- portal | manual | renewal (carried from last year)
    dob                TEXT DEFAULT '',   -- DD/MM/YYYY, policyholder (adult 1)
    pdf_path           TEXT DEFAULT '',
    manual_status      TEXT DEFAULT '',   -- '' | 'pending' | 'renewed' | 'not_renewed'
    addon_premium      TEXT DEFAULT '',   -- optional add-on portion extracted from renewal notice PDF
    exclude_addon      TEXT DEFAULT '',   -- '' | '0' (default: include) | '1' (unticked: base premium only)
    cumulative_bonus   TEXT DEFAULT '',   -- earned Cumulative / No-Claim Bonus extracted from renewal notice PDF
    renewed_date       TEXT DEFAULT '',   -- date customer renewed/paid (YYYY-MM-DD)
    schedule_pdf_path  TEXT DEFAULT '',   -- local path to downloaded complete Policy Schedule PDF
    schedule_sent_at   TEXT DEFAULT '',   -- timestamp when Policy Schedule was sent on WhatsApp
    sources            TEXT DEFAULT '',   -- scrape, report
    first_seen         TEXT DEFAULT '',
    updated_at         TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS policies_mobile ON policies(mobile);
CREATE INDEX IF NOT EXISTS policies_previous ON policies(previous_policy_no);
CREATE TABLE IF NOT EXISTS members (       -- everyone insured on a policy (portal: View Insured Details)
    policy_no  TEXT NOT NULL,
    n          INTEGER NOT NULL,              -- order on the portal (Adult 1 = 1 …)
    label      TEXT DEFAULT '',               -- 'Adult 1', 'Child 1'
    name       TEXT DEFAULT '',
    relation   TEXT DEFAULT '',               -- SELF / SPOUSE / SON / DAUGHTER / FATHER / MOTHER …
    dob        TEXT DEFAULT '',               -- YYYY-MM-DD
    updated_at TEXT DEFAULT '',
    PRIMARY KEY (policy_no, n)
);

CREATE TABLE IF NOT EXISTS wishes (        -- birthday wishes sent: once a year per person
    person  TEXT NOT NULL,                    -- name_key(name)
    dob     TEXT NOT NULL,                    -- YYYY-MM-DD
    year    INTEGER NOT NULL,
    mobile  TEXT DEFAULT '',
    sent_at TEXT DEFAULT '',
    PRIMARY KEY (person, dob, year)
);

CREATE TABLE IF NOT EXISTS endorsements (
    policy_no      TEXT NOT NULL,
    endorsement_no TEXT DEFAULT '',
    type           TEXT DEFAULT '',
    date           TEXT DEFAULT '',
    premium        TEXT DEFAULT '',
    PRIMARY KEY (policy_no, endorsement_no, type, date)
);
"""

FIELDS = ("previous_policy_no", "product", "proposer_name", "category", "premium", "addon_premium",
          "cumulative_bonus", "sum_insured", "issue_date",
          "from_date", "to_date", "grace_expiry", "payment_term", "payment_mode", "claims_paid", "dob", "pdf_path")
MOBILE_RANK = {"": 0, "renewal": 1, "manual": 2, "portal": 3}   # which source of a mobile number wins
EMPTY = {"", "nan", "none", "null", "na", "n/a", "-", "nat"}
DUE_SOON_DAYS = 30


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(policies)")}
    for col_def in (
        "manual_status TEXT DEFAULT ''",
        "addon_premium TEXT DEFAULT ''",
        "exclude_addon TEXT DEFAULT ''",
        "cumulative_bonus TEXT DEFAULT ''",
        "renewed_date TEXT DEFAULT ''",
        "schedule_pdf_path TEXT DEFAULT ''",
        "schedule_sent_at TEXT DEFAULT ''",
    ):
        if col_def.split()[0] not in cols:
            conn.execute(f"ALTER TABLE policies ADD COLUMN {col_def}")
    return conn


# ── value cleaning ───────────────────────────────────────────────────────────
def clean(value) -> str:
    s = "" if value is None else str(value).strip()
    return "" if s.lower() in EMPTY else s


def title_case(value) -> str:
    s = clean(value)
    return " ".join(part.capitalize() for part in s.split()) if s else ""


def ten_digits(value) -> str:
    digits = re.sub(r"\D", "", clean(value))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits if len(digits) == 10 and digits[0] in "6789" else ""


def amount(value) -> str:
    """'₹25,671.00' / '25671' / 25671.0 → '25671'; '' for empty or 0."""
    s = re.sub(r"[₹,\s]", "", clean(value))
    try:
        n = int(float(s))
    except ValueError:
        return ""
    return str(n) if n > 0 else ""


def iso_date(value) -> str:
    """Report / portal dates ('10/10/2026', '10-10-2026', '2026-10-10 00:00:00', '10-Oct-2026') → '2026-10-10'."""
    s = clean(value)
    if not s:
        return ""
    s = s.split(" ")[0] if re.match(r"^\d{4}-\d{2}-\d{2}[ T]", s) else s
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y", "%d/%b/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def policy_number(value) -> str:
    """Policy numbers are long digit strings; Excel sometimes turns them into '1.28e+15' or '…0.0'."""
    s = clean(value)
    if re.fullmatch(r"\d+\.0", s):
        s = s[:-2]
    return s if re.fullmatch(r"[0-9A-Za-z_/\-]{6,35}", s) else ""


def name_key(name: str) -> str:
    """For telling family members apart: 'MR. RAVI KUMAR .' → 'RAVI KUMAR', 'MRS.A.SRIVIDYA' → 'A SRIVIDYA'."""
    s = re.sub(r"[^A-Z ]", " ", clean(name).upper())          # dots between initials are separators
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"^(MR|MRS|MS|MISS|DR|SMT|SHRI|SRI) ", "", s)


# ── writing ──────────────────────────────────────────────────────────────────
def _upsert(conn, policy_no: str, values: dict, source: str, mobile: str = "", mobile_source: str = "") -> bool:
    """Insert or update one policy. Only non-empty values overwrite; a mobile
    number is replaced only by a better source. Returns True if it was new."""
    now = datetime.now().isoformat(timespec="seconds")
    row = conn.execute("SELECT * FROM policies WHERE policy_no=?", (policy_no,)).fetchone()
    values = {k: v for k, v in values.items() if k in FIELDS and v}
    if row is None:
        conn.execute(
            f"INSERT INTO policies (policy_no, {', '.join(values) + ', ' if values else ''}mobile, mobile_source, "
            f"sources, first_seen, updated_at) VALUES (?{', ?' * len(values)}, ?, ?, ?, ?, ?)",
            (policy_no, *values.values(), mobile, mobile_source if mobile else "", source, now, now))
        return True
    sources = ",".join(sorted(set(filter(None, (row["sources"] or "").split(","))) | {source}))
    updates = {**values, "sources": sources, "updated_at": now}
    if values.get("to_date") and row["to_date"] and values["to_date"] != row["to_date"]:
        updates.setdefault("cumulative_bonus", "")
        updates.setdefault("addon_premium", "")
    if mobile and MOBILE_RANK.get(mobile_source, 0) >= MOBILE_RANK.get(row["mobile_source"], 0):
        updates.update(mobile=mobile, mobile_source=mobile_source)
    conn.execute(f"UPDATE policies SET {', '.join(k + '=?' for k in updates)} WHERE policy_no=?",
                 (*updates.values(), policy_no))
    return False


def link_renewals(conn) -> dict:
    """Follow previous_policy_no: mark old terms renewed and carry the mobile number
    and date of birth forward to the new term (repeated, so a 3-year chain works)."""
    linked = carried = 0
    for _ in range(10):
        changed = 0
        for new in conn.execute("SELECT * FROM policies WHERE previous_policy_no != ''").fetchall():
            old = conn.execute("SELECT * FROM policies WHERE policy_no=?", (new["previous_policy_no"],)).fetchone()
            if old is None:
                continue
            if old["renewed_by"] != new["policy_no"]:
                conn.execute("UPDATE policies SET renewed_by=? WHERE policy_no=?", (new["policy_no"], old["policy_no"]))
                linked += 1
                changed += 1
            if old["mobile"] and not new["mobile"]:
                conn.execute("UPDATE policies SET mobile=?, mobile_source='renewal' WHERE policy_no=?",
                             (old["mobile"], new["policy_no"]))
                carried += 1
                changed += 1
            if old["dob"] and not new["dob"]:
                conn.execute("UPDATE policies SET dob=? WHERE policy_no=?", (old["dob"], new["policy_no"]))
                changed += 1
        if not changed:
            break
    return {"renewals_linked": linked, "mobiles_carried": carried}


def ingest_members(conn, path: str) -> int:
    """A scrape's members file (renewals_members.csv) → the members table. Each policy's
    list is replaced as a whole, so someone removed from the policy disappears too."""
    try:
        df = pd.read_csv(path, dtype=str).fillna("")
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    count = 0
    with conn:
        for pno, rows in df.groupby("policy_no", sort=False):
            pno = policy_number(pno)
            if not pno:
                continue
            conn.execute("DELETE FROM members WHERE policy_no=?", (pno,))
            for r in rows.to_dict("records"):
                conn.execute("INSERT OR REPLACE INTO members (policy_no, n, label, name, relation, dob, updated_at) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (pno, int(r.get("n") or 0), clean(r.get("label")), clean(r.get("name")).upper(),
                              clean(r.get("relation")).upper(), iso_date(r.get("dob")), now))
                count += 1
    return count


def record_portal_dates(conn, dates):
    conn.executemany("""INSERT INTO portal_dates(expiry,run_at) VALUES (?,?)
        ON CONFLICT(expiry) DO UPDATE SET run_at=MAX(run_at,excluded.run_at)""", dates.items())


def start_portal_range(conn, run_at, first, last):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    dates = {(start + timedelta(days=i)).isoformat(): run_at for i in range((end-start).days+1)}
    # Preserve the last unscoped run from a legacy client as a conservative floor.
    old = conn.execute("SELECT run_at FROM portal_checks WHERE policy_no='' AND to_date=''").fetchone()
    if old and not conn.execute("SELECT 1 FROM portal_dates WHERE run_at=?", (old[0],)).fetchone():
        dates["*"] = old[0]
    record_portal_dates(conn, dates)
    record_portal_check(conn, run_at)
    return dates


def record_portal_check(conn, run_at: str, policy_no: str = "", to_date: str = "", seen_at: str = ""):
    """UTC ISO timestamps. Older laptop snapshots must never move a check backwards."""
    if not run_at or (policy_no and (not to_date or not seen_at or seen_at < run_at)):
        return
    conn.execute("""INSERT INTO portal_checks VALUES (?, ?, ?, ?)
        ON CONFLICT(policy_no, to_date) DO UPDATE SET run_at=excluded.run_at, seen_at=excluded.seen_at
        WHERE (excluded.run_at, excluded.seen_at) > (portal_checks.run_at, portal_checks.seen_at)""",
        (policy_no, to_date, run_at, seen_at))


def ingest_scrape(conn, csv_path: str, portal_run: str = "") -> dict:
    """An imported or leftover CSV can update the book but cannot authorise calls."""
    if portal_run:
        scoped = conn.execute("SELECT 1 FROM portal_dates WHERE run_at=? AND expiry!='*'", (portal_run,)).fetchone()
        with conn:
            record_portal_check(conn, portal_run)
    try:
        df = pd.read_csv(csv_path, dtype=str).fillna("")
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return {"read": 0, "added": 0, "updated": 0}
    added = updated = 0
    with conn:
        for r in df.to_dict("records"):
            pno = policy_number(r.get("policy_no"))
            if not pno:
                continue
            bonus_raw = clean(r.get("cumulative_bonus"))
            bonus_val = amount(bonus_raw)
            if not bonus_val and re.sub(r"[₹,\s]", "", bonus_raw) in ("0", "0.0", "0.00"):
                bonus_val = "0"
            values = {
                "proposer_name": re.sub(r"[\s\-–,.]+$", "", clean(r.get("name"))),
                "product": clean(r.get("product_type")),
                "premium": amount(r.get("premium")),
                "addon_premium": amount(r.get("addon_premium")),
                "cumulative_bonus": bonus_val,
                "sum_insured": amount(r.get("sum_insured")),
                "to_date": iso_date(r.get("expiry_date")),
                "grace_expiry": iso_date(r.get("grace_expiry")),
                "dob": clean(r.get("dob")),
                "pdf_path": clean(r.get("pdf_path")),
            }
            if portal_run and r.get("portal_run_at") == portal_run and (not scoped or conn.execute(
                    "SELECT 1 FROM portal_dates WHERE expiry=? AND run_at=?", (values["to_date"], portal_run)).fetchone()):
                record_portal_check(conn, portal_run, pno, values["to_date"], clean(r.get("portal_seen_at")))
            if _upsert(conn, pno, values, "scrape", ten_digits(r.get("mobile")), "portal"):
                added += 1
            else:
                updated += 1
        links = link_renewals(conn)
    return {"read": len(df), "added": added, "updated": updated, **links}


REPORT_COLUMNS = {
    "policy_number": "policy_no", "previous_policy_number": "previous_policy_no", "product": "product",
    "proposer_name": "proposer_name", "policy_category": "category", "premium": "premium",
    "sum_insured": "sum_insured", "policy_issue_date": "issue_date", "policy_from_date": "from_date",
    "policy_to_date": "to_date", "payment_term": "payment_term", "payment_mode": "payment_mode",
    "claims_paid": "claims_paid",
}


def read_report(path: str) -> pd.DataFrame:
    """The portal's premium/policy report as downloaded (.xlsx, .xls or .csv); headings normalised."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        df = pd.read_excel(path, dtype=str, engine="openpyxl")
    elif ext == ".xls":
        df = pd.read_excel(path, dtype=str, engine="xlrd")
    else:
        df = pd.read_csv(path, dtype=str, encoding_errors="replace")
    df.columns = [re.sub(r"[^a-z0-9]+", "_", str(c).strip().lower()).strip("_") for c in df.columns]
    return df.fillna("")


def ingest_report(conn, path: str) -> dict:
    """Add the portal's premium report: policies (deduplicated by policy number),
    endorsements as notes, and renewal links via previous_policy_number."""
    df = read_report(path)
    if "policy_number" not in df.columns:
        raise ValueError("This doesn't look like the premium report — there's no policy_number column.")
    is_endorsement = df.get("endorsement_type", pd.Series([""] * len(df))).map(clean).astype(bool) | \
        df.get("endorsement_policy_no", pd.Series([""] * len(df))).map(clean).astype(bool)
    endorsements = df[is_endorsement]
    policies = df[~is_endorsement].copy()
    policies["_premium"] = policies["premium"].map(lambda v: int(amount(v) or 0)) if "premium" in policies else 0
    # the same policy can appear more than once — keep the row with the real premium
    policies = policies.sort_values("_premium", ascending=False).drop_duplicates("policy_number")

    added = updated = skipped = notes = 0
    with conn:
        for r in policies.to_dict("records"):
            pno = policy_number(r.get("policy_number"))
            if not pno:
                skipped += 1
                continue
            values = {}
            for col, field in REPORT_COLUMNS.items():
                if col == "policy_number" or col not in r:
                    continue
                v = r[col]
                if field.endswith("_date"):
                    v = iso_date(v)
                elif field in ("premium", "sum_insured", "claims_paid"):
                    v = amount(v)
                elif field == "previous_policy_no":
                    v = policy_number(v)
                else:
                    v = clean(v)
                values[field] = v
            if _upsert(conn, pno, values, "report"):
                added += 1
            else:
                updated += 1
        for r in endorsements.to_dict("records"):
            pno = policy_number(r.get("policy_number"))
            if not pno:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO endorsements (policy_no, endorsement_no, type, date, premium) VALUES (?, ?, ?, ?, ?)",
                (pno, clean(r.get("endorsement_policy_no")), clean(r.get("endorsement_type")),
                 iso_date(r.get("endorsement_date")), amount(r.get("premium"))))
            notes += cur.rowcount
        links = link_renewals(conn)
    return {"rows": len(df), "added": added, "updated": updated, "endorsements": notes, "skipped": skipped, **links}


def set_mobile(conn, policy_no: str, mobile: str) -> bool:
    """The advisor types a number for a policy that has none (e.g. a brand-new FRESH policy)."""
    digits = ten_digits(mobile)
    if not digits:
        raise ValueError("Enter a 10-digit mobile number")
    with conn:
        cur = conn.execute("UPDATE policies SET mobile=?, mobile_source='manual', updated_at=? WHERE policy_no=?",
                           (digits, datetime.now().isoformat(timespec="seconds"), policy_no))
        link_renewals(conn)
    return cur.rowcount == 1


VALID_MANUAL_STATUSES = {"", "pending", "renewed", "not_renewed"}


def set_manual_status(conn, policy_no: str, manual_status: str) -> bool:
    """Manually mark one policy in the monthly register as renewed (green),
    not_renewed (red), or pending/clear."""
    val = clean(manual_status).lower()
    if val not in VALID_MANUAL_STATUSES:
        raise ValueError("Invalid status (expected 'renewed', 'not_renewed', or 'pending')")
    if val == "":
        val = "pending"
    with conn:
        cur = conn.execute(
            "UPDATE policies SET manual_status=?, updated_at=? WHERE policy_no=?",
            (val, datetime.now().isoformat(timespec="seconds"), policy_no),
        )
    return cur.rowcount == 1


def effective_premium(total_premium, addon_premium, exclude_addon) -> str:
    """Return payable premium string (total minus add-on when unticked, else total)."""
    tot_s = amount(total_premium)
    add_s = amount(addon_premium)
    if not tot_s:
        return ""
    tot = int(tot_s)
    add = int(add_s) if add_s else 0
    excluded = clean(exclude_addon).lower() in ("1", "true", "yes")
    if excluded and 0 < add < tot:
        return str(tot - add)
    return str(tot)


def set_exclude_addon(conn, policy_no: str, exclude_addon: bool) -> bool:
    """Toggle optional add-on exclusion ('1' = without add-on, '0' = with add-on)."""
    val = "1" if exclude_addon else "0"
    with conn:
        cur = conn.execute(
            "UPDATE policies SET exclude_addon=?, updated_at=? WHERE policy_no=?",
            (val, datetime.now().isoformat(timespec="seconds"), policy_no),
        )
    return cur.rowcount == 1


_ADDON_PATTERNS = (
    re.compile(r"Add-?on\s*Premium\*?\s*[:\-]?\s*([0-9,]+(?:\.[0-9]{1,2})?)", re.IGNORECASE),
    re.compile(r"([0-9,]+(?:\.[0-9]{1,2})?)\s*Add-?on\s*Premium", re.IGNORECASE),
)


def extract_addon_premium_from_text(text: str) -> str:
    """Extract optional Add-on Premium (digits string, e.g. '4645') from renewal notice text, or ''."""
    for rx in _ADDON_PATTERNS:
        m = rx.search(text or "")
        if m:
            raw = m.group(1).replace(",", "").strip()
            try:
                f = float(raw)
                val = int(f + 0.5) if f >= 0 else int(f - 0.5)
                if val > 0:
                    return str(val)
            except ValueError:
                pass
    return ""


def extract_addon_premium(pdf_path: str) -> str:
    """Extract optional Add-on Premium from a saved Star Health renewal notice PDF, or ''."""
    if not pdf_path or not os.path.exists(pdf_path):
        return ""
    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        text = "\n".join([p.extract_text() or "" for p in reader.pages])
        return extract_addon_premium_from_text(text)
    except Exception:
        return ""


def extract_cumulative_bonus(pdf_path: str) -> str:
    """Extract earned Cumulative / No-Claim / Loyalty Bonus (digits string, e.g. '1000000')
    from Page 1 of a Star Health renewal notice PDF using table coordinates, or '' if 0 / absent."""
    if not pdf_path or not os.path.exists(pdf_path):
        return ""
    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        if not reader.pages:
            return ""
        tokens = []

        def _vis(text, _cm, tm, _fd, _fs):
            t = (text or "").strip()
            if t:
                tokens.append((float(tm[4]), float(tm[5]), t))

        reader.pages[0].extract_text(visitor_text=_vis)
        if not tokens:
            return ""

        # 1. Check for horizontal "Additional Details" bonus table (e.g. Super Star plans)
        add_det = [t for t in tokens if "additional details" in t[2].lower() and t[1] > 450]
        if add_det:
            ay = add_det[0][1]
            sub_bonus = [t for t in tokens if (ay - 28) <= t[1] < ay and "bonus" in t[2].lower()]
            if sub_bonus:
                hy0 = max(t[1] for t in sub_bonus)
                hdr_row = sorted([t for t in tokens if abs(t[1] - hy0) <= 5.0], key=lambda t: t[0])
                total = 0
                for idx, (hx, hy, htxt) in enumerate(hdr_row):
                    if "bonus" in htxt.lower():
                        left = (hdr_row[idx - 1][0] + hx) / 2.0 if idx > 0 else hx - 30.0
                        right = (hx + hdr_row[idx + 1][0]) / 2.0 if idx + 1 < len(hdr_row) else hx + 90.0
                        for x, y, txt in tokens:
                            if (hy - 30.0) <= y < (hy - 2.0) and left <= x <= right and re.fullmatch(r"[\d,]+", txt):
                                total += int(txt.replace(",", ""))
                if total > 0:
                    return str(total)

        # 2. Standard renewal notice table column (FHO, Comprehensive, Assure, Women Care, PA, etc.)
        bonus_hdrs = [
            t for t in tokens
            if t[1] > 480 and not t[2].startswith("#")
            and re.search(r"bonus|loyalty|cumulative", t[2], re.I)
        ]
        if not bonus_hdrs:
            return ""

        hy_top = max(t[1] for t in bonus_hdrs)
        hy_bot = min(t[1] for t in bonus_hdrs)
        bx_min = min(t[0] for t in bonus_hdrs)
        bx_max = max(t[0] for t in bonus_hdrs)
        bx_center = (bx_min + bx_max) / 2.0

        hdr_band = [t for t in tokens if (hy_bot - 10.0) <= t[1] <= (hy_top + 10.0)]
        left_hdrs = [
            t[0] for t in hdr_band
            if t[0] < bx_min - 12.0 and re.search(r"sum|insured|relation|with\s+proposer", t[2], re.I)
        ]
        right_hdrs = [
            t[0] for t in hdr_band
            if t[0] > bx_max + 8.0 and re.search(r"premium|policy|term", t[2], re.I)
        ]

        sx = max(left_hdrs) if left_hdrs else bx_center - 55.0
        rx = min(right_hdrs) if right_hdrs else bx_center + 55.0
        col_left = (sx + bx_center) / 2.0
        col_right = (bx_center + rx) / 2.0

        stoppers = [
            t[1] for t in tokens
            if t[1] < hy_bot and re.search(
                r"total\s+renewal|add-on|sub\s+total|wellness|gst\s*@|\*\*excess|#the\s+cumulative",
                t[2], re.I,
            )
        ]
        y_min = max(stoppers) + 2.0 if stoppers else hy_bot - 140.0

        total = 0
        for x, y, txt in tokens:
            if y_min <= y < (hy_bot - 2.0) and col_left <= x <= col_right and re.fullmatch(r"[\d,]+", txt):
                total += int(txt.replace(",", ""))
        return str(total) if total > 0 else ""
    except Exception:
        return ""


# ── reading ──────────────────────────────────────────────────────────────────
def status(p, today: date = None) -> dict:
    """Plain-language state of one policy term."""
    today = today or date.today()
    if p["renewed_by"]:
        return {"key": "renewed", "label": f"Renewed → {p['renewed_by']}"}
    if not p["to_date"]:
        return {"key": "unknown", "label": "Due date unknown"}
    days = (date.fromisoformat(p["to_date"]) - today).days
    if days > DUE_SOON_DAYS:
        return {"key": "active", "label": "Active", "days": days}
    if days > 1:
        return {"key": "due", "label": f"Due in {days} days", "days": days}
    if days in (0, 1):
        return {"key": "due", "label": "Due today" if days == 0 else "Due tomorrow", "days": days}
    return {"key": "expired", "label": f"Expired {-days} day{'s' if days < -1 else ''} ago — no renewal seen yet",
            "days": days}


def _policy_view(p, today) -> dict:
    return {**dict(p), "status": status(p, today)}


def _flags(mobile: str, names: list, advisor_phone: str) -> list:
    flags = []
    if mobile and mobile == ten_digits(advisor_phone):
        flags.append("This is the advisor's own number — customers can't be reached on it")
    surnames = {n.split()[-1] for n in names if n}
    if len(surnames) >= 3:
        flags.append("Many different names on one number — check it's the customer's own")
    return flags


def customers(conn, query: str = "", advisor_phone: str = "", limit: int | None = 300) -> list:
    """One card per mobile number (a policy without a number gets its own card), current policies only."""
    today = date.today()
    q = clean(query)
    rows = conn.execute("SELECT * FROM policies WHERE renewed_by = '' ORDER BY to_date").fetchall()
    if q:
        digits = re.sub(r"\D", "", q)
        ql = q.lower()
        hit_policies = {r["policy_no"] for r in conn.execute(
            "SELECT policy_no FROM policies WHERE policy_no LIKE ? OR previous_policy_no LIKE ?",
            (f"%{q}%", f"%{q}%")).fetchall()} if digits else set()
        rows = [r for r in rows if ql in (r["proposer_name"] or "").lower()
                or (len(digits) >= 4 and digits in (r["mobile"] or ""))
                or r["policy_no"] in hit_policies or (digits and digits in r["policy_no"])]
    groups = {}
    for r in rows:
        key = r["mobile"] or f"policy:{r['policy_no']}"
        groups.setdefault(key, []).append(r)
    cards = []
    for key, pols in groups.items():
        mobile = "" if key.startswith("policy:") else key
        names = list(dict.fromkeys(name_key(p["proposer_name"]) for p in pols if p["proposer_name"]))
        views = [_policy_view(p, today) for p in pols]
        upcoming = [v for v in views if v["to_date"]]
        nxt = min(upcoming, key=lambda v: v["to_date"]) if upcoming else None
        cards.append({"mobile": mobile, "names": [n.title() for n in names], "policies": len(pols),
                      "terms": [{"date": v["to_date"], "status": v["status"]} for v in views],
                      "next_due": nxt["to_date"] if nxt else "", "next_status": nxt["status"] if nxt else None,
                      "key": key, "flags": _flags(mobile, names, advisor_phone)})
    cards.sort(key=lambda c: (c["next_due"] or "9999", c["mobile"] or "z"))
    return cards[:limit]


def customer(conn, key: str, advisor_phone: str = "") -> dict:
    """Everything about one customer card: its current policies, each with its earlier terms and endorsements."""
    today = date.today()
    if key.startswith("policy:"):
        current = conn.execute("SELECT * FROM policies WHERE policy_no=?", (key[7:],)).fetchall()
        mobile = ""
    else:
        mobile = ten_digits(key)
        current = conn.execute("SELECT * FROM policies WHERE mobile=? AND renewed_by='' ORDER BY to_date",
                               (mobile,)).fetchall()
    out = []
    for p in current:
        history, prev = [], p["previous_policy_no"]
        for _ in range(10):
            if not prev:
                break
            old = conn.execute("SELECT * FROM policies WHERE policy_no=?", (prev,)).fetchone()
            if old is None:
                history.append({"policy_no": prev, "known": False})
                break
            history.append({**_policy_view(old, today), "known": True})
            prev = old["previous_policy_no"]
        notes = [dict(e) for e in conn.execute("SELECT * FROM endorsements WHERE policy_no=? ORDER BY date",
                                               (p["policy_no"],))]
        members = [dict(m) for m in conn.execute("SELECT label, name, relation, dob FROM members WHERE policy_no=? "
                                                 "ORDER BY n", (p["policy_no"],))]
        out.append({**_policy_view(p, today), "history": history, "endorsements": notes, "members": members})
    names = list(dict.fromkeys(name_key(p["proposer_name"]) for p in current if p["proposer_name"]))
    return {"mobile": mobile, "names": [n.title() for n in names], "policies": out,
            "flags": _flags(mobile, names, advisor_phone)}


def summary(conn) -> dict:
    today = date.today().isoformat()
    soon = date.fromordinal(date.today().toordinal() + DUE_SOON_DAYS).isoformat()
    month_ago = date.fromordinal(date.today().toordinal() - 30).isoformat()
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]   # noqa: E731
    return {
        "customers": one("SELECT COUNT(DISTINCT mobile) FROM policies WHERE renewed_by='' AND mobile!=''"),
        "policies": one("SELECT COUNT(*) FROM policies WHERE renewed_by=''"),
        "due_7_days": one("SELECT COUNT(*) FROM policies WHERE renewed_by='' AND to_date BETWEEN ? AND ?", today,
                          date.fromordinal(date.today().toordinal() + 7).isoformat()),
        "due_30_days": one("SELECT COUNT(*) FROM policies WHERE renewed_by='' AND to_date BETWEEN ? AND ?", today, soon),
        # past the due date in the last 30 days and no renewal seen yet (in grace, or lost)
        "lapsed_30_days": one("SELECT COUNT(*) FROM policies WHERE renewed_by='' AND to_date >= ? AND to_date < ?",
                              month_ago, today),
        "renewed_30_days": one("SELECT COUNT(*) FROM policies p WHERE previous_policy_no!='' AND issue_date>=? "
                               "AND EXISTS (SELECT 1 FROM policies o WHERE o.policy_no=p.previous_policy_no)", month_ago),
        "no_mobile": one("SELECT COUNT(*) FROM policies WHERE renewed_by='' AND mobile=''"),
        "last_update": one("SELECT MAX(updated_at) FROM policies") or "",
    }


def policies_for_mobile(conn, mobile: str) -> list:
    """For the WhatsApp bot later: the current policies registered to this number."""
    today = date.today()
    return [_policy_view(p, today) for p in conn.execute(
        "SELECT * FROM policies WHERE mobile=? AND renewed_by='' ORDER BY to_date", (ten_digits(mobile),))]


def also_due(conn, mobile: str, around: list, leave_out: set, days: int = 20) -> list:
    """Other current policies on this number due within `days` of the given due dates
    (date objects) that aren't in `leave_out` — e.g. the 12th's policy when only the
    10th was scraped. [{'policy_no', 'proposer_name', 'to_date'}], soonest first."""
    if not around:
        return []
    lo, hi = (min(around) - timedelta(days=days)).isoformat(), (max(around) + timedelta(days=days)).isoformat()
    rows = conn.execute("SELECT policy_no, proposer_name, to_date FROM policies WHERE mobile=? AND renewed_by='' "
                        "AND to_date BETWEEN ? AND ? ORDER BY to_date", (ten_digits(mobile), lo, hi))
    return [dict(r) for r in rows if r["policy_no"] not in leave_out]


# ── birthdays ────────────────────────────────────────────────────────────────
BIRTHDAY_DAYS_BACK = 2          # a missed birthday is still offered as a belated wish for 2 days
RELATION_WORDS = {"SON": "son", "DAUGHTER": "daughter", "FATHER": "father", "MOTHER": "mother",
                  "WIFE": "wife", "HUSBAND": "husband", "FATHER IN LAW": "father-in-law",
                  "MOTHER IN LAW": "mother-in-law", "GRANDSON": "grandson", "GRANDDAUGHTER": "granddaughter",
                  "BROTHER": "brother", "SISTER": "sister"}


def _birthday_in(year: int, dob: date) -> date:
    """This year's birthday; 29 Feb falls on 28 Feb in other years."""
    try:
        return dob.replace(year=year)
    except ValueError:
        return date(year, 2, 28)


def birthdays(conn, today: date = None, days_back: int = BIRTHDAY_DAYS_BACK) -> list:
    """Insured members whose birthday is today (or up to `days_back` days ago), grouped by the
    WhatsApp number of their policy — one card per number per day. Only policies that are
    current or lapsed within ~6 months. Each person: name, relation, dob, age, policy_no,
    days_ago, wished (already wished this year)."""
    today = today or date.today()
    since = (today - timedelta(days=183)).isoformat()
    rows = conn.execute(
        "SELECT m.name, m.relation, m.dob, p.policy_no, p.mobile, p.proposer_name FROM members m "
        "JOIN policies p ON p.policy_no = m.policy_no "
        "WHERE p.renewed_by='' AND p.mobile != '' AND m.dob != '' AND (p.to_date = '' OR p.to_date >= ?)",
        (since,)).fetchall()
    wished = {(r["person"], r["dob"], r["year"]) for r in conn.execute(
        "SELECT person, dob, year FROM wishes WHERE year IN (?, ?)", (today.year, today.year - 1))}
    # One wish per PERSON, even when they are insured on several policies (a base policy and
    # its top-up, or a son on his father's family policy AND on his own). Prefer the policy
    # where they are SELF — that's their own number.
    chosen = {}
    for r in rows:
        try:
            dob = date.fromisoformat(r["dob"])
        except ValueError:
            continue
        # this year's birthday — or last year's, for a belated wish on 1–2 January
        bday = next((b for b in (_birthday_in(today.year, dob), _birthday_in(today.year - 1, dob))
                     if 0 <= (today - b).days <= days_back), None)
        if bday is None:
            continue
        days_ago = (today - bday).days
        who = (name_key(r["name"]), r["dob"])
        if who not in chosen or (r["relation"] == "SELF" and chosen[who][0]["relation"] != "SELF"):
            chosen[who] = (r, dob, days_ago, bday.year)
    groups = {}
    for (person, _), (r, dob, days_ago, year) in chosen.items():
        key = f"{r['mobile']}:{days_ago}"
        g = groups.setdefault(key, {"key": key, "mobile": r["mobile"], "days_ago": days_ago, "year": year, "people": [],
                                    "proposer": name_key(r["proposer_name"]).title()})
        g["people"].append({"name": person.title(), "relation": r["relation"], "dob": r["dob"],
                            "age": year - dob.year, "policy_no": r["policy_no"],
                            "wished": (person, r["dob"], year) in wished})
    out = sorted(groups.values(), key=lambda g: (g["days_ago"], g["mobile"]))
    for g in out:
        g["wished"] = all(p["wished"] for p in g["people"])
    return out


def record_wish(conn, person: str, dob: str, mobile: str, year: int = None):
    with conn:
        conn.execute("INSERT OR REPLACE INTO wishes (person, dob, year, mobile, sent_at) VALUES (?, ?, ?, ?, ?)",
                     (name_key(person), dob, year or date.today().year, ten_digits(mobile),
                      datetime.now().isoformat(timespec="seconds")))


def record_renewed_policy(
    conn,
    prev_policy_no: str,
    current_policy_no: str = "",
    renewed_date: str = "",
    name: str = "",
    product: str = "",
    sum_insured: str = "",
    premium: str = "",
    mobile: str = "",
    schedule_pdf_path: str = "",
    from_date: str = "",
    to_date: str = "",
) -> str:
    """Record a confirmed renewed policy + optional Policy Schedule PDF without disturbing unpaid scraping data.
    Returns the primary policy_no key stored in `policies` (prefers matching existing prev_policy_no)."""
    now = datetime.now().isoformat(timespec="seconds")
    prev_key = policy_number(prev_policy_no)
    curr_key = policy_number(current_policy_no)
    ren_iso = iso_date(renewed_date) or clean(renewed_date)
    mob = ten_digits(mobile)
    clean_name = re.sub(r"[\s\-–,.]+$", "", clean(name))

    with conn:
        existing = conn.execute("SELECT * FROM policies WHERE policy_no=?", (prev_key,)).fetchone() if prev_key else None
        if existing is not None:
            upd = {
                "manual_status": "renewed",
                "updated_at": now,
            }
            if curr_key and curr_key != prev_key:
                upd["renewed_by"] = curr_key
            if ren_iso:
                upd["renewed_date"] = ren_iso
            if schedule_pdf_path:
                upd["schedule_pdf_path"] = schedule_pdf_path
            if mob and (not existing["mobile"] or MOBILE_RANK.get(existing["mobile_source"] or "", 0) < MOBILE_RANK["portal"]):
                upd["mobile"] = mob
                upd["mobile_source"] = "portal"
            if curr_key and not (existing["previous_policy_no"] or ""):
                # Also create/update the new-term record if we don't have one yet so link_renewals stays healthy
                new_row = conn.execute("SELECT policy_no FROM policies WHERE policy_no=?", (curr_key,)).fetchone()
                if new_row is None and (to_date or ren_iso):
                    conn.execute(
                        """INSERT INTO policies
                           (policy_no, previous_policy_no, proposer_name, product, premium, sum_insured,
                            from_date, to_date, issue_date, mobile, mobile_source, manual_status,
                            renewed_date, schedule_pdf_path, sources, first_seen, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, 'renewed_tab', ?, ?)""",
                        (
                            curr_key,
                            prev_key,
                            clean_name or existing["proposer_name"] or "",
                            clean(product) or existing["product"] or "",
                            amount(premium) or existing["premium"] or "",
                            amount(sum_insured) or existing["sum_insured"] or "",
                            iso_date(from_date),
                            iso_date(to_date),
                            ren_iso,
                            mob or existing["mobile"] or "",
                            "portal" if mob else (existing["mobile_source"] or ""),
                            ren_iso,
                            schedule_pdf_path or "",
                            now,
                            now,
                        ),
                    )
            sets = ", ".join(f"{k}=?" for k in upd)
            conn.execute(f"UPDATE policies SET {sets} WHERE policy_no=?", list(upd.values()) + [prev_key])
            return prev_key

        # No prior record for prev_policy_no — store under prev_key (or curr_key)
        store_key = prev_key or curr_key
        if not store_key:
            return ""
        _upsert(
            conn,
            store_key,
            {
                "proposer_name": clean_name,
                "product": clean(product),
                "premium": amount(premium),
                "sum_insured": amount(sum_insured),
                "from_date": iso_date(from_date),
                "to_date": iso_date(to_date),
                "issue_date": ren_iso,
            },
            "renewed_tab",
            mob,
            "portal" if mob else "",
        )
        upd2 = {"manual_status": "renewed", "updated_at": now}
        if curr_key and curr_key != store_key:
            upd2["renewed_by"] = curr_key
        if ren_iso:
            upd2["renewed_date"] = ren_iso
        if schedule_pdf_path:
            upd2["schedule_pdf_path"] = schedule_pdf_path
        sets = ", ".join(f"{k}=?" for k in upd2)
        conn.execute(f"UPDATE policies SET {sets} WHERE policy_no=?", list(upd2.values()) + [store_key])
        return store_key


def mark_schedule_sent(conn, policy_no: str, sent_at: str = "") -> bool:
    pno = policy_number(policy_no)
    if not pno:
        return False
    ts = sent_at or datetime.now().strftime("%Y-%m-%d %H:%M")
    with conn:
        cur = conn.execute(
            "UPDATE policies SET schedule_sent_at=?, updated_at=? WHERE policy_no=? OR renewed_by=?",
            (ts, datetime.now().isoformat(timespec="seconds"), pno, pno),
        )
    return cur.rowcount > 0


def extract_schedule_period(pdf_path: str) -> dict:
    """Best-effort extraction of policy period (from_date, to_date) from a Policy Schedule PDF."""
    out = {"from_date": "", "to_date": ""}
    if not pdf_path or not os.path.exists(pdf_path):
        return out
    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        if not reader.pages:
            return out
        for page in reader.pages[:4]:
            txt = (page.extract_text() or "").replace("\xa0", " ")
            m = re.search(
                r"(?:Period\s+of\s+Insurance|Policy\s+Period)[^\d]*(\d{1,2}[-/][A-Za-z0-9]{2,3}[-/]\d{4})\s*(?:to|–|-)\s*(?:Midnight\s+of\s*)?(\d{1,2}[-/][A-Za-z0-9]{2,3}[-/]\d{4})",
                txt,
                re.IGNORECASE,
            )
            if not m:
                m = re.search(
                    r"From\s*[:\-]?\s*(\d{1,2}[-/][A-Za-z0-9]{2,3}[-/]\d{4}).{0,60}?(?:To|Expiry)\s*[:\-]?\s*(?:Midnight\s+of\s*)?(\d{1,2}[-/][A-Za-z0-9]{2,3}[-/]\d{4})",
                    txt,
                    re.IGNORECASE | re.DOTALL,
                )
            if m:
                out["from_date"] = iso_date(m.group(1))
                out["to_date"] = iso_date(m.group(2))
                if out["from_date"] and out["to_date"]:
                    break
    except Exception:
        pass
    return out


def extract_schedule_details(pdf_path: str) -> dict:
    """Extract period, scheme (e.g. 2A+2C), zone, tenure, nominee, insured members, and 80D page from a Star Health schedule PDF."""
    details: dict = {
        "from_date": "",
        "to_date": "",
        "scheme": "",
        "zone": "",
        "inception_date": "",
        "policy_year": "",
        "sum_insured": "",
        "cumulative_bonus": "",
        "nominee": "",
        "members": [],
        "sec80d_page": None,
        "total_pages": 0,
    }
    if not pdf_path or not os.path.exists(pdf_path):
        return details
    try:
        import pypdf
        reader = pypdf.PdfReader(pdf_path)
        details["total_pages"] = len(reader.pages)
        period = extract_schedule_period(pdf_path)
        details["from_date"] = period["from_date"]
        details["to_date"] = period["to_date"]

        all_texts = [(p.extract_text() or "").replace("\xa0", " ") for p in reader.pages]
        joined = "\n".join(all_texts)

        # Scheme (e.g. 2A+2C), Inception, Policy Category (strict single-line matches)
        if m := re.search(r"Scheme\s+Description\s*[:\-][ \t]*([0-9]+\s*A(?:\s*\+\s*[0-9]+\s*C)?|Individual|Floater)\b", joined, re.IGNORECASE):
            details["scheme"] = re.sub(r"\s+", "", m.group(1).upper())
        if m := re.search(r"Date\s+of\s+Inception\s+of\s+first\s+policy\s*[:\-][ \t]*(\d{1,2}[-/][A-Za-z0-9]{2,3}[-/]\d{4})", joined, re.IGNORECASE):
            details["inception_date"] = m.group(1).strip()
        if m := re.search(r"Policy\s+Category\s*[:\-][ \t]*([A-Za-z0-9 ]{2,25}?\bYear)\b", joined, re.IGNORECASE):
            cat = m.group(1).strip()
            details["policy_year"] = re.sub(r"\bTwelveth\b", "Twelfth", cat, flags=re.IGNORECASE)
        if m := re.search(r"(?:Basic\s+Floater\s+Sum\s+Insured|Basic\s+Sum\s+Insured)\s*[:\-][ \t]*(?:Rs\.?|₹)\s*([\d,]+)", joined, re.IGNORECASE):
            details["sum_insured"] = m.group(1).replace(",", "").strip()
        if m := re.search(r"(?:Cumulative\s+)?Bonus\s*[:\-][ \t]*(?:Rs\.?|₹)\s*([\d,]+)", joined, re.IGNORECASE):
            details["cumulative_bonus"] = m.group(1).replace(",", "").strip()

        # Nominee (bounded window so blank tables never match across sections)
        if m := re.search(r"Nominee\s+Details.{0,180}?\b1\s+([A-Z][A-Z .]{1,40}?)\s+(Spouse|Son|Daughter|Father|Mother|Self|Brother|Sister|Wife|Husband)\s+(\d{1,3})\s+(\d{1,3})\b", joined, re.IGNORECASE | re.DOTALL):
            pct = int(m.group(4))
            if 1 <= pct <= 100:
                details["nominee"] = f"{title_case(m.group(1).strip())} ({m.group(2).title()} · {pct}%)"

        # Section 80D page (1-indexed)
        for idx, txt in enumerate(all_texts, start=1):
            if re.search(r"Section\s*80\s*D|80\s*D\s+of\s+Income\s+Tax", txt, re.IGNORECASE):
                details["sec80d_page"] = idx
                break

        # Insured persons (from Details of Insured Persons or Customer Identity Card)
        members = []
        seen_ids = set()
        # Pattern matches rows like: "1 G RAMA KRISHNA REDDY Male 25-Feb-1982 44 Self 3946785-1 15-Dec-2014"
        for m in re.finditer(
            r"\b\d{1,2}\s+([A-Z][A-Z .]{1,50}?)\s+(Male|Female|Other)\s+(\d{1,2}-[A-Za-z]{3}-\d{4})\s+(\d{1,3})\s+(Self|Spouse|Son|Daughter|Father|Mother|Wife|Husband|Brother|Sister|Child)\s+([0-9A-Za-z-]+)",
            joined,
            re.IGNORECASE,
        ):
            cid = m.group(6).strip()
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            members.append({
                "name": title_case(m.group(1).strip(" .")),
                "gender": m.group(2).title(),
                "dob": m.group(3),
                "age": m.group(4),
                "relation": m.group(5).title(),
                "id_card": cid,
            })
        if not members:
            # Fallback to Customer Identity Card rows: "NAME 25-Feb-1982 Male 3946785-1"
            for m in re.finditer(
                r"([A-Z][A-Z .]{2,50}?)\s+(\d{1,2}-[A-Za-z]{3}-\d{4})\s+(Male|Female|Other)\s+(\d{4,}-\d+)",
                joined,
            ):
                cid = m.group(4).strip()
                if cid in seen_ids:
                    continue
                seen_ids.add(cid)
                members.append({
                    "name": title_case(m.group(1).strip(" .")),
                    "gender": m.group(3).title(),
                    "dob": m.group(2),
                    "age": "",
                    "relation": "Insured",
                    "id_card": cid,
                })
        details["members"] = members
    except Exception:
        pass
    return details

